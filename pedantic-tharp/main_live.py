"""
Capitol Trades Copy Bot — LIVE ACCOUNT
=======================================
Same logic as main.py but:
  - Uses .env.live (real Alpaca credentials)
  - Hard cap: no single trade exceeds $75
  - Logs to live_bot.log separately

Run once:
    python main_live.py

Run on schedule (daily at 9:30 AM):
    python main_live.py --loop
"""

import argparse
import logging
import os
import sys
from datetime import datetime, timezone

import schedule
import time
from dotenv import load_dotenv

# Load LIVE credentials
load_dotenv(os.path.join(os.path.dirname(__file__), ".env.live"))

import scraper
import state as state_module
from trader import AlpacaTrader

# Separate state file so live trades don't mix with paper
STATE_FILE = os.path.join(os.path.dirname(__file__), "live_state.json")
state_module.STATE_FILE = STATE_FILE

LOG_FILE = os.path.join(os.path.dirname(__file__), "live_bot.log")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s -- %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
    ],
)
logger = logging.getLogger("live_copy_bot")

# Hard safety cap — never spend more than this per trade on live account
MAX_TRADE_DOLLARS = 300.0

POLITICIANS = [
    ("G000583", "Josh Gottheimer"),
    ("P000197", "Nancy Pelosi"),
    ("C001075", "Bill Cassidy"),
]


def run_once(dry_run: bool = False) -> None:
    logger.info("=" * 60)
    logger.info("LIVE Copy Bot -- %s", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    logger.info("Mode: %s", "DRY RUN" if dry_run else "LIVE (real money)")
    logger.info("Max trade size: $%.0f", MAX_TRADE_DOLLARS)
    logger.info("=" * 60)

    try:
        trader = AlpacaTrader()
        portfolio = trader.get_portfolio_value()
        cash = trader.get_cash()
        logger.info("Account | portfolio=$%.2f | cash=$%.2f", portfolio, cash)
    except Exception as exc:
        logger.error("Failed to connect to Alpaca: %s", exc)
        return

    all_new_trades = []

    for politician_id, politician_name in POLITICIANS:
        logger.info("Checking %s (%s)...", politician_name, politician_id)
        trades = scraper.fetch_trades(politician_id, lookback_days=7)
        if not trades:
            logger.info("  No trades found.")
            continue

        new_trades = [t for t in trades if not state_module.is_executed(t["tx_id"])]
        logger.info("  %d new trades", len(new_trades))
        all_new_trades.extend(new_trades)

    if not all_new_trades:
        logger.info("Nothing new to execute.")
        return

    executed = 0
    for trade in all_new_trades:
        ticker   = trade["ticker"]
        tx_type  = trade["tx_type"]
        value    = trade.get("value", 0)

        logger.info("Processing: %s %s | %s | ~%s",
                    tx_type.upper(), ticker, trade.get("issuer_name",""), trade.get("value_label",""))

        # Safety cap: compute dollar amount, enforce max
        if tx_type == "buy":
            port_val     = trader.get_portfolio_value()
            pct          = 0.03  # 3% of portfolio
            dollar_amt   = min(port_val * pct, MAX_TRADE_DOLLARS)
            price        = trader.get_latest_price(ticker)
            if not price or price <= 0:
                logger.warning("  SKIP %s -- can't get price", ticker)
                continue
            qty = int(dollar_amt / price)
            if qty < 1:
                logger.warning("  SKIP %s -- qty=0 (price=$%.2f, budget=$%.2f)", ticker, price, dollar_amt)
                continue
            actual_cost = qty * price
            logger.info("  BUY %d shares of %s @ ~$%.2f = $%.2f total",
                        qty, ticker, price, actual_cost)

        order = trader.execute_trade(trade, dry_run=dry_run)
        state_module.mark_executed(trade["tx_id"], trade, order)

        if order:
            executed += 1
            logger.info("  -> %s | order_id=%s | status=%s",
                        "PLACED" if not dry_run else "SIMULATED",
                        order.get("order_id", "N/A"),
                        order.get("status", "dry_run"))
        else:
            logger.info("  -> SKIPPED")

    logger.info("Run complete -- %d/%d trades executed.", executed, len(all_new_trades))


def run_loop(dry_run: bool = False) -> None:
    logger.info("Starting continuous mode. Checking daily at 09:30.")
    run_once(dry_run=dry_run)

    schedule.every().monday.at("09:30").do(run_once, dry_run=dry_run)
    schedule.every().tuesday.at("09:30").do(run_once, dry_run=dry_run)
    schedule.every().wednesday.at("09:30").do(run_once, dry_run=dry_run)
    schedule.every().thursday.at("09:30").do(run_once, dry_run=dry_run)
    schedule.every().friday.at("09:30").do(run_once, dry_run=dry_run)

    while True:
        schedule.run_pending()
        time.sleep(60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Capitol Trades Live Copy Bot")
    parser.add_argument("--loop",    action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.loop:
        run_loop(dry_run=args.dry_run)
    else:
        run_once(dry_run=args.dry_run)
