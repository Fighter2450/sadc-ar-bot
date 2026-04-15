"""
Alpaca paper trading execution module.
Translates Capitol Trades signals into Alpaca orders.
"""

import logging
import os
from decimal import Decimal
from datetime import datetime
import pytz

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.trading.requests import MarketOrderRequest, GetAssetsRequest
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestQuoteRequest

logger = logging.getLogger(__name__)

# How to size positions based on reported trade value from Capitol Trades.
# Format: (min_value, max_value) -> fraction of portfolio
VALUE_TIER_PCT = [
    (0,        15_000,    0.02),   # $1K–$15K  → 2%
    (15_000,   50_000,    0.03),   # $15K–$50K → 3%
    (50_000,   100_000,   0.05),   # $50K–$100K → 5%
    (100_000,  250_000,   0.08),   # $100K–$250K → 8%
    (250_000,  500_000,   0.10),   # $250K–$500K → 10%
    (500_000,  1_000_000, 0.12),   # $500K–$1M → 12%
    (1_000_000, 999_999_999, 0.15),# $1M+ → 15%
]


def _get_position_pct(value: int) -> float:
    for min_v, max_v, pct in VALUE_TIER_PCT:
        if min_v <= value < max_v:
            return pct
    return 0.05  # default 5%


class AlpacaTrader:
    def __init__(self):
        api_key = os.environ["ALPACA_API_KEY"]
        secret_key = os.environ["ALPACA_SECRET_KEY"]
        paper = os.environ.get("ALPACA_BASE_URL", "").startswith("https://paper-api")

        self.trading = TradingClient(api_key, secret_key, paper=paper)
        self.data = StockHistoricalDataClient(api_key, secret_key)

    def _is_regular_hours(self) -> bool:
        """Returns True if current time is within regular market hours (9:30-16:00 ET)."""
        et = pytz.timezone("America/New_York")
        now = datetime.now(et)
        return now.weekday() < 5 and (
            (now.hour == 9 and now.minute >= 30) or
            (10 <= now.hour < 16)
        )

    def get_portfolio_value(self) -> float:
        account = self.trading.get_account()
        return float(account.portfolio_value)

    def get_cash(self) -> float:
        account = self.trading.get_account()
        return float(account.cash)

    def get_position_qty(self, ticker: str) -> float:
        """Returns current shares held for ticker, 0 if none."""
        try:
            pos = self.trading.get_open_position(ticker)
            return float(pos.qty)
        except Exception:
            return 0.0

    def get_latest_price(self, ticker: str) -> float | None:
        try:
            req = StockLatestQuoteRequest(symbol_or_symbols=ticker)
            quotes = self.data.get_stock_latest_quote(req)
            quote = quotes.get(ticker)
            if quote:
                return float(quote.ask_price) or float(quote.bid_price)
        except Exception as exc:
            logger.warning("Could not get price for %s: %s", ticker, exc)
        return None

    def is_tradeable(self, ticker: str) -> bool:
        try:
            asset = self.trading.get_asset(ticker)
            return asset.tradable and asset.fractionable or asset.tradable
        except Exception:
            return False

    def execute_buy(self, ticker: str, value: int, dry_run: bool = False) -> dict | None:
        """
        Buy `ticker` using a dollar amount proportional to portfolio value.

        Args:
            ticker: Stock symbol
            value: Reported trade value from Capitol Trades
            dry_run: If True, log intent but don't submit order

        Returns:
            Order details dict or None on failure
        """
        if not self.is_tradeable(ticker):
            logger.warning("SKIP BUY %s — not tradeable on Alpaca", ticker)
            return None

        portfolio = self.get_portfolio_value()
        cash = self.get_cash()
        pct = _get_position_pct(value)
        dollar_amount = round(portfolio * pct, 2)

        # Don't exceed available cash
        dollar_amount = min(dollar_amount, cash * 0.95)

        if dollar_amount < 1.0:
            logger.warning("SKIP BUY %s — insufficient cash ($%.2f)", ticker, cash)
            return None

        price = self.get_latest_price(ticker)
        if price and price > 0:
            qty = int(dollar_amount / price)
        else:
            qty = None

        if qty is not None and qty < 1:
            logger.warning(
                "SKIP BUY %s — qty=0 (price=$%.2f, budget=$%.2f)", ticker, price, dollar_amount
            )
            return None

        logger.info(
            "%s BUY %s | budget=$%.2f (%.0f%% of $%.0f portfolio) | qty=%s",
            "DRY-RUN" if dry_run else "EXECUTE",
            ticker,
            dollar_amount,
            pct * 100,
            portfolio,
            qty if qty else "notional",
        )

        if dry_run:
            return {"ticker": ticker, "side": "buy", "qty": qty, "notional": dollar_amount}

        try:
            # Use extended_hours for pre/post market; DAY orders need limit price
            # outside regular hours so we use OPG/CLS or stick to market hours
            extended = not self._is_regular_hours()
            tif = TimeInForce.DAY
            if qty and qty >= 1:
                req = MarketOrderRequest(
                    symbol=ticker,
                    qty=qty,
                    side=OrderSide.BUY,
                    time_in_force=tif,
                    extended_hours=extended,
                )
            else:
                # Fractional / notional order
                req = MarketOrderRequest(
                    symbol=ticker,
                    notional=dollar_amount,
                    side=OrderSide.BUY,
                    time_in_force=tif,
                    extended_hours=extended,
                )
            order = self.trading.submit_order(req)
            logger.info("ORDER PLACED: %s %s id=%s", order.side, order.symbol, order.id)
            return {
                "ticker": ticker,
                "side": "buy",
                "qty": float(order.qty or 0),
                "notional": dollar_amount,
                "order_id": str(order.id),
                "status": str(order.status),
            }
        except Exception as exc:
            logger.error("Failed to place BUY order for %s: %s", ticker, exc)
            return None

    def execute_sell(self, ticker: str, dry_run: bool = False) -> dict | None:
        """
        Sell all shares of `ticker` currently held.

        Returns:
            Order details dict or None if no position / failure
        """
        qty = self.get_position_qty(ticker)
        if qty <= 0:
            logger.info("SKIP SELL %s — no position held", ticker)
            return None

        logger.info(
            "%s SELL %s | qty=%.4f",
            "DRY-RUN" if dry_run else "EXECUTE",
            ticker,
            qty,
        )

        if dry_run:
            return {"ticker": ticker, "side": "sell", "qty": qty}

        try:
            order = self.trading.close_position(ticker)
            logger.info("ORDER PLACED: SELL %s id=%s", ticker, order.id)
            return {
                "ticker": ticker,
                "side": "sell",
                "qty": qty,
                "order_id": str(order.id),
                "status": str(order.status),
            }
        except Exception as exc:
            logger.error("Failed to place SELL order for %s: %s", ticker, exc)
            return None

    def execute_trade(self, trade: dict, dry_run: bool = False) -> dict | None:
        """
        Execute a trade from a normalised Capitol Trades dict.
        """
        ticker = trade["ticker"]
        tx_type = trade["tx_type"]

        if tx_type == "buy":
            return self.execute_buy(ticker, trade.get("value", 0), dry_run=dry_run)
        elif tx_type == "sell":
            return self.execute_sell(ticker, dry_run=dry_run)
        else:
            logger.warning("Unknown tx_type '%s' for %s", tx_type, ticker)
            return None
