"""
Trading bot connector — queries Alpaca directly for portfolio/trade data.
"""
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

# Path to the trading bot's state file (same repo)
_STATE_FILE = Path(__file__).parent.parent.parent / "trades_state.json"
_WHEEL_STATE = Path(__file__).parent.parent.parent / "wheel_state.json"


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


async def get_portfolio() -> dict:
    """Get current Alpaca portfolio: equity, cash, positions, P&L."""
    try:
        from alpaca.trading.client import TradingClient
        client = TradingClient(
            os.environ["ALPACA_API_KEY"],
            os.environ["ALPACA_SECRET_KEY"],
            paper=True,
        )
        account = client.get_account()
        positions = client.get_all_positions()
        pos_list = [
            {
                "symbol": p.symbol,
                "qty": float(p.qty),
                "market_value": float(p.market_value),
                "unrealized_pl": float(p.unrealized_pl),
                "unrealized_plpc": round(float(p.unrealized_plpc) * 100, 2),
                "current_price": float(p.current_price),
            }
            for p in positions
        ]
        return {
            "equity": float(account.equity),
            "cash": float(account.cash),
            "buying_power": float(account.buying_power),
            "portfolio_value": float(account.portfolio_value),
            "unrealized_pl": sum(p["unrealized_pl"] for p in pos_list),
            "positions": pos_list,
            "status": "live",
        }
    except KeyError:
        return {"status": "error", "message": "Alpaca API keys not configured"}
    except Exception as e:
        logger.warning("Alpaca query failed: %s", e)
        return {"status": "error", "message": str(e)}


async def get_trade_history(limit: int = 20) -> dict:
    """Get recently executed trades from the state file."""
    state = _load_json(_STATE_FILE)
    orders = state.get("orders", [])[-limit:]
    return {
        "total_executed": len(state.get("executed_tx_ids", [])),
        "recent_orders": list(reversed(orders)),
    }


async def get_wheel_status() -> dict:
    """Get the wheel strategy state."""
    return _load_json(_WHEEL_STATE)
