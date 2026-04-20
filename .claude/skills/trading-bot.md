# Trading Bot Skill

name: trading-bot
description: >
  Full-stack trading assistant for Rocco's live Alpaca wheel strategy +
  Capitol Trades copy bot. Reads live account data, monitors positions,
  runs sentiment scans, checks logs, and reports P&L. All credentials
  are stored in .env — never ask the user for keys.

use when:
  - "check my trades"
  - "how are my positions"
  - "what's my P&L"
  - "how did we do today"
  - "what's the bot doing"
  - "show me the portfolio"
  - "run EOD report"
  - "check sentiment for [STOCK]"
  - "what happened today"
  - "are there any issues"
  - "close duplicates"
  - "what contracts do we have"
  - "when do contracts expire"
  - "how much did we make"

metadata:
  version: 2.0
  author: Claude
  account: Live Alpaca (api.alpaca.markets)
  ntfy_topic: roccotrades

---

## How It Works

### Step 1 — Load Credentials
Read `C:\Users\Rocco Chenet\Cluade trading\.env` for API keys.
Never ask the user. Base URL: `https://api.alpaca.markets/v2`

### Step 2 — Pull Live Data
Fetch from Alpaca:
- `GET /account` → portfolio value, cash, daily P&L
- `GET /positions` → all open positions
- `GET /orders?status=all&limit=50` → today's orders

### Step 3 — Parse Options
Option positions have symbols longer than 6 chars past the ticker.
Example: `NVDA260422P00190000` = NVDA put, exp Apr 22 2026, strike $190.
Group by underlying stock. Identify shorts (qty < 0) and longs (qty > 0).

### Step 4 — Detect Issues
- Duplicate shorts: more than 1 short put per stock → flag for closure
- Missed profit close: short put unrealized_plpc > 50% → flag
- Large losses: unrealized_plpc < -150% → flag (stop-loss territory)

### Step 5 — Report
Format a clear summary:
```
Portfolio:  $XX,XXX
Cash:       $XX,XXX
Daily P&L:  +/-$XXX (+/-X.XX%)

Open Positions:
  NVDA   +$140  exp 04/22  [WINNING]
  COIN   -$181  exp 04/24  [LOSING]
  ...

Issues: none / list any problems
```

---

## Bot Architecture

### Wheel Strategy Bot (`wheel_strategy.py`)
- Runs every 15 min, 9:35 AM – 3:50 PM ET (Mon–Fri) via GitHub Actions
- Sells cash-secured puts ~5-10% OTM on 8 stocks
- Closes at 50% profit or 2.5x stop-loss
- Checks sentiment before opening new positions (advisory, never blocks)
- Uses bull put spreads to reduce capital per trade
- Checks for duplicates at the top of every run

**8 Stocks:**
| Symbol | Company | Sector |
|--------|---------|--------|
| NVDA | Nvidia | AI Chips |
| PLTR | Palantir | AI/Data |
| COIN | Coinbase | Crypto |
| MSTR | MicroStrategy | Bitcoin |
| SOFI | SoFi | Fintech |
| HOOD | Robinhood | Brokerage |
| RIOT | Riot Platforms | BTC Mining |
| MARA | Marathon Digital | BTC Mining |

### Capitol Trades Copy Bot (`pedantic-tharp/main_live.py`)
- Runs at 8:30 AM and 9:30 AM ET (Mon–Fri) via GitHub Actions
- Copies trades from 7 politicians: Pelosi, Gottheimer, Cassidy,
  Tuberville, Crenshaw, Mast, MTG
- Buys same stocks they disclose, sized at 5% of portfolio per trade

### Sentiment Scanner (`sentiment.py`)
- Runs inside wheel bot before each new position open
- Sources: Reddit (WSB/stocks/options) + Yahoo Finance + Finviz RSS
- Uses VADER scoring: -1.0 (bearish) to +1.0 (bullish)
- Results cached 30 min — advisory only, never blocks trades

### EOD Self-Diagnostic (`eod_check.py`)
- Runs at 4:05 PM ET (Mon–Fri) via GitHub Actions
- Syncs wheel_state.json to actual Alpaca positions
- Sends ntfy push notification to phone (topic: roccotrades)
- Reports: portfolio value, cash, daily P&L, per-stock breakdown

---

## Key Files

| File | Purpose |
|------|---------|
| `wheel_strategy.py` | Main wheel bot |
| `sentiment.py` | Sentiment scanner |
| `eod_check.py` | EOD diagnostic + ntfy report |
| `notify.py` | Push notifications via ntfy.sh |
| `pedantic-tharp/main_live.py` | Capitol Trades copy bot |
| `wheel_state.json` | Bot memory (stage per stock) |
| `snapshot.json` | Last EOD Alpaca snapshot |
| `.env` | API credentials (never commit) |
| `wheel.log` | Wheel bot activity log |
| `eod.log` | EOD report log |

---

## Stage Reference

Each stock cycles through stages stored in `wheel_state.json`:

```
idle → put → [assigned] → call → idle → ...
         ↓
    expires worthless / 50% profit close
         ↓
        idle (open new put)
```

| Stage | Meaning |
|-------|---------|
| `idle` | No open position — bot will sell a new put next check |
| `put` | Short put is open — monitoring for profit/loss/expiry |
| `call` | Assigned shares, selling covered calls |

---

## Alerts (ntfy.sh → phone)

Fires automatically on:
- New put sold
- 50% profit close
- Stop-loss triggered
- Assigned (stock purchased)
- EOD daily report
- Duplicate position closed

Subscribe: install ntfy app → subscribe to `roccotrades`

---

## Mac Mini Setup (pending)

When Mac Mini arrives, run in Terminal:
```bash
curl -fsSL https://raw.githubusercontent.com/Fighter2450/Claude-trading/claude/serene-ardinghelli/setup_mac_mini.sh | bash
```
Installs everything and starts all 3 bots automatically.
