"""
Persistent state manager — tracks which Capitol Trades tx_ids have already
been executed so we never duplicate an order across runs.
"""

import json
import logging
import os
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

STATE_FILE = os.path.join(os.path.dirname(__file__), "trades_state.json")


def _load() -> dict:
    if not os.path.exists(STATE_FILE):
        return {"executed_tx_ids": [], "orders": []}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("Could not load state file, starting fresh: %s", exc)
        return {"executed_tx_ids": [], "orders": []}


def _save(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def is_executed(tx_id: int) -> bool:
    state = _load()
    return tx_id in state.get("executed_tx_ids", [])


def mark_executed(tx_id: int, trade: dict, order: dict | None) -> None:
    state = _load()
    executed = state.setdefault("executed_tx_ids", [])
    if tx_id not in executed:
        executed.append(tx_id)
    state.setdefault("orders", []).append({
        "tx_id": tx_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "trade": trade,
        "order": order,
    })
    _save(state)
    logger.debug("Marked tx_id=%s as executed", tx_id)


def get_all_orders() -> list[dict]:
    return _load().get("orders", [])
