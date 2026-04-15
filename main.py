"""
Copy Trading Bot — main entry point.

Fetches the latest trades filed by the target politician on Capitol Trades,
then mirrors any new trades via the Alpaca paper trading API.

Run once:
    python main.py

Run continuously (checks every morning at 9:30 AM):
    python main.py --loop
"""

import argparse
import logging
import os
import sys
from datetime import datetime, timezone

import schedule
import time

from dotenv import load_dotenv

import scraper
import state
from trader import AlpacaTrader

# Load .env from the same directory as this script
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(
            os.path.join(os.path.dirname(__file__), "bot.log"), encoding="utf-8"
        ),
    ],
)
logger = logging.getLogger("copy_bot")


def run_once(dry_run: bool = False) -> None:
    politician_id = os.environ.get("POLITICIAN_ID", "G000583")
    politician_name = os.environ.get("POLITICIAN_NAME", "Josh Gottheimer")

    logger.info("=" * 60)
    logger.info("Copy Trading Bot — %s", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    logger.info("Following: %s (%s)", politician_name, politician_id)
    logger.info("Mode: %s", "DRY RUN" if dry_run else "LIVE (paper trading)")
    logger.info("=" * 60)

    # 1. Fetch latest trades from Capitol Trades
    trades = scraper.fetch_trades(politician_id, lookback_days=90)
    if not trades:
        logger.warning("No trades fetched — Capitol Trades may be blocking or no new activity.")
        return

    logger.info("Found %d total copyable trades in the last 90 days", len(trades))

    # 2. Filter to only new (unexecuted) trades
    new_trades = [t for t in trades if not state.is_executed(t["tx_id"])]
    logger.info("%d new trades to execute", len(new_trades))

    if not new_trades:
        logger.info("Nothing to do — all trades already mirrored.")
        return

    # 3. Connect to Alpaca
    try:
        trader = AlpacaTrader()
        portfolio = trader.get_portfolio_value()
        cash = trader.get_cash()
        logger.info("Alpaca account | portfolio=$%.2f | cash=$%.2f", portfolio, cash)
    except Exception as exc:
        logger.error("Failed to connect to Alpaca: %s", exc)
        return

    # 4. Execute each new trade
    executed_count = 0
    for trade in new_trades:
        logger.info(
            "Processing: %s %s | %s | reported ~%s | filed %s",
            trade["tx_type"].upper(),
            trade["ticker"],
            trade["issuer_name"],
            trade["value_label"],
            trade.get("pub_date", "?")[:10],
        )

        order = trader.execute_trade(trade, dry_run=dry_run)
        state.mark_executed(trade["tx_id"], trade, order)

        if order:
            executed_count += 1
            logger.info(
                "  -> %s | order_id=%s | status=%s",
                "PLACED" if not dry_run else "SIMULATED",
                order.get("order_id", "N/A"),
                order.get("status", "dry_run"),
            )
        else:
            logger.info("  -> SKIPPED (not tradeable or insufficient funds)")

    logger.info(
        "Run complete — %d/%d trades executed.", executed_count, len(new_trades)
    )


def run_loop(dry_run: bool = False) -> None:
    """
    Schedule the bot to run every weekday at 09:30 ET (market open + buffer)
    and also immediately on start.
    """
    logger.info("Starting continuous mode. Will check for new trades daily at 09:30.")

    # Run immediately on start
    run_once(dry_run=dry_run)

    # Then schedule for every day at 09:30 (local time)
    schedule.every().monday.at("09:30").do(run_once, dry_run=dry_run)
    schedule.every().tuesday.at("09:30").do(run_once, dry_run=dry_run)
    schedule.every().wednesday.at("09:30").do(run_once, dry_run=dry_run)
    schedule.every().thursday.at("09:30").do(run_once, dry_run=dry_run)
    schedule.every().friday.at("09:30").do(run_once, dry_run=dry_run)

    while True:
        schedule.run_pending()
        time.sleep(60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Capitol Trades Copy Bot")
    parser.add_argument(
        "--loop",
        action="store_true",
        help="Run continuously on a daily schedule (instead of once).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate trades without placing real orders.",
    )
    args = parser.parse_args()

    if args.loop:
        run_loop(dry_run=args.dry_run)
    else:
        run_once(dry_run=args.dry_run)
