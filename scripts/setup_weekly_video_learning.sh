#!/usr/bin/env bash
# Installs the Hermes Video Learning System.
#
# Usage:
#   ./scripts/setup_weekly_video_learning.sh
#
# Prerequisites: .env file in repo root with all required values.
# See .env.example for the template.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR="${INSTALL_DIR:-/opt/hermes-video-learning}"
SERVICE_USER="${SERVICE_USER:-hermes}"

echo "=== Hermes Video Learning Setup ==="
echo "Repo:   ${REPO_DIR}"
echo "Target: ${INSTALL_DIR}"
echo "User:   ${SERVICE_USER}"
echo

if [[ ! -f "${REPO_DIR}/.env" ]]; then
    echo "ERROR: ${REPO_DIR}/.env not found."
    echo "Copy .env.example to .env and fill in your values first."
    exit 1
fi

echo "[1/6] Creating service user '${SERVICE_USER}' (if needed)..."
if ! id "${SERVICE_USER}" &>/dev/null; then
    sudo useradd --system --no-create-home --shell /usr/sbin/nologin "${SERVICE_USER}"
    echo "  Created user '${SERVICE_USER}'"
else
    echo "  User '${SERVICE_USER}' already exists"
fi

echo "[2/6] Installing to ${INSTALL_DIR}..."
if [[ "${REPO_DIR}" != "${INSTALL_DIR}" ]]; then
    sudo mkdir -p "${INSTALL_DIR}"
    sudo cp -r "${REPO_DIR}"/* "${INSTALL_DIR}/"
    sudo cp "${REPO_DIR}/.env" "${INSTALL_DIR}/.env"
fi

echo "[3/6] Creating data directory..."
sudo mkdir -p "${INSTALL_DIR}/data"

echo "[4/6] Setting ownership..."
sudo chown -R "${SERVICE_USER}:${SERVICE_USER}" "${INSTALL_DIR}"

echo "[5/6] Installing systemd units..."
sudo cp "${INSTALL_DIR}/systemd/learning-notifier.service" /etc/systemd/system/
sudo cp "${INSTALL_DIR}/systemd/hermes-video-learning.service" /etc/systemd/system/
sudo cp "${INSTALL_DIR}/systemd/hermes-video-learning.timer" /etc/systemd/system/

# Replace placeholder paths with actual install dir
sudo sed -i "s|/opt/hermes-video-learning|${INSTALL_DIR}|g" \
    /etc/systemd/system/learning-notifier.service \
    /etc/systemd/system/hermes-video-learning.service
sudo sed -i "s|User=hermes|User=${SERVICE_USER}|g; s|Group=hermes|Group=${SERVICE_USER}|g" \
    /etc/systemd/system/learning-notifier.service \
    /etc/systemd/system/hermes-video-learning.service

sudo systemctl daemon-reload

echo "[6/6] Enabling services..."
sudo systemctl enable --now learning-notifier.service
sudo systemctl enable --now hermes-video-learning.timer

echo
echo "Setup complete."
echo
echo "Verify:"
echo "  curl http://localhost:7894/health"
echo "  systemctl status learning-notifier.service"
echo "  systemctl list-timers hermes-video-learning.timer"
