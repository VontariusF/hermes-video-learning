"""Orchestration for discovery, approval, and learning."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from .control_plane import (
    TelegramPublisher,
    build_candidate_card,
    build_lobby_message,
    build_topic_proposal_card,
    build_weekly_digest,
)
from .automation import AutomationConfig, discover_automatically, load_automation_config
from .learning import LearningStore, TranscriptLearner, fetch_youtube_transcript_text
from .models import LearningArtifact, TopicNode, VideoCandidate, utc_now_iso
from .registry import TopicRegistry
from .scoring import propose_expansions, rank_candidates
from .state import VideoLearningState


@dataclass
class CycleResult:
    ranked_candidates: List[VideoCandidate]
    proposals: List[TopicNode]
    artifacts: List[LearningArtifact]


class VideoLearningSystem:
    """Stateful coordinator for the Hermes-backed video learning loop."""

    def __init__(
        self,
        root_dir: Path | str,
        registry_path: Path | str | None = None,
        state_path: Path | str | None = None,
        automation_config_path: Path | str | None = None,
        bot_token: str = "",
        chat_id: str = "",
        thread_id: str | int | None = None,
    ):
        self.root_dir = Path(root_dir)
        self.registry = TopicRegistry(registry_path or (self.root_dir / "topic_registry.json"))
        self.state = VideoLearningState(state_path or (self.root_dir / "state.json"))
        self.automation_config = load_automation_config(
            automation_config_path or (self.root_dir / "automation.json")
        )
        self.store = LearningStore(self.root_dir / "learning")
        self.learner = TranscriptLearner(self.store)
        self.publisher = TelegramPublisher(bot_token, chat_id, thread_id) if bot_token and chat_id else None

    def discover(self, raw_candidates: Sequence[VideoCandidate]) -> CycleResult:
        seen_ids = set(self.state.data.get("learned_video_ids", []))
        seen_ids.update(self.state.data.get("approved_video_ids", []))
        seen_ids.update(self.state.data.get("rejected_video_ids", []))
        discoverable: List[VideoCandidate] = []
        for candidate in raw_candidates:
            if not self.state.should_emit_candidate(candidate):
                continue
            candidate = self.state.merge_discovered_candidate(candidate)
            discoverable.append(candidate)
        ranked = rank_candidates(discoverable, self.registry, seen_ids=seen_ids)
        proposals: List[TopicNode] = []
        for candidate in ranked:
            self.state.mark_seen_candidate(candidate.source_key)
            self.state.upsert_candidate(candidate)
            proposals.extend(propose_expansions(candidate, self.registry))
        if ranked:
            self.state.update_source_cursor("discover", utc_now_iso())
        return CycleResult(ranked_candidates=ranked, proposals=proposals, artifacts=[])

    def autodiscover(self, github_token: Optional[str] = None) -> CycleResult:
        raw_candidates = discover_automatically(self.registry, self.automation_config, github_token=github_token)
        result = self.discover(raw_candidates)
        if result.ranked_candidates:
            self.state.update_source_cursor("youtube", utc_now_iso())
            self.state.update_source_cursor("paper", utc_now_iso())
            self.state.update_source_cursor("github", utc_now_iso())
        return result

    def approve_candidate(self, video_id: str) -> Optional[VideoCandidate]:
        candidate = self.state.get_candidate(video_id)
        if not candidate:
            return None
        if candidate.status in {"learning", "learned"}:
            return candidate
        if candidate.status == "approved" and candidate.source_key in self.state.data.get("learning_queue", []):
            return candidate
        candidate.status = "approved"
        candidate.approved_at = candidate.approved_at or utc_now_iso()
        self.state.upsert_candidate(candidate)
        self.state.mark_approved(video_id)
        self.state.enqueue_candidate(video_id)
        return candidate

    def reject_candidate(self, video_id: str) -> Optional[VideoCandidate]:
        candidate = self.state.get_candidate(video_id)
        if not candidate:
            return None
        candidate.status = "suppressed"
        self.state.upsert_candidate(candidate)
        self.state.mark_rejected(video_id)
        queue = self.state.data.get("learning_queue", [])
        if video_id in queue and self.state.data.get("active_learning_job") != video_id:
            self.state.data["learning_queue"] = [item for item in queue if item != video_id]
            self.state.save()
        return candidate

    def defer_candidate(self, video_id: str) -> Optional[VideoCandidate]:
        candidate = self.state.get_candidate(video_id)
        if not candidate:
            return None
        candidate.status = "deferred"
        candidate.deferred_at = utc_now_iso()
        self.state.upsert_candidate(candidate)
        return candidate

    def blacklist_candidate(self, video_id: str, reason: str = "manual_blacklist") -> Optional[VideoCandidate]:
        candidate = self.state.get_candidate(video_id)
        if not candidate:
            return None
        self.state.blacklist_candidate(video_id, reason=reason)
        return self.state.get_candidate(video_id)

    def approve_topic(self, slug: str) -> Optional[TopicNode]:
        topic = self.registry.by_slug(slug)
        if not topic:
            return None
        approved = self.registry.approve_topic(slug)
        self.rescore_learning_queue()
        return approved

    def reject_topic(self, slug: str) -> Optional[TopicNode]:
        topic = self.registry.by_slug(slug)
        if not topic:
            return None
        return self.registry.reject_topic(slug)

    def learn_approved(
        self,
        video_id: str,
        transcript: object,
        topic_slug: Optional[str] = None,
        notes: Optional[Sequence[str]] = None,
    ) -> Optional[LearningArtifact]:
        candidate = self.state.get_candidate(video_id)
        if not candidate:
            return None
        topic_slug = topic_slug or (candidate.matched_topics[0] if candidate.matched_topics else None)
        if not topic_slug:
            return None
        topic = self.registry.by_slug(topic_slug)
        if not topic or topic.status != "active":
            return None
        self.state.enqueue_candidate(video_id)
        if self.state.data.get("active_learning_job") and self.state.data.get("active_learning_job") != video_id:
            return None
        processed = self.process_learning_queue(max_jobs=1)
        return processed[0] if processed else None

    def _best_effort_source_text(self, candidate: VideoCandidate) -> str:
        if candidate.source_type == "youtube":
            return fetch_youtube_transcript_text(candidate.source_key) or ""
        return candidate.normalized_text or candidate.description or ""

    def _learn_candidate(
        self,
        candidate: VideoCandidate,
        transcript: object,
        topic: TopicNode,
        notes: Optional[Sequence[str]] = None,
    ) -> Optional[LearningArtifact]:
        try:
            artifact = self.learner.learn(candidate, topic, transcript, extra_notes=notes)
        except Exception as exc:
            self.state.fail_active_job(candidate.source_key, str(exc))
            return None
        topic = self.registry.record_learning(topic.slug, candidate.video_id)
        self.store.maybe_write_skill_stub(artifact, topic)
        self.state.complete_active_job(artifact)
        return artifact

    def process_learning_queue(self, max_jobs: int = 1) -> List[LearningArtifact]:
        artifacts: List[LearningArtifact] = []
        self.state.recover_stuck_job()
        if self.state.data.get("active_learning_job"):
            return artifacts
        processed = 0
        while processed < max_jobs:
            candidate = self.state.dequeue_next_candidate()
            if not candidate:
                break
            topic_slug = candidate.matched_topics[0] if candidate.matched_topics else None
            topic = self.registry.by_slug(topic_slug) if topic_slug else None
            if not topic or topic.status != "active":
                self.state.fail_active_job(candidate.source_key, "missing_active_topic")
                continue
            transcript = self._best_effort_source_text(candidate)
            if not transcript or len(transcript.strip()) < 50:
                self.state.fail_active_job(candidate.source_key, "transcript_unavailable")
                continue
            artifact = self._learn_candidate(candidate, transcript, topic)
            if artifact:
                artifacts.append(artifact)
                processed += 1
            else:
                continue
        return artifacts

    def rescore_learning_queue(self) -> List[VideoCandidate]:
        queued = self.state.rescore_queue()
        rescored: List[VideoCandidate] = []
        for candidate in queued:
            ranked = rank_candidates([candidate], self.registry, seen_ids=set())
            if ranked:
                self.state.upsert_candidate(ranked[0])
                rescored.append(ranked[0])
        return rescored

    def weekly_digest(self) -> str:
        return build_weekly_digest(
            monday_topics=self.registry.active_topics(),
            wednesday_queue=self.state.candidates(),
            friday_artifacts=self.state.artifacts(),
        )

    def telegram_card_for_candidate(self, candidate: VideoCandidate) -> dict:
        return build_candidate_card(candidate)

    def telegram_card_for_topic(self, topic: TopicNode) -> dict:
        return build_topic_proposal_card(topic)

    def telegram_lobby(self) -> str:
        topics = self.registry.active_topics()
        topic = topics[0] if topics else TopicNode(slug="video-learning", name="Video Learning")
        return build_lobby_message(topic)

    def send_candidate(self, candidate: VideoCandidate) -> dict:
        if not self.publisher:
            return {"ok": False, "error": "telegram publisher disabled"}
        card = build_candidate_card(candidate)
        return self.publisher.send(card["text"], card["reply_markup"])

    def send_topic(self, topic: TopicNode) -> dict:
        if not self.publisher:
            return {"ok": False, "error": "telegram publisher disabled"}
        card = build_topic_proposal_card(topic)
        return self.publisher.send(card["text"], card["reply_markup"])

    def send_digest(self) -> dict:
        if not self.publisher:
            return {"ok": False, "error": "telegram publisher disabled"}
        return self.publisher.send(self.weekly_digest())
