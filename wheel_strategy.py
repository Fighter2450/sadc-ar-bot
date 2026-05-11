"""
Wheel Strategy — Enhanced
==========================
Stage 1 (SELL PUTS):
  - Sell a cash-secured put ~5-10% OTM, 1-3 weeks out (weekly cycles preferred)
  - Collect premium. If expires worthless, sell another.
  - If assigned (we buy shares), move to Stage 2.
  - If stock is flat/ranging, also sell a call (strangle mode)

Stage 2 (SELL CALLS):
  - Sell a covered call ~10% above cost basis, 1-2 weeks out
  - Collect premium. If expires worthless, sell another.
  - If called away, go back to Stage 1.

Upgrades:
  1. Weekly cycles      — 1-week DTE preferred (more cycles = more premium)
  2. High IV targeting  — OTM % tightens when IV is high (more premium per strike)
  3. Bull put spreads   — Buy a lower put to cap risk, use less capital, run more positions
  4. Strangles          — Sell put + call simultaneously when stock is in a range
  5. Earnings guard     — Never sell into an earnings event
  6. 50% early close    — Lock in profit, redeploy capital faster

Usage:
  python wheel_strategy.py check          # 15-min check (run via scheduler)
  python wheel_strategy.py summary        # EOD summary
  python wheel_strategy.py start SYMBOL   # Start a new wheel on a symbol
"""

import json
import os
import sys
import logging
from datetime import datetime, date, timedelta
import requests
from notify import send_alert
from sentiment import sentiment_ok, sentiment_label

# ── Credentials ───────────────────────────────────────────────────────────────
API_KEY    = os.environ.get("ALPACA_API_KEY",    "PKOJBFBMA27BICHZOKR2TGV4M5")
SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY", "FhHVTgGeqdJTszTtP8Ph1mwTmLLf849FwZoZ9vyFjtwH")
BASE_URL   = os.environ.get("ALPACA_BASE_URL",   "https://paper-api.alpaca.markets") + "/v2"
DATA_URL   = "https://data.alpaca.markets/v2"

HEADERS = {
    "APCA-API-KEY-ID":     API_KEY,
    "APCA-API-SECRET-KEY": SECRET_KEY,
    "Content-Type":        "application/json",
}

STATE_FILE = os.path.join(os.path.dirname(__file__), "wheel_state.json")
LOG_FILE   = os.path.join(os.path.dirname(__file__), "wheel.log")

# ── Default symbols — always run wheel on these ───────────────────────────────
DEFAULT_SYMBOLS = ["NVDA", "PLTR", "COIN", "MSTR", "SOFI", "HOOD", "RIOT", "MARA"]

# ── Strategy parameters ────────────────────────────────────────────────────────
# Weekly cycles — prefer 7-day contracts, max 21 days
MIN_DTE             = 5     # minimum days to expiration (weekly)
MAX_DTE             = 21    # maximum days to expiration
TARGET_DTE          = 7     # ideal DTE for weekly cycles

# OTM % adjusts based on IV — higher IV = can go further OTM and still collect good premium
OTM_PUT_PCT_LOW_IV  = 0.05  # 5% OTM when IV < 30% (stay closer for premium)
OTM_PUT_PCT_HIGH_IV = 0.10  # 10% OTM when IV >= 30% (more cushion, still great premium)
OTM_CALL_PCT        = 0.10  # calls always ~10% above cost basis

EARLY_CLOSE_PCT      = 0.50  # close at 50% profit
STOP_LOSS_MULTIPLIER = 2.5   # Close put if worth 2.5x what we sold it for (cut losses)
EARNINGS_WINDOW     = 21    # skip if earnings within 21 days (covers weekly + 3-week contracts)
MIN_PREMIUM          = 50    # minimum $50 net premium to bother opening a position

# Spread parameters — buy a put 5% below the sold put to cap downside
USE_SPREADS         = True   # bull put spreads — lower collateral per position, orphan bug already fixed
SPREAD_WIDTH_PCT    = 0.05  # buy put 5% below sold put strike

# Strangle parameters — sell call + put simultaneously when stock is range-bound
USE_STRANGLES       = False  # disabled — adds complexity and capital usage
STRANGLE_CALL_PCT   = 0.10  # call strike 10% above current price for strangle

