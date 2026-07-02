#!/usr/bin/env python3
"""
Interactive onboarding wizard for the Hermes Video Learning System.

Walks the user through:
1. System dependency checks (Python, yt-dlp, bun, ffmpeg)
2. Telegram bot setup (token + chat ID)
3. YouTube cookie configuration
4. Topic selection (choose from defaults + add custom)
5. Environment file generation
6. Optional: systemd installation

Usage:
    python3 scripts/onboard.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = REPO_ROOT / ".env"
DEFAULT_DATA_ROOT = REPO_ROOT / "data"

# ─── Topic catalog ───────────────────────────────────────────────────────────

TOPIC_CATALOG = [
    ("Finance", "Valuation, capital allocation, earnings, FP&A, fundamentals"),
    ("M&A", "Deal structure, diligence, negotiation, integration patterns"),
    ("Business", "Operating leverage, strategy, go-to-market, management systems"),
    ("Trading", "Market structure, execution, risk management, derivatives"),
    ("Asset Management", "Portfolio construction, manager selection, factors, allocation"),
    ("Coding", "Implementation patterns, architecture choices, automation"),
    ("Yield Protocols", "Onchain yield, protocol design, token incentives, risk surfaces"),
    ("Hermes AI Agents", "Agent frameworks, multi-agent orchestration, workflow automation"),
    ("AI Agent Architecture", "Tool use, planning loops, memory, retrieval, delegation"),
    ("AI Self-Improvement", "Metacognitive AI, self-modifying systems, automated skill acquisition"),
    ("LLM Tooling", "Fine-tuning, prompting, RAG, inference optimization, deployment"),
    ("Venture Capital", "Deal flow, term sheets, portfolio strategy, exits"),
    ("Data Science", "Statistics, ML, data pipelines, visualization"),
    ("Product Management", "Roadmaps, user research, prioritization, metrics"),
    ("Marketing", "Growth, content strategy, SEO, brand, analytics"),
    ("Crypto / Web3", "DeFi, tokenomics, governance, L2s, staking"),
    ("Real Estate", "Deal analysis, financing, property management, REITs"),
    ("Legal", "Contracts, compliance, corporate law, IP"),
]

# ─── Helpers ─────────────────────────────────────────────────────────────────

def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    val = input(f"{prompt}{suffix}: ").strip()
    return val or default


def ask_yes_no(prompt: str, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    val = input(f"{prompt} ({hint}): ").strip().lower()
    if not val:
        return default
    return val in ("y", "yes")


def check_command(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def check_command_version(cmd: str) -> str | None:
    try:
        result = subprocess.run([cmd, "--version"], capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            line = result.stdout.strip().split("\n")[0]
            return line
    except Exception:
        pass
    return None


def banner(title: str) -> None:
    line = "=" * 60
    print(f"\n{line}")
    print(f"  {title}")
    print(f"{line}\n")


def warning(msg: str) -> None:
    print(f"  ⚠️  {msg}")


def success(msg: str) -> None:
    print(f"  ✅ {msg}")


def error(msg: str) -> None:
    print(f"  ❌ {msg}")


# ─── Onboarding steps ────────────────────────────────────────────────────────

def step_dependencies() -> dict:
    """Check system dependencies and report what's missing."""
    banner("Step 1: System Dependencies")

    deps = {}
    checks = [
        ("python3", "Python 3"),
        ("yt-dlp", "yt-dlp (YouTube downloader)"),
        ("ffmpeg", "ffmpeg (media processing)"),
        ("pip3", "pip (Python package installer)"),
    ]

    all_ok = True
    for cmd, label in checks:
        version = check_command_version(cmd) if check_command(cmd) else None
        deps[cmd] = version
        if version:
            success(f"{label}: {version}")
        else:
            error(f"{label}: NOT FOUND")
            all_ok = False

    # Check bun (may not be on PATH)
    bun_path = shutil.which("bun")
    if bun_path:
        bun_ver = check_command_version("bun")
        deps["bun"] = bun_ver
        success(f"bun JS runtime: {bun_ver}")
    else:
        # Check common install location
        common = Path.home() / ".bun" / "bin" / "bun"
        if common.exists():
            deps["bun"] = str(common)
            success(f"bun JS runtime: found at {common}")
        else:
            error("bun JS runtime: NOT FOUND")
            warning("yt-dlp needs bun to solve YouTube JS challenges on cloud IPs")
            print("    Install: curl -fsSL https://bun.sh/install | bash")
            all_ok = False

    # Check flask
    try:
        import flask
        deps["flask"] = flask.__version__
        success(f"Flask: {flask.__version__}")
    except ImportError:
        error("Flask: NOT INSTALLED")
        deps["flask"] = None
        all_ok = False

    # Check requests
    try:
        import requests
        deps["requests"] = requests.__version__
        success(f"requests: {requests.__version__}")
    except ImportError:
        error("requests: NOT INSTALLED")
        deps["requests"] = None
        all_ok = False

    if not all_ok:
        print()
        warning("Some dependencies are missing. Install them before continuing:")
        print("  pip3 install -r requirements.txt")
        print("  curl -fsSL https://bun.sh/install | bash")
        if not ask_yes_no("Continue anyway?", default=False):
            print("Exiting. Install missing dependencies and re-run this wizard.")
            sys.exit(1)

    return deps


