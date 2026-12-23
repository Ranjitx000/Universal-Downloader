#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "[1/5] Pulling latest code..."
git pull origin main

echo "[2/5] Installing Node.js (JS runtime for yt-dlp challenge solver)..."
if ! command -v node >/dev/null 2>&1; then
  sudo apt-get update -qq
  sudo apt-get install -y nodejs
fi
echo "Node version: $(node -v)"

echo "[3/5] Upgrading yt-dlp, curl_cffi, bgutil PO token plugin, and Playwright..."
source .venv/bin/activate
pip install --upgrade -r requirements.txt
pip install --upgrade yt-dlp

echo "[4/5] Ensuring headless Chromium is installed..."
playwright install chromium
sudo .venv/bin/playwright install-deps chromium

echo "[5/5] Restarting gunicorn on port ${PORT:-8080}..."
sudo fuser -k "${PORT:-8080}/tcp" 2>/dev/null || true
sleep 1
nohup .venv/bin/gunicorn app:app --bind "0.0.0.0:${PORT:-8080}" --workers 1 --threads 8 --timeout 120 > server.log 2>&1 &
sleep 3

echo "=== Health check ==="
curl -s "http://127.0.0.1:${PORT:-8080}/api/health"
echo ""