# Capital safety limits
MAX_CAPITAL_DEPLOY_PCT = 0.50  # Never deploy more than 50% of cash in open option positions
MAX_OPEN_SPREADS       = 8     # Max total open spread positions at once (1 per stock max)

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
    ],
)
log = logging.getLogger("wheel")

# ── State ─────────────────────────────────────────────────────────────────────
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
        "stage":              "idle",
        "current_contract":   None,
        "strangle_call":      None,   # strangle call contract if active
        "spread_long_put":    None,   # long put leg of spread if active
        "current_order_id":   None,
        "sell_premium":       0.0,
        "premium_collected":  0.0,
        "cost_basis":         None,
        "cycles":             0,
        "history":            [],
    })

# ── Alpaca helpers ─────────────────────────────────────────────────────────────
def api_get(path: str, params: dict = None):
    r = requests.get(f"{BASE_URL}{path}", headers=HEADERS, params=params)
    r.raise_for_status()
    return r.json()

def api_post(path: str, body: dict):
    r = requests.post(f"{BASE_URL}{path}", headers=HEADERS, json=body)
    if not r.ok:
        log.error("API POST %s failed: %s — body: %s — response: %s",
                  path, r.status_code, body, r.text[:500])
    r.raise_for_status()
    return r.json()

def get_account():
    return api_get("/account")

def get_latest_price(symbol: str) -> float:
    r = requests.get(f"{DATA_URL}/stocks/{symbol}/trades/latest", headers=HEADERS)
    r.raise_for_status()
    return float(r.json()["trade"]["p"])

def get_stock_position(symbol: str):
    try:
        return api_get(f"/positions/{symbol}")
    except Exception:
        return None

def has_open_options(symbol: str) -> bool:
    """Check Alpaca positions directly — returns True if any open option for this symbol exists.
    Option symbols are always longer than the ticker (e.g. NVDA260422P00190000 vs NVDA).
    FAIL-SAFE: returns True on API error to prevent accidental duplicate opens."""
    try:
        positions = api_get("/positions")
        for p in positions:
            sym = p.get("symbol", "")
            if sym.startswith(symbol) and len(sym) > len(symbol) + 6:
                log.info("%s: Found open option %s — skipping new position.", symbol, sym)
                return True
        return False
    except Exception as e:
        log.warning("%s: has_open_options check failed — assuming YES to be safe: %s", symbol, e)
        return True  # FAIL-SAFE: block trade rather than risk a duplicate

def get_option_quote(contract_symbol: str):
    try:
        r = requests.get(f"{DATA_URL}/options/snapshots/{contract_symbol}", headers=HEADERS)
        if r.status_code == 200:
            snap = r.json().get("snapshot", {})
            q = snap.get("latestQuote", {})
            bid, ask = q.get("bp", 0), q.get("ap", 0)
            if bid and ask:
                return round((bid + ask) / 2, 4)
    except Exception:
        pass
    return None

def get_implied_volatility(symbol: str, stock_price: float) -> float:
    """Get IV from nearest ATM put."""
    try:
        strike = round(stock_price * 0.95, 0)
        exp_min = (date.today() + timedelta(days=5)).isoformat()
        exp_max = (date.today() + timedelta(days=21)).isoformat()
        r = requests.get(f"{BASE_URL}/options/contracts", headers=HEADERS, params={
            "underlying_symbols":  symbol, "type": "put",
            "expiration_date_gte": exp_min, "expiration_date_lte": exp_max,
            "strike_price_gte":    str(strike - 5), "strike_price_lte": str(strike + 5),
            "limit": 3,
        })
        contracts = r.json().get("option_contracts", [])
        if not contracts:
            return 0.0
        snap_r = requests.get(f"{DATA_URL}/options/snapshots/{contracts[0]['symbol']}", headers=HEADERS)
        greeks = snap_r.json().get("snapshot", {}).get("greeks", {})
        return float(greeks.get("impliedVolatility", 0) or 0)
    except Exception:
        return 0.0

def is_market_hours() -> bool:
    try:
        return api_get("/clock").get("is_open", False)
    except Exception:
        return False

def sell_contract(contract_symbol: str, qty: int = 1) -> dict:
    order = api_post("/orders", {
        "symbol": contract_symbol, "qty": str(qty),
        "side": "sell", "type": "market", "time_in_force": "day",
    })
    log.info("SELL TO OPEN: %s | id=%s | status=%s", contract_symbol, order.get("id"), order.get("status"))
    return order

