"""
EOD Self-Diagnostic — runs daily at 4:05 PM ET
Checks everything, auto-fixes what it can, sends ntfy report.
On Mac Mini: scheduled via launchd to run Mon-Fri at 4:05 PM ET.
"""
import json
import os
import sys
import logging
from datetime import date, datetime
import requests

# ── Setup ─────────────────────────────────────────────────────────────────────
API_KEY    = os.environ.get("ALPACA_API_KEY",    "PKOJBFBMA27BICHZOKR2TGV4M5")
SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY", "FhHVTgGeqdJTszTtP8Ph1mwTmLLf849FwZoZ9vyFjtwH")
BASE_URL   = os.environ.get("ALPACA_BASE_URL",   "https://paper-api.alpaca.markets") + "/v2"

HEADERS = {
    "APCA-API-KEY-ID":     API_KEY,
    "APCA-API-SECRET-KEY": SECRET_KEY,
    "Content-Type":        "application/json",
}

STATE_FILE    = os.path.join(os.path.dirname(__file__), "wheel_state.json")
SNAPSHOT_FILE = os.path.join(os.path.dirname(__file__), "snapshot.json")
LOG_FILE      = os.path.join(os.path.dirname(__file__), "eod.log")
NTFY_URL      = "https://ntfy.sh/roccotrades"

DEFAULT_SYMBOLS = ["NVDA", "PLTR", "COIN", "MSTR", "SOFI", "HOOD", "RIOT", "MARA"]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
    ],
)
log = logging.getLogger("eod")


def get(path, params=None):
    r = requests.get(f"{BASE_URL}{path}", headers=HEADERS, params=params)
    r.raise_for_status()
    return r.json()


def post(path, body):
    r = requests.post(f"{BASE_URL}{path}", headers=HEADERS, json=body)
    r.raise_for_status()
    return r.json()


def notify(subject, body):
    try:
        requests.post(NTFY_URL, data=body.encode(), headers={"Title": subject}, timeout=10)
    except Exception as e:
        log.warning("ntfy failed: %s", e)


def close_position(symbol, qty=1):
    """Close an option position (buy to close if short, sell to close if long).
    Uses GTC so the order executes at next market open if placed after hours."""
    try:
        pos = get(f"/positions/{symbol}")
        pos_qty = float(pos.get("qty", 0))
        side = "buy" if pos_qty < 0 else "sell"
        close_qty = str(abs(int(pos_qty)))

        # Use GTC so after-hours close orders execute at next market open
        from datetime import datetime
        import pytz
        now_et = datetime.now(pytz.timezone("America/New_York"))
        market_open = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
        market_close = now_et.replace(hour=16, minute=0, second=0, microsecond=0)
        in_hours = market_open <= now_et <= market_close and now_et.weekday() < 5
        tif = "day" if in_hours else "gtc"

        order = post("/orders", {
            "symbol": symbol, "qty": close_qty,
            "side": side, "type": "market", "time_in_force": tif,
        })
        label = "Closed" if in_hours else "Queued GTC close for"
        log.info("%s %s (qty=%s, side=%s, tif=%s) | order=%s",
                 label, symbol, close_qty, side, tif, order.get("id"))
        return True
    except Exception as e:
        log.error("Failed to close %s: %s", symbol, e)
        return False


