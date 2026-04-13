"""
TSLA Trailing Stop + Ladder-In Strategy
========================================
Rules:
  - Initial stop:   Sell ALL if price drops 10% from purchase price
  - Trailing stop:  Once price rises 10%, trail stop 5% below price.
                    Every time it climbs another 5%, raise the stop.
                    Stop only moves UP, never down.
  - Ladder in:      If price drops 10% -> buy  5 more shares  (probe)
                    If price drops 20% -> buy 15 more shares  (meaningful add)
                    If price drops 30% -> buy 25 more shares  (max add at deep discount)
"""

import os
import sys
import time
import requests
from datetime import datetime

# ── Credentials ──────────────────────────────────────────────────────────────
API_KEY    = os.environ.get("ALPACA_API_KEY",    "PKOJBFBMA27BICHZOKR2TGV4M5")
SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY", "FhHVTgGeqdJTszTtP8Ph1mwTmLLf849FwZoZ9vyFjtwH")
BASE_URL   = os.environ.get("ALPACA_BASE_URL", "https://paper-api.alpaca.markets") + "/v2"
DATA_URL   = "https://data.alpaca.markets/v2"

HEADERS = {
    "APCA-API-KEY-ID":     API_KEY,
    "APCA-API-SECRET-KEY": SECRET_KEY,
    "Content-Type":        "application/json",
}

# ── Strategy parameters ───────────────────────────────────────────────────────
SYMBOL              = "TSLA"
INITIAL_ORDER_ID    = "6e17872a-d044-4bf3-ab26-92c50844779a"

INITIAL_STOP_PCT    = 0.10   # sell everything if down 10%
TRAIL_TRIGGER_PCT   = 0.10   # start trailing once up 10%
TRAIL_BELOW_PCT     = 0.05   # trail 5% below high-water mark
TRAIL_INCREMENT_PCT = 0.05   # raise stop every 5% climb

LADDER_10_DROP      = 0.10   # buy  5 shares if down 10% (probe)
LADDER_10_QTY       = 5
LADDER_20_DROP      = 0.20   # buy 15 shares if down 20%
LADDER_20_QTY       = 15
LADDER_30_DROP      = 0.30   # buy 25 shares if down 30% (biggest add)
LADDER_30_QTY       = 25

CHECK_INTERVAL_SECS = 30     # how often to poll price

# ── Helpers ───────────────────────────────────────────────────────────────────
def log(msg):
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)

def get_latest_price():
    r = requests.get(f"{DATA_URL}/stocks/{SYMBOL}/trades/latest", headers=HEADERS)
    r.raise_for_status()
    return float(r.json()["trade"]["p"])

def get_position():
    r = requests.get(f"{BASE_URL}/positions/{SYMBOL}", headers=HEADERS)
    if r.status_code == 200:
        return r.json()
    return None

def place_order(qty, side):
    data = {
        "symbol":        SYMBOL,
        "qty":           str(qty),
        "side":          side,
        "type":          "market",
        "time_in_force": "day",
    }
    r = requests.post(f"{BASE_URL}/orders", headers=HEADERS, json=data)
    r.raise_for_status()
    o = r.json()
    log(f"  >>> ORDER PLACED: {side.upper()} {qty} {SYMBOL} | status={o['status']} | id={o['id']}")
    return o

