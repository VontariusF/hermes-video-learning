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

## Quick Start

### 1. Clone and Install Dependencies

```bash
git clone https://github.com/VontariusF/hermes-video-learning.git
cd hermes-video-learning
pip3 install -r requirements.txt
```

### 2. Install System Dependencies

```bash
# bun JS runtime (required by yt-dlp for YouTube JS challenges)
curl -fsSL https://bun.sh/install | bash

# ffmpeg
sudo apt-get install -y ffmpeg

# yt-dlp
pip3 install yt-dlp
```

### 3. Run the Onboarding Wizard

```bash
python3 scripts/onboard.py
```

The wizard walks you through everything:

- **Dependency check** - Verifies Python, yt-dlp, bun, ffmpeg, Flask are installed
- **Telegram bot setup** - Guides you through creating a bot via @BotFather and getting your chat ID
- **YouTube cookies** - Explains how to install the "Get cookies.txt LOCALLY" browser extension and export cookies
- **Topic selection** - Pick from 18 preset topics or add your own custom topics
- **Configuration** - Sets data directory, bun path, optional GitHub token
- **Service installation** - Optionally installs systemd services + cron sweep
- **Verification** - Health check to confirm everything is working

That's it. The wizard generates your `.env` file, creates the topic registry, and installs the services.

### Manual Setup

If you prefer to configure manually instead of using the wizard:

1. Copy `.env.example` to `.env` and fill in all values
2. Create your data directory (`mkdir -p data`)
3. Create a `data/topic_registry.json` (see [Topic Registry](#topic-registry) below)
4. Install services: `sudo ./scripts/setup_weekly_video_learning.sh`
5. Install cron sweep (see [Cron Sweep](#cron-sweep) below)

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

## Getting YouTube Cookies

YouTube blocks cloud provider IPs. The system uses `yt-dlp` with cookies to bypass this.

1. Install the **"Get cookies.txt LOCALLY"** browser extension:
   - Chrome: [Get cookies.txt LOCALLY](https://chromewebstore.google.com/detail/cclelndahbckbenkjhflpdbgdldlbecc)
   - Firefox: [Get cookies.txt LOCALLY](https://addons.mozilla.org/en-US/firefox/addon/get-cookies-txt-locally/)
2. Open YouTube in your browser and make sure you are logged in
3. Click the extension icon and export cookies for `youtube.com`
4. Save as `yt_cookies.txt` in the repo root (or set `YT_COOKIES_PATH` in `.env`)

> **Note:** Cookies expire periodically. If transcripts stop fetching, re-export and re-upload. Refresh every 2-4 weeks.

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

### Preset Topics (selectable during onboarding)

Finance, M&A, Business, Trading, Asset Management, Coding, Yield Protocols, Hermes AI Agents, AI Agent Architecture, AI Self-Improvement, LLM Tooling, Venture Capital, Data Science, Product Management, Marketing, Crypto / Web3, Real Estate, Legal

### Custom Topics

Add custom topics during onboarding, or manually add them to `topic_registry.json`:

```json
{
  "slug": "climate-tech",
  "name": "Climate Tech",
  "status": "active",
  "thesis": "Track decarbonization, carbon credits, and clean energy infrastructure.",
  "keywords": ["climate", "carbon", "clean energy", "decarbonization", "esg"],
  "learned_count": 0,
  "learned_video_ids": [],
  "notes": [],
  "metadata": {}
}
```

## Learning Artifacts

Each approved candidate produces a JSON + Markdown artifact containing:

- **Summary** - Top sentences weighted by topic relevance
- **Key Takeaways** - 5 most informative sentences
- **Claims** - Sentences with causal/quantitative language
- **Vocabulary** - Domain terms (8+ chars, deduplicated)
- **Transcript Excerpt** - First 8 sentences
- **Reusable Notes**

Artifacts are stored at `data/learning/artifacts/`.

After 3+ learnings in a topic, a Hermes-compatible `SKILL.md` is generated at `data/learning/skills/<topic>/SKILL.md`. Each subsequent learning enriches the skill with new takeaways, vocabulary, and reference docs.

### Skill Format

Generated skills follow the [Hermes authoring standards](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills#skillmd-format):

- **YAML frontmatter** with name, description (<=60 chars), version, tags, category
- **When to Use** section with trigger conditions
- **Core Thesis** from the topic registry
- **Key Knowledge** section accumulating takeaways across all artifacts
- **Domain Vocabulary** aggregated from all learnings
- **Pitfalls** section with known limitations
- **Verification** section with source URLs
- **References** pointer for progressive disclosure

Each artifact is also copied to `data/learning/skills/<topic>/references/<video_id>.md` so the agent can drill into specific learnings via Hermes' progressive disclosure pattern (`skill_view` with a reference path).

### Using Skills with Hermes

The generated skill directory is compatible with Hermes' skills system. To make your accumulated learnings available to a Hermes agent:

1. Copy or symlink the skills directory:
   ```bash
   ln -s /opt/hermes-video-learning/data/learning/skills ~/.hermes/skills/video-learning
   ```

2. Or configure Hermes to scan the directory as an external skill source:
   ```yaml
   # ~/.hermes/config.yaml
   skills:
     external_dirs:
       - /opt/hermes-video-learning/data/learning/skills
   ```

3. The agent can then invoke accumulated knowledge as a skill:
   ```
   /finance What valuation framework applies here?
   ```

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

### Environment Variables

| Variable | Required | Description |
|---|---|---|
| `VIDEO_LEARNING_TELEGRAM_BOT_TOKEN` | Yes | Bot token from @BotFather |
| `VIDEO_LEARNING_TELEGRAM_CHAT_ID` | Yes | Your Telegram chat ID |
| `VIDEO_LEARNING_TELEGRAM_THREAD_ID` | No | Forum thread ID (empty for non-forum) |
| `VIDEO_LEARNING_ROOT` | Yes | Data directory path |
| `YT_COOKIES_PATH` | Yes | Path to YouTube cookies file |
| `BUN_PATH` | Yes | Path to bun binary |
| `GITHUB_TOKEN` | No | GitHub token for higher API rate limits |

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
  "github_templates": ["{topic}", "{topic} toolkit", "{{topic} playbook"]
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

### Cron Sweep

```bash
cat > /etc/cron.d/hermes-video-learning <<'EOF'
# Learning notifier sweep every 2 hours
0 */2 * * * root curl -sf -X POST http://localhost:7894/notify/check >> /tmp/learning_notifier_cron.log 2>&1
EOF
```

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
│   ├── onboard.py                       # Interactive setup wizard
│   ├── learning_notifier.py             # Flask + Telegram bot (port 7894)
│   ├── run_weekly_video_learning.py     # Weekly discovery entry point
│   └── setup_weekly_video_learning.sh   # systemd installer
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