def buy_contract(contract_symbol: str, qty: int = 1) -> dict:
    order = api_post("/orders", {
        "symbol": contract_symbol, "qty": str(qty),
        "side": "buy", "type": "market", "time_in_force": "day",
    })
    log.info("BUY: %s | id=%s | status=%s", contract_symbol, order.get("id"), order.get("status"))
    return order

def buy_to_close(contract_symbol: str, qty: int = 1) -> dict:
    order = api_post("/orders", {
        "symbol": contract_symbol, "qty": str(qty),
        "side": "buy", "type": "market", "time_in_force": "day",
    })
    log.info("BUY TO CLOSE: %s | id=%s | status=%s", contract_symbol, order.get("id"), order.get("status"))
    return order

def sell_to_close(contract_symbol: str, qty: int = 1) -> dict:
    order = api_post("/orders", {
        "symbol": contract_symbol, "qty": str(qty),
        "side": "sell", "type": "market", "time_in_force": "day",
    })
    log.info("SELL TO CLOSE: %s | id=%s | status=%s", contract_symbol, order.get("id"), order.get("status"))
    return order

# ── Contract finders ──────────────────────────────────────────────────────────
def find_contract(symbol: str, option_type: str, target_strike: float, target_dte: int = TARGET_DTE) -> dict | None:
    today = date.today()
    exp_min = (today + timedelta(days=MIN_DTE)).isoformat()
    exp_max = (today + timedelta(days=MAX_DTE)).isoformat()
    try:
        r = requests.get(f"{BASE_URL}/options/contracts", headers=HEADERS, params={
            "underlying_symbols":  symbol, "type": option_type,
            "expiration_date_gte": exp_min, "expiration_date_lte": exp_max,
            "strike_price_gte":    str(target_strike - 7.5),
            "strike_price_lte":    str(target_strike + 7.5),
            "limit": 20,
        })
        contracts = r.json().get("option_contracts", [])
        if not contracts:
            return None
        contracts.sort(key=lambda c: (
            abs(float(c["strike_price"]) - target_strike),
            abs((date.fromisoformat(c["expiration_date"]) - today).days - target_dte),
        ))
        return contracts[0]
    except Exception as e:
        log.error("Error finding %s contract: %s", option_type, e)
        return None

# ── Earnings guard ────────────────────────────────────────────────────────────
def has_earnings_soon(symbol: str) -> bool:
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
        return False

# ── Core strategy ─────────────────────────────────────────────────────────────
def check_symbol(symbol: str, pos_state: dict) -> dict:
    stage = pos_state.get("stage", "idle")
    log.info("-- %s | stage=%s --", symbol, stage)
    if stage == "idle":
        # Safety check: verify no open options exist in Alpaca before opening new ones
        if has_open_options(symbol):
            log.warning("%s: State says idle but open options found in Alpaca — skipping to avoid duplicates.", symbol)
            return pos_state
        # Sentiment scan — advisory only, never blocks a trade
        try:
            sent_ok, sent_score, sent_label = sentiment_ok(symbol)
            log.info("%s: Sentiment — %s (%.3f)", symbol, sent_label, sent_score)
        except Exception as e:
            log.debug("%s: Sentiment scan failed (non-critical): %s", symbol, e)
        return start_put_stage(symbol, pos_state)
    if stage == "put":
        return check_put_stage(symbol, pos_state)
    if stage == "call":
        return check_call_stage(symbol, pos_state)
    return pos_state


