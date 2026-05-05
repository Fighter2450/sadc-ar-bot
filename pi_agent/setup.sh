#!/bin/bash
# HiLo Pi Agent setup script
# Run once on your Raspberry Pi: bash setup.sh

set -e

echo "=== HiLo Pi Agent Setup ==="

# System deps
sudo apt-get update -qq
sudo apt-get install -y python3-pip espeak espeak-ng python3-venv

# Python venv
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Create .env if it doesn't exist
if [ ! -f .env ]; then
  echo "Creating .env — fill in your NEXUS URL and secret"
  cat > .env <<EOF
NEXUS_URL=wss://YOUR_NEXUS_URL.railway.app/ws/hilo
NEXUS_SECRET=your-nexus-secret-here
EOF
  echo ".env created — edit it with your NEXUS URL before running."
fi

# Install as systemd service so it auto-starts on boot
SERVICE=/etc/systemd/system/hilo-agent.service
sudo tee $SERVICE > /dev/null <<EOF
[Unit]
Description=HiLo NEXUS Agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$(pwd)
ExecStart=$(pwd)/venv/bin/python agent.py
Restart=always
RestartSec=5
EnvironmentFile=$(pwd)/.env

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable hilo-agent
echo ""
echo "=== Setup complete ==="
echo "Edit .env with your NEXUS URL, then run: sudo systemctl start hilo-agent"
echo "Check status with: sudo systemctl status hilo-agent"
echo "View logs with: journalctl -u hilo-agent -f"
