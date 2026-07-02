"""Telegram control-plane rendering for candidate and topic approvals."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence
from urllib import request

from .models import TopicNode, VideoCandidate, LearningArtifact


def _escape_md(text: str) -> str:
    """Escape Markdown special characters for Telegram legacy Markdown parse_mode."""
    if not text:
        return ""
    return re.sub(r"([_*`\[\]])", r"\\\1", str(text))


def callback(action: str, kind: str, target_id: str) -> str:
    return f"ytlearn|{kind}|{action}|{target_id}"


def parse_callback(payload: str) -> Optional[Dict[str, str]]:
    parts = payload.split("|")
    if len(parts) != 4 or parts[0] != "ytlearn":
        return None
    return {"kind": parts[1], "action": parts[2], "target_id": parts[3]}


def _keyboard(rows: Sequence[Sequence[tuple[str, str]]]) -> dict:
    return {
        "inline_keyboard": [
            [{"text": label, "callback_data": data} for label, data in row]
            for row in rows
        ]
    }


def build_candidate_card(candidate: VideoCandidate) -> dict:
    matched = ", ".join(candidate.matched_topics) if candidate.matched_topics else "none"
    source_label = candidate.source_name or candidate.channel or candidate.source_type
    text = (
        f"*Candidate*\n"
        f"*Title:* {_escape_md(candidate.title)}\n"
        f"*Source type:* {candidate.source_type}\n"
        f"*Source:* {_escape_md(source_label)}\n"
        f"*Score:* {candidate.score:.1f}/100\n"
        f"*Topic fit:* {candidate.topic_fit:.2f}\n"
        f"*Source quality:* {candidate.source_quality:.2f}\n"
        f"*Learning value:* {candidate.learning_value:.2f}\n"
        f"*Matched topics:* {_escape_md(matched)}\n\n"
        f"Approve before transcript fetch and learning."
    )
    return {
        "text": text,
        "reply_markup": _keyboard(
            [
                [
                    ("Approve & Learn", callback("approve", "candidate", candidate.video_id)),
                    ("Reject", callback("reject", "candidate", candidate.video_id)),
                ],
                [
                    ("Defer", callback("defer", "candidate", candidate.video_id)),
                    ("Expand Topic", callback("expand", "candidate", candidate.video_id)),
                ],
            ]
        ),
    }


def build_topic_proposal_card(topic: TopicNode) -> dict:
    parent = topic.parent_slug or "core"
    text = (
        f"*Topic expansion proposal*\n"
        f"*Topic:* {_escape_md(topic.name)}\n"
        f"*Parent:* {_escape_md(parent)}\n"
        f"*Status:* {topic.status}\n\n"
        f"*Thesis:* {_escape_md(topic.thesis or 'No thesis provided')}\n"
        f"*Evidence:* {_escape_md(', '.join(topic.notes[-2:]) if topic.notes else 'None')}\n"
    )
    return {
        "text": text,
        "reply_markup": _keyboard(
            [
                [
                    ("Approve Topic", callback("approve", "topic", topic.slug)),
                    ("Reject Topic", callback("reject", "topic", topic.slug)),
                ],
                [("Defer", callback("defer", "topic", topic.slug))],
            ]
        ),
    }


def build_learning_card(artifact: LearningArtifact) -> dict:
    takeaways_text = "\n".join(
        f"  \u2022 {_escape_md(item)}" for item in artifact.key_takeaways[:3]
    ) or "  \u2022 N/A"
    vocab_text = ", ".join(artifact.vocabulary[:8]) or "N/A"
    source_label = artifact.source_name or artifact.title
    value_lines = []
    if artifact.key_takeaways:
        value_lines.append(f"{len(artifact.key_takeaways)} reusable takeaways captured")
    if artifact.claims:
        value_lines.append(f"{len(artifact.claims)} testable claims extracted")
    if artifact.vocabulary:
        value_lines.append(f"{len(artifact.vocabulary)} domain terms indexed")
    if not value_lines:
        value_lines.append("Transcript ingested for future reference")
    value_text = "\n".join(f"  \u2022 {v}" for v in value_lines)
    text = (
        f"\U0001f4da *Learning Complete*\n"
        f"\U0001f539 *Title:* {_escape_md(artifact.title)}\n"
        f"\U0001f539 *Topic:* {_escape_md(artifact.topic_name)}\n"
        f"\U0001f539 *Source:* {_escape_md(source_label)}\n"
        f"\U0001f539 *Type:* {artifact.source_type}\n\n"
        f"\U0001f4d6 *Summary*\n{_escape_md(artifact.summary)}\n\n"
        f"\U0001f3af *Key Takeaways*\n{takeaways_text}\n\n"
        f"\U0001f4ca *Value Captured*\n{value_text}\n\n"
        f"\U0001f4dd *Vocabulary*\n{_escape_md(vocab_text)}\n"
    )
    return {"text": text, "reply_markup": None}


def build_weekly_digest(
    monday_topics: Sequence[TopicNode],
    wednesday_queue: Sequence[VideoCandidate],
    friday_artifacts: Sequence[LearningArtifact],
) -> str:
    topic_names = ", ".join(topic.name for topic in monday_topics) or "none"
    queue_lines = "\n".join(
        f"- {_escape_md(item.title)} ({item.score:.1f})" for item in wednesday_queue[:8]
    ) or "- none"
    artifact_lines = "\n".join(
        f"- {_escape_md(item.title)} -> {_escape_md(item.topic_name)}" for item in friday_artifacts[:8]
    ) or "- none"
    return (
        "Weekly video learning digest\n\n"
        f"Monday topic map: {_escape_md(topic_names)}\n\n"
        f"Midweek backlog:\n{queue_lines}\n\n"
        f"Friday learnings:\n{artifact_lines}\n"
    )


def build_lobby_message(topic: TopicNode) -> str:
    return (
        f"Topic mode is active for {_escape_md(topic.name)}.\n"
        "Send a candidate, approve expansion, or mark a learned item.\n"
    )


def build_learning_summary_text(artifacts: Sequence[LearningArtifact]) -> str:
    """Build the batch summary message text (plain, no Markdown parse_mode)."""
    if not artifacts:
        return ""
    lines = []
    for i, artifact in enumerate(artifacts, 1):
        takeaways = artifact.key_takeaways[:2]
        takeaway_text = "; ".join(takeaways) if takeaways else "N/A"
        title = artifact.title[:60]
        lines.append(
            f"{i}. {title}\n"
            f"   Topic: {artifact.topic_name} | Takeaways: {takeaway_text}"
        )
    return (
        "\U0001f4ca Learning Session Complete\n"
        f"Processed {len(artifacts)} item(s):\n\n"
        + "\n".join(lines)
    )


class TelegramPublisher:
    """Minimal Bot API client for sending approval cards."""

    def __init__(self, bot_token: str, chat_id: str, thread_id: str | int | None = None):
        self.bot_token = bot_token
        self.chat_id = str(chat_id)
        self.thread_id = int(thread_id) if thread_id not in {None, "", 0, "0"} else None

    def send(self, text: str, reply_markup: Optional[dict] = None) -> dict:
        if not self.bot_token:
            return {"ok": False, "error": "missing bot token"}
        payload = {"chat_id": self.chat_id, "text": text, "parse_mode": "Markdown"}
        if self.thread_id is not None:
            payload["message_thread_id"] = self.thread_id
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup)
        data = json.dumps(payload).encode()
        req = request.Request(
            f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
            data=data,
            headers={"Content-Type": "application/json"},
        )
        with request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode())