def start_put_stage(symbol: str, pos_state: dict) -> dict:
    """Sell a cash-secured put (or bull put spread). Optionally add a strangle call."""
    if has_earnings_soon(symbol):
        log.warning("%s: Earnings within %d days — skipping.", symbol, EARNINGS_WINDOW)
        return pos_state

    acct        = get_account()
    cash        = float(acct["cash"])
    stock_price = get_latest_price(symbol)

    # Capital safety check — don't deploy more than MAX_CAPITAL_DEPLOY_PCT of cash
    try:
        all_positions = api_get("/positions")
        # Any position whose symbol starts with ticker + 6+ extra chars is an option
        open_options = [p for p in all_positions
                        if p.get("symbol","").startswith(symbol)
                        and len(p.get("symbol","")) > len(symbol) + 6]
        if open_options:
            log.warning("%s: Already have %d open option(s) — skipping to prevent duplicates.",
                        symbol, len(open_options))
            return pos_state

        all_open_options = [p for p in all_positions
                            if len(p.get("symbol","")) > 10]  # options have long symbols
        unique_underlyings = len(set(
            next((s for s in DEFAULT_SYMBOLS if p["symbol"].startswith(s)), None)
            for p in all_open_options
        ) - {None})
        if unique_underlyings >= MAX_OPEN_SPREADS:
            log.info("%s: Max open spreads (%d) reached — skipping.", symbol, MAX_OPEN_SPREADS)
            return pos_state
        total_option_value = sum(abs(float(p.get("market_value", 0))) for p in all_open_options)
        if total_option_value > cash * MAX_CAPITAL_DEPLOY_PCT:
            log.info("%s: Capital limit reached — $%.0f deployed vs $%.0f limit (%.0f%% of $%.0f cash)",
                     symbol, total_option_value, cash * MAX_CAPITAL_DEPLOY_PCT,
                     MAX_CAPITAL_DEPLOY_PCT * 100, cash)
            return pos_state
    except Exception as e:
        log.warning("%s: Capital check failed (non-critical): %s", symbol, e)

    # IV-adjusted OTM %
    iv = get_implied_volatility(symbol, stock_price)
    otm_pct = OTM_PUT_PCT_HIGH_IV if iv >= 0.30 else OTM_PUT_PCT_LOW_IV
    log.info("%s: IV=%.0f%% — using %.0f%% OTM puts", symbol, iv * 100, otm_pct * 100)

    target_put_strike = round(stock_price * (1 - otm_pct), 0)
    put_contract = find_contract(symbol, "put", target_put_strike)
    if not put_contract:
        log.warning("%s: No put contract found.", symbol)
        return pos_state

    put_strike = float(put_contract["strike_price"])

    # Minimum premium check — skip if the contract won't pay enough to be worth it
    estimated_premium = get_option_quote(put_contract["symbol"])
    if estimated_premium is not None:
        estimated_dollar = round(estimated_premium * 100, 2)
        if estimated_dollar < MIN_PREMIUM:
            log.info("%s: Premium too low ($%.2f < $%.2f minimum) — skipping.",
                     symbol, estimated_dollar, MIN_PREMIUM)
            return pos_state
        log.info("%s: Estimated premium $%.2f — above minimum, proceeding.", symbol, estimated_dollar)

    # ── Bull put spread: buy a lower put to reduce capital requirement ────────
    long_put_contract = None
    if USE_SPREADS:
        long_strike = round(put_strike * (1 - SPREAD_WIDTH_PCT), 0)
        long_put_contract = find_contract(symbol, "put", long_strike, target_dte=TARGET_DTE)
        # With spread, capital at risk = (short_strike - long_strike) * 100
        required_cash = (put_strike - (float(long_put_contract["strike_price"]) if long_put_contract else 0)) * 100
        log.info("%s: Bull put spread — short $%.0f / long $%.0f | capital at risk: $%.0f",
                 symbol, put_strike, float(long_put_contract["strike_price"]) if long_put_contract else 0, required_cash)
    else:
        required_cash = put_strike * 100

    if cash < required_cash:
        log.warning("%s: Insufficient cash ($%.2f), need $%.2f", symbol, cash, required_cash)
        return pos_state

    # Buy the long put FIRST so Alpaca recognizes the spread and allows the short put
    long_cost = 0.0
    if USE_SPREADS and long_put_contract:
        long_order  = buy_contract(long_put_contract["symbol"])
        long_fill   = float(long_order.get("filled_avg_price") or 0)
        long_cost   = round(long_fill * 100, 2)
        pos_state["spread_long_put"] = long_put_contract["symbol"]
        log.info("%s: Bought long put leg %s @ $%.2f", symbol, long_put_contract["symbol"], long_fill)

    # Now sell the short put (Alpaca sees it as hedged by the long put)
    put_order   = sell_contract(put_contract["symbol"])
    fill_price  = float(put_order.get("filled_avg_price") or 0)
    premium     = round(fill_price * 100, 2)

    if USE_SPREADS and long_put_contract:
        net_premium = round(premium - long_cost, 2)
        log.info("%s: Spread net premium: $%.2f (sold $%.2f, bought $%.2f)", symbol, net_premium, premium, long_cost)
        premium = net_premium

    pos_state.update({
        "stage":            "put",
        "current_contract": put_contract["symbol"],
        "current_order_id": put_order["id"],
        "sell_premium":     fill_price,
        "contract_exp":     put_contract["expiration_date"],
        "contract_strike":  put_strike,
        "iv_at_entry":      round(iv, 4),
    })
    if premium > 0:
        pos_state["premium_collected"] = round(pos_state.get("premium_collected", 0) + premium, 2)
        log.info("%s: Premium collected: $%.2f (total: $%.2f)", symbol, premium, pos_state["premium_collected"])

    # ── Strangle: also sell a call if we're in put-only stage ────────────────
    if USE_STRANGLES:
        target_call_strike = round(stock_price * (1 + STRANGLE_CALL_PCT), 0)
        call_contract = find_contract(symbol, "call", target_call_strike)
        if call_contract:
            call_order      = sell_contract(call_contract["symbol"])
            call_fill       = float(call_order.get("filled_avg_price") or 0)
            call_premium    = round(call_fill * 100, 2)
            pos_state["strangle_call"] = call_contract["symbol"]
            if call_premium > 0:
                pos_state["premium_collected"] = round(pos_state.get("premium_collected", 0) + call_premium, 2)
                log.info("%s: STRANGLE call sold %s | premium $%.2f | total collected $%.2f",
                         symbol, call_contract["symbol"], call_premium, pos_state["premium_collected"])

    # Alert
    total_prem = pos_state.get("premium_collected", 0)
    send_alert(
        f"Put Sold: {symbol}",
        f"Sold {put_contract['symbol']}\nStrike: ${put_strike:.0f}  Exp: {put_contract['expiration_date']}\n"
        f"Premium: ${premium:.2f}  Total collected: ${total_prem:.2f}"
    )

    return pos_state


