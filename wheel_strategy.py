"""
Wheel Strategy — Cash-Secured Puts + Covered Calls
====================================================
Stage 1 (SELL PUTS):
  - Sell a cash-secured put ~10% OTM, 2-4 weeks out
  - Collect premium. If expires worthless, sell another.
  - If assigned (we buy shares), move to Stage 2.

Stage 2 (SELL CALLS):
  - Sell a covered call ~10% above cost basis, 2-4 weeks out
  - Collect premium. If expires worthless, sell another.
  - If called away (shares sold), go back to Stage 1.

Rules:
  - Never sell a put without enough cash to cover assignment
  - Never sell a call below cost basis (including all premiums collected)
  - Close any position early at 50% profit
  - Check every 15 min during market hours
  - Daily summary at market close

Usage:
  python wheel_strategy.py check          # 15-min check (run via scheduler)
  python wheel_strategy.py summary        # EOD summary
  python wheel_strategy.py start SYMBOL   # Start a new wheel on a symbol
"""

import json
import os
import sys
import logging
from datetime import datetime, date, timedelta, timezone
import requests

# ── Credentials ───────────────────────────────────────────────────────────────
API_KEY    = os.environ.get("ALPACA_API_KEY",    "PKOJBFBMA27BICHZOKR2TGV4M5")
SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY", "FhHVTgGeqdJTszTtP8Ph1mwTmLLf849FwZoZ9vyFjtwH")
BASE_URL   = os.environ.get("ALPACA_BASE_URL", "https://paper-api.alpaca.markets") + "/v2"
DATA_URL   = "https://data.alpaca.markets/v2"

HEADERS = {
    "APCA-API-KEY-ID":     API_KEY,
    "APCA-API-SECRET-KEY": SECRET_KEY,
    "Content-Type":        "application/json",
}

STATE_FILE = os.path.join(os.path.dirname(__file__), "wheel_state.json")
LOG_FILE   = os.path.join(os.path.dirname(__file__), "wheel.log")

# ── Strategy parameters ────────────────────────────────────────────────────────
OTM_PUT_PCT       = 0.10   # sell put 10% below current price
OTM_CALL_PCT      = 0.10   # sell call 10% above cost basis
MIN_DTE           = 14     # minimum days to expiration
MAX_DTE           = 28     # maximum days to expiration
EARLY_CLOSE_PCT   = 0.50   # close at 50% profit

# ── Logging ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
    ],
)
log = logging.getLogger("wheel")

# ── State helpers ──────────────────────────────────────────────────────────────
def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            return json.load(f)
    return {"positions": {}}

def save_state(state: dict):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

def get_position_state(state: dict, symbol: str) -> dict:
    return state["positions"].setdefault(symbol, {
        "stage": "idle",
        "current_contract": None,
        "current_order_id": None,
        "sell_premium": 0.0,       # premium received when we sold the contract
        "premium_collected": 0.0,  # total premium collected all-time
        "cost_basis": None,        # avg price paid for shares (if in call stage)
        "cycles": 0,
        "history": [],
    })

# ── Alpaca helpers ─────────────────────────────────────────────────────────────
def api_get(path: str, params: dict = None):
    r = requests.get(f"{BASE_URL}{path}", headers=HEADERS, params=params)
    r.raise_for_status()
    return r.json()

def api_post(path: str, body: dict):
    r = requests.post(f"{BASE_URL}{path}", headers=HEADERS, json=body)
    r.raise_for_status()
    return r.json()

def api_delete(path: str):
    r = requests.delete(f"{BASE_URL}{path}", headers=HEADERS)
    return r.status_code

def get_account():
    return api_get("/account")

def get_latest_price(symbol: str) -> float:
    r = requests.get(f"{DATA_URL}/stocks/{symbol}/trades/latest", headers=HEADERS)
    r.raise_for_status()
    return float(r.json()["trade"]["p"])

def get_stock_position(symbol: str) -> dict | None:
    try:
        return api_get(f"/positions/{symbol}")
    except Exception:
        return None

