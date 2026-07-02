"""Discovery scoring and topic-expansion heuristics."""

from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .models import TopicNode, VideoCandidate
from .registry import TopicRegistry, slugify


LEARNING_SIGNAL_TERMS = {
    "deep dive",
    "explained",
    "masterclass",
    "lecture",
    "case study",
    "framework",
    "walkthrough",
    "from scratch",
    "how to",
    "primer",
    "seminar",
    "tutorial",
    "architecture",
    "strategy",
    "model",
    "interview",
}

EXPANSION_TRIGGERS = {
    "finance": {
        "private credit": "Credit markets deserve their own lane because private credit has a distinct underwriting and risk framework.",
        "equity research": "Equity research deserves explicit tracking because it produces reusable valuation and catalyst patterns.",
        "fp&a": "FP&A is operationally distinct and can become a durable decision-making subtopic.",
        "valuation": "Valuation should expand because it recurs across deal, portfolio, and strategy content.",
    },
    "m-and-a": {
        "lbo": "LBO mechanics deserve their own lane because they recur in deal evaluation and structuring discussions.",
        "due diligence": "Due diligence is a reusable subtopic because the operating checklist transfers across deals.",
        "integration": "Post-close integration is a distinct skill lane with repeatable operating lessons.",
    },
    "business": {
        "go-to-market": "Go-to-market deserves explicit tracking because sales, pricing, and distribution lessons compound.",
        "pricing": "Pricing strategy is a high-value subtopic because it drives margin and positioning decisions.",
        "operations": "Operations is broad enough to split because process design and throughput have reusable patterns.",
    },
    "trading": {
        "market microstructure": "Microstructure is a distinct edge source with durable execution and spread lessons.",
        "options": "Options deserves a dedicated lane because contract structure and Greeks recur in practice.",
        "execution": "Execution should be separated because fill quality and slippage are recurring practical lessons.",
    },
    "asset-management": {
        "factor investing": "Factor investing is a strong subtopic because it creates reusable portfolio construction rules.",
        "allocator mindset": "Allocator mindset is distinct from manager selection and should be tracked separately.",
    },
    "coding": {
        "software architecture": "Architecture deserves a separate lane because patterns are reusable across codebases.",
        "data engineering": "Data engineering is a durable subtopic because pipelines, schemas, and orchestration recur.",
        "api design": "API design should be explicit because it affects integration quality and maintainability.",
    },
    "yield-protocols": {
        "restaking": "Restaking is a distinct DeFi subtopic with enough novelty and risk nuance to merit its own lane.",
        "liquidity mining": "Liquidity mining deserves explicit tracking because incentives and emissions recur across protocols.",
        "protocol risk": "Protocol risk should be isolated because the risk surface is the main lesson in many yield systems.",
    },
}


def _keyword_score(text: str, keywords: Sequence[str]) -> float:
    if not keywords:
        return 0.0
    haystack = text.lower()
    hits = 0.0
    for keyword in keywords:
        if keyword.lower() in haystack:
            hits += 1.0
    return min(hits / len(keywords), 1.0)


def _source_quality(candidate: VideoCandidate) -> float:
    score = 0.4
    if candidate.source_type in {"paper", "github"}:
        score += 0.1
    views = candidate.views or 0
    if views >= 500_000:
        score += 0.25
    elif views >= 100_000:
        score += 0.2
    elif views >= 25_000:
        score += 0.1
    duration = candidate.duration_seconds or 0
    if 480 <= duration <= 5400:
        score += 0.15
    elif 180 <= duration < 480:
        score += 0.05
    channel = candidate.channel.lower()
    if any(word in channel for word in ("official", "university", "conference", "summit", "academy")):
        score += 0.1
    return min(score, 1.0)


def _learning_value(candidate: VideoCandidate) -> float:
    text = f"{candidate.title} {candidate.description} {candidate.normalized_text or candidate.transcript_preview}".lower()
    score = 0.2
    if any(term in text for term in LEARNING_SIGNAL_TERMS):
        score += 0.45
    if any(char.isdigit() for char in text):
        score += 0.1
    duration = candidate.duration_seconds or 0
    if 600 <= duration <= 4200:
        score += 0.15
    elif duration > 4200:
        score += 0.05
    if "part 1" in text or "part 2" in text or "series" in text:
        score += 0.1
    return min(score, 1.0)