def check_put_stage(symbol: str, pos_state: dict) -> dict:
    contract_symbol = pos_state["current_contract"]
    sell_premium    = pos_state.get("sell_premium", 0)
    exp_date        = pos_state.get("contract_exp", "")
    strangle_call   = pos_state.get("strangle_call")
    long_put        = pos_state.get("spread_long_put")

    # Check if assigned
    stock_pos = get_stock_position(symbol)
    if stock_pos:
        qty  = float(stock_pos["qty"])
        cost = float(stock_pos["avg_entry_price"])
        log.info("%s: ASSIGNED! Own %.0f shares @ $%.2f", symbol, qty, cost)
        # Close strangle call and long put if open
        if strangle_call:
            buy_to_close(strangle_call)
            pos_state["strangle_call"] = None
        if long_put:
            sell_to_close(long_put)
            pos_state["spread_long_put"] = None
        pos_state.update({"stage": "call", "cost_basis": cost,
                          "cycles": pos_state.get("cycles", 0) + 1})
        pos_state["history"].append({"event": "assigned", "contract": contract_symbol, "date": str(date.today())})
        send_alert(
            f"Assigned: {symbol}",
            f"Put was assigned — now own {qty:.0f} shares of {symbol} @ ${cost:.2f}\n"
            f"Next step: selling covered calls to earn premium back."
        )
        return pos_state

    # Check strangle call at 50% profit
    if strangle_call:
        call_price = get_option_quote(strangle_call)
        call_sell_price = pos_state.get("strangle_call_premium", 0)
        if call_price and call_sell_price and call_price <= call_sell_price * (1 - EARLY_CLOSE_PCT):
            log.info("%s: Strangle call at 50%% profit — closing", symbol)
            buy_to_close(strangle_call)
            pos_state["strangle_call"] = None

    # Check expiration
    if exp_date and date.today() > date.fromisoformat(exp_date):
        log.info("%s: Put expired worthless! Starting new cycle.", symbol)
        if long_put:
            sell_to_close(long_put)
            pos_state["spread_long_put"] = None
        total_prem = pos_state.get("premium_collected", 0)
        pos_state.update({"stage": "idle", "current_contract": None,
                          "strangle_call": None,
                          "cycles": pos_state.get("cycles", 0) + 1})
        pos_state["history"].append({"event": "expired_worthless", "contract": contract_symbol, "date": str(date.today())})
        send_alert(
            f"Premium Banked: {symbol}",
            f"{contract_symbol} expired worthless — full premium kept!\n"
            f"Total collected so far: ${total_prem:.2f}"
        )
        return check_symbol(symbol, pos_state)

    # Check stop-loss and 50% profit early close
    current_price = get_option_quote(contract_symbol)
    if current_price is not None:
        # If sell_premium unknown (state was lost), infer from Alpaca position cost basis
        effective_sell_premium = sell_premium
        if effective_sell_premium == 0:
            try:
                pos_data = api_get(f"/positions/{contract_symbol}")
                cost_basis_val = abs(float(pos_data.get("cost_basis", 0)))
                qty_val = abs(float(pos_data.get("qty", 1)))
                if cost_basis_val and qty_val:
                    effective_sell_premium = round(cost_basis_val / qty_val / 100, 4)
                    log.info("%s: Inferred sell_premium=%.4f from position cost basis",
                             symbol, effective_sell_premium)
            except Exception:
                pass

        if effective_sell_premium > 0:
            # Stop-loss: close if put is worth 2.5x what we sold it for
            if current_price >= effective_sell_premium * STOP_LOSS_MULTIPLIER:
                loss = round((current_price - effective_sell_premium) * 100, 2)
                log.warning("%s: STOP-LOSS triggered — put worth %.1fx entry ($%.2f loss)",
                            symbol, current_price / effective_sell_premium, loss)
                buy_to_close(contract_symbol)
                if long_put:
                    sell_to_close(long_put)
                    pos_state["spread_long_put"] = None
                if strangle_call:
                    buy_to_close(strangle_call)
                    pos_state["strangle_call"] = None
                pos_state.update({"stage": "idle", "current_contract": None})
                pos_state["history"].append({"event": "stop_loss", "contract": contract_symbol,
                                              "loss": loss, "date": str(date.today())})
                send_alert(
                    f"STOP-LOSS: {symbol}",
                    f"Closed {contract_symbol} — stop-loss triggered\n"
                    f"Sold @ ${effective_sell_premium:.4f}, closed @ ${current_price:.4f}\n"
                    f"Loss: ${loss:.2f}"
                )
                return check_symbol(symbol, pos_state)

            # 50% profit early close
            elif current_price <= effective_sell_premium * (1 - EARLY_CLOSE_PCT):
                profit = round((effective_sell_premium - current_price) * 100, 2)
                log.info("%s: 50%% profit on put — closing early ($%.2f profit)", symbol, profit)
                buy_to_close(contract_symbol)
                if long_put:
                    sell_to_close(long_put)
                    pos_state["spread_long_put"] = None
                if strangle_call:
                    buy_to_close(strangle_call)
                    pos_state["strangle_call"] = None
                pos_state.update({"stage": "idle", "current_contract": None})
                pos_state["history"].append({"event": "closed_50pct", "contract": contract_symbol,
                                              "profit": profit, "date": str(date.today())})
                send_alert(
                    f"Profit Locked: {symbol}",
                    f"Closed {contract_symbol} at 50%% profit\n"
                    f"Profit: ${profit:.2f}"
                )
                return check_symbol(symbol, pos_state)

            else:
                pct = (effective_sell_premium - current_price) / effective_sell_premium * 100
                log.info("%s: Put %s | sold=$%.4f | now=$%.4f | profit=%.1f%% | exp=%s",
                         symbol, contract_symbol, effective_sell_premium, current_price, pct, exp_date)

    return pos_state