def wait_for_fill(order_id, max_wait=300):
    """Poll until order fills or timeout. Returns fill price or None."""
    log(f"Waiting for order {order_id} to fill...")
    for _ in range(max_wait // 5):
        r = requests.get(f"{BASE_URL}/orders/{order_id}", headers=HEADERS)
        o = r.json()
        if o.get("filled_avg_price"):
            price = float(o["filled_avg_price"])
            log(f"Order filled at ${price:.2f}")
            return price
        time.sleep(5)
    log("Order not filled within timeout — using latest market price as purchase price.")
    return None

# ── Main strategy loop ────────────────────────────────────────────────────────
def run_strategy(purchase_price: float):
    stop       = round(purchase_price * (1 - INITIAL_STOP_PCT), 2)
    hwm        = purchase_price          # high-water mark
    trailing   = False
    ladder_10  = False
    ladder_20  = False
    ladder_30  = False

    log("=" * 60)
    log(f"STRATEGY ACTIVE — {SYMBOL}")
    log(f"  Purchase price  : ${purchase_price:.2f}")
    log(f"  Initial stop    : ${stop:.2f}  (−10%)")
    log(f"  Trail triggers  : price ≥ ${purchase_price*(1+TRAIL_TRIGGER_PCT):.2f}  (+10%)")
    log(f"  Ladder  5 shares: price ≤ ${purchase_price*(1-LADDER_10_DROP):.2f}  (−10%)")
    log(f"  Ladder 15 shares: price ≤ ${purchase_price*(1-LADDER_20_DROP):.2f}  (−20%)")
    log(f"  Ladder 25 shares: price ≤ ${purchase_price*(1-LADDER_30_DROP):.2f}  (−30%)")
    log("=" * 60)

    while True:
        try:
            position = get_position()
            if position is None:
                log("No open position found. Strategy complete.")
                break

            price    = get_latest_price()
            qty_held = int(float(position["qty"]))
            change   = (price - purchase_price) / purchase_price * 100

            # ── Update high-water mark ─────────────────────────────────────
            if price > hwm:
                hwm = price

            # ── Trailing stop logic ────────────────────────────────────────
            if not trailing:
                if price >= purchase_price * (1 + TRAIL_TRIGGER_PCT):
                    trailing = True
                    new_stop = round(hwm * (1 - TRAIL_BELOW_PCT), 2)
                    if new_stop > stop:
                        stop = new_stop
                    log(f"Trailing ACTIVATED — stop raised to ${stop:.2f}")
            else:
                new_stop = round(hwm * (1 - TRAIL_BELOW_PCT), 2)
                if new_stop > stop:
                    log(f"Stop raised ${stop:.2f} → ${new_stop:.2f}  (HWM ${hwm:.2f})")
                    stop = new_stop

            log(f"Price: ${price:.2f} ({change:+.1f}%)  |  Stop: ${stop:.2f}  |  HWM: ${hwm:.2f}  |  Qty: {qty_held}")

            # ── Stop loss / trailing stop triggered ────────────────────────
            if price <= stop:
                log(f"STOP TRIGGERED at ${price:.2f}! Selling all {qty_held} shares.")
                order = place_order(qty_held, "sell")
                log("All shares sold. Strategy complete.")
                break

            # ── Ladder in on the way down (bigger buys at bigger discounts) ──
            drop = (purchase_price - price) / purchase_price

            if not ladder_30 and drop >= LADDER_30_DROP:
                log(f"30% DROP — buying {LADDER_30_QTY} more shares at ${price:.2f}")
                place_order(LADDER_30_QTY, "buy")
                ladder_30 = True

            elif not ladder_20 and drop >= LADDER_20_DROP:
                log(f"20% DROP — buying {LADDER_20_QTY} more shares at ${price:.2f}")
                place_order(LADDER_20_QTY, "buy")
                ladder_20 = True

            elif not ladder_10 and drop >= LADDER_10_DROP:
                log(f"10% DROP — buying {LADDER_10_QTY} more shares at ${price:.2f}")
                place_order(LADDER_10_QTY, "buy")
                ladder_10 = True

            time.sleep(CHECK_INTERVAL_SECS)

        except KeyboardInterrupt:
            log("Strategy manually stopped.")
            break
        except Exception as e:
            log(f"Error: {e} — retrying in {CHECK_INTERVAL_SECS}s")
            time.sleep(CHECK_INTERVAL_SECS)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"

    # "check" mode: one-shot used by GitHub Actions / scheduled tasks
    if cmd == "check":
        pos = get_position()
        if pos is None:
            # No position yet — try to buy 10 shares
            log("No TSLA position found. Placing initial buy order...")
            order = place_order(10, "buy")
            fill_price = wait_for_fill(order["id"], max_wait=60)
            if fill_price is None:
                fill_price = get_latest_price()
            log(f"Purchase price set to ${fill_price:.2f}")
            run_strategy(fill_price)
        else:
            # Already have a position — resume strategy from avg entry price
            fill_price = float(pos.get("avg_entry_price", get_latest_price()))
            log(f"Resuming strategy | avg entry=${fill_price:.2f} | qty={pos['qty']}")
            run_strategy(fill_price)
        sys.exit(0)

    # Default "run" mode: wait for the paper account's initial order
    fill_price = wait_for_fill(INITIAL_ORDER_ID)
    if fill_price is None:
        fill_price = get_latest_price()
        log(f"Using current market price as purchase price: ${fill_price:.2f}")

    run_strategy(fill_price)