def step_telegram() -> dict:
    """Guide Telegram bot setup."""
    banner("Step 2: Telegram Bot Setup")

    print("The system sends candidate cards and learning summaries to Telegram.")
    print("You need a bot token and your chat ID.\n")

    print("To create a bot:")
    print("  1. Open Telegram and message @BotFather")
    print("  2. Send /newbot and follow the prompts")
    print("  3. Copy the bot token (looks like 123456789:ABCdefGHIjkl...)\n")

    print("To get your chat ID:")
    print("  1. Open Telegram and message @userinfobot (or @getmyid_bot)")
    print("  2. It will reply with your numeric chat ID\n")

    token = ask("Enter your Telegram bot token")
    while not token:
        error("Bot token is required.")
        token = ask("Enter your Telegram bot token")

    chat_id = ask("Enter your Telegram chat ID")
    while not chat_id:
        error("Chat ID is required.")
        chat_id = ask("Enter your Telegram chat ID")

    thread_id = ask("Forum thread ID (leave empty if not using a forum chat)", "")

    return {
        "token": token,
        "chat_id": chat_id,
        "thread_id": thread_id,
    }


def step_cookies(deps: dict) -> str:
    """Guide YouTube cookie setup."""
    banner("Step 3: YouTube Cookies")

    print("YouTube blocks cloud provider IPs. You need cookies from a browser")
    print("session to bypass bot detection.\n")

    print("To get cookies:")
    print('  1. Install the "Get cookies.txt LOCALLY" browser extension:')
    print("     Chrome:  https://chromewebstore.google.com/detail/cclelndahbckbenkjhflpdbgdldlbecc")
    print("     Firefox: https://addons.mozilla.org/en-US/firefox/addon/get-cookies-txt-locally/")
    print("  2. Open YouTube in your browser and make sure you're logged in")
    print("  3. Click the extension icon and export cookies for youtube.com")
    print("  4. Save as yt_cookies.txt\n")

    default_path = str(REPO_ROOT / "yt_cookies.txt")
    cookies_path = ask("Path to your yt_cookies.txt file", default_path)

    if Path(cookies_path).exists():
        success(f"Found cookies file at {cookies_path}")
    else:
        warning(f"File not found at {cookies_path}")
        warning("You can continue, but transcript fetching will fail until cookies are in place.")
        if not ask_yes_no("Continue anyway?", default=True):
            print("Please place the cookies file and re-run.")
            sys.exit(1)

    return cookies_path


def step_topics() -> list[dict]:
    """Interactive topic selection."""
    banner("Step 4: Choose Your Learning Topics")

    print("The system discovers content based on your topic graph.")
    print("Select which topics interest you. You can also add custom topics.\n")

    print("Available topics:\n")
    for i, (name, desc) in enumerate(TOPIC_CATALOG, 1):
        print(f"  {i:2d}. {name}")
        print(f"      {desc}")
    print()

    # Default selection
    selected_indices = ask(
        "Enter topic numbers to enable (comma-separated, or 'all')",
        "1,2,3,4,5,6,7"
    )

    chosen = []
    if selected_indices.lower().strip() == "all":
        chosen = list(range(len(TOPIC_CATALOG)))
    else:
        for part in selected_indices.replace(" ", "").split(","):
            try:
                idx = int(part) - 1
                if 0 <= idx < len(TOPIC_CATALOG):
                    chosen.append(idx)
            except ValueError:
                pass

    topics = []
    print("\nSelected topics:")
    for idx in chosen:
        name, desc = TOPIC_CATALOG[idx]
        topics.append({"name": name, "thesis": desc})
        success(f"{name}")

    # Add custom topics
    print()
    while ask_yes_no("Add a custom topic?", default=False):
        name = ask("  Topic name (e.g. 'Climate Tech', 'Behavioral Economics')")
        if not name:
            continue
        thesis = ask("  Brief description / why this interests you")
        topics.append({"name": name, "thesis": thesis})
        success(f"Added: {name}")

    if not topics:
        warning("No topics selected. Using defaults (Finance, M&A, Business).")
        topics = [
            {"name": "Finance", "thesis": TOPIC_CATALOG[0][1]},
            {"name": "M&A", "thesis": TOPIC_CATALOG[1][1]},
            {"name": "Business", "thesis": TOPIC_CATALOG[2][1]},
        ]

    return topics


