#!/usr/bin/env python3
"""Run the Hermes-backed weekly video learning loop."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hermes_video_learning import VideoCandidate, VideoLearningSystem
from hermes_video_learning.automation import discover_automatically
from hermes_video_learning.sources import discover_candidates_from_queries
from hermes_video_learning.scheduler import cadence_for_day, weekly_message_for_day, timer_oncalendar


def load_candidates(path: Path | None) -> list[VideoCandidate]:
    if not path or not path.exists():
        return []
    payload = json.loads(path.read_text())
    raw = payload if isinstance(payload, list) else payload.get("candidates", [])
    return [VideoCandidate.from_dict(item) for item in raw]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root-dir", default=os.getenv("VIDEO_LEARNING_ROOT", str(REPO_ROOT / "data")))
    parser.add_argument("--registry", default=os.getenv("VIDEO_LEARNING_REGISTRY", ""))
    parser.add_argument("--state", default=os.getenv("VIDEO_LEARNING_STATE", ""))
    parser.add_argument("--candidates-json", default=os.getenv("VIDEO_LEARNING_CANDIDATES_JSON", ""))
    parser.add_argument("--paper-query", action="append", default=[])
    parser.add_argument("--github-query", action="append", default=[])
    parser.add_argument("--github-token", default=os.getenv("GITHUB_TOKEN", ""))
    parser.add_argument("--day", default="", help="Override the control day, e.g. 2026-06-24")
    parser.add_argument("--print-timer", action="store_true")
    args = parser.parse_args()

    root_dir = Path(args.root_dir)
    registry_path = Path(args.registry) if args.registry else None
    state_path = Path(args.state) if args.state else None
    candidates_path = Path(args.candidates_json) if args.candidates_json else None
    system = VideoLearningSystem(
        root_dir=root_dir,
        registry_path=registry_path,
        state_path=state_path,
        bot_token=os.getenv("VIDEO_LEARNING_TELEGRAM_BOT_TOKEN", ""),
        chat_id=os.getenv("VIDEO_LEARNING_TELEGRAM_CHAT_ID", ""),
        thread_id=os.getenv("VIDEO_LEARNING_TELEGRAM_THREAD_ID", ""),
    )

    if args.print_timer:
        print(timer_oncalendar())
        return 0

    candidates = discover_automatically(
        system.registry,
        system.automation_config,
        github_token=args.github_token or None,
    )
    candidates.extend(load_candidates(candidates_path))
    if args.paper_query or args.github_query:
        candidates.extend(
            discover_candidates_from_queries(
                paper_queries=args.paper_query,
                github_queries=args.github_query,
                github_token=args.github_token or None,
            )
        )
    result = system.discover(candidates)

    if args.day:
        run_day = date.fromisoformat(args.day)
    else:
        run_day = date.today()

    cadence = cadence_for_day(run_day)
    print(json.dumps({
        "day": run_day.isoformat(),
        "cadence": cadence,
        "message": weekly_message_for_day(run_day),
        "ranked": [candidate.to_dict() for candidate in result.ranked_candidates],
        "proposals": [topic.to_dict() for topic in result.proposals],
        "digest": system.weekly_digest(),
    }, indent=2))

    if system.publisher and cadence:
        system.send_digest()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
