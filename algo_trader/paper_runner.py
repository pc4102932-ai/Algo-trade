"""Daily paper-trading run for strategy card #1. Sends NO orders.

Run once a day after the market closes (the GitHub workflow does this at 3:45 PM):
  1. finish any carried position whose exit day has come,
  2. replay today's rules on today's 1-minute candles and log the result.

    python -m algo_trader.paper_runner                  # today
    python -m algo_trader.paper_runner --date 2026-12-21
    python -m algo_trader.paper_runner --date "2026-12-30 redo"   # recompute that day
    python -m algo_trader.paper_runner --date preview             # view only, any time
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import engine
from .version import NAME, VERSION

IST = ZoneInfo("Asia/Kolkata")
HERE = Path(__file__).parent
MAX_SCAN = 150  # safety cap on strikes looked at per side

TRADE_COLUMNS = ["entry_date", "trade_no", "side", "trading_symbol", "strike", "expiry",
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


def _read_trades_file(f: Path):
    with f.open(newline="") as fh:
        r = csv.DictReader(fh)
        return list(r.fieldnames or []), list(r)


def _write_trades_file(f: Path, rows: list):
    with f.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=TRADE_COLUMNS)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in TRADE_COLUMNS})


def _migrate_trades(d: Path):
    """Upgrade an older trades.csv (no trade_no column) in place."""
    f = d / "trades.csv"
    if not f.exists():
        return
    header, rows = _read_trades_file(f)
    if header == TRADE_COLUMNS:
        return
    for row in rows:
        row.setdefault("trade_no", "1")
        if not row.get("trade_no"):
            row["trade_no"] = "1"
    _write_trades_file(f, rows)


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


def redo_day(d: Path, day: date):
    """Forget what was recorded for the ENTRY side of one day so it can be recomputed."""
    iso = day.isoformat()
    f = d / "daily_log.jsonl"
    if f.exists():
        keep = [ln for ln in f.read_text().splitlines()
                if ln.strip() and str(json.loads(ln).get("day"))[:10] != iso]
        f.write_text("".join(ln + "\n" for ln in keep))
    _migrate_trades(d)
    t = d / "trades.csv"
    if t.exists():
        _, rows = _read_trades_file(t)
        _write_trades_file(t, [r for r in rows if r.get("entry_date") != iso])
    st = _load_state(d)
    st["open"] = [p for p in st["open"] if p["entry_date"] != iso]
    st["processed_days"] = [x for x in st["processed_days"] if x != iso]
    _save_state(d, st)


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


def _pick_legs(api, contracts, day: date, card: dict, spot: float):
    """Choose the expiry and the Call/Put strikes for this day. Used by the daily run
    and by the view-only preview."""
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
    return expiry, atm, legs, scans


def preview_day(api, day: date, card: dict) -> str:
    """View-only: today's picks and how they stand right now. Saves NOTHING."""
    idx = api.candles(card["index_key"], day)
    spot = engine.select_price(idx, day, engine.parse_hhmm(card["select_time"]))
    if spot is None:
        return "No 9:20 price yet (before 9:21 AM, a holiday, or no data)."
    contracts = api.load_options(card["underlying"])
    expiry, atm, legs, _ = _pick_legs(api, contracts, day, card, spot)
    res = engine.simulate_entry_day(day, legs, card)
    last = idx[-1].ts.strftime("%H:%M") if idx else "?"
    out = [f"Preview for {day} (data up to {last} IST). View only: nothing is saved.",
           f"Nifty at 9:20: {spot:.0f}   Expiry used: {expiry}", ""]
    for side, name in (("CE", "CALL"), ("PE", "PUT")):
        L = legs.get(side)
        if not L:
            out.append(f"{name}: no option priced {card['price_band_low']}-"
                       f"{card['price_band_high']}")
            continue
        info = res["legs_info"].get(side) or {}
        cs = L["candles"]
        now_p = cs[-1].c if cs else float("nan")
        hi = max((c.h for c in cs if c.ts.strftime("%H:%M") >= card["select_time"]),
                 default=float("nan"))
        trig = info.get("trigger")
        out.append(f"{name}: strike {L['strike']:g}  ({L['trading_symbol']})")
        out.append(f"   9:20 price {L['ref']:.2f}  | buy trigger {trig:.2f}  | "
                   f"price now {now_p:.2f}  | day high so far {hi:.2f}")
        out.append("   " + ("trigger not reached yet" if not info.get("hit_time") else
                            f"trigger reached at {info['hit_time']} ({info.get('result')})"))
    out.append("")
    for t in res["trades"]:
        out.append(f"Trade {t['trade_no']}: {t['side']} bought {t['entry_time'][-5:]} @ "
                   f"{t['entry_price']}, {t['exit_reason']} @ {t['exit_price']} "
                   f"(P&L Rs {t['pnl_rupees']})")
    p = res["position"]
    if p:
        out.append(f"Trade {p['trade_no']}: {p['side']} bought {p['entry_time'][-5:]} @ "
                   f"{p['entry_price']}, stop-loss {p['sl']}. Still open.")
    if not res["trades"] and not p:
        out.append("No trade so far.")
    return "\n".join(out)


