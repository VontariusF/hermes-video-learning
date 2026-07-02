"""Core data models for the weekly multi-source learning system."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
from typing import Any, Dict, List, Optional, Tuple


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TopicNode:
    slug: str
    name: str
    parent_slug: Optional[str] = None
    status: str = "active"
    thesis: str = ""
    keywords: Tuple[str, ...] = field(default_factory=tuple)
    created_at: str = field(default_factory=utc_now_iso)
    approved_at: Optional[str] = None
    rejected_at: Optional[str] = None
    learned_count: int = 0
    learned_video_ids: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["keywords"] = list(self.keywords)
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TopicNode":
        payload = dict(data)
        payload["keywords"] = tuple(payload.get("keywords", []))
        return cls(**payload)


@dataclass
class VideoCandidate:
    video_id: str
    title: str
    url: str
    channel: str
    source_type: str = "youtube"
    source_id: Optional[str] = None
    published_at: Optional[str] = None
    duration_seconds: Optional[int] = None
    views: Optional[int] = None
    description: str = ""
    source: str = "youtube"
    transcript_preview: str = ""
    normalized_text: str = ""
    source_name: str = ""
    source_warning: str = ""
    status: str = "pending"
    approved_at: Optional[str] = None
    enqueued_at: Optional[str] = None
    learning_started_at: Optional[str] = None
    learned_at: Optional[str] = None
    rejected_at: Optional[str] = None
    deferred_at: Optional[str] = None
    suppressed_until: Optional[str] = None
    suppression_reason: str = ""
    hard_blacklisted: bool = False
    retry_count: int = 0
    next_retry_at: Optional[str] = None
    last_error: str = ""
    last_attempt_at: Optional[str] = None
    last_discovered_at: Optional[str] = None
    last_rescored_at: Optional[str] = None
    score: float = 0.0
    topic_fit: float = 0.0
    source_quality: float = 0.0
    novelty: float = 0.0
    learning_value: float = 0.0
    matched_topics: List[str] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    content_hash: str = ""

    def __post_init__(self) -> None:
        if not self.source_id:
            self.source_id = self.video_id
        if not self.source_name:
            self.source_name = self.channel or self.source_type.title()
        if not self.source:
            self.source = self.source_type
        if not self.normalized_text:
            self.normalized_text = self.transcript_preview or self.description or self.title
        if not self.status:
            self.status = "discovered"
        if not self.content_hash:
            self.content_hash = hashlib.sha256(
                "|".join([
                    self.source_type or "",
                    self.source_key,
                    self.title or "",
                    self.url or "",
                    self.normalized_text or "",
                ]).encode("utf-8")
            ).hexdigest()

    @property
    def source_key(self) -> str:
        return self.source_id or self.video_id

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "VideoCandidate":
        payload = dict(data)
        payload.pop("source_key", None)
        return cls(**payload)


@dataclass
class LearningArtifact:
    video_id: str
    topic_slug: str
    topic_name: str
    title: str
    source_url: str
    summary: str
    source_type: str = "youtube"
    source_id: Optional[str] = None
    source_name: str = ""
    key_takeaways: List[str] = field(default_factory=list)
    claims: List[str] = field(default_factory=list)
    vocabulary: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    transcript_excerpt: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)
    metadata: Dict[str, Any] = field(default_factory=dict)
    learning_index: int = 0

    def __post_init__(self) -> None:
        if not self.source_id:
            self.source_id = self.video_id
        if not self.source_name:
            self.source_name = self.title

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LearningArtifact":
        return cls(**dict(data))

    def to_markdown(self) -> str:
        takeaways = "\n".join(f"- {item}" for item in self.key_takeaways) or "- None"
        claims = "\n".join(f"- {item}" for item in self.claims) or "- None"
        vocab = "\n".join(f"- {item}" for item in self.vocabulary) or "- None"
        notes = "\n".join(f"- {item}" for item in self.notes) or "- None"
        excerpt = "\n".join(f"> {line}" for line in self.transcript_excerpt[:8]) or "> None"
        return (
            f"# {self.title}\n\n"
            f"- Topic: `{self.topic_name}` (`{self.topic_slug}`)\n"
            f"- Source type: `{self.source_type}`\n"
            f"- Source: {self.source_url}\n"
            f"- Created: {self.created_at}\n\n"
            f"## Summary\n{self.summary}\n\n"
            f"## Key Takeaways\n{takeaways}\n\n"
            f"## Claims\n{claims}\n\n"
            f"## Vocabulary\n{vocab}\n\n"
            f"## Reusable Notes\n{notes}\n\n"
            f"## Transcript Excerpt\n{excerpt}\n"
        )
