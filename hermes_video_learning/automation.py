"""Autonomous discovery planning and source cursor management."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .models import TopicNode, VideoCandidate
from .registry import TopicRegistry
from .sources import (
    search_github_candidates,
    search_arxiv_candidates,
    search_youtube_candidates,
)


DEFAULT_AUTOMATION_CONFIG = {
    "youtube_max_results": 3,
    "paper_max_results": 3,
    "github_max_results": 3,
    "max_candidates_per_cycle": 20,
    "min_score_threshold": 50,
    "youtube_templates": [
        "{topic}",
        "{topic} deep dive",
        "{topic} masterclass",
    ],
    "paper_templates": [
        "{topic}",
        "{topic} valuation",
        "{topic} risk",
    ],
    "github_templates": [
        "{topic}",
        "{topic} toolkit",
        "{topic} playbook",
    ],
}


@dataclass
class AutomationConfig:
    youtube_max_results: int = 3
    paper_max_results: int = 3
    github_max_results: int = 3
    max_candidates_per_cycle: int = 20
    min_score_threshold: int = 50
    youtube_templates: List[str] = field(default_factory=lambda: list(DEFAULT_AUTOMATION_CONFIG["youtube_templates"]))
    paper_templates: List[str] = field(default_factory=lambda: list(DEFAULT_AUTOMATION_CONFIG["paper_templates"]))
    github_templates: List[str] = field(default_factory=lambda: list(DEFAULT_AUTOMATION_CONFIG["github_templates"]))

    @classmethod
    def from_dict(cls, payload: Dict[str, object]) -> "AutomationConfig":
        data = dict(DEFAULT_AUTOMATION_CONFIG)
        data.update(payload or {})
        return cls(
            youtube_max_results=int(data.get("youtube_max_results", 3)),
            paper_max_results=int(data.get("paper_max_results", 3)),
            github_max_results=int(data.get("github_max_results", 3)),
            max_candidates_per_cycle=int(data.get("max_candidates_per_cycle", 20)),
            min_score_threshold=int(data.get("min_score_threshold", 50)),
            youtube_templates=list(data.get("youtube_templates", DEFAULT_AUTOMATION_CONFIG["youtube_templates"])),
            paper_templates=list(data.get("paper_templates", DEFAULT_AUTOMATION_CONFIG["paper_templates"])),
            github_templates=list(data.get("github_templates", DEFAULT_AUTOMATION_CONFIG["github_templates"])),
        )

    def to_dict(self) -> Dict[str, object]:
        return {
            "youtube_max_results": self.youtube_max_results,
            "paper_max_results": self.paper_max_results,
            "github_max_results": self.github_max_results,
            "max_candidates_per_cycle": self.max_candidates_per_cycle,
            "min_score_threshold": self.min_score_threshold,
            "youtube_templates": list(self.youtube_templates),
            "paper_templates": list(self.paper_templates),
            "github_templates": list(self.github_templates),
        }


def load_automation_config(path: Path | str) -> AutomationConfig:
    path = Path(path)
    if not path.exists():
        config = AutomationConfig()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config.to_dict(), indent=2, sort_keys=True))
        return config
    return AutomationConfig.from_dict(json.loads(path.read_text()))


def topic_query_terms(topic: TopicNode) -> List[str]:
    terms = [topic.name]
    if topic.thesis:
        first_phrase = topic.thesis.split(".")[0].strip()
        if first_phrase:
            terms.append(first_phrase)
    terms.extend(topic.keywords[:4])
    return [term for term in terms if term]


def build_queries(topics: Sequence[TopicNode], templates: Sequence[str]) -> List[str]:
    queries: List[str] = []
    seen = set()
    for topic in topics:
        topic_terms = topic_query_terms(topic)
        for template in templates:
            for term in topic_terms[:3]:
                query = template.format(topic=term)
                key = query.strip().lower()
                if key not in seen:
                    seen.add(key)
                    queries.append(query)
    return queries


def discover_automatically(
    registry: TopicRegistry,
    config: Optional[AutomationConfig] = None,
    github_token: Optional[str] = None,
) -> List[VideoCandidate]:
    config = config or AutomationConfig()
    active_topics = registry.active_topics()
    if not active_topics:
        return []

    youtube_queries = build_queries(active_topics, config.youtube_templates)
    paper_queries = build_queries(active_topics, config.paper_templates)
    github_queries = build_queries(active_topics, config.github_templates)

    # Limit queries per source to avoid pulling hundreds of candidates.
    # Pick at most 1 query per topic, capped to max_candidates_per_cycle / 3 per source.
    per_source_cap = max(1, config.max_candidates_per_cycle // 3)
    youtube_queries = youtube_queries[:per_source_cap]
    paper_queries = paper_queries[:per_source_cap]
    github_queries = github_queries[:per_source_cap]

    candidates: List[VideoCandidate] = []
    for query in youtube_queries:
        candidates.extend(search_youtube_candidates(query, max_results=config.youtube_max_results))
        if len(candidates) >= config.max_candidates_per_cycle:
            break
    for query in paper_queries:
        candidates.extend(search_arxiv_candidates(query, max_results=config.paper_max_results))
        if len(candidates) >= config.max_candidates_per_cycle:
            break
    for query in github_queries:
        candidates.extend(search_github_candidates(query, max_results=config.github_max_results, token=github_token))
        if len(candidates) >= config.max_candidates_per_cycle:
            break

    # Hard cap
    candidates = candidates[:config.max_candidates_per_cycle]
    return candidates