def step_config(telegram: dict, cookies_path: str, deps: dict) -> dict:
    """Configure remaining settings."""
    banner("Step 5: Configuration")

    data_root = ask("Data directory path", str(DEFAULT_DATA_ROOT))

    bun_path = shutil.which("bun") or str(Path.home() / ".bun" / "bin" / "bun")
    bun_env = ask("Bun binary path", bun_path)

    github_token = ask("GitHub token (optional, for higher API rate limits)", "")

    return {
        "data_root": data_root,
        "bun_path": bun_env,
        "github_token": github_token,
        "cookies_path": cookies_path,
    }


def write_env(telegram: dict, config: dict) -> Path:
    """Write the .env file."""
    banner("Step 6: Writing Configuration")

    env_path = REPO_ROOT / ".env"

    lines = [
        f"VIDEO_LEARNING_TELEGRAM_BOT_TOKEN={telegram['token']}",
        f"VIDEO_LEARNING_TELEGRAM_CHAT_ID={telegram['chat_id']}",
        f"VIDEO_LEARNING_TELEGRAM_THREAD_ID={telegram['thread_id']}",
        f"VIDEO_LEARNING_ROOT={config['data_root']}",
        f"YT_COOKIES_PATH={config['cookies_path']}",
        f"BUN_PATH={config['bun_path']}",
        f"GITHUB_TOKEN={config['github_token']}",
    ]

    env_path.write_text("\n".join(lines) + "\n")
    success(f"Written: {env_path}")

    # Create data directory
    data_dir = Path(config["data_root"])
    data_dir.mkdir(parents=True, exist_ok=True)
    success(f"Created: {data_dir}")

    return env_path