def process_day(api, day: date, card: dict, state_dir: Path) -> dict:
    state_dir.mkdir(parents=True, exist_ok=True)
    _migrate_trades(state_dir)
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

    # 2) today's entries ---------------------------------------------------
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
            expiry, atm, legs, scans = _pick_legs(api, contracts, day, card, spot)
            res = engine.simulate_entry_day(day, legs, card)
            summary["entry"] = res["status"]
            for t in res["trades"]:
                _append_trade(state_dir, t)
            if res["position"]:
                state["open"].append(res["position"])
            state["processed_days"].append(day.isoformat())
            _log(state_dir, {
                "day": day, "version": VERSION, "spot_at_select": spot, "atm": atm,
                "expiry": expiry, "strikes_scanned": scans,
                "legs": res["legs_info"], "status": res["status"],
                "trades": len(res["trades"]) + (1 if res["position"] else 0),
                "reason": res.get("reason"),
            })
            print(f"  {day}: {res['status']} ({len(res['trades'])} closed, "
                  f"{'1 open' if res['position'] else 'none open'})")
    _save_state(state_dir, state)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help='YYYY-MM-DD, or "YYYY-MM-DD redo" to recompute '
                                   "that day (default: today, India time)")
    ap.add_argument("--card", default=str(HERE / "cards" / "nifty_option_breakout.json"))
    ap.add_argument("--state-dir", default=str(HERE / "paper_data"))
    a = ap.parse_args(argv)
    card = json.loads(Path(a.card).read_text())
    now = datetime.now(IST)
    parts = (a.date or "").split()
    preview = bool(parts) and parts[0].lower() == "preview"
    if preview:
        parts = []
    redo = len(parts) > 1 and parts[1].lower() == "redo"
    day = date.fromisoformat(parts[0]) if parts else now.date()
    if not preview and day == now.date() and (now.hour, now.minute) < (15, 35):
        print("Market is still open. Run this after 3:35 PM India time.")
        return 0
    from .upstox_data import UpstoxData, TokenError
    try:
        api = UpstoxData()
    except TokenError as e:
        print(f"ERROR: {e}")
        return 1
    print(f"{NAME} v{VERSION} - {card['name']} - {day}" + (" (redo)" if redo else "")
          + (" (preview)" if preview else ""))
    if preview:
        text = preview_day(api, day, card)
        print(text)
        summ = os.environ.get("GITHUB_STEP_SUMMARY")
        if summ:  # also show it on the run page
            with open(summ, "a") as fh:
                fh.write("```\n" + text + "\n```\n")
        return 0
    state_dir = Path(a.state_dir)
    if redo:
        state_dir.mkdir(parents=True, exist_ok=True)
        redo_day(state_dir, day)
    process_day(api, day, card, state_dir)
    try:  # the table is a convenience; never let it hide a successful run
        from .report import write_report
        print(f"Report written: {write_report(state_dir)}")
    except Exception as e:  # noqa: BLE001
        print(f"(report skipped: {type(e).__name__}: {e})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