def get_option_quote(contract_symbol: str) -> float | None:
    """Get latest mid-price for an options contract."""
    try:
        r = requests.get(
            f"{DATA_URL}/options/snapshots/{contract_symbol}",
            headers=HEADERS,
        )
        if r.status_code == 200:
            snap = r.json().get("snapshot", {})
            greeks = snap.get("latestQuote", {})
            bid = greeks.get("bp", 0)
            ask = greeks.get("ap", 0)
            if bid and ask:
                return round((bid + ask) / 2, 4)
    except Exception:
        pass
    return None

def get_order(order_id: str) -> dict:
    return api_get(f"/orders/{order_id}")

def find_put_contract(symbol: str, stock_price: float) -> dict | None:
    """Find the best put contract: ~10% OTM, 2-4 weeks out."""
    target_strike = round(stock_price * (1 - OTM_PUT_PCT), 0)
    today = date.today()
    exp_min = (today + timedelta(days=MIN_DTE)).isoformat()
    exp_max = (today + timedelta(days=MAX_DTE)).isoformat()
    strike_min = target_strike - 5
    strike_max = target_strike + 5

    try:
        r = requests.get(
            f"{BASE_URL}/options/contracts",
            headers=HEADERS,
            params={
                "underlying_symbols": symbol,
                "type": "put",
                "expiration_date_gte": exp_min,
                "expiration_date_lte": exp_max,
                "strike_price_gte": str(strike_min),
                "strike_price_lte": str(strike_max),
                "limit": 20,
            },
        )
        contracts = r.json().get("option_contracts", [])
        if not contracts:
            return None
        # Pick closest strike to target, prefer ~3 weeks out
        contracts.sort(key=lambda c: (
            abs(float(c["strike_price"]) - target_strike),
            abs((date.fromisoformat(c["expiration_date"]) - today).days - 21),
        ))
        return contracts[0]
    except Exception as e:
        log.error("Error finding put contract: %s", e)
        return None

def find_call_contract(symbol: str, cost_basis: float) -> dict | None:
    """Find the best call contract: ~10% above cost basis, 2-4 weeks out."""
    target_strike = round(cost_basis * (1 + OTM_CALL_PCT), 0)
    today = date.today()
    exp_min = (today + timedelta(days=MIN_DTE)).isoformat()
    exp_max = (today + timedelta(days=MAX_DTE)).isoformat()
    strike_min = target_strike - 5
    strike_max = target_strike + 5

    try:
        r = requests.get(
            f"{BASE_URL}/options/contracts",
            headers=HEADERS,
            params={
                "underlying_symbols": symbol,
                "type": "call",
                "expiration_date_gte": exp_min,
                "expiration_date_lte": exp_max,
                "strike_price_gte": str(strike_min),
                "strike_price_lte": str(strike_max),
                "limit": 20,
            },
        )
        contracts = r.json().get("option_contracts", [])
        if not contracts:
            return None
        contracts.sort(key=lambda c: (
            abs(float(c["strike_price"]) - target_strike),
            abs((date.fromisoformat(c["expiration_date"]) - today).days - 21),
        ))
        return contracts[0]
    except Exception as e:
        log.error("Error finding call contract: %s", e)
        return None

def sell_contract(contract_symbol: str, qty: int = 1) -> dict:
    """Sell to open an options contract."""
    order = api_post("/orders", {
        "symbol":        contract_symbol,
        "qty":           str(qty),
        "side":          "sell",
        "type":          "market",
        "time_in_force": "day",
    })
    log.info("SELL TO OPEN: %s | order_id=%s | status=%s", contract_symbol, order.get("id"), order.get("status"))
    return order

def buy_to_close(contract_symbol: str, qty: int = 1) -> dict:
    """Buy to close (early profit take)."""
    order = api_post("/orders", {
        "symbol":        contract_symbol,
        "qty":           str(qty),
        "side":          "buy",
        "type":          "market",
        "time_in_force": "day",
    })
    log.info("BUY TO CLOSE: %s | order_id=%s | status=%s", contract_symbol, order.get("id"), order.get("status"))
    return order

# ── Market hours check ─────────────────────────────────────────────────────────
def is_market_hours() -> bool:
    """Rough check: Mon-Fri 9:30-16:00 ET."""
    try:
        clock = api_get("/clock")
        return clock.get("is_open", False)
    except Exception:
        return False

