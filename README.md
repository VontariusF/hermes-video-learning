# Hermes Video Learning System

Autonomous multi-source learning loop that discovers content from YouTube, academic papers, and GitHub repos, routes candidates through Telegram for human approval, then ingests transcripts and writes durable learning artifacts.

## What It Does

1. **Discovery** - Searches YouTube, arXiv, and GitHub against a configurable topic graph
2. **Scoring** - Ranks candidates by topic fit, source quality, novelty, and learning value
3. **Telegram Review** - Sends inline approval cards to Telegram (Approve & Learn / Reject / Defer)
4. **Transcript Fetch** - Pulls subtitles via `yt-dlp` (cookies + bun runtime to bypass YouTube bot detection on cloud IPs)
5. **Artifact Generation** - Extracts summaries, key takeaways, claims, vocabulary, and transcript excerpts
6. **Telegram Summary** - Sends a completion notification with what was learned and the value captured
7. **Skill Promotion** - After 3+ learnings in a topic, auto-generates a `SKILL.md` playbook stub

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│  hermes-video-learning.timer (Mon/Wed/Fri 9am)              │
│  └── run_weekly_video_learning.py                           │
│      └── VideoLearningSystem.autodiscover()                  │
│          ├── searches YouTube / arXiv / GitHub               │
│          ├── scores & ranks candidates                       │
│          └── writes to state.json + topic_registry.json      │
│                                                              │
│  learning-notifier.service (always-on, port 7894)           │
│  └── learning_notifier.py                                   │
│      ├── Flask API on :7894                                 │
│      ├── Telegram long-poll for callback_query               │
│      ├── sends candidate cards to Telegram                   │
│      └── on Approve: fetch transcript -> learn -> notify     │
│                                                              │
│  cron: /notify/check every 2 hours                          │
│  └── sweeps pending candidates -> Telegram cards             │
└─────────────────────────────────────────────────────────────┘
```

## Setup

### Prerequisites

- Linux server (Ubuntu 22.04+ recommended)
- Python 3.10+
- A Telegram bot token (create one via [@BotFather](https://t.me/BotFather))
- Your Telegram chat ID

### 1. Install System Dependencies

```bash
# yt-dlp for YouTube subtitle/search
pip3 install yt-dlp

# bun JS runtime (required by yt-dlp to solve YouTube JS challenges)
curl -fsSL https://bun.sh/install | bash
# bun installs to ~/.bun/bin/bun

# ffmpeg
apt-get install -y ffmpeg

# Python packages
pip3 install -r requirements.txt
```

### 2. Get YouTube Cookies

YouTube blocks cloud provider IPs. You need cookies from a browser session to bypass this.

1. Install the **"Get cookies.txt LOCALLY"** browser extension:
   - Chrome: [Get cookies.txt LOCALLY](https://chromewebstore.google.com/detail/cclelndahbckbenkjhflpdbgdldlbecc)
   - Firefox: [Get cookies.txt LOCALLY](https://addons.mozilla.org/en-US/firefox/addon/get-cookies-txt-locally/)

2. Open YouTube in your browser and make sure you are logged in.

3. Click the extension icon and export cookies for `youtube.com`. Save the file as `yt_cookies.txt`.

4. Upload `yt_cookies.txt` to your server:
   ```bash
   scp yt_cookies.txt root@<your-server>:/opt/hermes-video-learning/yt_cookies.txt
   ```

> **Note:** Cookies expire periodically. If transcripts stop fetching, re-export and re-upload. Refresh every 2-4 weeks.

### 3. Clone and Install

```bash
git clone https://github.com/VontariusF/hermes-video-learning.git /opt/hermes-video-learning
cd /opt/hermes-video-learning
pip3 install -r requirements.txt
```

### 4. Configure Environment

```bash
cp .env.example .env
```

Edit `.env` with your values:

```bash
VIDEO_LEARNING_TELEGRAM_BOT_TOKEN=<your-bot-token>
VIDEO_LEARNING_TELEGRAM_CHAT_ID=<your-chat-id>
VIDEO_LEARNING_TELEGRAM_THREAD_ID=
VIDEO_LEARNING_ROOT=/opt/hermes-video-learning/data
YT_COOKIES_PATH=/opt/hermes-video-learning/yt_cookies.txt
BUN_PATH=/root/.bun/bin/bun
GITHUB_TOKEN=
```

### 5. Install systemd Services

```bash
./scripts/setup_weekly_video_learning.sh
```

Or manually:

```bash
sudo cp systemd/learning-notifier.service /etc/systemd/system/
sudo cp systemd/hermes-video-learning.service /etc/systemd/system/
sudo cp systemd/hermes-video-learning.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now learning-notifier.service
sudo systemctl enable --now hermes-video-learning.timer
```

### 6. Install Cron Sweep

```bash
cat > /etc/cron.d/hermes-video-learning <<'EOF'
# Learning notifier sweep every 2 hours
0 */2 * * * root curl -sf -X POST http://localhost:7894/notify/check >> /tmp/learning_notifier_cron.log 2>&1
EOF
```

### 7. Verify

```bash
# Check notifier health
curl http://localhost:7894/health

