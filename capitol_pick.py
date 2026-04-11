"""
Capitol Trades Stock Picker
============================
Scrapes Capitol Trades for the most-bought stocks by politicians
in the last 30 days, filters for wheel-strategy suitability,
and starts a new wheel cycle on the top pick.

Run by the Monday morning scheduled task.
"""

import sys
import os
import json
import logging
import requests
import re
from collections import Counter
from datetime import date, timedelta

# Add the pedantic-tharp worktree to path so we can use its scraper
SCRAPER_PATH = os.path.join(
    os.path.dirname(__file__),
    ".claude", "worktrees", "pedantic-tharp"
)
sys.path.insert(0, SCRAPER_PATH)

API_KEY    = "PKOJBFBMA27BICHZOKR2TGV4M5"
SECRET_KEY = "FhHVTgGeqdJTszTtP8Ph1mwTmLLf849FwZoZ9vyFjtwH"
BASE_URL   = "https://paper-api.alpaca.markets/v2"
DATA_URL   = "https://data.alpaca.markets/v2"

HEADERS = {
    "APCA-API-KEY-ID":     API_KEY,
    "APCA-API-SECRET-KEY": SECRET_KEY,
    "Content-Type":        "application/json",
}

# Wheel strategy suitability: price range where 1 contract is manageable
MIN_PRICE = 20.0
MAX_PRICE = 500.0

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("capitol_pick")


# ── Top politicians to follow ──────────────────────────────────────────────────
POLITICIANS = [
    ("G000583", "Josh Gottheimer"),
    ("P000197", "Nancy Pelosi"),
    ("C001075", "Bill Cassidy"),
    ("B001257", "Gus Bilirakis"),
    ("M001150", "Kevin McCarthy"),
]


def fetch_trades_for_politician(politician_id: str, name: str) -> list[dict]:
    try:
        import scraper
        trades = scraper.fetch_trades(politician_id, lookback_days=30)
        log.info("  %s: %d trades", name, len(trades))
        return trades
    except Exception as e:
        log.warning("  Failed to fetch %s: %s", name, e)
        return []


def get_latest_price(symbol: str) -> float | None:
    try:
        r = requests.get(f"{DATA_URL}/stocks/{symbol}/trades/latest", headers=HEADERS)
        r.raise_for_status()
        return float(r.json()["trade"]["p"])
    except Exception:
        return None


def is_optionable(symbol: str) -> bool:
    try:
        r = requests.get(
            f"{BASE_URL}/options/contracts",
            headers=HEADERS,
            params={"underlying_symbols": symbol, "type": "put", "limit": 1},
        )
        contracts = r.json().get("option_contracts", [])
        return len(contracts) > 0
    except Exception:
        return False


def pick_best_stock(buys: Counter) -> str | None:
    """
    From the most-bought tickers, pick the best one for the wheel:
    - Must be optionable
    - Price between $20–$500
    - Already running a wheel? Skip it.
    """
    from wheel_strategy import load_state
    active = set(load_state().get("positions", {}).keys())

    log.info("Evaluating top picks...")
    for symbol, count in buys.most_common(20):
        if symbol in active:
            log.info("  %s: already in wheel — skipping", symbol)
            continue

        price = get_latest_price(symbol)
        if price is None:
            log.info("  %s: can't get price — skipping", symbol)
            continue
        if not (MIN_PRICE <= price <= MAX_PRICE):
            log.info("  %s: price $%.2f out of range — skipping", symbol, price)
            continue
        if not is_optionable(symbol):
            log.info("  %s: not optionable — skipping", symbol)
            continue

        log.info("  ✓ %s: %d buys | price=$%.2f | optionable ← PICKED", symbol, count, price)
        return symbol

    return None


def run():
    log.info("=" * 60)
    log.info("CAPITOL TRADES STOCK PICKER — %s", date.today())
    log.info("=" * 60)

    all_buys: Counter = Counter()

    for pid, name in POLITICIANS:
        trades = fetch_trades_for_politician(pid, name)
        for t in trades:
            if t.get("tx_type") == "buy":
                all_buys[t["ticker"]] += 1

    if not all_buys:
        log.warning("No buys found from Capitol Trades — API may be down.")
        log.info("Falling back to NVDA (default wheel candidate).")
        symbol = "NVDA"
    else:
        log.info("\nTop bought tickers:")
        for sym, cnt in all_buys.most_common(10):
            log.info("  %s: %d politicians", sym, cnt)

        symbol = pick_best_stock(all_buys)

    if not symbol:
        log.warning("No suitable stock found. Exiting.")
        return

    log.info("\nStarting wheel strategy on: %s", symbol)
    # Import and run wheel start
    sys.path.insert(0, os.path.dirname(__file__))
    from wheel_strategy import cmd_start
    cmd_start(symbol)
    log.info("Done. Check wheel_state.json for current state.")


if __name__ == "__main__":
    run()
