"""Rule engine for strategy card #1 (Nifty option breakout).

Pure logic: it only looks at the prices it is handed. No internet, no token,
no orders. The same functions will later drive backtests and live trading.

Rules (all numbers come from the card, nothing is hard-coded):
  1. At select_time (09:20) look at the Call and Put side separately and pick,
     on each side, the option priced inside the band (50-70) closest to the
     target (60).
  2. Watch both. The first one whose price touches / crosses
     (select-time price + trigger_rise_percent) is bought. One side only.
  3. Stop-loss = sl_percent_of_buy_price of the buy price (50%).
  4. SL hit the same day  -> trade closed, no more trades that day.
     Otherwise            -> sell at exit_time (09:25) of the next trading
                             day at market. The SL stays active until then.
  5. Entries are allowed only before last_entry_time (15:25).
  6. Expiry: nearest expiry, but on an expiry day use the next one.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Optional

TICK = 0.05


def round_tick(x: float) -> float:
    """Round a price to the 0.05 tick used by NSE options."""
    return round(round(x / TICK) * TICK, 2)


def parse_hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


@dataclass
class Candle:
    ts: datetime  # start of the minute, India time
    o: float
    h: float
    l: float
    c: float


# --------------------------------------------------------------------------
# choosing the contract
# --------------------------------------------------------------------------
def pick_expiry(expiries, day: date) -> Optional[date]:
    """Nearest expiry after today. On an expiry day that means the next one."""
    future = sorted({e for e in expiries if e > day})
    return future[0] if future else None


def pick_strike(prices: dict, lo: float, hi: float, target: float):
    """Strike whose price is inside [lo, hi] and closest to target.

    Ties go to the cheaper option, then the lower strike.
    Returns None when nothing is inside the band.
    """
    ok = [(abs(p - target), p, k) for k, p in prices.items()
          if p is not None and lo <= p <= hi]
    if not ok:
        return None
    ok.sort()
    return ok[0][2]


def select_price(candles, day: date, select_time: time) -> Optional[float]:
    """Price at select time = open of that minute's candle.

    If that minute had no trade, use the last close before it.
    """
    same = sorted((c for c in candles if c.ts.date() == day), key=lambda c: c.ts)
    for c in same:
        if c.ts.time() == select_time:
            return c.o
    before = [c for c in same if c.ts.time() < select_time]
    return before[-1].c if before else None


# --------------------------------------------------------------------------
# entry
# --------------------------------------------------------------------------
def find_trigger(candles, day: date, ref: float, card: dict):
    """First minute in the entry window whose high reaches the trigger price."""
    trigger = round_tick(ref * (1 + card["trigger_rise_percent"] / 100.0))
    start = parse_hhmm(card["select_time"])
    stop = parse_hhmm(card["last_entry_time"])
    for c in sorted(candles, key=lambda c: c.ts):
        if c.ts.date() != day:
            continue
        t = c.ts.time()
        if t < start or t >= stop:
            continue
        if c.h >= trigger:
            base = c.o if c.o >= trigger else trigger  # gap up: filled at the open
            fill = round_tick(base * (1 + card.get("slippage_percent", 0) / 100.0))
            return {"candle": c, "trigger": trigger, "fill": fill,
                    "strength": c.h / trigger}
    return None


def _trade_record(pos: dict, exit_ts: datetime, exit_px: float, reason: str) -> dict:
    pts = round(exit_px - pos["entry_price"], 2)
    return {
        "entry_date": pos["entry_date"], "side": pos["side"],
        "trading_symbol": pos["trading_symbol"], "strike": pos["strike"],
        "expiry": pos["expiry"], "ref_price": pos["ref_price"],
        "trigger": pos["trigger"], "entry_time": pos["entry_time"],
        "entry_price": pos["entry_price"], "sl": pos["sl"],
        "exit_time": exit_ts.strftime("%Y-%m-%d %H:%M"),
        "exit_price": round(exit_px, 2), "exit_reason": reason,
        "lot_size": pos["lot_size"], "lots": pos["lots"],
        "pnl_points": pts,
        "pnl_rupees": round(pts * pos["lot_size"] * pos["lots"], 2),
    }


def simulate_entry_day(day: date, legs: dict, card: dict) -> dict:
    """Run the rules for one day.

    legs = {"CE": leg_or_None, "PE": leg_or_None}; a leg is a dict with
    key, trading_symbol, strike, expiry (date), lot_size, ref, candles.

    Returns {"status": "no_trade"} | {"status": "closed", "trade": {...}}
            | {"status": "open", "position": {...}}
    """
    hits = []
    info = {"CE": None, "PE": None}   # what each side looked like, for the report
    for side, leg in legs.items():
        if not leg or leg.get("ref") is None:
            continue
        h = find_trigger(leg["candles"], day, leg["ref"], card)
        info[side] = {
            "symbol": leg["trading_symbol"], "strike": leg["strike"],
            "ref": leg["ref"],
            "trigger": round_tick(leg["ref"] * (1 + card["trigger_rise_percent"] / 100.0)),
            "hit_time": h["candle"].ts.strftime("%H:%M") if h else None,
        }
        if h:
            hits.append((h["candle"].ts, -h["strength"], side, h))
    if not hits:
        return {"status": "no_trade", "legs_info": info,
                "reason": "no option rose enough before the entry cut-off"}
    hits.sort(key=lambda x: (x[0], x[1]))  # earliest first; tie -> bigger move
    _, _, side, h = hits[0]
    leg = legs[side]
    entry = h["fill"]
    sl = round_tick(entry * card["sl_percent_of_buy_price"] / 100.0)
    pos = {
        "entry_date": day.isoformat(), "side": side, "key": leg["key"],
        "trading_symbol": leg["trading_symbol"], "strike": leg["strike"],
        "expiry": leg["expiry"].isoformat(), "lot_size": leg["lot_size"],
        "lots": card["lots"], "ref_price": leg["ref"], "trigger": h["trigger"],
        "entry_time": h["candle"].ts.strftime("%Y-%m-%d %H:%M"),
        "entry_price": entry, "sl": sl,
    }
    # stop-loss check on the remaining minutes of the same day
    for c in sorted(leg["candles"], key=lambda c: c.ts):
        if c.ts.date() != day or c.ts <= h["candle"].ts:
            continue
        if c.l <= sl:
            px = c.o if c.o <= sl else sl  # gap down: filled at the open
            return {"status": "closed", "legs_info": info,
                    "trade": _trade_record(pos, c.ts, px, "SL_SAME_DAY")}
    return {"status": "open", "legs_info": info, "position": pos}


# --------------------------------------------------------------------------
# exit on a later day
# --------------------------------------------------------------------------
def resolve_exit(pos: dict, day: date, candles, card: dict) -> Optional[dict]:
    """Close a carried position using the candles of a later trading day.

    Before exit_time the stop-loss is still live. At exit_time we sell at the
    open of that minute. Returns None if that day has no candles (holiday).
    """
    if date.fromisoformat(pos["entry_date"]) >= day:
        return None
    todays = sorted((c for c in candles if c.ts.date() == day), key=lambda c: c.ts)
    if not todays:
        return None
    exit_t = parse_hhmm(card["exit_time"])
    for c in todays:
        if c.ts.time() < exit_t:
            if c.l <= pos["sl"]:
                px = c.o if c.o <= pos["sl"] else pos["sl"]
                return _trade_record(pos, c.ts, px, "SL_NEXT_MORNING")
        else:
            return _trade_record(pos, c.ts, c.o, "TIME_EXIT")
    last = todays[-1]  # no trade at/after exit time (very illiquid)
    return _trade_record(pos, last.ts, last.c, "TIME_EXIT_NO_CANDLE_AT_925")
