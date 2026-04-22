"""
Capitol Trades Stock Picker — Enhanced
=======================================
Scrapes Capitol Trades for the most-bought stocks by politicians
in the last 30 days, then scores each candidate through 6 filters:

ORIGINAL (hard filters — must pass both):
  1. Optionable          — has tradeable puts/calls on Alpaca
  2. Price $20–$500      — 1 contract (100 shares) is affordable

NEW (applied after original filters):
  3. No earnings in next 28 days  — avoids binary event blow-ups (hard filter)
  4. Above 50-day MA              — trend is up, not fighting the tape (hard filter)
  5. RSI 14-day between 30-70     — not overbought/oversold (scored)
  6. High implied volatility      — fatter premiums to collect (scored)
  7. Sector ETF above 20-day MA   — sector tailwind behind the stock (scored)

Final pick = highest scoring stock that passes all hard filters.
"""

import sys
import os
import logging
import requests
from collections import Counter
from datetime import date, timedelta, datetime

# Add parent dir to path for notify module
sys.path.insert(0, os.path.dirname(__file__))
from notify import send_alert

# Add pedantic-tharp to path for scraper
SCRAPER_PATH = os.path.join(os.path.dirname(__file__), "pedantic-tharp")
sys.path.insert(0, SCRAPER_PATH)

API_KEY    = os.environ.get("ALPACA_API_KEY",    "PKOJBFBMA27BICHZOKR2TGV4M5")
SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY", "FhHVTgGeqdJTszTtP8Ph1mwTmLLf849FwZoZ9vyFjtwH")
BASE_URL   = os.environ.get("ALPACA_BASE_URL",   "https://paper-api.alpaca.markets") + "/v2"
DATA_URL   = "https://data.alpaca.markets/v2"

HEADERS = {
    "APCA-API-KEY-ID":     API_KEY,
    "APCA-API-SECRET-KEY": SECRET_KEY,
    "Content-Type":        "application/json",
}

MIN_PRICE       = 20.0
MAX_PRICE       = 500.0
EARNINGS_WINDOW = 28    # skip if earnings within this many days

# Sector ETF map for momentum check
SECTOR_ETFS = {
    "Technology":             "QQQ",
    "Consumer Cyclical":      "XLY",
    "Financial Services":     "XLF",
    "Healthcare":             "XLV",
    "Communication Services": "XLC",
    "Industrials":            "XLI",
    "Consumer Defensive":     "XLP",
    "Energy":                 "XLE",
    "Basic Materials":        "XLB",
    "Real Estate":            "XLRE",
    "Utilities":              "XLU",
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("capitol_pick")

POLITICIANS = [
    ("G000583", "Josh Gottheimer"),
    ("P000197", "Nancy Pelosi"),
    ("C001075", "Bill Cassidy"),
    ("B001257", "Gus Bilirakis"),
    ("M001150", "Kevin McCarthy"),
    ("F000479", "John Fetterman"),
]

# ── Data helpers ───────────────────────────────────────────────────────────────

def get_price_history(symbol: str, days: int = 60) -> list:
    start = (date.today() - timedelta(days=days)).isoformat()
    try:
        r = requests.get(
            f"{DATA_URL}/stocks/{symbol}/bars",
            headers=HEADERS,
            params={"timeframe": "1Day", "start": start, "limit": days},
        )
        return [b["c"] for b in r.json().get("bars", [])]
    except Exception:
        return []


def get_latest_price(symbol: str):
    try:
        r = requests.get(f"{DATA_URL}/stocks/{symbol}/trades/latest", headers=HEADERS)
        return float(r.json()["trade"]["p"])
    except Exception:
        return None


def is_optionable(symbol: str) -> bool:
    """Original filter #1."""
    try:
        r = requests.get(
            f"{BASE_URL}/options/contracts",
            headers=HEADERS,
            params={"underlying_symbols": symbol, "type": "put", "limit": 1},
        )
        return len(r.json().get("option_contracts", [])) > 0
    except Exception:
        return False


def get_implied_volatility(symbol: str, stock_price: float) -> float:
    """Get IV from nearest ATM put snapshot via Alpaca greeks."""
    try:
        strike_target = round(stock_price * 0.95, 0)
        exp_min = (date.today() + timedelta(days=14)).isoformat()
        exp_max = (date.today() + timedelta(days=28)).isoformat()
        r = requests.get(
            f"{BASE_URL}/options/contracts",
            headers=HEADERS,
            params={
                "underlying_symbols":  symbol,
                "type":                "put",
                "expiration_date_gte": exp_min,
                "expiration_date_lte": exp_max,
                "strike_price_gte":    str(strike_target - 5),
                "strike_price_lte":    str(strike_target + 5),
                "limit":               5,
            },
        )
        contracts = r.json().get("option_contracts", [])
        if not contracts:
            return 0.0
        snap_r = requests.get(
            f"{DATA_URL}/options/snapshots/{contracts[0]['symbol']}",
            headers=HEADERS,
        )
        greeks = snap_r.json().get("snapshot", {}).get("greeks", {})
        iv = greeks.get("impliedVolatility", 0)
        return float(iv) if iv else 0.0
    except Exception:
        return 0.0


def has_earnings_soon(symbol: str) -> bool:
    """Returns True if earnings fall within the next EARNINGS_WINDOW days."""
    try:
        import yfinance as yf
        cal = yf.Ticker(symbol).calendar
        if cal is None or cal.empty:
            return False
        if "Earnings Date" in cal.index:
            today = datetime.today()
            cutoff = today + timedelta(days=EARNINGS_WINDOW)
            for val in cal.loc["Earnings Date"]:
                if isinstance(val, datetime) and today <= val <= cutoff:
                    return True
        return False
    except Exception:
        return False  # can't get data — don't block the stock


def calc_rsi(closes: list, period: int = 14):
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0))
        losses.append(max(-diff, 0))
    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period
    if avg_loss == 0:
        return 100.0
    return round(100 - (100 / (1 + avg_gain / avg_loss)), 2)


