#!/usr/bin/env python3
"""
learning_notifier.py - Telegram approval bot for the Hermes Video Learning System.

Runs as a Flask service on port 7894.
- Sends inline approval cards for pending learning candidates (with buttons)
- Background thread polls Telegram for callback_query responses
- On "Approve & Learn": fetches transcript, generates learning artifact, sends confirmation
- On "Reject": marks candidate suppressed
- On "Defer": marks candidate deferred
- Background thread drains learning queue every 60s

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
from flask import Flask, jsonify

# Setup paths
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from hermes_video_learning.runner import VideoLearningSystem
from hermes_video_learning.control_plane import (
    build_candidate_card,
    build_topic_proposal_card,
    parse_callback,
    build_learning_card,
    build_learning_summary_text,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

# Config
BOT_TOKEN = os.getenv("VIDEO_LEARNING_TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("VIDEO_LEARNING_TELEGRAM_CHAT_ID", "")
LEARNING_ROOT = os.getenv("VIDEO_LEARNING_ROOT", str(REPO_ROOT / "data"))
PORT = 7894
MAX_PER_SWEEP = 5
QUEUE_DRAIN_INTERVAL = 60  # seconds

# Fail fast if credentials are missing
if not BOT_TOKEN or not CHAT_ID:
    log.error("VIDEO_LEARNING_TELEGRAM_BOT_TOKEN and VIDEO_LEARNING_TELEGRAM_CHAT_ID must be set")
    sys.exit(1)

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
        resp = r.json()
        if not resp.get("ok") and method != "answerCallbackQuery":
            log.warning("Telegram %s returned: %s", method, resp.get("description", "unknown"))
        return resp
    except Exception as e:
        log.error("Telegram %s error: %s", method, e)
        return {}


def send_candidate_card(candidate):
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
    notified = _load_notified()
    candidates = system.state.candidates()
    pending = [
        c for c in candidates
        if c.status == "pending_review"
        and c.video_id not in notified
        and c.score >= 75
    ]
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
        time.sleep(0.5)

    if len(pending) > 0 and sent == 0:
        log.warning("Sweep found %d pending candidates but sent 0 cards (check Markdown escaping or score threshold)", len(pending))

    _save_notified(notified)
    log.info("Learning notifier sweep: sent %d cards (of %d pending)", sent, len(pending))
    return sent


def handle_callback(cb):
    data = cb.get("data", "")
    msg_id = cb.get("message", {}).get("message_id")
    parsed = parse_callback(data)

    # Always answer the callback to remove the loading spinner
    if not parsed:
        tg("answerCallbackQuery", callback_query_id=cb.get("id"), text="Unrecognized action")
        return

    tg("answerCallbackQuery", callback_query_id=cb.get("id"))

    kind = parsed["kind"]
    action = parsed["action"]
    target_id = parsed["target_id"]
    log.info("Callback: kind=%s action=%s target=%s", kind, action, target_id)

    if kind == "candidate":
        candidate = system.state.get_candidate(target_id)
        if not candidate:
            tg("sendMessage", chat_id=CHAT_ID, text=f"Candidate {target_id} not found.")
            return

        if action == "approve":
            log.info("Approving candidate: %s", target_id)
            approved = system.approve_candidate(target_id)
            if approved:
                artifacts = system.process_learning_queue(max_jobs=3)
                if artifacts:
                    _send_artifact_notifications(artifacts)
                    _safe_edit_message(msg_id, f"Approved & Learned: {candidate.title[:50]}")
                else:
                    _safe_edit_message(msg_id, f"Approved (learning queued): {candidate.title[:50]}")
            else:
                tg("sendMessage", chat_id=CHAT_ID, text=f"Failed to approve {target_id}")

        elif action == "reject":
            system.reject_candidate(target_id)
            _safe_edit_message(msg_id, f"Rejected: {candidate.title[:50]}")

        elif action == "defer":
            system.defer_candidate(target_id)
            _safe_edit_message(msg_id, f"Deferred: {candidate.title[:50]}")

        elif action == "expand":
            topics = ", ".join(candidate.matched_topics) if candidate.matched_topics else "general"
            tg("sendMessage",
                chat_id=CHAT_ID,
                text=f"Topic expansion requested for: {topics}\nCandidate: {candidate.title[:50]}",
            )

    elif kind == "topic":
        if action == "approve":
            topic = system.approve_topic(target_id)
            if topic:
                _safe_edit_message(msg_id, f"Topic Approved: {topic.name}")
            else:
                tg("sendMessage", chat_id=CHAT_ID, text=f"Failed to approve topic {target_id}")
        elif action == "reject":
            topic = system.reject_topic(target_id)
            if topic:
                _safe_edit_message(msg_id, f"Topic Rejected: {topic.name}")
        elif action == "defer":
            _safe_edit_message(msg_id, f"Topic Deferred: {target_id}")


def _send_artifact_notifications(artifacts):
    """Send individual learning cards + a batch summary."""
    for artifact in artifacts:
        card = build_learning_card(artifact)
        tg("sendMessage",
            chat_id=CHAT_ID,
            text=card["text"],
            parse_mode="Markdown",
            disable_web_page_preview=True,
        )
    summary = build_learning_summary_text(artifacts)
    if summary:
        # Send summary as plain text (no parse_mode) to avoid Markdown failures
        tg("sendMessage",
            chat_id=CHAT_ID,
            text=summary,
            disable_web_page_preview=True,
        )


def _safe_edit_message(msg_id, text):
    """Edit message text, gracefully handling missing msg_id."""
    if not msg_id:
        tg("sendMessage", chat_id=CHAT_ID, text=text)
        return
    tg("editMessageText", chat_id=CHAT_ID, message_id=msg_id, text=text)


def telegram_polling_loop():
    log.info("Telegram polling started (chat_id=%s)", CHAT_ID)
    offset = 0
    consecutive_errors = 0
    while True:
        try:
            resp = tg("getUpdates", offset=offset, timeout=30)
            if not resp.get("ok"):
                # Detect 409 conflict (duplicate instance)
                if resp.get("error_code") == 409:
                    log.error("Telegram 409 Conflict: another instance is running. Exiting.")
                    sys.exit(1)
                consecutive_errors += 1
                if consecutive_errors > 10:
                    log.error("Too many consecutive polling errors, backing off 60s")
                    time.sleep(60)
                    consecutive_errors = 0
                else:
                    time.sleep(5)
                continue
            consecutive_errors = 0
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


def queue_drain_loop():
    """Background thread: periodically drain the learning queue."""
    log.info("Queue drain thread started (interval=%ds)", QUEUE_DRAIN_INTERVAL)
    while True:
        try:
            time.sleep(QUEUE_DRAIN_INTERVAL)
            queue = system.state.data.get("learning_queue", [])
            if queue:
                log.info("Queue drain: %d items pending", len(queue))
                artifacts = system.process_learning_queue(max_jobs=5)
                if artifacts:
                    _send_artifact_notifications(artifacts)
                    log.info("Queue drain: processed %d artifacts", len(artifacts))
        except Exception as e:
            log.error("Queue drain error: %s", e)


# Flask routes
@app.route("/health")
def health():
    candidates = system.state.candidates()
    pending = [c for c in candidates if c.status == "pending_review"]
    queue = system.state.data.get("learning_queue", [])
    return jsonify({
        "status": "ok",
        "chat_id": CHAT_ID,
        "total_candidates": len(candidates),
        "pending_review": len(pending),
        "learning_queue": len(queue),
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


@app.route("/process", methods=["GET", "POST"])
def process_queue():
    """Manually trigger learning queue processing."""
    artifacts = system.process_learning_queue(max_jobs=5)
    if artifacts:
        _send_artifact_notifications(artifacts)
    return jsonify({"processed": len(artifacts)})


if __name__ == "__main__":
    poller = threading.Thread(target=telegram_polling_loop, daemon=True)
    poller.start()

    drainer = threading.Thread(target=queue_drain_loop, daemon=True)
    drainer.start()

    log.info("Starting Learning Notifier on port %d", PORT)
    app.run(host="0.0.0.0", port=PORT, debug=False)
