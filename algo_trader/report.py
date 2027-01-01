"""Turns the raw paper-trading files into one easy date-wise table (REPORT.md).

    python -m algo_trader.report            # rewrites REPORT.md in the top folder
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

from .version import NAME, VERSION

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
    """One row per trade (a day can have two), or one row for a day with no trade."""
    log = _read_log(state_dir / "daily_log.jsonl")
    closed = defaultdict(list)
    for t in _read_trades(state_dir / "trades.csv"):
        closed[t["entry_date"]].append(t)
    opened = defaultdict(list)
    sf = state_dir / "state.json"
    if sf.exists():
        for p in json.loads(sf.read_text()).get("open", []):
            opened[p["entry_date"]].append(p)

    rows, cum = [], 0.0
    for e in sorted(log, key=lambda x: str(x["day"])):
        day = str(e["day"])[:10]
        legs = e.get("legs") or _legacy_legs(e)
        items = [(int(t.get("trade_no") or 1), "closed", t) for t in closed.get(day, [])]
        items += [(int(p.get("trade_no") or 1), "open", p) for p in opened.get(day, [])]
        items.sort(key=lambda x: x[0])

        def base(first):
            return {"date": day, "expiry": str(e.get("expiry", ""))[:10],
                    "nifty_920": e.get("spot_at_select"),
                    "call": legs.get("CE"), "put": legs.get("PE"),
                    "first_of_day": first, "version": e.get("version", ""),
                    "trade_no": "-", "bought": "", "buy_time": "", "buy_price": None,
                    "sl": None, "result": "No trade", "exit_time": "", "exit_price": None,
                    "pnl_points": None, "pnl_rupees": None, "cumulative": None}

        if not items:
            rows.append(base(True))
            continue
        for i, (n, kind, x) in enumerate(items):
            row = base(i == 0)
            row.update(trade_no=n, bought="Call" if x["side"] == "CE" else "Put",
                       buy_time=_hhmm(x["entry_time"]), sl=float(x["sl"]),
                       buy_price=float(x["entry_price"]))
            if kind == "closed":
                row.update(result=RESULT_TEXT.get(x["exit_reason"], x["exit_reason"]),
                           exit_time=x["exit_time"], exit_price=float(x["exit_price"]),
                           pnl_points=float(x["pnl_points"]),
                           pnl_rupees=float(x["pnl_rupees"]))
                cum += float(x["pnl_rupees"])
                row["cumulative"] = round(cum, 2)
            else:
                row["result"] = "Open (carried to next day)"
            rows.append(row)
    return rows


def _leg_text(leg) -> str:
    if not leg:
        return "none priced 50-70"
    txt = f"{leg['strike']:g} @ {leg['ref']:.2f}" if leg.get("strike") is not None \
        else f"@ {leg['ref']:.2f}"
    if leg.get("trigger") is not None:
        txt += f" (needs {leg['trigger']:.2f}; "
        if not leg.get("hit_time"):
            txt += "not hit)"
        else:
            tail = {"bought": " → bought", "hit, not taken": ", not taken"}.get(
                leg.get("result"), "")
            txt += f"hit {leg['hit_time']}{tail})"
    return txt


def _n(x, fmt="{:.2f}") -> str:
    return "" if x is None or x == "" else fmt.format(x)


def to_markdown(rows: list[dict]) -> str:
    closed = [r for r in rows if r["pnl_rupees"] is not None]
    wins = [r for r in closed if r["pnl_rupees"] > 0]
    total = sum(r["pnl_rupees"] for r in closed)
    still_open = [r for r in rows if r["result"].startswith("Open")]
    days = len({r["date"] for r in rows})
    out = [f"# Paper trading report - Nifty option breakout (card 1)", "",
           f"**{NAME} v{VERSION}**. Paper trading only: no real orders. "
           "Prices are one-minute candles from Upstox.", "",
           f"- Days logged: **{days}**  |  Trades finished: **{len(closed)}**  |  "
           f"Open now: **{len(still_open)}**",
           f"- Winning trades: **{len(wins)}**" +
           (f" ({100 * len(wins) / len(closed):.0f}%)" if closed else ""),
           f"- Total P&L (1 lot, before brokerage and charges): **Rs {total:,.2f}**", ""]
    if not rows:
        return "\n".join(out + ["_No days recorded yet._", ""])
    head = ["Date", "Trade", "Expiry", "Nifty 9:20", "Call (strike @ 9:20 price)",
            "Put (strike @ 9:20 price)", "Bought", "Buy time", "Buy price",
            "Stop-loss", "Result", "Exit time", "Exit price", "P&L Rs", "Total Rs"]
    out.append("| " + " | ".join(head) + " |")
    out.append("|" + "|".join(["---"] * len(head)) + "|")
    by_day = defaultdict(list)
    for r in rows:
        by_day[r["date"]].append(r)
    for day in sorted(by_day, reverse=True):          # newest day first
        for r in by_day[day]:                          # trade 1, then trade 2
            f = r["first_of_day"]
            cells = [r["date"], str(r["trade_no"]),
                     r["expiry"] if f else "",
                     _n(r["nifty_920"], "{:.0f}") if f else "",
                     _leg_text(r["call"]) if f else "",
                     _leg_text(r["put"]) if f else "",
                     r["bought"] or "-", r["buy_time"] or "-", _n(r["buy_price"]),
                     _n(r["sl"]), r["result"], r["exit_time"] or "-",
                     _n(r["exit_price"]), _n(r["pnl_rupees"], "{:,.2f}"),
                     _n(r["cumulative"], "{:,.2f}")]
            out.append("| " + " | ".join(cells) + " |")
    out += ["", "_Each side (Call, Put) trades at most once a day and there is never more "
            "than one open position. After a stop-loss, the other side is bought only if it "
            "crosses its trigger afterwards. Buy price = trigger level (or the open if the "
            "minute opened above it). Total = running total in the order trades were "
            "entered._", ""]
    return "\n".join(out)


CSV_HEAD = ["Date", "Trade", "Expiry", "Nifty 9:20",
            "Call strike", "Call 9:20 price", "Call needs", "Call hit time", "Call outcome",
            "Put strike", "Put 9:20 price", "Put needs", "Put hit time", "Put outcome",
            "Bought", "Buy time", "Buy price", "Stop-loss", "Result",
            "Exit time", "Exit price", "P&L Rs", "Version"]


def _leg_cells(leg) -> list:
    if not leg:
        return ["", "", "", "", "none priced 50-70"]
    outcome = {"bought": "bought", "hit, not taken": "hit, not taken"}.get(
        leg.get("result"), "hit" if leg.get("hit_time") else "not hit")
    strike = leg.get("strike")
    return ["" if strike is None else f"{strike:g}", _n(leg.get("ref")),
            _n(leg.get("trigger")), leg.get("hit_time") or "", outcome]


def to_csv_rows(rows: list[dict]) -> list[list]:
    """Same information as the markdown table, one clean value per column.
    Day details are repeated on every row so the file can be sorted or filtered."""
    out = []
    by_day = defaultdict(list)
    for r in rows:
        by_day[r["date"]].append(r)
    for day in sorted(by_day, reverse=True):          # newest day first
        for r in by_day[day]:
            out.append([r["date"], r["trade_no"], r["expiry"],
                        _n(r["nifty_920"], "{:.0f}")]
                       + _leg_cells(r["call"]) + _leg_cells(r["put"])
                       + [r["bought"] or "-", r["buy_time"] or "-", _n(r["buy_price"]),
                          _n(r["sl"]), r["result"], r["exit_time"] or "-",
                          _n(r["exit_price"]), _n(r["pnl_rupees"]),
                          r["version"] or "older"])
    return out


def _dot(x: float) -> str:
    return "🟢" if x > 0 else "🔴" if x < 0 else "⚪"


def summary_rows(rows: list[dict]) -> list[list]:
    """Two or three lines at the top of the CSV: total now, total before the latest
    finished trade, and the change that trade made."""
    done = [r for r in rows if r["pnl_rupees"] is not None]
    blank = [""] * (len(CSV_HEAD) - 1)

    def line(text, value):
        cells = ["SUMMARY"] + blank
        cells[CSV_HEAD.index("Result")] = text
        cells[CSV_HEAD.index("P&L Rs")] = value
        return cells
    if not done:
        return [line("⚪ No finished trades yet", "")]
    latest = max(done, key=lambda r: (r["exit_time"], r["date"], r["trade_no"]))
    total = round(sum(r["pnl_rupees"] for r in done), 2)
    before = round(total - latest["pnl_rupees"], 2)
    return [line(f"{_dot(total)} Total now", f"{total:.2f}"),
            line(f"{_dot(before)} Before the latest trade", f"{before:.2f}"),
            line(f"{_dot(latest['pnl_rupees'])} Change from the latest trade "
                 f"({latest['date']} {latest['bought']})", f"{latest['pnl_rupees']:+.2f}")]


def write_report(state_dir: Path, out: Path | None = None) -> Path:
    """Write the table as REPORT.csv in the top folder of the repo (next to the
    algo_trader folder). GitHub shows a .csv file as a neat table."""
    path = Path(out) if out else HERE.parent / "REPORT.csv"
    rows = build_rows(Path(state_dir))
    # utf-8-sig so Excel shows the green/red circles correctly
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_HEAD)
        w.writerows(summary_rows(rows))
        w.writerows(to_csv_rows(rows))
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=str(HERE / "paper_data"))
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    print(write_report(Path(a.state_dir), Path(a.out) if a.out else None))