def above_ma(closes: list, period: int) -> bool:
    if len(closes) < period:
        return False
    return closes[-1] > sum(closes[-period:]) / period


def sector_has_momentum(sector: str) -> bool:
    """Sector ETF above its 20-day MA."""
    etf = SECTOR_ETFS.get(sector)
    if not etf:
        return True
    closes = get_price_history(etf, days=30)
    return above_ma(closes, 20) if closes else True


def get_sector(symbol: str) -> str:
    try:
        import yfinance as yf
        return yf.Ticker(symbol).info.get("sector", "")
    except Exception:
        return ""

# ── Scoring ───────────────────────────────────────────────────────────────────

def score_stock(symbol: str, politician_buys: int):
    """
    Runs all 6 filters. Returns score dict or None if a hard filter fails.

    Score breakdown (max 110):
      IV               : up to 40 pts  <- HIGHEST WEIGHT (more IV = more premium)
      Politician buys  : up to 25 pts
      RSI sweet spot   : up to 20 pts
      Sector momentum  : 15 pts
      Above 50-day MA  : 10 pts (also a hard filter)

    IV is weighted highest because it directly determines how much premium we collect.
    A high-IV stock with fewer politician buys beats a low-IV stock with more buys.
    """
    log.info("  Scoring %s...", symbol)

    # ── Original filter 1: price range ───────────────────────────────────────
    price = get_latest_price(symbol)
    if price is None or not (MIN_PRICE <= price <= MAX_PRICE):
        log.info("    SKIP -- price $%.2f out of range", price or 0)
        return None

    # ── Original filter 2: optionable ────────────────────────────────────────
    if not is_optionable(symbol):
        log.info("    SKIP -- not optionable")
        return None

    # ── New hard filter 3: no earnings soon ──────────────────────────────────
    if has_earnings_soon(symbol):
        log.info("    SKIP -- earnings within %d days", EARNINGS_WINDOW)
        return None

    # ── Price history for MA + RSI ────────────────────────────────────────────
    closes = get_price_history(symbol, days=60)

    # ── New hard filter 4: above 50-day MA ───────────────────────────────────
    if not above_ma(closes, 50):
        log.info("    SKIP -- below 50-day MA")
        return None

    # ── Scoring ───────────────────────────────────────────────────────────────
    score = 0
    notes = []

    # IV score (up to 40 pts) — HIGHEST WEIGHT, directly drives premium income
    iv = get_implied_volatility(symbol, price)
    if iv >= 0.80:
        iv_pts = 40   # extreme IV — massive premiums
    elif iv >= 0.60:
        iv_pts = 35   # very high IV
    elif iv >= 0.40:
        iv_pts = 25   # high IV
    elif iv >= 0.20:
        iv_pts = 10   # moderate IV
    else:
        iv_pts = 0    # low IV — skip if possible
    score += iv_pts
    notes.append(f"IV={iv:.0%}(+{iv_pts})")

    # Politician buys (up to 25 pts)
    buy_pts = min(politician_buys * 8, 25)
    score += buy_pts
    notes.append(f"buys={politician_buys}(+{buy_pts})")

    # RSI score (up to 20 pts)
    rsi = calc_rsi(closes)
    if rsi is not None:
        rsi_pts = 20 if 40 <= rsi <= 60 else 15 if 30 <= rsi < 40 else 10 if 60 < rsi <= 70 else 0
        score += rsi_pts
        notes.append(f"RSI={rsi:.1f}(+{rsi_pts})")

    # Sector momentum (15 pts)
    sector = get_sector(symbol)
    if sector_has_momentum(sector):
        score += 15
        notes.append(f"sector={sector or 'unknown'}(+15)")
    else:
        notes.append(f"sector={sector} weak(+0)")

    # Above 50-day MA confirmed — award 10 pts
    score += 10
    notes.append("above50MA(+10)")

    log.info("    PASS -- score=%d | $%.2f | %s", score, price, " | ".join(notes))
    return {"symbol": symbol, "score": score, "price": price, "iv": iv, "rsi": rsi, "sector": sector}

