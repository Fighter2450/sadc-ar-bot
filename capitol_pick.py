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

# Fallback list — used only if the live API fetch fails completely
POLITICIANS_FALLBACK = [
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

# ── Fetch ALL congressional buys ──────────────────────────────────────────────

def fetch_all_congressional_buys(lookback_days: int = 30) -> tuple[Counter, dict]:
    """
    Pull every recent buy from ALL members of Congress via the Capitol Trades
    BFF API — no politician filter, so we see the full picture.

    Returns:
        buys        : Counter mapping ticker → number of unique politicians who bought
        pol_detail  : dict mapping ticker → list of politician names who bought it
    """
    BFF_URL = "https://bff.capitoltrades.com/trades"
    HEADERS_BFF = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Origin": "https://www.capitoltrades.com",
        "Referer": "https://www.capitoltrades.com/",
    }

    buys: Counter = Counter()
    pol_detail: dict = {}  # ticker → set of politician names
    total_fetched = 0
    page = 1

    while True:
        try:
            resp = requests.get(
                BFF_URL,
                headers=HEADERS_BFF,
                params={
                    "txDate": f"{lookback_days}d",
                    "txType": "buy",
                    "pageSize": 100,
                    "page": page,
                },
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            log.warning("BFF API page %d failed: %s", page, e)
            break

        trades = data.get("data", [])
        if not trades:
            break

        for t in trades:
            issuer = t.get("issuer") or {}
            ticker_raw = issuer.get("issuerTicker", "")
            if not ticker_raw or not ticker_raw.endswith(":US"):
                continue
            ticker = ticker_raw.replace(":US", "").strip().upper()
            if not __import__("re").match(r"^[A-Z]{1,5}$", ticker):
                continue

            pol = t.get("politician") or {}
            pol_name = f"{pol.get('firstName','')} {pol.get('lastName','')}".strip()

            # Count unique politicians per ticker
            if ticker not in pol_detail:
                pol_detail[ticker] = set()
            if pol_name not in pol_detail[ticker]:
                pol_detail[ticker].add(pol_name)
                buys[ticker] += 1

        total_fetched += len(trades)
        meta = data.get("meta", {})
        total_pages = meta.get("totalPages") or meta.get("pages") or 1
        log.info("BFF API page %d/%d — %d trades so far", page, total_pages, total_fetched)

        if page >= total_pages or page >= 10:  # cap at 10 pages / 1000 trades
            break
        page += 1

    log.info("Total: %d unique tickers bought by %d+ politicians in last %d days",
             len(buys), sum(buys.values()), lookback_days)
    return buys, {k: list(v) for k, v in pol_detail.items()}


def fetch_buys_fallback() -> Counter:
    """Use the hardcoded politician list if the live API fails."""
    buys: Counter = Counter()
    sys.path.insert(0, SCRAPER_PATH)
    import scraper
    for pid, name in POLITICIANS_FALLBACK:
        try:
            trades = scraper.fetch_trades(pid, lookback_days=30)
            for t in trades:
                if t.get("tx_type") == "buy":
                    buys[t["ticker"]] += 1
            log.info("  Fallback %s: %d trades", name, len(trades))
        except Exception as e:
            log.warning("  Fallback failed %s: %s", name, e)
    return buys


# ── Main ───────────────────────────────────────────────────────────────────────

def run():
    log.info("=" * 60)
    log.info("CAPITOL TRADES ENHANCED PICKER -- %s", date.today())
    log.info("Scanning ALL members of Congress — last 30 days of buys")
    log.info("=" * 60)

    # Try live full-congress scan first
    buys, pol_detail = fetch_all_congressional_buys(lookback_days=30)

    # Fall back to hardcoded list if API returned nothing
    if not buys:
        log.warning("Live API returned no data — falling back to hardcoded politician list")
        buys = fetch_buys_fallback()
        pol_detail = {}

    candidates = []
    symbol = "NVDA"  # default fallback

    if not buys:
        log.warning("No Capitol Trades data available -- falling back to NVDA")
    else:
        log.info("\nTop stocks bought by most politicians:")
        for sym, cnt in buys.most_common(15):
            pols = ", ".join(pol_detail.get(sym, [])[:5])
            log.info("  %s: %d politicians [%s]", sym, cnt, pols)

        # Skip stocks already in the wheel
        try:
            from wheel_strategy import load_state
            active = set(load_state().get("positions", {}).keys())
        except Exception:
            active = set()

        # Score top 30 candidates
        for sym, count in buys.most_common(30):
            if sym in active:
                log.info("  %s: already in wheel -- skipping", sym)
                continue
            result = score_stock(sym, count)
            if result:
                result["politicians"] = pol_detail.get(sym, [])
                candidates.append(result)

        if not candidates:
            log.warning("No candidates passed all filters -- falling back to NVDA")
        else:
            candidates.sort(key=lambda x: x["score"], reverse=True)
            log.info("\nRanked candidates:")
            for c in candidates[:10]:
                marker = " <-- PICK" if c == candidates[0] else ""
                pols = ", ".join(c.get("politicians", [])[:3])
                log.info("  %s: score=%d | $%.2f | IV=%.0f%% | RSI=%s | buyers=[%s]%s",
                         c["symbol"], c["score"], c["price"],
                         c["iv"] * 100, f"{c['rsi']:.1f}" if c["rsi"] else "N/A",
                         pols, marker)
            symbol = candidates[0]["symbol"]

    # Send ntfy notification with the pick
    if candidates:
        pick = candidates[0]
        pol_names = ", ".join(pick.get("politicians", [])[:4]) or "unknown"
        rsi_str = f"{pick['rsi']:.1f}" if pick["rsi"] else "N/A"
        msg = (
            f"This week's pick: {pick['symbol']}\n"
            f"Score: {pick['score']}/110\n"
            f"Price: ${pick['price']:.2f}  IV: {pick['iv']:.0%}  RSI: {rsi_str}\n"
            f"Sector: {pick['sector']}\n"
            f"Bought by: {pol_names}\n"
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