# ── Core strategy logic ────────────────────────────────────────────────────────
def check_symbol(symbol: str, pos_state: dict) -> dict:
    """Run one check cycle for a symbol. Returns updated pos_state."""
    stage = pos_state.get("stage", "idle")
    log.info("-- %s | stage=%s --", symbol, stage)

    # ── IDLE: start a new put cycle ────────────────────────────────────────────
    if stage == "idle":
        return start_put_stage(symbol, pos_state)

    # ── PUT STAGE: monitor the sold put ───────────────────────────────────────
    if stage == "put":
        return check_put_stage(symbol, pos_state)

    # ── CALL STAGE: monitor the sold call ─────────────────────────────────────
    if stage == "call":
        return check_call_stage(symbol, pos_state)

    return pos_state


def has_earnings_soon(symbol: str, window_days: int = 28) -> bool:
    """Returns True if earnings fall within the next contract window."""
    try:
        import yfinance as yf
        from datetime import datetime
        cal = yf.Ticker(symbol).calendar
        if cal is None or cal.empty:
            return False
        if "Earnings Date" in cal.index:
            today = datetime.today()
            cutoff = today + timedelta(days=window_days)
            for val in cal.loc["Earnings Date"]:
                if isinstance(val, datetime) and today <= val <= cutoff:
                    return True
        return False
    except Exception:
        return False


def start_put_stage(symbol: str, pos_state: dict) -> dict:
    """Find and sell a cash-secured put."""
    # Earnings check — never sell into an earnings event
    if has_earnings_soon(symbol):
        log.warning("%s: Earnings within 28 days — skipping put sale to avoid binary risk.", symbol)
        return pos_state

    acct = get_account()
    cash = float(acct["cash"])
    stock_price = get_latest_price(symbol)

    # Cash check: need strike × 100 available
    contract = find_put_contract(symbol, stock_price)
    if not contract:
        log.warning("%s: No suitable put contract found.", symbol)
        return pos_state

    strike = float(contract["strike_price"])
    required_cash = strike * 100

    if cash < required_cash:
        log.warning("%s: Insufficient cash ($%.2f) to sell put at $%.0f (need $%.2f)",
                    symbol, cash, strike, required_cash)
        return pos_state

    contract_symbol = contract["symbol"]
    log.info("%s: Selling put %s | strike=$%.2f | exp=%s | stock=$%.2f",
             symbol, contract_symbol, strike, contract["expiration_date"], stock_price)

    order = sell_contract(contract_symbol)
    fill_price = float(order.get("filled_avg_price") or 0)
    premium = round(fill_price * 100, 2)

    pos_state.update({
        "stage":            "put",
        "current_contract": contract_symbol,
        "current_order_id": order["id"],
        "sell_premium":     fill_price,
        "contract_exp":     contract["expiration_date"],
        "contract_strike":  strike,
    })
    if premium > 0:
        pos_state["premium_collected"] = round(pos_state.get("premium_collected", 0) + premium, 2)
        log.info("%s: Premium collected: $%.2f (total: $%.2f)", symbol, premium, pos_state["premium_collected"])

    return pos_state