def score_candidate(candidate: VideoCandidate, registry: TopicRegistry, seen_ids: Optional[set[str]] = None) -> VideoCandidate:
    """Return candidate enriched with score components and matched topics."""
    seen_ids = seen_ids or set()
    text = f"{candidate.title} {candidate.channel} {candidate.description} {candidate.normalized_text or candidate.transcript_preview}"
    active_topics = registry.active_topics()

    topic_matches: List[Tuple[float, TopicNode]] = []
    for topic in active_topics:
        keywords = list(topic.keywords) + [topic.slug, topic.name]
        score = _keyword_score(text, keywords)
        if score > 0:
            topic_matches.append((score, topic))

    topic_matches.sort(key=lambda item: item[0], reverse=True)
    top_match_score = topic_matches[0][0] if topic_matches else 0.0
    matched_topics = [topic.slug for _, topic in topic_matches[:3]]

    novelty = 0.0
    if candidate.video_id and candidate.video_id not in seen_ids:
        novelty = 1.0
    elif candidate.video_id:
        novelty = 0.2

    source_quality = _source_quality(candidate)
    learning_value = _learning_value(candidate)
    topic_fit = min(1.0, top_match_score * 1.1)
    if candidate.source_type in {"paper", "github"} and learning_value < 0.4:
        learning_value += 0.1
    overall = (
        0.42 * topic_fit
        + 0.22 * source_quality
        + 0.20 * novelty
        + 0.16 * learning_value
    )
    reasons = []
    if topic_fit >= 0.6:
        reasons.append("strong topic fit")
    if source_quality >= 0.7:
        reasons.append("credible source")
    if novelty >= 0.9:
        reasons.append("novel video")
    if learning_value >= 0.6:
        reasons.append("high learning value")
    if not reasons:
        reasons.append("candidate is plausible but low-signal")

    candidate.score = round(overall * 100, 2)
    candidate.topic_fit = round(topic_fit, 3)
    candidate.source_quality = round(source_quality, 3)
    candidate.novelty = round(novelty, 3)
    candidate.learning_value = round(learning_value, 3)
    candidate.matched_topics = matched_topics
    candidate.reasons = reasons
    candidate.metadata["topic_match_score"] = round(top_match_score, 3)
    candidate.metadata["source_type"] = candidate.source_type
    candidate.metadata["score_components"] = {
        "topic_fit": candidate.topic_fit,
        "source_quality": candidate.source_quality,
        "novelty": candidate.novelty,
        "learning_value": candidate.learning_value,
    }
    return candidate


def rank_candidates(
    candidates: Iterable[VideoCandidate],
    registry: TopicRegistry,
    seen_ids: Optional[set[str]] = None,
) -> List[VideoCandidate]:
    """Deduplicate and rank candidates descending by learning score."""
    seen_ids = seen_ids or set()
    unique: Dict[str, VideoCandidate] = {}
    for candidate in candidates:
        if candidate.video_id in unique:
            continue
        unique[candidate.video_id] = score_candidate(candidate, registry, seen_ids=seen_ids)
    return sorted(unique.values(), key=lambda cand: cand.score, reverse=True)


def propose_expansions(candidate: VideoCandidate, registry: TopicRegistry) -> List[TopicNode]:
    """Return pending subtopic proposals inferred from a candidate."""
    proposals: List[TopicNode] = []
    text = f"{candidate.title} {candidate.description} {candidate.transcript_preview}".lower()
    for topic in registry.active_topics():
        trigger_map = EXPANSION_TRIGGERS.get(topic.slug, {})
        for trigger, thesis in trigger_map.items():
            if trigger in text:
                slug = slugify(trigger)
                existing = registry.by_slug(slug)
                if existing and existing.status == "active":
                    continue
                proposal = registry.propose_topic(
                    name=trigger.title(),
                    parent_slug=topic.slug,
                    thesis=thesis,
                    evidence=f"Proposed from {candidate.video_id}: {candidate.title}",
                    source_video_id=candidate.video_id,
                )
                proposals.append(proposal)
    return proposals
