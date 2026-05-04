#!/bin/bash
# ============================================================
# Mac Mini Setup — Trading Bots
# ============================================================
# Run this ONE time when your Mac Mini arrives:
#
#   1. Open Terminal (press Cmd+Space, type Terminal, hit Enter)
#   2. Paste this and hit Enter:
#
#   curl -fsSL https://raw.githubusercontent.com/Fighter2450/Claude-trading/claude/serene-ardinghelli/setup_mac_mini.sh | bash
#
# That's it. Everything installs automatically.
# ============================================================

set -e

echo ""
echo "============================================"
echo "  Trading Bot Setup — Mac Mini"
echo "============================================"
echo ""

# ── Step 1: Install Homebrew ──────────────────────────────────────────────────
echo "[1/7] Installing Homebrew..."
if ! command -v brew &>/dev/null; then
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  # Add brew to PATH for Apple Silicon Macs
  if [ -f /opt/homebrew/bin/brew ]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
    echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> ~/.zprofile
  fi
else
  echo "  Homebrew already installed — skipping"
fi

# ── Step 2: Install Python 3 and Git ─────────────────────────────────────────
echo "[2/7] Installing Python 3 and Git..."
brew install python3 git

# ── Step 3: Clone the repo ────────────────────────────────────────────────────
echo "[3/7] Cloning trading bot repo..."
INSTALL_DIR="$HOME/trading"
if [ ! -d "$INSTALL_DIR" ]; then
  git clone -b claude/serene-ardinghelli https://github.com/Fighter2450/Claude-trading.git "$INSTALL_DIR"
else
  echo "  Repo already exists — pulling latest..."
  cd "$INSTALL_DIR" && git pull
fi

WHEEL_DIR="$INSTALL_DIR"
COPY_DIR="$INSTALL_DIR"

# ── Step 4: Install Python dependencies ──────────────────────────────────────
echo "[4/7] Installing Python packages..."
pip3 install requests yfinance alpaca-py python-dotenv schedule pytz beautifulsoup4 lxml vaderSentiment

# ── Step 5: Set up credentials ────────────────────────────────────────────────
echo "[5/7] Setting up credentials..."
ENV_FILE="$INSTALL_DIR/.env"
if [ ! -f "$ENV_FILE" ]; then
  cat > "$ENV_FILE" <<EOF
ALPACA_API_KEY=YOUR_API_KEY_HERE
ALPACA_SECRET_KEY=YOUR_SECRET_KEY_HERE
ALPACA_BASE_URL=https://api.alpaca.markets
EOF
  echo ""
  echo "  *** IMPORTANT ***"
  echo "  Open this file and add your Alpaca API keys:"
  echo "  $ENV_FILE"
  echo ""
  echo "  Your API key starts with AKOX..."
  echo "  You can find both keys at: alpaca.markets → API Keys"
  echo ""
  read -p "  Press Enter when you've added your keys to $ENV_FILE..."
fi

# Source the env file to verify keys are set
source "$ENV_FILE" 2>/dev/null || true
if [ -z "$ALPACA_API_KEY" ] || [ "$ALPACA_API_KEY" = "YOUR_API_KEY_HERE" ]; then
  echo "  ERROR: API key not set in $ENV_FILE"
  echo "  Please edit the file and re-run this script."
  exit 1
fi
echo "  API key found — OK"

# ── Step 6: Set up launchd schedules ─────────────────────────────────────────
echo "[6/7] Setting up automatic scheduling..."

# Load env vars into launchd plist format
PLIST_ENV="<key>EnvironmentVariables</key>
    <dict>
        <key>ALPACA_API_KEY</key><string>$ALPACA_API_KEY</string>
        <key>ALPACA_SECRET_KEY</key><string>$ALPACA_SECRET_KEY</string>
        <key>ALPACA_BASE_URL</key><string>https://api.alpaca.markets</string>
        <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    </dict>"

PYTHON=$(which python3)

