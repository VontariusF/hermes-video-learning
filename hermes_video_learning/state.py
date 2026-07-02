"""Durable queue and review state for the video learning system."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from .models import LearningArtifact, TopicNode, VideoCandidate


DEFAULT_REJECT_COOLDOWN_DAYS = 7
DEFAULT_RETRY_BACKOFF_MINUTES = 15
STUCK_JOB_TTL_MINUTES = 10


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except Exception:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class VideoLearningState:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.data = {
            "candidates": [],
            "topic_proposals": [],
            "approved_video_ids": [],
            "rejected_video_ids": [],
            "learned_video_ids": [],
            "artifacts": [],
            "discovery_seen_keys": [],
            "source_cursors": {},
            "learning_queue": [],
            "active_learning_job": "",
        }
        self.load()

    def load(self) -> None:
        if self.path.exists():
            payload = json.loads(self.path.read_text())
            self.data.update(payload)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Atomic write: temp file + rename
            fd, tmp_path = tempfile.mkstemp(
                dir=str(self.path.parent), suffix=".tmp", prefix=".state_"
            )
            try:
                with os.fdopen(fd, "w") as f:
                    json.dump(self.data, f, indent=2, sort_keys=True)
                os.replace(tmp_path, self.path)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise

    def recover_stuck_job(self) -> None:
        """Release an active_learning_job stuck for longer than STUCK_JOB_TTL_MINUTES."""
        with self._lock:
            job = self.data.get("active_learning_job")
            if not job:
                return
            candidate = self.get_candidate(job)
            if not candidate:
                self.data["active_learning_job"] = ""
                self.save()
                return
            started = _parse_iso(candidate.learning_started_at)
            if started and (_utcnow() - started).total_seconds() > STUCK_JOB_TTL_MINUTES * 60:
                candidate.status = "failed"
                candidate.last_error = "stuck_job_recovery"
                candidate.last_attempt_at = _utcnow().isoformat()
                self.upsert_candidate(candidate)
                self.data["active_learning_job"] = ""
                self.save()

    def upsert_candidate(self, candidate: VideoCandidate) -> None:
        items = [
            item for item in self.data["candidates"]
            if item.get("source_key") not in {candidate.source_key, candidate.video_id}
            and item.get("video_id") not in {candidate.source_key, candidate.video_id}
        ]
        payload = candidate.to_dict()
        payload["source_key"] = candidate.source_key
        items.append(payload)
        self.data["candidates"] = items
        self.save()

    def candidates(self) -> List[VideoCandidate]:
        return [VideoCandidate.from_dict(item) for item in self.data["candidates"]]

    def get_candidate(self, video_id: str) -> Optional[VideoCandidate]:
        for item in self.data["candidates"]:
            if item.get("source_key") == video_id or item.get("video_id") == video_id:
                return VideoCandidate.from_dict(item)
        return None

    def get_candidate_by_key(self, source_key: str) -> Optional[VideoCandidate]:
        return self.get_candidate(source_key)

    def update_candidate(self, candidate: VideoCandidate) -> VideoCandidate:
        self.upsert_candidate(candidate)
        return candidate

    def should_resurface(self, existing: Optional[VideoCandidate], incoming: VideoCandidate) -> bool:
        if not existing:
            return True
        if existing.hard_blacklisted:
            return False
        if existing.content_hash and existing.content_hash != incoming.content_hash:
            return True
        now = _utcnow()
        suppressed_until = _parse_iso(existing.suppressed_until)
        if suppressed_until and suppressed_until > now:
            return False
        next_retry = _parse_iso(existing.next_retry_at)
        if existing.status == "failed" and next_retry and next_retry > now:
            return False
        if existing.status in {"learning", "approved", "pending_review"}:
            return False
        if existing.status == "learned":
            return False
        return existing.status in {"rejected", "suppressed", "deferred", "failed", "discovered"}

    def should_emit_candidate(self, candidate: VideoCandidate) -> bool:
        existing = self.get_candidate_by_key(candidate.source_key)
        if not existing:
            return True
        return self.should_resurface(existing, candidate)

    def merge_discovered_candidate(self, incoming: VideoCandidate) -> VideoCandidate:
        existing = self.get_candidate_by_key(incoming.source_key)
        if not existing:
            incoming.status = "pending_review"
            incoming.last_discovered_at = _utcnow().isoformat()
            return incoming

        content_changed = existing.content_hash and existing.content_hash != incoming.content_hash

        incoming.approved_at = existing.approved_at
        incoming.enqueued_at = existing.enqueued_at
        incoming.learning_started_at = existing.learning_started_at
        incoming.learned_at = existing.learned_at
        incoming.rejected_at = existing.rejected_at
        incoming.deferred_at = existing.deferred_at
        incoming.retry_count = existing.retry_count
        incoming.last_error = existing.last_error
        incoming.last_attempt_at = existing.last_attempt_at
        incoming.hard_blacklisted = existing.hard_blacklisted
        incoming.last_discovered_at = _utcnow().isoformat()
        incoming.last_rescored_at = _utcnow().isoformat()

        if existing.hard_blacklisted:
            incoming.status = "suppressed"
            incoming.suppressed_until = None
            incoming.suppression_reason = existing.suppression_reason or "manual_blacklist"
            return incoming

        now = _utcnow()
        suppressed_until = _parse_iso(existing.suppressed_until)
        next_retry = _parse_iso(existing.next_retry_at)
        if content_changed:
            incoming.status = "pending_review"
            incoming.suppressed_until = None
            incoming.suppression_reason = ""
            incoming.next_retry_at = None
            return incoming
        if suppressed_until and suppressed_until > now:
            incoming.status = "suppressed"
            incoming.suppressed_until = existing.suppressed_until
            incoming.suppression_reason = existing.suppression_reason or "cooldown_reject"
            return incoming
        if existing.status == "failed" and next_retry and next_retry > now:
            incoming.status = "failed"
            incoming.next_retry_at = existing.next_retry_at
            incoming.suppression_reason = existing.suppression_reason
            return incoming

        incoming.status = "pending_review"
        incoming.suppressed_until = None
        incoming.suppression_reason = ""
        incoming.next_retry_at = None
        return incoming

    def mark_approved(self, video_id: str) -> None:
        self._append_unique("approved_video_ids", video_id)
        self._remove_from("rejected_video_ids", video_id)
        candidate = self.get_candidate(video_id)
        if candidate:
            candidate.status = "approved"
            candidate.approved_at = candidate.approved_at or _utcnow().isoformat()
            candidate.suppressed_until = None
            candidate.suppression_reason = ""
            self.upsert_candidate(candidate)
        self.save()

    def mark_rejected(self, video_id: str, cooldown_days: int = DEFAULT_REJECT_COOLDOWN_DAYS) -> None:
        self._append_unique("rejected_video_ids", video_id)
        self._remove_from("approved_video_ids", video_id)
        candidate = self.get_candidate(video_id)
        if candidate:
            candidate.status = "suppressed"
            candidate.rejected_at = _utcnow().isoformat()
            candidate.suppressed_until = (_utcnow() + timedelta(days=cooldown_days)).isoformat()
            candidate.suppression_reason = "cooldown_reject"
            queue = self.data.get("learning_queue", [])
            if video_id in queue and self.data.get("active_learning_job") != video_id:
                self.data["learning_queue"] = [item for item in queue if item != video_id]
            self.upsert_candidate(candidate)
        self.save()

    def mark_learned(self, video_id: str, artifact: LearningArtifact) -> None:
        self._append_unique("learned_video_ids", video_id)
        self._remove_from("approved_video_ids", video_id)
        queue = self.data.get("learning_queue", [])
        self.data["learning_queue"] = [item for item in queue if item != video_id]
        if self.data.get("active_learning_job") == video_id:
            self.data["active_learning_job"] = ""
        self.data["artifacts"] = [
            item for item in self.data["artifacts"] if item["video_id"] != video_id
        ]
        self.data["artifacts"].append(artifact.to_dict())
        candidate = self.get_candidate(video_id)
        if candidate:
            candidate.status = "learned"
            candidate.learned_at = _utcnow().isoformat()
            self.upsert_candidate(candidate)
        self.save()

    def artifacts(self) -> List[LearningArtifact]:
        return [LearningArtifact.from_dict(item) for item in self.data["artifacts"]]

    def has_seen_candidate(self, source_key: str) -> bool:
        return source_key in self.data.get("discovery_seen_keys", [])

    def mark_seen_candidate(self, source_key: str) -> None:
        self._append_unique("discovery_seen_keys", source_key)
        self.save()

    def update_source_cursor(self, source_name: str, cursor: str) -> None:
        self.data.setdefault("source_cursors", {})[source_name] = cursor
        self.save()

    def get_source_cursor(self, source_name: str) -> str:
        return str(self.data.get("source_cursors", {}).get(source_name, ""))

    def enqueue_candidate(self, video_id: str) -> bool:
        candidate = self.get_candidate(video_id)
        if not candidate:
            return False
        if candidate.hard_blacklisted:
            return False
        if candidate.status in {"approved", "learning", "learned"}:
            if video_id not in self.data["learning_queue"] and self.data.get("active_learning_job") != video_id:
                self._append_unique("learning_queue", video_id)
                self.save()
            return True
        candidate.status = "approved"
        candidate.approved_at = candidate.approved_at or _utcnow().isoformat()
        candidate.enqueued_at = _utcnow().isoformat()
        candidate.suppressed_until = None
        candidate.suppression_reason = ""
        self.upsert_candidate(candidate)
        self._append_unique("learning_queue", video_id)
        self.save()
        return True

    def dequeue_next_candidate(self) -> Optional[VideoCandidate]:
        with self._lock:
            if self.data.get("active_learning_job"):
                return self.get_candidate(self.data["active_learning_job"])
            queue = self.data.get("learning_queue", [])
            while queue:
                video_id = queue[0]
                candidate = self.get_candidate(video_id)
                if not candidate:
                    queue = queue[1:]
                    self.data["learning_queue"] = queue
                    self.save()
                    continue
                if candidate.status == "failed":
                    next_retry = _parse_iso(candidate.next_retry_at)
                    if next_retry and next_retry > _utcnow():
                        # Skip past this failed candidate, try the next one
                        queue = queue[1:]
                        self.data["learning_queue"] = queue
                        self.save()
                        continue
                if candidate.status in {"suppressed", "learned"} and not candidate.hard_blacklisted:
                    queue = queue[1:]
                    self.data["learning_queue"] = queue
                    self.save()
                    continue
                if candidate.hard_blacklisted:
                    queue = queue[1:]
                    self.data["learning_queue"] = queue
                    self.save()
                    continue
                self.data["active_learning_job"] = video_id
                candidate.status = "learning"
                candidate.learning_started_at = _utcnow().isoformat()
                candidate.last_attempt_at = candidate.learning_started_at
                self.upsert_candidate(candidate)
                self.save()
                return candidate
            self.data["learning_queue"] = []
            self.save()
            return None

    def complete_active_job(self, artifact: LearningArtifact) -> None:
        video_id = artifact.video_id
        self.data["active_learning_job"] = ""
        self.data["learning_queue"] = [item for item in self.data.get("learning_queue", []) if item != video_id]
        self.mark_learned(video_id, artifact)

    def fail_active_job(self, video_id: str, error: str, retry_backoff_minutes: int = DEFAULT_RETRY_BACKOFF_MINUTES) -> None:
        candidate = self.get_candidate(video_id)
        if not candidate:
            return
        self.data["active_learning_job"] = ""
        candidate.status = "failed"
        candidate.retry_count += 1
        candidate.last_error = error
        candidate.last_attempt_at = _utcnow().isoformat()
        candidate.next_retry_at = (_utcnow() + timedelta(minutes=retry_backoff_minutes * max(1, candidate.retry_count))).isoformat()
        self.upsert_candidate(candidate)
        self.save()

    def blacklist_candidate(self, video_id: str, reason: str = "manual_blacklist") -> None:
        candidate = self.get_candidate(video_id)
        if not candidate:
            return
        candidate.status = "suppressed"
        candidate.hard_blacklisted = True
        candidate.suppression_reason = reason
        candidate.suppressed_until = None
        self.upsert_candidate(candidate)
        self.save()

    def rescore_queue(self) -> List[VideoCandidate]:
        queued = []
        for video_id in list(self.data.get("learning_queue", [])):
            candidate = self.get_candidate(video_id)
            if candidate:
                candidate.last_rescored_at = _utcnow().isoformat()
                queued.append(candidate)
                self.upsert_candidate(candidate)
        self.save()
        return queued

    def _append_unique(self, key: str, value: str) -> None:
        if value not in self.data[key]:
            self.data[key].append(value)

    def _remove_from(self, key: str, value: str) -> None:
        self.data[key] = [item for item in self.data[key] if item != value]