def check_call_stage(symbol: str, pos_state: dict) -> dict:
    cost_basis      = pos_state.get("cost_basis", 0)
    contract_symbol = pos_state.get("current_contract")
    sell_premium    = pos_state.get("sell_premium", 0)
    exp_date        = pos_state.get("contract_exp", "")
    stock_pos       = get_stock_position(symbol)

    # No call sold yet
    if not contract_symbol:
        if not stock_pos:
            log.warning("%s: No stock position — resetting.", symbol)
            pos_state["stage"] = "idle"
            return pos_state
        if has_earnings_soon(symbol):
            log.warning("%s: Earnings soon — holding, not selling call.", symbol)
            return pos_state

        target_call_strike = round(cost_basis * (1 + OTM_CALL_PCT), 0)
        call_contract = find_contract(symbol, "call", target_call_strike)
        if not call_contract:
            log.warning("%s: No call contract found.", symbol)
            return pos_state

        call_strike = float(call_contract["strike_price"])
        if call_strike < cost_basis:
            log.warning("%s: Call strike $%.2f below cost basis $%.2f — skipping.", symbol, call_strike, cost_basis)
            return pos_state

        order      = sell_contract(call_contract["symbol"])
        fill_price = float(order.get("filled_avg_price") or 0)
        premium    = round(fill_price * 100, 2)
        pos_state.update({
            "current_contract": call_contract["symbol"],
            "current_order_id": order["id"],
            "sell_premium":     fill_price,
            "contract_exp":     call_contract["expiration_date"],
            "contract_strike":  call_strike,
        })
        if premium > 0:
            pos_state["premium_collected"] = round(pos_state.get("premium_collected", 0) + premium, 2)
            log.info("%s: Call premium $%.2f (total: $%.2f)", symbol, premium, pos_state["premium_collected"])
        return pos_state

    # Shares called away
    if not stock_pos:
        log.info("%s: Shares called away! Starting new put cycle.", symbol)
        pos_state.update({"stage": "idle", "current_contract": None,
                          "cost_basis": None, "cycles": pos_state.get("cycles", 0) + 1})
        pos_state["history"].append({"event": "called_away", "contract": contract_symbol, "date": str(date.today())})
        return check_symbol(symbol, pos_state)

    # Call expired worthless
    if exp_date and date.today() > date.fromisoformat(exp_date):
        log.info("%s: Call expired worthless — selling new call.", symbol)
        pos_state["current_contract"] = None
        pos_state["history"].append({"event": "expired_worthless", "contract": contract_symbol, "date": str(date.today())})
        return check_call_stage(symbol, pos_state)

    # 50% profit close
    if sell_premium > 0:
        current_price = get_option_quote(contract_symbol)
        if current_price is not None and current_price <= sell_premium * (1 - EARLY_CLOSE_PCT):
            profit = round((sell_premium - current_price) * 100, 2)
            log.info("%s: 50%% profit on call — closing ($%.2f profit)", symbol, profit)
            buy_to_close(contract_symbol)
            pos_state["current_contract"] = None
            pos_state["history"].append({"event": "closed_50pct", "contract": contract_symbol,
                                          "profit": profit, "date": str(date.today())})
            return check_call_stage(symbol, pos_state)
        elif current_price:
            pct = (sell_premium - current_price) / sell_premium * 100
            log.info("%s: Call %s | sold=$%.2f | now=$%.2f | profit=%.1f%% | exp=%s",
                     symbol, contract_symbol, sell_premium, current_price, pct, exp_date)

    return pos_state