# Wheel strategy — every 15 min, 9:35 AM to 3:50 PM ET (13:35-19:50 UTC)
PLIST_WHEEL="$HOME/Library/LaunchAgents/com.tradingbot.wheel.plist"
cat > "$PLIST_WHEEL" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.tradingbot.wheel</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PYTHON</string>
        <string>$WHEEL_DIR/wheel_strategy.py</string>
        <string>check</string>
    </array>
    <key>WorkingDirectory</key><string>$WHEEL_DIR</string>
    $PLIST_ENV
    <key>StartInterval</key><integer>900</integer>
    <key>RunAtLoad</key><false/>
    <key>StandardOutPath</key><string>$WHEEL_DIR/wheel.log</string>
    <key>StandardErrorPath</key><string>$WHEEL_DIR/wheel_err.log</string>
</dict>
</plist>
PLIST

# Capitol Trades copy bot — 8:30 AM and 9:30 AM ET (12:30 and 13:30 UTC)
PLIST_COPY="$HOME/Library/LaunchAgents/com.tradingbot.copybot.plist"
cat > "$PLIST_COPY" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.tradingbot.copybot</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PYTHON</string>
        <string>$COPY_DIR/main_live.py</string>
    </array>
    <key>WorkingDirectory</key><string>$COPY_DIR</string>
    $PLIST_ENV
    <key>StartCalendarInterval</key>
    <array>
        <dict><key>Hour</key><integer>12</integer><key>Minute</key><integer>30</integer><key>Weekday</key><integer>1</integer></dict>
        <dict><key>Hour</key><integer>12</integer><key>Minute</key><integer>30</integer><key>Weekday</key><integer>2</integer></dict>
        <dict><key>Hour</key><integer>12</integer><key>Minute</key><integer>30</integer><key>Weekday</key><integer>3</integer></dict>
        <dict><key>Hour</key><integer>12</integer><key>Minute</key><integer>30</integer><key>Weekday</key><integer>4</integer></dict>
        <dict><key>Hour</key><integer>12</integer><key>Minute</key><integer>30</integer><key>Weekday</key><integer>5</integer></dict>
        <dict><key>Hour</key><integer>13</integer><key>Minute</key><integer>30</integer><key>Weekday</key><integer>1</integer></dict>
        <dict><key>Hour</key><integer>13</integer><key>Minute</key><integer>30</integer><key>Weekday</key><integer>2</integer></dict>
        <dict><key>Hour</key><integer>13</integer><key>Minute</key><integer>30</integer><key>Weekday</key><integer>3</integer></dict>
        <dict><key>Hour</key><integer>13</integer><key>Minute</key><integer>30</integer><key>Weekday</key><integer>4</integer></dict>
        <dict><key>Hour</key><integer>13</integer><key>Minute</key><integer>30</integer><key>Weekday</key><integer>5</integer></dict>
    </array>
    <key>StandardOutPath</key><string>$COPY_DIR/live_bot.log</string>
    <key>StandardErrorPath</key><string>$COPY_DIR/live_bot_err.log</string>
</dict>
</plist>
PLIST

# EOD diagnostic — 4:05 PM ET (20:05 UTC)
PLIST_EOD="$HOME/Library/LaunchAgents/com.tradingbot.eod.plist"
cat > "$PLIST_EOD" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.tradingbot.eod</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PYTHON</string>
        <string>$WHEEL_DIR/eod_check.py</string>
    </array>
    <key>WorkingDirectory</key><string>$WHEEL_DIR</string>
    $PLIST_ENV
    <key>StartCalendarInterval</key>
    <array>
        <dict><key>Hour</key><integer>20</integer><key>Minute</key><integer>5</integer><key>Weekday</key><integer>1</integer></dict>
        <dict><key>Hour</key><integer>20</integer><key>Minute</key><integer>5</integer><key>Weekday</key><integer>2</integer></dict>
        <dict><key>Hour</key><integer>20</integer><key>Minute</key><integer>5</integer><key>Weekday</key><integer>3</integer></dict>
        <dict><key>Hour</key><integer>20</integer><key>Minute</key><integer>5</integer><key>Weekday</key><integer>4</integer></dict>
        <dict><key>Hour</key><integer>20</integer><key>Minute</key><integer>5</integer><key>Weekday</key><integer>5</integer></dict>
    </array>
    <key>StandardOutPath</key><string>$WHEEL_DIR/eod.log</string>
    <key>StandardErrorPath</key><string>$WHEEL_DIR/eod_err.log</string>
</dict>
</plist>
PLIST

# Load all agents
launchctl load "$PLIST_WHEEL"
launchctl load "$PLIST_COPY"
launchctl load "$PLIST_EOD"