def check_put_stage(symbol: str, pos_state: dict) -> dict:
    contract_symbol = pos_state["current_contract"]
    sell_premium    = pos_state.get("sell_premium", 0)
    exp_date        = pos_state.get("contract_exp", "")

    # Check if we got assigned (we now own shares)
    stock_pos = get_stock_position(symbol)
    if stock_pos:
        qty  = float(stock_pos["qty"])
        cost = float(stock_pos["avg_entry_price"])
        log.info("%s: ASSIGNED! Now own %.0f shares at avg $%.2f", symbol, qty, cost)
        pos_state["stage"]      = "call"
        pos_state["cost_basis"] = cost
        pos_state["cycles"]     = pos_state.get("cycles", 0) + 1
        pos_state["history"].append({"event": "assigned", "contract": contract_symbol, "date": str(date.today())})
        return pos_state

    # Check if contract expired worthless
    if exp_date and date.today() > date.fromisoformat(exp_date):
        log.info("%s: Put expired worthless! Full premium kept. Starting new cycle.", symbol)
        pos_state["stage"]            = "idle"
        pos_state["current_contract"] = None
        pos_state["cycles"]           = pos_state.get("cycles", 0) + 1
        pos_state["history"].append({"event": "expired_worthless", "contract": contract_symbol, "date": str(date.today())})
        return check_symbol(symbol, pos_state)  # immediately start new cycle

    # Check early close at 50% profit
    if sell_premium > 0:
        current_price = get_option_quote(contract_symbol)
        if current_price is not None and current_price <= sell_premium * (1 - EARLY_CLOSE_PCT):
            profit = round((sell_premium - current_price) * 100, 2)
            log.info("%s: 50%% profit target hit! Closing put (sold $%.2f, now $%.2f, profit $%.2f)",
                     symbol, sell_premium, current_price, profit)
            buy_to_close(contract_symbol)
            pos_state["stage"]            = "idle"
            pos_state["current_contract"] = None
            pos_state["history"].append({"event": "closed_50pct", "contract": contract_symbol,
                                          "profit": profit, "date": str(date.today())})
            return check_symbol(symbol, pos_state)  # start new cycle
        elif current_price:
            pct_profit = (sell_premium - current_price) / sell_premium * 100
            log.info("%s: Put %s | sold=$%.2f | now=$%.2f | profit=%.1f%% | exp=%s",
                     symbol, contract_symbol, sell_premium, current_price, pct_profit, exp_date)

    return pos_state


def check_call_stage(symbol: str, pos_state: dict) -> dict:
    cost_basis      = pos_state.get("cost_basis", 0)
    contract_symbol = pos_state.get("current_contract")
    sell_premium    = pos_state.get("sell_premium", 0)
    exp_date        = pos_state.get("contract_exp", "")

    # Check if we still own shares
    stock_pos = get_stock_position(symbol)

    # No call sold yet — sell one now (after earnings check)
    if not contract_symbol:
        if not stock_pos:
            log.warning("%s: In call stage but no stock position found. Resetting.", symbol)
            pos_state["stage"] = "idle"
            return pos_state

        if has_earnings_soon(symbol):
            log.warning("%s: Earnings within 28 days — holding shares, skipping call sale.", symbol)
            return pos_state

        contract = find_call_contract(symbol, cost_basis)
        if not contract:
            log.warning("%s: No suitable call contract found.", symbol)
            return pos_state

        call_strike = float(contract["strike_price"])

        # Never sell below cost basis
        if call_strike < cost_basis:
            log.warning("%s: Call strike $%.2f is below cost basis $%.2f — skipping.",
                        symbol, call_strike, cost_basis)
            return pos_state

        contract_symbol = contract["symbol"]
        log.info("%s: Selling call %s | strike=$%.2f | exp=%s | cost_basis=$%.2f",
                 symbol, contract_symbol, call_strike, contract["expiration_date"], cost_basis)

        order = sell_contract(contract_symbol)
        fill_price = float(order.get("filled_avg_price") or 0)
        premium = round(fill_price * 100, 2)

        pos_state.update({
            "current_contract": contract_symbol,
            "current_order_id": order["id"],
            "sell_premium":     fill_price,
            "contract_exp":     contract["expiration_date"],
            "contract_strike":  call_strike,
        })
        if premium > 0:
            pos_state["premium_collected"] = round(pos_state.get("premium_collected", 0) + premium, 2)
            log.info("%s: Premium collected: $%.2f (total: $%.2f)", symbol, premium, pos_state["premium_collected"])
        return pos_state

    # Call sold — check if shares were called away
    if not stock_pos:
        log.info("%s: Shares called away! Cycle complete. Starting new put cycle.", symbol)
        pos_state["stage"]            = "idle"
        pos_state["current_contract"] = None
        pos_state["cost_basis"]       = None
        pos_state["cycles"]           = pos_state.get("cycles", 0) + 1
        pos_state["history"].append({"event": "called_away", "contract": contract_symbol, "date": str(date.today())})
        return check_symbol(symbol, pos_state)

    # Check if call expired worthless
    if exp_date and date.today() > date.fromisoformat(exp_date):
        log.info("%s: Call expired worthless! Premium kept. Selling new call.", symbol)
        pos_state["current_contract"] = None
        pos_state["history"].append({"event": "expired_worthless", "contract": contract_symbol, "date": str(date.today())})
        return check_call_stage(symbol, pos_state)

    # Check 50% profit early close
    if sell_premium > 0:
        current_price = get_option_quote(contract_symbol)
        if current_price is not None and current_price <= sell_premium * (1 - EARLY_CLOSE_PCT):
            profit = round((sell_premium - current_price) * 100, 2)
            log.info("%s: 50%% profit on call! Closing (sold $%.2f, now $%.2f, profit $%.2f)",
                     symbol, sell_premium, current_price, profit)
            buy_to_close(contract_symbol)
            pos_state["current_contract"] = None
            pos_state["history"].append({"event": "closed_50pct", "contract": contract_symbol,
                                          "profit": profit, "date": str(date.today())})
            return check_call_stage(symbol, pos_state)
        elif current_price:
            pct_profit = (sell_premium - current_price) / sell_premium * 100
            log.info("%s: Call %s | sold=$%.2f | now=$%.2f | profit=%.1f%% | exp=%s",
                     symbol, contract_symbol, sell_premium, current_price, pct_profit, exp_date)

    return pos_state

