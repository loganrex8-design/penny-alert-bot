#!/usr/bin/env bash
# Pull the latest code from GitHub and restart the scanner:  bash deploy/update.sh
set -euo pipefail
cd "$(dirname "$0")/.."
git pull --ff-only
.venv/bin/pip install -q -r requirements.txt
sudo systemctl restart penny-scanner
echo "Updated and restarted."