# Trigger a manual discovery cycle
python3 scripts/run_weekly_video_learning.py

# Check timer schedule
systemctl list-timers hermes-video-learning.timer
```

## Topic Registry

Topics are stored in `data/topic_registry.json`. Each topic has:

| Field | Description |
|---|---|
| `slug` | URL-safe identifier |
| `name` | Display name |
| `status` | `active`, `pending`, or `rejected` |
| `thesis` | Why this topic matters |
| `keywords` | Terms used for scoring and discovery queries |
| `learned_count` | Number of artifacts produced for this topic |

The system auto-proposes new subtopics based on expansion triggers in `scoring.py`. Proposed topics appear as Telegram cards with Approve / Reject buttons.

### Default Topics

Finance, M&A, Business, Trading, Asset Management, Coding, Yield Protocols, Hermes AI Agents, AI Agent Architecture, AI Self-Improvement, LLM Tooling

## Learning Artifacts

Each approved candidate produces a JSON + Markdown artifact containing:

- **Summary** - Top sentences weighted by topic relevance
- **Key Takeaways** - 5 most informative sentences
- **Claims** - Sentences with causal/quantitative language
- **Vocabulary** - Domain terms (8+ chars, deduplicated)
- **Transcript Excerpt** - First 8 sentences
- **Reusable Notes**

Artifacts are stored at `data/learning/artifacts/`.

After 3+ learnings in a topic, a `SKILL.md` playbook stub is generated at `data/learning/skills/<topic>/SKILL.md`.

## Telegram Flow

1. **Candidate Card** - Title, source, score, topic fit, matched topics. Buttons: Approve & Learn, Reject, Defer, Expand Topic
2. **Topic Proposal Card** - Proposed subtopic with thesis and evidence. Buttons: Approve Topic, Reject Topic
3. **Learning Complete Card** - Summary, key takeaways, value captured, vocabulary
4. **Batch Summary** - Session summary listing all items learned

## YouTube Transcript Fetch

The system uses `yt-dlp` to download subtitle files (VTT format) and parses them into plain text. This requires:

1. **Cookies** - Path configurable via `YT_COOKIES_PATH` env var
2. **Bun** JS runtime - Path configurable via `BUN_PATH` env var
3. **Player client** set to `tv` to bypass bot detection

## Configuration

### automation.json

Auto-created at `data/automation.json` on first run:

```json
{
  "youtube_max_results": 3,
  "paper_max_results": 3,
  "github_max_results": 3,
  "max_candidates_per_cycle": 20,
  "min_score_threshold": 75,
  "youtube_templates": ["{topic}", "{topic} deep dive", "{topic} masterclass"],
  "paper_templates": ["{topic}", "{topic} valuation", "{topic} risk"],
  "github_templates": ["{topic}", "{topic} toolkit", "{topic} playbook"]
}
```

### Adjusting Cadence

Edit `systemd/hermes-video-learning.timer`:

```ini
[Timer]
OnCalendar=Mon,Fri *-*-* 09:00:00 America/New_York
```

### Adjusting Candidate Volume

In `scripts/learning_notifier.py`, `MAX_PER_SWEEP` controls how many candidate cards are sent per sweep.

## File Layout

```
hermes-video-learning/
├── hermes_video_learning/
│   ├── __init__.py              # Package exports
│   ├── models.py                # VideoCandidate, TopicNode, LearningArtifact
│   ├── registry.py              # Topic registry with default topics
│   ├── state.py                 # Durable queue and review state
│   ├── scoring.py               # Discovery scoring + topic expansion
│   ├── sources.py               # YouTube / arXiv / GitHub source adapters
│   ├── automation.py            # Autonomous discovery planning
│   ├── learning.py              # Transcript ingestion + artifact generation
│   ├── control_plane.py         # Telegram card rendering
│   ├── runner.py                # Stateful coordinator (VideoLearningSystem)
│   └── scheduler.py             # Mon/Wed/Fri cadence helper
├── scripts/
│   ├── learning_notifier.py            # Flask + Telegram bot (port 7894)
│   ├── run_weekly_video_learning.py    # Weekly discovery entry point
│   └── setup_weekly_video_learning.sh  # systemd installer
├── systemd/
│   ├── learning-notifier.service
│   ├── hermes-video-learning.service
│   └── hermes-video-learning.timer
├── requirements.txt
├── .env.example
└── README.md
```

## License

MIT
