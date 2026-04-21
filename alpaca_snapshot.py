"""
Alpaca Snapshot — pull all account data into snapshot.json
Run anytime: python alpaca_snapshot.py
Claude can then read snapshot.json to see everything without user pasting data.
"""
import json
import os
import sys
from datetime import date, datetime
import requests

API_KEY    = os.environ.get("ALPACA_API_KEY",    "PKOJBFBMA27BICHZOKR2TGV4M5")
SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY", "FhHVTgGeqdJTszTtP8Ph1mwTmLLf849FwZoZ9vyFjtwH")
BASE_URL   = os.environ.get("ALPACA_BASE_URL",   "https://paper-api.alpaca.markets") + "/v2"
DATA_URL   = "https://data.alpaca.markets/v2"

HEADERS = {
    "APCA-API-KEY-ID":     API_KEY,
    "APCA-API-SECRET-KEY": SECRET_KEY,
    "Content-Type":        "application/json",
}

SNAPSHOT_FILE = os.path.join(os.path.dirname(__file__), "snapshot.json")

DEFAULT_SYMBOLS = ["NVDA", "PLTR", "COIN", "MSTR", "SOFI", "HOOD", "RIOT", "MARA"]


def get(path, params=None):
    r = requests.get(f"{BASE_URL}{path}", headers=HEADERS, params=params)
    r.raise_for_status()
    return r.json()


def fmt(n):
    try:
        return f"${float(n):,.2f}"
    except:
        return str(n)