def fix_state_for_symbol(state, symbol, options_by_stock):
    """Fix the wheel state to match actual Alpaca positions."""
    pos_state = state["positions"].get(symbol, {})
    opts = options_by_stock.get(symbol, [])

    if not opts:
        # No open options — reset to idle
        if pos_state.get("stage") != "idle":
            log.info("%s: No open options found — resetting state to idle", symbol)
            pos_state["stage"] = "idle"
            pos_state["current_contract"] = None
            pos_state["spread_long_put"] = None
            pos_state["strangle_call"] = None
        return pos_state

    # Find the short put (the one we sold)
    shorts = [o for o in opts if float(o.get("qty",0)) < 0]
    longs  = [o for o in opts if float(o.get("qty",0)) > 0]

    if shorts:
        main_contract = shorts[0]["symbol"]
        if pos_state.get("stage") == "idle" or pos_state.get("current_contract") != main_contract:
            log.info("%s: State mismatch — updating to reflect open short put %s", symbol, main_contract)
            pos_state["stage"] = "put"
            pos_state["current_contract"] = main_contract
            # Infer sell_premium from cost basis
            try:
                cost = abs(float(shorts[0].get("cost_basis", 0)))
                qty  = abs(float(shorts[0].get("qty", 1)))
                pos_state["sell_premium"] = round(cost / qty / 100, 4)
                pos_state["contract_exp"] = main_contract[len(symbol):len(symbol)+6]  # extract YYMMDD
                # Reformat to YYYY-MM-DD
                yymmdd = pos_state["contract_exp"]
                pos_state["contract_exp"] = f"20{yymmdd[:2]}-{yymmdd[2:4]}-{yymmdd[4:6]}"
            except Exception:
                pass

    if longs:
        pos_state["spread_long_put"] = longs[0]["symbol"]

    return pos_state