# ── Commands ──────────────────────────────────────────────────────────────────
def cmd_start(symbol: str):
    symbol = symbol.upper()
    state  = load_state()
    pos    = get_position_state(state, symbol)
    if pos["stage"] != "idle":
        log.info("%s already active (stage=%s)", symbol, pos["stage"])
        return
    price = get_latest_price(symbol)
    iv    = get_implied_volatility(symbol, price)
    log.info("Registered %s | price=$%.2f | IV=%.0f%%", symbol, price, iv * 100)
    log.info("Weekly put will be sold at next market-hours check.")
    state["positions"][symbol] = pos
    save_state(state)


def close_duplicate_options():
    """During market hours: clean up messy option positions per symbol.

    For each underlying we expect at most:
      - 1 short put (negative qty)  — the position we sold for premium
      - 1 long put  (positive qty)  — the spread hedge leg

    Anything beyond that is a duplicate we close immediately.
    Orphaned long puts (long with no matching short) are also closed.
    Options only support 'day' orders so this MUST run during market hours.
    """
    try:
        positions = api_get("/positions")
    except Exception as e:
        log.warning("close_duplicate_options: failed to fetch positions: %s", e)
        return

    # Group option positions by underlying symbol
    by_symbol = {}
    for p in positions:
        sym = p.get("symbol", "")
        for underlying in DEFAULT_SYMBOLS:
            if sym.startswith(underlying) and len(sym) > len(underlying) + 6:
                by_symbol.setdefault(underlying, []).append(p)
                break

    for underlying, opts in by_symbol.items():
        shorts = sorted(
            [o for o in opts if float(o.get("qty", 0)) < 0],
            key=lambda o: float(o.get("unrealized_pl", 0)),
            reverse=True,  # keep most profitable short
        )
        longs = sorted(
            [o for o in opts if float(o.get("qty", 0)) > 0],
            key=lambda o: float(o.get("unrealized_pl", 0)),
            reverse=False,  # keep least-losing long (closest to the short strike)
        )

        # ── Close extra short puts (keep only the best one) ──────────────────
        if len(shorts) > 1:
            log.warning("%s: %d duplicate short puts — closing %d extras",
                        underlying, len(shorts), len(shorts) - 1)
            for extra in shorts[1:]:
                contract = extra["symbol"]
                qty = str(abs(int(float(extra.get("qty", 1)))))
                try:
                    order = api_post("/orders", {
                        "symbol": contract, "qty": qty,
                        "side": "buy", "type": "market", "time_in_force": "day",
                    })
                    log.info("Closed duplicate short %s (qty=%s) | order=%s",
                             contract, qty, order.get("id"))
                    send_alert("Duplicate Closed",
                               f"Closed extra short put {contract} (qty={qty})")
                except Exception as e:
                    log.error("Failed to close duplicate short %s: %s", contract, e)

        # ── Close orphaned / extra long puts ─────────────────────────────────
        # If no short exists → all longs are orphaned, close them all
        # If 1 short exists → keep 1 long (the hedge), close the rest
        max_longs = 1 if shorts else 0
        if len(longs) > max_longs:
            extras = longs[max_longs:]  # longs beyond what we need
            if not shorts:
                log.warning("%s: %d orphaned long put(s) with no short — closing all",
                            underlying, len(longs))
            else:
                log.warning("%s: %d excess long put(s) (expected 1 hedge) — closing %d",
                            underlying, len(longs), len(extras))
            for extra in extras:
                contract = extra["symbol"]
                qty = str(abs(int(float(extra.get("qty", 1)))))
                try:
                    order = api_post("/orders", {
                        "symbol": contract, "qty": qty,
                        "side": "sell", "type": "market", "time_in_force": "day",
                    })
                    log.info("Closed orphaned long %s (qty=%s) | order=%s",
                             contract, qty, order.get("id"))
                    send_alert("Orphan Cleaned",
                               f"Closed orphaned long put {contract} (qty={qty})")
                except Exception as e:
                    log.error("Failed to close orphaned long %s: %s", contract, e)


