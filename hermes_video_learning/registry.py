"""Topic registry with durable pending/active subtopic tracking."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from .models import TopicNode, utc_now_iso


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "topic"


DEFAULT_TOPICS: List[dict] = [
    {
        "slug": "finance",
        "name": "Finance",
        "thesis": "Use finance content to reinforce valuation, capital allocation, and decision quality.",
        "keywords": ["finance", "valuation", "cfo", "earnings", "fp&a", "fundamentals"],
    },
    {
        "slug": "m-and-a",
        "name": "M&A",
        "thesis": "Track deal structure, diligence, negotiation, and integration patterns that transfer across transactions.",
        "keywords": ["m&a", "merger", "acquisition", "diligence", "deal", "integration"],
    },
    {
        "slug": "business",
        "name": "Business",
        "thesis": "Capture operating leverage, strategy, go-to-market, and management systems.",
        "keywords": ["business", "strategy", "operations", "growth", "management", "leadership"],
    },
    {
        "slug": "trading",
        "name": "Trading",
        "thesis": "Build durable intuition around market structure, execution, and risk management.",
        "keywords": ["trading", "market structure", "execution", "risk", "options", "derivatives"],
    },
    {
        "slug": "asset-management",
        "name": "Asset Management",
        "thesis": "Learn portfolio construction, manager selection, factors, and long-horizon allocation.",
        "keywords": ["asset management", "portfolio", "allocator", "factor", "hedge fund", "private equity"],
    },
    {
        "slug": "coding",
        "name": "Coding",
        "thesis": "Convert technical walkthroughs into reusable implementation patterns and architecture choices.",
        "keywords": ["coding", "python", "javascript", "api", "architecture", "automation", "software"],
    },
    {
        "slug": "yield-protocols",
        "name": "Yield Protocols",
        "thesis": "Study onchain yield, protocol design, token incentives, and risk surfaces.",
        "keywords": ["yield", "protocol", "defi", "stablecoin", "liquidity", "staking", "restaking"],
    },
    {
        "slug": "hermes-agents",
        "name": "Hermes AI Agents",
        "thesis": "Study how people use Hermes and similar agent frameworks to automate workflows, manage tasks, and orchestrate multi-agent systems.",
        "keywords": ["hermes", "agent", "automation", "workflow", "orchestration", "multi-agent", "hermes-agent"],
    },
    {
        "slug": "ai-agent-architecture",
        "name": "AI Agent Architecture",
        "thesis": "Learn agent design patterns: tool use, planning loops, memory systems, retrieval, and delegation strategies.",
        "keywords": ["agent architecture", "tool use", "planning", "memory", "retrieval", "agentic", "function calling", "mcp"],
    },
    {
        "slug": "ai-self-improvement",
        "name": "AI Self-Improvement",
        "thesis": "Explore metacognitive AI, self-modifying systems, automated skill acquisition, and how AI can learn to improve its own workflows.",
        "keywords": ["self-improvement", "self-modifying", "metacognition", "automated skill", "self-reflection", "recursive improvement", "bootstrapping"],
    },
    {
        "slug": "llm-tooling",
        "name": "LLM Tooling",
        "thesis": "Track practical LLM tooling: fine-tuning approaches, prompting techniques, evaluation, inference optimization, and deployment patterns.",
        "keywords": ["llm", "fine-tuning", "prompting", "rag", "inference", "vllm", "quantization", "fine tuning", "evaluation"],
    },
]


class TopicRegistry:
    """Persistent registry for active topics and approved/pending expansions."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.topics: Dict[str, TopicNode] = {}
        self.version = 1
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self._seed_defaults()
            self.save()
            return

        payload = json.loads(self.path.read_text())
        self.version = int(payload.get("version", 1))
        self.topics = {
            item["slug"]: TopicNode.from_dict(item)
            for item in payload.get("topics", [])
        }
        if not self.topics:
            self._seed_defaults()
            self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": self.version,
            "topics": [topic.to_dict() for topic in self.topics.values()],
        }
        self.path.write_text(json.dumps(payload, indent=2, sort_keys=True))

    def _seed_defaults(self) -> None:
        self.topics = {}
        for row in DEFAULT_TOPICS:
            topic = TopicNode(
                slug=row["slug"],
                name=row["name"],
                status="active",
                thesis=row["thesis"],
                keywords=tuple(row["keywords"]),
                approved_at=utc_now_iso(),
            )
            self.topics[topic.slug] = topic

    def ensure_topic(self, name: str, parent_slug: Optional[str] = None, thesis: str = "") -> TopicNode:
        slug = slugify(name)
        topic = self.topics.get(slug)
        if topic:
            return topic
        topic = TopicNode(
            slug=slug,
            name=name,
            parent_slug=parent_slug,
            status="pending",
            thesis=thesis,
        )
        self.topics[slug] = topic
        self.save()
        return topic

    def propose_topic(
        self,
        name: str,
        parent_slug: Optional[str] = None,
        thesis: str = "",
        evidence: Optional[str] = None,
        source_video_id: Optional[str] = None,
    ) -> TopicNode:
        topic = self.ensure_topic(name=name, parent_slug=parent_slug, thesis=thesis)
        if topic.status == "active":
            return topic
        topic.status = "pending"
        topic.parent_slug = parent_slug
        if thesis:
            topic.thesis = thesis
        if evidence:
            topic.notes.append(evidence)
        if source_video_id and source_video_id not in topic.learned_video_ids:
            topic.metadata.setdefault("proposal_video_ids", [])
            if source_video_id not in topic.metadata["proposal_video_ids"]:
                topic.metadata["proposal_video_ids"].append(source_video_id)
        topic.metadata["last_proposed_at"] = utc_now_iso()
        self.save()
        return topic

    def approve_topic(self, slug: str) -> TopicNode:
        topic = self.topics[slug]
        topic.status = "active"
        topic.approved_at = utc_now_iso()
        topic.rejected_at = None
        self.save()
        return topic

    def reject_topic(self, slug: str) -> TopicNode:
        topic = self.topics[slug]
        topic.status = "rejected"
        topic.rejected_at = utc_now_iso()
        self.save()
        return topic

    def record_learning(self, slug: str, video_id: str) -> TopicNode:
        topic = self.topics[slug]
        if video_id not in topic.learned_video_ids:
            topic.learned_video_ids.append(video_id)
            topic.learned_count += 1
            topic.metadata["last_learned_at"] = utc_now_iso()
            self.save()
        return topic

    def active_topics(self) -> List[TopicNode]:
        return [topic for topic in self.topics.values() if topic.status == "active"]

    def pending_topics(self) -> List[TopicNode]:
        return [topic for topic in self.topics.values() if topic.status == "pending"]

    def by_slug(self, slug: str) -> Optional[TopicNode]:
        return self.topics.get(slug)

    def to_dict(self) -> Dict[str, object]:
        return {
            "version": self.version,
            "topics": [topic.to_dict() for topic in self.topics.values()],
        }
