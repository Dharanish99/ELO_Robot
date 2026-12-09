#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="${SUDO_USER:-$USER}"
SERVICE=/etc/systemd/system/elo-core.service
sudo tee "$SERVICE" >/dev/null <<UNIT
[Unit]
Description=ELO Integrated Robot Core
After=network.target
Wants=network.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$ROOT
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=-$ROOT/.env
ExecStart=$ROOT/.venv/bin/python -m elo_core.main
Restart=on-failure
RestartSec=2
Nice=-2

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable elo-core.service
sudo systemctl restart elo-core.service
sudo systemctl --no-pager --full status elo-core.service || true
