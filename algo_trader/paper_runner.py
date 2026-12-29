"""Daily paper-trading run for strategy card #1. Sends NO orders.

Run once a day after the market closes (the GitHub workflow does this at 3:45 PM):
  1. finish any carried position whose exit day has come,
  2. replay today's rules on today's 1-minute candles and log the result.

    python -m algo_trader.paper_runner               # today
    python -m algo_trader.paper_runner --date 2026-12-21
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import engine

IST = ZoneInfo("Asia/Kolkata")
HERE = Path(__file__).parent
MAX_SCAN = 150  # safety cap on strikes looked at per side

TRADE_COLUMNS = ["entry_date", "side", "trading_symbol", "strike", "expiry",
                 "ref_price", "trigger", "entry_time", "entry_price", "sl",
                 "exit_time", "exit_price", "exit_reason", "lot_size", "lots",
                 "pnl_points", "pnl_rupees"]


def _load_state(d: Path) -> dict:
    f = d / "state.json"
    if f.exists():
        return json.loads(f.read_text())
    return {"open": [], "processed_days": []}


def _save_state(d: Path, st: dict):
    (d / "state.json").write_text(json.dumps(st, indent=2))


def _append_trade(d: Path, trade: dict):
    f = d / "trades.csv"
    new = not f.exists()
    with f.open("a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=TRADE_COLUMNS)
        if new:
            w.writeheader()
        w.writerow({k: trade.get(k, "") for k in TRADE_COLUMNS})


def _log(d: Path, entry: dict):
    with (d / "daily_log.jsonl").open("a") as fh:
        fh.write(json.dumps(entry, default=str) + "\n")


def _scan_side(api, by_strike: dict, atm: float, side: str, day: date,
               card: dict, cache: dict) -> dict:
    """Walk outward from the money, stop once prices fall below the band."""
    strikes = sorted(by_strike)
    if side == "CE":
        order = [k for k in strikes if k >= atm]
    else:
        order = sorted((k for k in strikes if k <= atm), reverse=True)
    sel = engine.parse_hhmm(card["select_time"])
    prices = {}
    for k in order[:MAX_SCAN]:
        c = by_strike[k]
        cs = api.candles(c["key"], day)
        cache[c["key"]] = cs
        ref = engine.select_price(cs, day, sel)
        prices[k] = ref
        if ref is not None and ref < card["price_band_low"]:
            break
    return prices


def process_day(api, day: date, card: dict, state_dir: Path) -> dict:
    state_dir.mkdir(parents=True, exist_ok=True)
    state = _load_state(state_dir)
    summary = {"day": day.isoformat(), "closed_carried": 0, "entry": None}

    # needed for step 1 and 2
    contracts = api.load_options(card["underlying"])

    # 1) finish carried positions --------------------------------------
    still_open = []
    for pos in state["open"]:
        if date.fromisoformat(pos["entry_date"]) >= day:
            still_open.append(pos)
            continue
        cs = api.candles(pos["key"], day)
        trade = engine.resolve_exit(pos, day, cs, card)
        if trade is None:
            print(f"  position {pos['trading_symbol']} still open (no candles on {day})")
            still_open.append(pos)
        else:
            _append_trade(state_dir, trade)
            summary["closed_carried"] += 1
            print(f"  closed {trade['trading_symbol']}: {trade['exit_reason']} "
                  f"@ {trade['exit_price']} (P&L Rs {trade['pnl_rupees']})")
    state["open"] = still_open

    # 2) today's entry ---------------------------------------------------
    if day.isoformat() in state["processed_days"]:
        summary["entry"] = "already processed"
    elif day.weekday() >= 5:
        summary["entry"] = "weekend"
    else:
        idx = api.candles(card["index_key"], day)
        spot = engine.select_price(idx, day, engine.parse_hhmm(card["select_time"]))
        if spot is None:
            summary["entry"] = "no market data (holiday?)"
        else:
            expiry = engine.pick_expiry({c["expiry"] for c in contracts}, day)
            if expiry is None:
                raise RuntimeError("no future expiry found in the instruments file")
            step = 50.0
            atm = round(spot / step) * step
            legs, cache, scans = {}, {}, {}
            for side in ("CE", "PE"):
                by_strike = {c["strike"]: c for c in contracts
                             if c["type"] == side and c["expiry"] == expiry}
                prices = _scan_side(api, by_strike, atm, side, day, card, cache)
                scans[side] = len([p for p in prices.values() if p is not None])
                k = engine.pick_strike(prices, card["price_band_low"],
                                       card["price_band_high"], card["target_price"])
                if k is None:
                    legs[side] = None
                    continue
                c = by_strike[k]
                legs[side] = {"key": c["key"], "trading_symbol": c["symbol"],
                              "strike": k, "expiry": expiry, "lot_size": c["lot_size"],
                              "ref": prices[k], "candles": cache[c["key"]]}
            res = engine.simulate_entry_day(day, legs, card)
            summary["entry"] = res["status"]
            if res["status"] == "closed":
                _append_trade(state_dir, res["trade"])
            elif res["status"] == "open":
                state["open"].append(res["position"])
            state["processed_days"].append(day.isoformat())
            _log(state_dir, {
                "day": day, "spot_at_select": spot, "atm": atm, "expiry": expiry,
                "strikes_scanned": scans,
                "legs": res.get("legs_info"),
                "outcome": res.get("trade") or res.get("position") or res.get("reason"),
                "status": res["status"],
            })
            print(f"  {day}: {res['status']}")
    _save_state(state_dir, state)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="YYYY-MM-DD (default: today, India time)")
    ap.add_argument("--card", default=str(HERE / "cards" / "nifty_option_breakout.json"))
    ap.add_argument("--state-dir", default=str(HERE / "paper_data"))
    a = ap.parse_args(argv)
    card = json.loads(Path(a.card).read_text())
    now = datetime.now(IST)
    day = date.fromisoformat(a.date) if a.date else now.date()
    if day == now.date() and (now.hour, now.minute) < (15, 35):
        print("Market is still open. Run this after 3:35 PM India time.")
        return 0
    from .upstox_data import UpstoxData, TokenError
    try:
        api = UpstoxData()
    except TokenError as e:
        print(f"ERROR: {e}")
        return 1
    print(f"Paper trader - {card['name']} - {day}")
    process_day(api, day, card, Path(a.state_dir))
    try:  # the table is a convenience; never let it hide a successful run
        from .report import write_report
        print(f"Report written: {write_report(Path(a.state_dir))}")
    except Exception as e:  # noqa: BLE001
        print(f"(report skipped: {type(e).__name__}: {e})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
