"""Turns the raw paper-trading files into one easy date-wise table (REPORT.md).

    python -m algo_trader.report            # rewrites paper_data/REPORT.md
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

HERE = Path(__file__).parent

RESULT_TEXT = {
    "SL_SAME_DAY": "Stop-loss hit (same day)",
    "SL_NEXT_MORNING": "Stop-loss hit (next morning)",
    "TIME_EXIT": "Sold at 9:25 next day",
    "TIME_EXIT_NO_CANDLE_AT_925": "Sold next day (no trade at 9:25)",
}


def _read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def _read_trades(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def _legacy_legs(e: dict) -> dict:
    """Older log lines only had call/put symbol and 9:20 price."""
    out = {"CE": None, "PE": None}
    for key, side in (("call", "CE"), ("put", "PE")):
        d = e.get(key)
        if d:
            parts = str(d.get("trading_symbol", "")).split()
            try:
                strike = float(parts[1])
            except (IndexError, ValueError):
                strike = None
            out[side] = {"strike": strike, "ref": d.get("ref"),
                         "trigger": None, "hit_time": None}
    return out


def _hhmm(s) -> str:
    s = str(s or "")
    return s[-5:] if len(s) >= 5 else s


def build_rows(state_dir: Path) -> list[dict]:
    log = _read_log(state_dir / "daily_log.jsonl")
    trades = {t["entry_date"]: t for t in _read_trades(state_dir / "trades.csv")}
    sf = state_dir / "state.json"
    open_pos = {}
    if sf.exists():
        open_pos = {p["entry_date"]: p for p in json.loads(sf.read_text()).get("open", [])}
    rows, cum = [], 0.0
    for e in sorted(log, key=lambda x: str(x["day"])):
        day = str(e["day"])[:10]
        legs = e.get("legs") or _legacy_legs(e)
        row = {
            "date": day, "expiry": str(e.get("expiry", ""))[:10],
            "nifty_920": e.get("spot_at_select"),
            "call": legs.get("CE"), "put": legs.get("PE"),
            "bought": "", "buy_time": "", "buy_price": None, "sl": None,
            "result": "No trade", "exit_time": "", "exit_price": None,
            "pnl_points": None, "pnl_rupees": None, "cumulative": None,
        }
        t, p = trades.get(day), open_pos.get(day)
        if t:
            row.update(bought="Call" if t["side"] == "CE" else "Put",
                       buy_time=_hhmm(t["entry_time"]), buy_price=float(t["entry_price"]),
                       sl=float(t["sl"]),
                       result=RESULT_TEXT.get(t["exit_reason"], t["exit_reason"]),
                       exit_time=t["exit_time"], exit_price=float(t["exit_price"]),
                       pnl_points=float(t["pnl_points"]), pnl_rupees=float(t["pnl_rupees"]))
            cum += float(t["pnl_rupees"])
            row["cumulative"] = round(cum, 2)
        elif p:
            row.update(bought="Call" if p["side"] == "CE" else "Put",
                       buy_time=_hhmm(p["entry_time"]), buy_price=p["entry_price"],
                       sl=p["sl"], result="Open (carried to next day)")
        rows.append(row)
    return rows


def _leg_text(leg) -> str:
    if not leg:
        return "none priced 50-70"
    txt = f"{leg['strike']:g} @ {leg['ref']:.2f}" if leg.get("strike") is not None \
        else f"@ {leg['ref']:.2f}"
    if leg.get("trigger") is not None:
        txt += f" (needs {leg['trigger']:.2f}; " + \
               (f"hit {leg['hit_time']})" if leg.get("hit_time") else "not hit)")
    return txt


def _n(x, fmt="{:.2f}") -> str:
    return "" if x is None or x == "" else fmt.format(x)


def to_markdown(rows: list[dict]) -> str:
    closed = [r for r in rows if r["pnl_rupees"] is not None]
    wins = [r for r in closed if r["pnl_rupees"] > 0]
    total = sum(r["pnl_rupees"] for r in closed)
    still_open = [r for r in rows if r["result"].startswith("Open")]
    out = ["# Paper trading report - Nifty option breakout (card 1)", "",
           "Paper trading only: no real orders. Prices are one-minute candles from Upstox.", "",
           f"- Days logged: **{len(rows)}**  |  Trades finished: **{len(closed)}**  |  "
           f"Open now: **{len(still_open)}**",
           f"- Winning trades: **{len(wins)}**" +
           (f" ({100 * len(wins) / len(closed):.0f}%)" if closed else ""),
           f"- Total P&L (1 lot, before brokerage and charges): **Rs {total:,.2f}**", ""]
    if not rows:
        return "\n".join(out + ["_No days recorded yet._", ""])
    head = ["Date", "Expiry", "Nifty 9:20", "Call (strike @ 9:20 price)",
            "Put (strike @ 9:20 price)", "Bought", "Buy time", "Buy price",
            "Stop-loss", "Result", "Exit time", "Exit price", "P&L Rs", "Total Rs"]
    out.append("| " + " | ".join(head) + " |")
    out.append("|" + "|".join(["---"] * len(head)) + "|")
    for r in reversed(rows):  # newest day first
        cells = [r["date"], r["expiry"], _n(r["nifty_920"], "{:.0f}"),
                 _leg_text(r["call"]), _leg_text(r["put"]), r["bought"] or "-",
                 r["buy_time"] or "-", _n(r["buy_price"]), _n(r["sl"]), r["result"],
                 r["exit_time"] or "-", _n(r["exit_price"]), _n(r["pnl_rupees"], "{:,.2f}"),
                 _n(r["cumulative"], "{:,.2f}")]
        out.append("| " + " | ".join(cells) + " |")
    out += ["", "_Buy price = trigger level (or the open if the minute opened above it). "
            "Exit time of a day's trade is on the following trading day unless the "
            "stop-loss hit the same day._", ""]
    return "\n".join(out)


def write_report(state_dir: Path) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "REPORT.md"
    path.write_text(to_markdown(build_rows(state_dir)))
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=str(HERE / "paper_data"))
    print(write_report(Path(ap.parse_args().state_dir)))