def main():
    print("Pulling Alpaca snapshot...")

    account   = get("/account")
    clock     = get("/clock")
    positions = get("/positions")
    orders    = get("/orders", {"status": "all", "limit": 50})

    # Portfolio history today
    try:
        history = get("/account/portfolio/history", {"period": "1D", "timeframe": "5Min"})
    except:
        history = {}

    # Separate stock vs option positions
    stock_positions  = [p for p in positions if len(p.get("symbol","")) <= 6]
    option_positions = [p for p in positions if len(p.get("symbol","")) > 6]

    # Group options by underlying
    options_by_stock = {}
    for p in option_positions:
        sym = p["symbol"]
        underlying = next((s for s in DEFAULT_SYMBOLS if sym.startswith(s)), sym[:4])
        options_by_stock.setdefault(underlying, []).append(p)

    # Today's orders
    today_str = date.today().isoformat()
    todays_orders = [o for o in orders if o.get("submitted_at","").startswith(today_str)]

    # Calculate today's P&L from option positions
    total_option_pl   = sum(float(p.get("unrealized_pl", 0)) for p in option_positions)
    short_option_pl   = sum(float(p.get("unrealized_pl", 0)) for p in option_positions if float(p.get("qty",0)) < 0)
    long_option_pl    = sum(float(p.get("unrealized_pl", 0)) for p in option_positions if float(p.get("qty",0)) > 0)

    snapshot = {
        "timestamp":       datetime.now().isoformat(),
        "date":            today_str,
        "market_open":     clock.get("is_open"),
        "account": {
            "portfolio_value":  account.get("portfolio_value"),
            "cash":             account.get("cash"),
            "equity":           account.get("equity"),
            "buying_power":     account.get("buying_power"),
            "last_equity":      account.get("last_equity"),
            "daily_pl":         str(round(float(account.get("equity",0)) - float(account.get("last_equity",0)), 2)),
            "daily_pl_pct":     str(round((float(account.get("equity",0)) - float(account.get("last_equity",0))) / float(account.get("last_equity",1)) * 100, 2)),
        },
        "positions": {
            "stocks":  stock_positions,
            "options": option_positions,
            "options_by_stock": {k: v for k,v in options_by_stock.items()},
            "total_option_pl":  total_option_pl,
            "short_option_pl":  short_option_pl,
            "long_option_pl":   long_option_pl,
        },
        "orders": {
            "todays_orders": todays_orders,
            "recent_orders": orders[:20],
        },
        "issues": [],
    }

    # ── Auto-detect issues ────────────────────────────────────────────────────
    issues = []

    # Issue 1: Duplicate positions (more than 2 options per stock — short + long is normal)
    for stock, opts in options_by_stock.items():
        shorts = [o for o in opts if float(o.get("qty",0)) < 0]
        longs  = [o for o in opts if float(o.get("qty",0)) > 0]
        if len(shorts) > 1:
            issues.append({
                "type":    "duplicate_short_puts",
                "stock":   stock,
                "count":   len(shorts),
                "detail":  f"{stock} has {len(shorts)} short puts — should have max 1",
                "fix":     "close_extra_short_puts",
            })
        if len(longs) > len(shorts) + 1:
            issues.append({
                "type":    "excess_long_puts",
                "stock":   stock,
                "count":   len(longs),
                "detail":  f"{stock} has {len(longs)} long puts vs {len(shorts)} short puts",
                "fix":     "close_excess_long_puts",
            })

    # Issue 2: High-profit positions that didn't close (> 70% profit)
    for p in option_positions:
        qty = float(p.get("qty", 0))
        if qty < 0:  # short position
            pl_pct = float(p.get("unrealized_plpc", 0)) * 100
            if pl_pct > 70:
                issues.append({
                    "type":   "high_profit_not_closed",
                    "symbol": p["symbol"],
                    "profit": f"{pl_pct:.1f}%",
                    "detail": f"{p['symbol']} is at {pl_pct:.1f}% profit — should have closed at 50%",
                    "fix":    "close_position",
                })

    # Issue 3: Big losers (short put worth 3x+ what it was sold for)
    for p in option_positions:
        qty = float(p.get("qty", 0))
        if qty < 0:
            pl_pct = float(p.get("unrealized_plpc", 0)) * 100
            if pl_pct < -200:
                issues.append({
                    "type":   "large_loss",
                    "symbol": p["symbol"],
                    "loss":   f"{pl_pct:.1f}%",
                    "detail": f"{p['symbol']} is at {pl_pct:.1f}% loss — stop-loss may have failed",
                    "fix":    "review_manually",
                })

    snapshot["issues"] = issues

    # Save snapshot
    with open(SNAPSHOT_FILE, "w") as f:
        json.dump(snapshot, f, indent=2, default=str)

    # Print clean summary
    print(f"\n{'='*55}")
    print(f"  ALPACA SNAPSHOT — {today_str}")
    print(f"{'='*55}")
    print(f"  Market:        {'OPEN' if clock.get('is_open') else 'CLOSED'}")
    print(f"  Portfolio:     {fmt(account.get('portfolio_value'))}")
    print(f"  Cash:          {fmt(account.get('cash'))}")
    eq   = float(account.get('equity', 0))
    leq  = float(account.get('last_equity', eq))
    diff = eq - leq
    pct  = diff/leq*100 if leq else 0
    sign = '+' if diff >= 0 else ''
    print(f"  Daily P&L:     {sign}{fmt(diff)} ({sign}{pct:.2f}%)")
    print(f"  Option P&L:    {'+' if total_option_pl>=0 else ''}{fmt(total_option_pl)}")
    print(f"\n  Open Positions ({len(option_positions)} options across {len(options_by_stock)} stocks):")
    for stock, opts in sorted(options_by_stock.items()):
        shorts = [o for o in opts if float(o.get("qty",0)) < 0]
        longs  = [o for o in opts if float(o.get("qty",0)) > 0]
        stock_pl = sum(float(o.get("unrealized_pl",0)) for o in opts)
        sign = '+' if stock_pl >= 0 else ''
        print(f"    {stock:<6} {len(shorts)} short / {len(longs)} long  |  P&L: {sign}{fmt(stock_pl)}")

    print(f"\n  Today's Orders: {len(todays_orders)}")

    if issues:
        print(f"\n  WARNING: ISSUES FOUND ({len(issues)}):")
        for iss in issues:
            print(f"    * {iss['detail']}")
    else:
        print(f"\n  No issues found")

    print(f"\n  Saved to: snapshot.json")
    print(f"{'='*55}\n")

    return snapshot


if __name__ == "__main__":
    main()