# ── Website Bot setup ─────────────────────────────────────────────────────────
echo ""
echo "============================================"
echo "  Setting up WebsiteBot"
echo "============================================"
echo ""

WEBSITE_BOT_DIR="$INSTALL_DIR/website_bot"
pip3 install flask flask-cors googlemaps anthropic requests python-dotenv

# Prompt for website bot env vars if not already set
WEBSITE_ENV="$INSTALL_DIR/.env"
add_env_var() {
  local key=$1 prompt=$2
  if ! grep -q "^$key=" "$WEBSITE_ENV" 2>/dev/null; then
    read -p "  $prompt: " val
    echo "$key=$val" >> "$WEBSITE_ENV"
  fi
}

echo "Enter your WebsiteBot API keys (press Enter to skip if already in .env):"
add_env_var "GOOGLE_PLACES_API_KEY" "Google Places API Key"
add_env_var "ANTHROPIC_API_KEY"     "Anthropic API Key"
add_env_var "GITHUB_TOKEN"          "GitHub Token (for Gist deployment)"
add_env_var "SMTP_HOST"             "SMTP Host (e.g. smtp.gmail.com)"
add_env_var "SMTP_PORT"             "SMTP Port (e.g. 587)"
add_env_var "SMTP_USER"             "SMTP Email Address"
add_env_var "SMTP_PASS"             "SMTP App Password"
add_env_var "FROM_NAME"             "Sender Name (e.g. Alex from WebsiteBot)"

# Create launchd plist for the website bot dashboard (runs on port 5050, always-on)
PLIST_WEBSITE="$HOME/Library/LaunchAgents/com.tradingbot.websitebot.plist"
source "$WEBSITE_ENV" 2>/dev/null || true

cat > "$PLIST_WEBSITE" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.tradingbot.websitebot</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PYTHON</string>
        <string>$WEBSITE_BOT_DIR/admin/server.py</string>
    </array>
    <key>WorkingDirectory</key><string>$WEBSITE_BOT_DIR</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>GOOGLE_PLACES_API_KEY</key><string>$GOOGLE_PLACES_API_KEY</string>
        <key>ANTHROPIC_API_KEY</key><string>$ANTHROPIC_API_KEY</string>
        <key>GITHUB_TOKEN</key><string>$GITHUB_TOKEN</string>
        <key>SMTP_HOST</key><string>$SMTP_HOST</string>
        <key>SMTP_PORT</key><string>$SMTP_PORT</string>
        <key>SMTP_USER</key><string>$SMTP_USER</string>
        <key>SMTP_PASS</key><string>$SMTP_PASS</string>
        <key>FROM_NAME</key><string>$FROM_NAME</string>
        <key>PORT</key><string>5050</string>
        <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    </dict>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><true/>
    <key>StandardOutPath</key><string>$WEBSITE_BOT_DIR/websitebot.log</string>
    <key>StandardErrorPath</key><string>$WEBSITE_BOT_DIR/websitebot_err.log</string>
</dict>
</plist>
PLIST

launchctl load "$PLIST_WEBSITE"
echo "  WebsiteBot dashboard starting on http://localhost:5050"

# ── Step 7: Verify everything is running ──────────────────────────────────────
echo ""
echo "[7/7] Verifying setup..."
echo ""
echo "Active bots:"
launchctl list | grep tradingbot | awk '{print "  " $0}'

echo ""
echo "============================================"
echo "  Setup Complete!"
echo "============================================"
echo ""
echo "Bots are now running automatically:"
echo "  Wheel Strategy  — every 15 min, 9:35 AM-3:50 PM ET"
echo "  Capitol Trades  — 8:30 AM and 9:30 AM ET"
echo "  EOD Diagnostic  — 4:05 PM ET daily"
echo "  WebsiteBot      — always-on at http://localhost:5050"
echo ""
echo "Logs saved to: $INSTALL_DIR"
echo "  wheel.log          — wheel strategy activity"
echo "  live_bot.log       — capitol trades activity"
echo "  eod.log            — end of day reports"
echo "  website_bot/websitebot.log — website bot activity"
echo ""
echo "To stop all bots:"
echo "  launchctl unload ~/Library/LaunchAgents/com.tradingbot.*.plist"
echo ""
echo "To check bot status:"
echo "  launchctl list | grep tradingbot"
echo ""