# ── Commands ───────────────────────────────────────────────────────────────────
def cmd_start(symbol: str):
    """Register a symbol for the wheel. Actual order placed at next market-hours check."""
    symbol = symbol.upper()
    state  = load_state()
    pos    = get_position_state(state, symbol)
    if pos["stage"] != "idle":
        log.info("%s already active (stage=%s)", symbol, pos["stage"])
        return
    price = get_latest_price(symbol)
    log.info("Registered %s for wheel strategy | current price=$%.2f", symbol, price)
    log.info("Put will be sold at next market-hours check (Mon 9:35 AM).")
    state["positions"][symbol] = pos
    save_state(state)


def cmd_check():
    """15-minute check for all active symbols."""
    if not is_market_hours():
        log.info("Market is closed — skipping check.")
        return

    state   = load_state()
    symbols = list(state["positions"].keys())
    if not symbols:
        log.info("No active wheel positions.")
        return

    for symbol in symbols:
        try:
            pos = check_symbol(symbol, state["positions"][symbol])
            state["positions"][symbol] = pos
        except Exception as e:
            log.error("Error checking %s: %s", symbol, e)

    save_state(state)


def cmd_summary():
    """End-of-day summary."""
    state   = load_state()
    acct    = get_account()
    portfolio = float(acct["portfolio_value"])
    cash      = float(acct["cash"])

    log.info("=" * 60)
    log.info("WHEEL STRATEGY — EOD SUMMARY %s", date.today())
    log.info("Portfolio: $%.2f | Cash: $%.2f", portfolio, cash)
    log.info("=" * 60)

    if not state["positions"]:
        log.info("No active positions.")
        return

    total_premium = 0
    for symbol, pos in state["positions"].items():
        stage     = pos.get("stage", "idle")
        premium   = pos.get("premium_collected", 0)
        cycles    = pos.get("cycles", 0)
        contract  = pos.get("current_contract", "none")
        strike    = pos.get("contract_strike", 0)
        exp       = pos.get("contract_exp", "?")
        cost      = pos.get("cost_basis")
        total_premium += premium

        log.info("")
        log.info("  %s", symbol)
        log.info("    Stage              : %s", stage.upper())
        log.info("    Active contract    : %s", contract)
        log.info("    Strike / Exp       : $%.0f / %s", strike, exp)
        if cost:
            log.info("    Cost basis         : $%.2f", cost)
        log.info("    Premium collected  : $%.2f", premium)
        log.info("    Completed cycles   : %d", cycles)

    log.info("")
    log.info("  TOTAL PREMIUM COLLECTED: $%.2f", total_premium)
    log.info("  TOTAL RETURN (premium): %.2f%%", total_premium / portfolio * 100)
    log.info("=" * 60)


# ── Entry point ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"

    if cmd == "start" and len(sys.argv) > 2:
        cmd_start(sys.argv[2])
    elif cmd == "check":
        cmd_check()
    elif cmd == "summary":
        cmd_summary()
    else:
        print(__doc__)
