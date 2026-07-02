#!/usr/bin/env python3
"""
learning_notifier.py — Telegram approval bot for the Hermes Video Learning System.

Runs as a Flask service on port 7894.
- Sends inline approval cards for pending learning candidates (with buttons)
- Background thread polls Telegram for callback_query responses
- On "Approve & Learn": fetches transcript, generates learning artifact, sends confirmation
- On "Reject": marks candidate suppressed
- On "Defer": marks candidate deferred

Trigger a notification sweep: GET/POST http://localhost:7894/notify/check
Health check: GET http://localhost:7894/health
"""

import os
import sys
import json
import logging
import time
import threading
import requests
from pathlib import Path
from flask import Flask, request, jsonify

# Setup paths
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from hermes_video_learning.runner import VideoLearningSystem
from hermes_video_learning.control_plane import (
    build_candidate_card,
    parse_callback,
    build_learning_card,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger(__name__)

# Config
BOT_TOKEN = os.getenv("VIDEO_LEARNING_TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("VIDEO_LEARNING_TELEGRAM_CHAT_ID", "")
LEARNING_ROOT = os.getenv("VIDEO_LEARNING_ROOT", str(REPO_ROOT / "data"))
PORT = 7894
MAX_PER_SWEEP = 5

TG = f"https://api.telegram.org/bot{BOT_TOKEN}"
NOTIFIED_F = Path(LEARNING_ROOT) / "tg_notified.json"

# Initialize the learning system
system = VideoLearningSystem(
    root_dir=LEARNING_ROOT,
    bot_token=BOT_TOKEN,
    chat_id=CHAT_ID,
)

app = Flask(__name__)


def _load_notified():
    if NOTIFIED_F.exists():
        try:
            return set(json.loads(NOTIFIED_F.read_text()))
        except Exception:
            pass
    return set()


def _save_notified(notified):
    NOTIFIED_F.parent.mkdir(parents=True, exist_ok=True)
    NOTIFIED_F.write_text(json.dumps(list(notified)))


def tg(method, **kwargs):
    try:
        r = requests.post(f"{TG}/{method}", json=kwargs, timeout=35)
        return r.json()
    except Exception as e:
        log.error("Telegram %s error: %s", method, e)
        return {}


def send_candidate_card(candidate):
    """Send a candidate card with inline keyboard buttons."""
    card = build_candidate_card(candidate)
    text = card["text"]
    reply_markup = card.get("reply_markup")
    if isinstance(reply_markup, dict):
        reply_markup = json.dumps(reply_markup)
    resp = tg("sendMessage",
        chat_id=CHAT_ID,
        text=text,
        parse_mode="Markdown",
        reply_markup=reply_markup,
        disable_web_page_preview=True,
    )
    return bool(resp.get("ok"))


def send_topic_card(topic):
    """Send a topic proposal card."""
    card = build_candidate_card.__wrapped__ if hasattr(build_candidate_card, "__wrapped__") else None
    from hermes_video_learning.control_plane import build_topic_proposal_card
    card = build_topic_proposal_card(topic)
    text = card["text"]
    reply_markup = card.get("reply_markup")
    if isinstance(reply_markup, dict):
        reply_markup = json.dumps(reply_markup)
    resp = tg("sendMessage",
        chat_id=CHAT_ID,
        text=text,
        parse_mode="Markdown",
        reply_markup=reply_markup,
    )
    return bool(resp.get("ok"))


def check_and_notify():
    """Send inline approval cards for unnotified pending candidates."""
    notified = _load_notified()
    candidates = system.state.candidates()
    pending = [
        c for c in candidates
        if c.status == "pending_review"
        and c.video_id not in notified
        and c.score >= 75
    ]
    # Sort by score descending
    pending.sort(key=lambda c: c.score, reverse=True)

    sent = 0
    for candidate in pending:
        if sent >= MAX_PER_SWEEP:
            log.info("MAX_PER_SWEEP reached, deferring %d remaining", len(pending) - sent)
            break
        ok = send_candidate_card(candidate)
        if ok:
            notified.add(candidate.video_id)
            sent += 1
            log.info("Sent candidate card: %s (score=%.1f)", candidate.title[:50], candidate.score)
        else:
            log.error("Failed to send card for %s", candidate.video_id)
        time.sleep(0.5)  # Rate limit

    _save_notified(notified)
    log.info("Learning notifier sweep: sent %d cards (of %d pending)", sent, len(pending))
    return sent


def handle_callback(cb):
    """Process a Telegram callback_query from inline keyboard buttons."""
    data = cb.get("data", "")
    msg_id = cb.get("message", {}).get("message_id")
    parsed = parse_callback(data)
    if not parsed:
        return

    kind = parsed["kind"]
    action = parsed["action"]
    target_id = parsed["target_id"]
    log.info("Callback: kind=%s action=%s target=%s", kind, action, target_id)

    # Answer the callback to remove loading state
    tg("answerCallbackQuery", callback_query_id=cb.get("id"))

    if kind == "candidate":
        candidate = system.state.get_candidate(target_id)
        if not candidate:
            tg("sendMessage", chat_id=CHAT_ID, text=f"Candidate {target_id} not found.")
            return

        if action == "approve":
            # Approve and learn
            log.info("Approving candidate: %s", target_id)
            approved = system.approve_candidate(target_id)
            if approved:
                # Process learning queue
                artifacts = system.process_learning_queue(max_jobs=3)
                if artifacts:
                    for artifact in artifacts:
                        card = build_learning_card(artifact)
                        tg("sendMessage",
                            chat_id=CHAT_ID,
                            text=card["text"],
                            parse_mode="Markdown",
                            disable_web_page_preview=True,
                        )
                    send_learning_summary(artifacts)
                    tg("editMessageText",
                        chat_id=CHAT_ID,
                        message_id=msg_id,
                        text=f"Approved & Learned: {candidate.title[:50]}",
                    )
                else:
                    tg("editMessageText",
                        chat_id=CHAT_ID,
                        message_id=msg_id,
                        text=f"Approved (learning queued): {candidate.title[:50]}",
                    )
            else:
                tg("sendMessage", chat_id=CHAT_ID, text=f"Failed to approve {target_id}")

        elif action == "reject":
            system.reject_candidate(target_id)
            tg("editMessageText",
                chat_id=CHAT_ID,
                message_id=msg_id,
                text=f"Rejected: {candidate.title[:50]}",
            )

        elif action == "defer":
            system.defer_candidate(target_id)
            tg("editMessageText",
                chat_id=CHAT_ID,
                message_id=msg_id,
                text=f"Deferred: {candidate.title[:50]}",
            )

        elif action == "expand":
            # Send a message about expanding topics
            topics = ", ".join(candidate.matched_topics) if candidate.matched_topics else "general"
            tg("sendMessage",
                chat_id=CHAT_ID,
                text=f"Topic expansion requested for: {topics}\nCandidate: {candidate.title[:50]}",
            )

    elif kind == "topic":
        if action == "approve":
            topic = system.approve_topic(target_id)
            if topic:
                tg("editMessageText",
                    chat_id=CHAT_ID,
                    message_id=msg_id,
                    text=f"Topic Approved: {topic.name}",
                )
        elif action == "reject":
            topic = system.reject_topic(target_id)
            if topic:
                tg("editMessageText",
                    chat_id=CHAT_ID,
                    message_id=msg_id,
                    text=f"Topic Rejected: {topic.name}",
                )
        elif action == "defer":
            tg("editMessageText",
                chat_id=CHAT_ID,
                message_id=msg_id,
                text=f"Topic Deferred: {target_id}",
            )


def telegram_polling_loop():
    """Background thread: long-poll Telegram for callback_query updates."""
    log.info("Telegram polling started (chat_id=%s)", CHAT_ID)
    offset = 0
    while True:
        try:
            resp = tg("getUpdates", offset=offset, timeout=30)
            if not resp.get("ok"):
                time.sleep(5)
                continue
            for update in resp.get("result", []):
                offset = update.get("update_id", offset) + 1
                cb = update.get("callback_query")
                if cb:
                    try:
                        handle_callback(cb)
                    except Exception as e:
                        log.error("Callback handler error: %s", e)
        except Exception as e:
            log.error("Polling error: %s", e)
            time.sleep(5)


# Flask routes
@app.route("/health")
def health():
    candidates = system.state.candidates()
    pending = [c for c in candidates if c.status == "pending_review"]
    return jsonify({
        "status": "ok",
        "chat_id": CHAT_ID,
        "total_candidates": len(candidates),
        "pending_review": len(pending),
    })


@app.route("/notify/check", methods=["GET", "POST"])
def notify_check():
    sent = check_and_notify()
    return jsonify({"sent": sent})


@app.route("/notify/topic/<slug>", methods=["POST"])
def notify_topic(slug):
    topic = system.registry.by_slug(slug)
    if not topic:
        return jsonify({"error": "topic not found"}), 404
    ok = send_topic_card(topic)
    return jsonify({"sent": ok})



def send_learning_summary(artifacts):
    """Send a batch summary to Telegram after learning completes."""
    if not artifacts:
        return
    lines = []
    for i, artifact in enumerate(artifacts, 1):
        takeaways = artifact.key_takeaways[:2]
        takeaway_text = "; ".join(takeaways) if takeaways else "N/A"
        lines.append(
            f"{i}. *{artifact.title[:60]}*\n"
            f"   Topic: {artifact.topic_name} | Takeaways: {takeaway_text}"
        )
    summary_text = (
        f"\U0001f4ca *Learning Session Complete*\n"
        f"Processed {len(artifacts)} item(s):\n\n"
        + "\n".join(lines)
    )
    tg("sendMessage", chat_id=CHAT_ID, text=summary_text, parse_mode="Markdown",
       disable_web_page_preview=True)


def process_and_notify(max_jobs=5):
    """Process the learning queue and send summary notifications."""
    artifacts = system.process_learning_queue(max_jobs=max_jobs)
    if artifacts:
        for artifact in artifacts:
            card = build_learning_card(artifact)
            tg("sendMessage", chat_id=CHAT_ID, text=card["text"], parse_mode="Markdown",
               disable_web_page_preview=True)
        send_learning_summary(artifacts)
        log.info("Learning batch complete: %d artifacts", len(artifacts))
    else:
        log.info("No artifacts produced from learning queue")
    return artifacts

if __name__ == "__main__":
    # Start polling thread
    poller = threading.Thread(target=telegram_polling_loop, daemon=True)
    poller.start()

    log.info("Starting Learning Notifier on port %d", PORT)
    app.run(host="0.0.0.0", port=PORT, debug=False)