def write_topic_registry(topics: list[dict], data_root: str) -> Path:
    """Write the topic_registry.json with the user's selected topics."""
    import re
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()
    registry_path = Path(data_root) / "topic_registry.json"

    def slugify(name: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "topic"

    # Keyword suggestions per known topic
    keyword_map = {
        "finance": ["finance", "valuation", "cfo", "earnings", "fp&a", "fundamentals"],
        "m&a": ["m&a", "merger", "acquisition", "diligence", "deal", "integration"],
        "business": ["business", "strategy", "operations", "growth", "management"],
        "trading": ["trading", "market structure", "execution", "risk", "options"],
        "asset management": ["asset management", "portfolio", "allocator", "factor"],
        "coding": ["coding", "python", "api", "architecture", "automation", "software"],
        "yield protocols": ["yield", "protocol", "defi", "stablecoin", "staking"],
        "hermes ai agents": ["hermes", "agent", "automation", "workflow", "orchestration"],
        "ai agent architecture": ["agent architecture", "tool use", "planning", "memory", "retrieval"],
        "ai self-improvement": ["self-improvement", "metacognition", "bootstrapping"],
        "llm tooling": ["llm", "fine-tuning", "prompting", "rag", "inference", "vllm"],
        "venture capital": ["venture", "vc", "startup", "term sheet", "portfolio"],
        "data science": ["data science", "statistics", "machine learning", "ml", "pipeline"],
        "product management": ["product", "roadmap", "user research", "prioritization"],
        "marketing": ["marketing", "growth", "content", "seo", "brand", "analytics"],
        "crypto / web3": ["crypto", "web3", "defi", "tokenomics", "governance", "staking"],
        "real estate": ["real estate", "property", "reit", "financing", "rental"],
        "legal": ["legal", "contracts", "compliance", "corporate law", "ip"],
    }

    registry_topics = []
    for t in topics:
        name = t["name"]
        slug = slugify(name)
        keywords = keyword_map.get(slug, [slug, name.lower()])
        registry_topics.append({
            "slug": slug,
            "name": name,
            "parent_slug": None,
            "status": "active",
            "thesis": t["thesis"],
            "keywords": keywords,
            "created_at": now,
            "approved_at": now,
            "rejected_at": None,
            "learned_count": 0,
            "learned_video_ids": [],
            "notes": [],
            "metadata": {},
        })

    registry = {"version": 1, "topics": registry_topics}
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    registry_path.write_text(json.dumps(registry, indent=2, sort_keys=True))
    success(f"Written: {registry_path} ({len(registry_topics)} topics)")
    return registry_path


def step_install_services() -> bool:
    """Optionally install systemd services."""
    banner("Step 7: Service Installation")

    if not ask_yes_no("Install systemd services now?", default=True):
        print("You can install later with: ./scripts/setup_weekly_video_learning.sh")
        return False

    setup_script = REPO_ROOT / "scripts" / "setup_weekly_video_learning.sh"
    if not setup_script.exists():
        warning("Setup script not found. Skipping.")
        return False

    try:
        subprocess.run(
            ["bash", str(setup_script)],
            check=False,
        )
        return True
    except Exception as e:
        error(f"Setup script failed: {e}")
        warning("You can run it manually later.")
        return False


def step_cron() -> None:
    """Install the cron sweep entry."""
    banner("Step 8: Cron Sweep")

    if not ask_yes_no("Install cron sweep (notifies every 2 hours)?", default=True):
        print("You can install later by creating /etc/cron.d/hermes-video-learning")
        return

    cron_content = (
        "# Learning notifier sweep every 2 hours\n"
        "0 */2 * * * root curl -sf -X POST http://localhost:7894/notify/check "
        ">> /tmp/learning_notifier_cron.log 2>&1\n"
    )

    try:
        import getpass
        user = getpass.getuser()
        if user == "root":
            Path("/etc/cron.d/hermes-video-learning").write_text(cron_content)
            success("Cron installed at /etc/cron.d/hermes-video-learning")
        else:
            subprocess.run(
                ["sudo", "tee", "/etc/cron.d/hermes-video-learning"],
                input=cron_content.encode(),
                check=True,
                capture_output=True,
            )
            success("Cron installed at /etc/cron.d/hermes-video-learning")
    except Exception as e:
        error(f"Failed to install cron: {e}")
        print(f"Manual install: echo '{cron_content.strip()}' | sudo tee /etc/cron.d/hermes-video-learning")


def step_verify() -> None:
    """Quick health check."""
    banner("Step 9: Verification")

    print("Checking notifier health...")
    try:
        import requests
        r = requests.get("http://localhost:7894/health", timeout=5)
        if r.status_code == 200:
            data = r.json()
            success(f"Notifier is healthy (chat_id={data.get('chat_id')})")
            success(f"Pending candidates: {data.get('pending_review', 0)}")
            success(f"Total candidates: {data.get('total_candidates', 0)}")
        else:
            warning(f"Notifier returned HTTP {r.status_code}")
    except Exception:
        warning("Notifier not responding yet.")
        print("  It may still be starting up. Check with:")
        print("  systemctl status learning-notifier.service")

    print()
    print("To trigger a manual discovery cycle:")
    print("  python3 scripts/run_weekly_video_learning.py")


# ─── Main ────────────────────────────────────────────────────────────────────

def main() -> int:
    banner("Hermes Video Learning System - Setup Wizard")
    print("This wizard will walk you through setting up the learning system.")
    print("You can press Ctrl+C at any time to exit.\n")

    try:
        deps = step_dependencies()
        telegram = step_telegram()
        cookies_path = step_cookies(deps)
        topics = step_topics()
        config = step_config(telegram, cookies_path, deps)

        write_env(telegram, config)
        write_topic_registry(topics, config["data_root"])

        step_install_services()
        step_cron()
        step_verify()

        banner("Setup Complete!")
        print("Your Hermes Video Learning System is configured and ready.")
        print()
        print("What happens next:")
        print("  1. The weekly timer runs discovery on Mon/Wed/Fri at 9am")
        print("  2. Every 2 hours, the notifier sweeps for pending candidates")
        print("  3. You'll get Telegram cards for each candidate to Approve/Reject")
        print("  4. When you Approve, the system fetches the transcript and learns")
        print("  5. You'll get a summary with what was learned and the value captured")
        print()
        print("Useful commands:")
        print("  systemctl status learning-notifier.service")
        print("  systemctl list-timers hermes-video-learning.timer")
        print("  python3 scripts/run_weekly_video_learning.py  # manual discovery")
        print("  curl http://localhost:7894/health  # health check")
        print()
        return 0

    except KeyboardInterrupt:
        print("\n\nSetup cancelled. Re-run when ready: python3 scripts/onboard.py")
        return 1
    except Exception as e:
        print(f"\n\nSetup error: {e}")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
