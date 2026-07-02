#!/usr/bin/env bash
# Installs the weekly Hermes video learning cycle.
#
# Usage:
#   ./scripts/setup_weekly_video_learning.sh
#
# Expects .env in repo root with:
#   VIDEO_LEARNING_TELEGRAM_BOT_TOKEN=...
#   VIDEO_LEARNING_TELEGRAM_CHAT_ID=...
#   VIDEO_LEARNING_TELEGRAM_THREAD_ID=...
#   VIDEO_LEARNING_ROOT=/path/to/data
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR="${INSTALL_DIR:-/opt/hermes-video-learning}"
REMOTE_SCRIPT="${INSTALL_DIR}/scripts/run_weekly_video_learning.py"
ENV_FILE="${INSTALL_DIR}/.env"

echo "=== Hermes Video Learning Setup ==="
echo "Repo: ${REPO_DIR}"
echo "Install target: ${INSTALL_DIR}"

if [[ ! -f "${REPO_DIR}/.env" ]]; then
    echo "ERROR: ${REPO_DIR}/.env not found. Copy .env.example and fill in your values."
    exit 1
fi

echo "[1/4] Installing systemd services..."
sudo cp "${REPO_DIR}/systemd/learning-notifier.service" /etc/systemd/system/
sudo cp "${REPO_DIR}/systemd/hermes-video-learning.service" /etc/systemd/system/
sudo cp "${REPO_DIR}/systemd/hermes-video-learning.timer" /etc/systemd/system/
sudo sed -i "s|/opt/hermes-video-learning|${INSTALL_DIR}|g" \
    /etc/systemd/system/learning-notifier.service \
    /etc/systemd/system/hermes-video-learning.service

echo "[2/4] Reloading systemd..."
sudo systemctl daemon-reload

echo "[3/4] Enabling learning-notifier service..."
sudo systemctl enable --now learning-notifier.service

echo "[4/4] Enabling weekly discovery timer..."
sudo systemctl enable --now hermes-video-learning.timer

echo
echo "Done. Verify with:"
echo "  curl http://localhost:7894/health"
echo "  systemctl status learning-notifier.service"
echo "  systemctl list-timers hermes-video-learning.timer"