# ── Main ───────────────────────────────────────────────────────────────────────

def run():
    log.info("=" * 60)
    log.info("CAPITOL TRADES ENHANCED PICKER -- %s", date.today())
    log.info("Filters: optionable + price $20-$500 + no earnings + above 50MA + RSI + IV + sector")
    log.info("=" * 60)

    # Fetch politician buys
    buys: Counter = Counter()
    for pid, name in POLITICIANS:
        try:
            import scraper
            trades = scraper.fetch_trades(pid, lookback_days=30)
            for t in trades:
                if t.get("tx_type") == "buy":
                    buys[t["ticker"]] += 1
            log.info("  %s: %d trades fetched", name, len(trades))
        except Exception as e:
            log.warning("  Failed %s: %s", name, e)

    if not buys:
        log.warning("No Capitol Trades data available -- falling back to NVDA")
        symbol = "NVDA"
    else:
        log.info("\nTop politician buys:")
        for sym, cnt in buys.most_common(10):
            log.info("  %s: %d politicians", sym, cnt)

        # Skip stocks already in the wheel
        try:
            from wheel_strategy import load_state
            active = set(load_state().get("positions", {}).keys())
        except Exception:
            active = set()

        # Score all candidates
        candidates = []
        for symbol, count in buys.most_common(20):
            if symbol in active:
                log.info("  %s: already in wheel -- skipping", symbol)
                continue
            result = score_stock(symbol, count)
            if result:
                candidates.append(result)

        if not candidates:
            log.warning("No candidates passed all filters -- falling back to NVDA")
            symbol = "NVDA"
        else:
            candidates.sort(key=lambda x: x["score"], reverse=True)
            log.info("\nRanked candidates:")
            for c in candidates:
                marker = " <-- PICK" if c == candidates[0] else ""
                log.info("  %s: score=%d | $%.2f | IV=%.0f%% | RSI=%s | %s%s",
                         c["symbol"], c["score"], c["price"],
                         c["iv"] * 100, f"{c['rsi']:.1f}" if c["rsi"] else "N/A",
                         c["sector"], marker)
            symbol = candidates[0]["symbol"]

    # Send ntfy notification with the pick
    if candidates:
        pick = candidates[0]
        msg = (
            f"This week's pick: {pick['symbol']}\n"
            f"Score: {pick['score']}/110\n"
            f"Price: ${pick['price']:.2f}  IV: {pick['iv']:.0%}  RSI: {pick['rsi']:.1f if pick['rsi'] else 'N/A'}\n"
            f"Sector: {pick['sector']}\n"
            f"Starting wheel strategy now."
        )
        send_alert("🏛 Capitol Trades Pick", msg)
    else:
        send_alert("🏛 Capitol Trades Pick", f"No candidates passed filters — falling back to {symbol}")

    log.info("\nStarting wheel on: %s", symbol)
    sys.path.insert(0, os.path.dirname(__file__))
    from wheel_strategy import cmd_start
    cmd_start(symbol)
    log.info("Done.")


if __name__ == "__main__":
    run()
