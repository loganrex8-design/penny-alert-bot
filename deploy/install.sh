#!/usr/bin/env bash
# One-time setup on the Oracle Cloud Ubuntu server.
# Run from inside the project folder:  bash deploy/install.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RUN_USER="$(whoami)"
cd "$APP_DIR"

echo "==> Installing Python (this can take a minute)..."
sudo apt-get update -y -qq
sudo apt-get install -y -qq python3 python3-venv python3-pip git

echo "==> Setting up the bot's private Python environment..."
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

if [ ! -f .env ]; then
  echo
  echo "==> Now paste your secrets. What you type will be hidden. Press Enter after each one."
  read -rsp "Discord webhook URL: " HOOK; echo
  read -rsp "Alpaca API Key ID: " AKEY; echo
  read -rsp "Alpaca Secret Key: " ASEC; echo
  umask 077
  cat > .env <<ENV
DISCORD_WEBHOOK_URL=$HOOK
ALPACA_API_KEY=$AKEY
ALPACA_API_SECRET=$ASEC
ENV
  chmod 600 .env
  echo "Saved to .env (only your user can read it)."
else
  echo "==> .env already exists, keeping it. (Edit it with: nano $APP_DIR/.env)"
fi

echo "==> Sending a test message to Discord..."
.venv/bin/python -m alertbot.scanner --test

echo "==> Installing the scanner as a service that starts on boot and restarts if it crashes..."
sudo tee /etc/systemd/system/penny-scanner.service >/dev/null <<UNIT
[Unit]
Description=Penny stock real-time scanner
After=network-online.target
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python -m alertbot.scanner
Restart=always
RestartSec=30
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable --now penny-scanner
sleep 3
sudo systemctl --no-pager status penny-scanner | head -n 5
echo
echo "Done! The scanner is running. Useful commands:"
echo "  See live log:   journalctl -u penny-scanner -f      (Ctrl+C to stop watching)"
echo "  Restart:        sudo systemctl restart penny-scanner"
echo "  Stop:           sudo systemctl stop penny-scanner"
echo "  Change settings: nano $APP_DIR/.env   then restart"