def run():
    log.info("=" * 60)
    log.info("EOD SELF-DIAGNOSTIC — %s", date.today())
    log.info("=" * 60)

    # Pull all data
    account   = get("/account")
    positions = get("/positions")
    orders    = get("/orders", {"status": "all", "limit": 100})

    portfolio_value = float(account.get("portfolio_value", 0))
    cash            = float(account.get("cash", 0))
    equity          = float(account.get("equity", 0))
    last_equity     = float(account.get("last_equity", equity))
    daily_pl        = round(equity - last_equity, 2)
    daily_pl_pct    = round(daily_pl / last_equity * 100, 2) if last_equity else 0

    log.info("Portfolio: $%.2f | Cash: $%.2f | Daily P&L: %+.2f (%.2f%%)",
             portfolio_value, cash, daily_pl, daily_pl_pct)

    # Separate options
    option_positions = [p for p in positions if len(p.get("symbol","")) > 6]
    options_by_stock = {}
    for p in option_positions:
        sym = p["symbol"]
        underlying = next((s for s in DEFAULT_SYMBOLS if sym.startswith(s)), sym[:5])
        options_by_stock.setdefault(underlying, []).append(p)

    total_option_pl = sum(float(p.get("unrealized_pl", 0)) for p in option_positions)

    # Today's orders
    today_str = date.today().isoformat()
    todays_orders = [o for o in orders if o.get("submitted_at","").startswith(today_str)]
    log.info("Today's orders: %d | Open option positions: %d", len(todays_orders), len(option_positions))

    # ── Detect and fix issues ─────────────────────────────────────────────────
    issues_found   = []
    issues_fixed   = []
    issues_manual  = []

    # 1. Fix duplicate short puts — close extras, keep best (highest profit)
    for stock, opts in options_by_stock.items():
        shorts = sorted(
            [o for o in opts if float(o.get("qty",0)) < 0],
            key=lambda o: float(o.get("unrealized_pl", 0)),
            reverse=True
        )
        if len(shorts) > 1:
            issue = f"{stock}: {len(shorts)} duplicate short puts"
            issues_found.append(issue)
            log.warning(issue)
            # Keep the most profitable short, close the rest
            for extra in shorts[1:]:
                sym = extra["symbol"]
                log.info("Closing duplicate short put: %s", sym)
                if close_position(sym):
                    issues_fixed.append(f"Closed duplicate {sym}")
                else:
                    issues_manual.append(f"Failed to close duplicate {sym} — close manually")

    # 2. Flag high-profit shorts that the bot missed (>70% profit)
    # NOTE: Do NOT try to close — options market is already closed at 4:05 PM.
    # The 15-min wheel bot handles early closes during market hours.
    # Just alert so the user knows to watch it tomorrow morning.
    for p in option_positions:
        qty    = float(p.get("qty", 0))
        pl_pct = float(p.get("unrealized_plpc", 0)) * 100
        if qty < 0 and pl_pct > 70:
            issue = f"{p['symbol']}: {pl_pct:.0f}% profit — wheel bot will close at open tomorrow"
            issues_found.append(issue)
            log.info(issue)
            # Just notify — no close attempt (options can't trade after 4 PM)

    # 3. Fix wheel state to match actual positions
    state = {}
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            state = json.load(f)
    if "positions" not in state:
        state["positions"] = {}

    for sym in DEFAULT_SYMBOLS:
        if sym not in state["positions"]:
            state["positions"][sym] = {
                "stage": "idle", "current_contract": None, "spread_long_put": None,
                "strangle_call": None, "sell_premium": 0.0, "premium_collected": 0.0,
                "cost_basis": None, "cycles": 0, "history": [],
            }
        state["positions"][sym] = fix_state_for_symbol(state, sym, options_by_stock)

    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)
    log.info("Wheel state synced to match actual Alpaca positions")
    issues_fixed.append("Synced wheel_state.json to match actual Alpaca positions")

    # 4. Save snapshot for Claude to read
    snapshot = {
        "timestamp": datetime.now().isoformat(),
        "date": today_str,
        "account": {
            "portfolio_value": portfolio_value,
            "cash": cash,
            "daily_pl": daily_pl,
            "daily_pl_pct": daily_pl_pct,
        },
        "options_by_stock": {
            k: [{"symbol": o["symbol"], "qty": o["qty"], "pl": o.get("unrealized_pl"),
                 "pl_pct": str(round(float(o.get("unrealized_plpc",0))*100,1))+"%" }
                for o in v]
            for k, v in options_by_stock.items()
        },
        "total_option_pl": total_option_pl,
        "todays_order_count": len(todays_orders),
        "issues_found": issues_found,
        "issues_fixed": issues_fixed,
        "issues_manual": issues_manual,
    }
    with open(SNAPSHOT_FILE, "w") as f:
        json.dump(snapshot, f, indent=2, default=str)

    # ── Send ntfy summary ─────────────────────────────────────────────────────
    sign = "+" if daily_pl >= 0 else ""
    status = "Good day" if daily_pl >= 0 else "Rough day"

    # Per-stock breakdown
    stock_lines = []
    for stock, opts in sorted(options_by_stock.items()):
        shorts = [o for o in opts if float(o.get("qty", 0)) < 0]
        stock_pl = sum(float(o.get("unrealized_pl", 0)) for o in opts)
        stock_sign = "+" if stock_pl >= 0 else ""
        exp = ""
        if shorts:
            sym = shorts[0]["symbol"]
            # Extract expiration from option symbol e.g. NVDA260422P... -> Apr 22
            try:
                date_part = sym[len(stock):len(stock)+6]
                exp = f"exp {date_part[2:4]}/{date_part[4:6]}"
            except Exception:
                pass
        stock_lines.append(f"  {stock:<6} {stock_sign}${stock_pl:,.2f}  {exp}")

    body_lines = [
        f"{status} — {date.today().strftime('%b %d')}",
        f"",
        f"Portfolio:  ${portfolio_value:,.2f}",
        f"Cash:       ${cash:,.2f}",
        f"Daily P&L:  {sign}${daily_pl:,.2f} ({sign}{daily_pl_pct:.2f}%)",
        f"",
        f"Open positions:",
    ] + stock_lines + [
        f"",
        f"Total option P&L: {'+' if total_option_pl>=0 else ''}${total_option_pl:,.2f}",
        f"Orders today: {len(todays_orders)}",
    ]
    if issues_fixed:
        body_lines.append(f"")
        body_lines.append(f"Auto-fixed {len(issues_fixed)} issue(s):")
        for f_item in issues_fixed[:3]:
            body_lines.append(f"  * {f_item}")
    if issues_manual:
        body_lines.append(f"")
        body_lines.append(f"Needs attention:")
        for m in issues_manual[:3]:
            body_lines.append(f"  ! {m}")

    notify("EOD Report", "\n".join(body_lines))
    log.info("EOD report sent via ntfy")
    log.info("=" * 60)


if __name__ == "__main__":
    run()
