"""Hermes-backed weekly multi-source learning system."""

from .models import LearningArtifact, TopicNode, VideoCandidate
from .registry import TopicRegistry
from .runner import VideoLearningSystem
from .sources import (
    candidate_from_github,
    candidate_from_paper,
    candidate_from_youtube,
    discover_candidates_from_queries,
    normalize_text,
)

__all__ = [
    "LearningArtifact",
    "TopicNode",
    "VideoCandidate",
    "TopicRegistry",
    "VideoLearningSystem",
    "candidate_from_github",
    "candidate_from_paper",
    "candidate_from_youtube",
    "discover_candidates_from_queries",
    "normalize_text",
]