def cmd_check():
    if not is_market_hours():
        log.info("Market is closed — skipping check.")
        return
    state = load_state()

    # Close any duplicate short puts first (must happen during market hours)
    close_duplicate_options()

    # Auto-register any default symbols not yet in state
    for sym in DEFAULT_SYMBOLS:
        if sym not in state["positions"]:
            log.info("Auto-registering default symbol: %s", sym)
            get_position_state(state, sym)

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
    state     = load_state()
    acct      = get_account()
    portfolio = float(acct["portfolio_value"])
    cash      = float(acct["cash"])

    log.info("=" * 60)
    log.info("WHEEL STRATEGY -- EOD SUMMARY %s", date.today())
    log.info("Portfolio: $%.2f | Cash: $%.2f", portfolio, cash)
    log.info("=" * 60)

    if not state["positions"]:
        log.info("No active positions.")
        return

    total_premium = 0
    for symbol, pos in state["positions"].items():
        stage    = pos.get("stage", "idle")
        premium  = pos.get("premium_collected", 0)
        cycles   = pos.get("cycles", 0)
        contract = pos.get("current_contract", "none")
        strike   = pos.get("contract_strike", 0)
        exp      = pos.get("contract_exp", "?")
        cost     = pos.get("cost_basis")
        strangle = pos.get("strangle_call")
        spread   = pos.get("spread_long_put")
        total_premium += premium

        log.info("")
        log.info("  %s", symbol)
        log.info("    Stage              : %s", stage.upper())
        log.info("    Active contract    : %s", contract)
        log.info("    Strike / Exp       : $%.0f / %s", strike, exp)
        if strangle: log.info("    Strangle call      : %s", strangle)
        if spread:   log.info("    Spread long put    : %s", spread)
        if cost:     log.info("    Cost basis         : $%.2f", cost)
        log.info("    Premium collected  : $%.2f", premium)
        log.info("    Completed cycles   : %d", cycles)

    log.info("")
    log.info("  TOTAL PREMIUM COLLECTED : $%.2f", total_premium)
    log.info("  TOTAL RETURN (premium)  : %.2f%%", total_premium / portfolio * 100 if portfolio else 0)
    log.info("=" * 60)


# ── Entry point ───────────────────────────────────────────────────────────────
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
