"""Scenario tests with made-up prices. Run:  python3 -m algo_trader.test_rules"""
import csv
import json
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import engine
from .engine import Candle
from .paper_runner import (process_day, redo_day, _migrate_trades, TRADE_COLUMNS,
                           preview_day)

IST = ZoneInfo("Asia/Kolkata")
CARD = json.loads((Path(__file__).parent / "cards" / "nifty_option_breakout.json").read_text())
D1 = date(2026, 12, 21)   # Monday
D2 = date(2026, 12, 22)   # Tuesday (an expiry day)


def at(day, hh, mm):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST)


def day_candles(day, base, moves=None, start=(9, 15), end=(15, 30)):
    """Flat price 'base' every minute; moves = {(h,m): (o,h,l,c)} overrides."""
    moves = moves or {}
    out, t = [], at(day, *start)
    stop = at(day, *end)
    while t < stop:
        o, h, l, c = moves.get((t.hour, t.minute), (base, base, base, base))
        out.append(Candle(t, o, h, l, c))
        t += timedelta(minutes=1)
    return out


def leg(side, ref, candles, strike=24000):
    return {"key": f"K_{side}", "trading_symbol": f"NIFTY {strike} {side}",
            "strike": strike, "expiry": D2, "lot_size": 65, "ref": ref,
            "candles": candles}


def sim(ce=None, pe=None, card=CARD):
    return engine.simulate_entry_day(D1, {"CE": ce, "PE": pe}, card)


# ---- picking ------------------------------------------------------------
def test_pick_strike():
    p = {24000: 90, 24050: 71, 24100: 62, 24150: 58.5, 24200: 49}
    assert engine.pick_strike(p, 50, 70, 60) == 24150          # 58.5 is closer than 62
    assert engine.pick_strike({1: 80, 2: 45}, 50, 70, 60) is None
    assert engine.pick_strike({1: 58, 2: 62}, 50, 70, 60) == 1  # tie -> cheaper


def test_expiry_rule():
    ex = [date(2026, 12, 22), date(2026, 12, 29)]
    assert engine.pick_expiry(ex, date(2026, 12, 21)) == date(2026, 12, 22)
    assert engine.pick_expiry(ex, date(2026, 12, 22)) == date(2026, 12, 29)  # expiry day


# ---- one trade ----------------------------------------------------------
def test_user_example_call_62_to_93():
    cs = day_candles(D1, 62, {(10, 30): (62, 93, 62, 93)})
    r = sim(leg("CE", 62, cs))
    assert r["status"] == "open" and r["trades"] == []
    p = r["position"]
    assert p["trigger"] == 93.0 and p["entry_price"] == 93.0 and p["sl"] == 46.5
    assert p["trade_no"] == 1


def test_sl_same_day_when_other_side_never_triggers():
    cs = day_candles(D1, 62, {(10, 30): (62, 93, 62, 93), (11, 0): (90, 90, 45, 46)})
    r = sim(leg("CE", 62, cs), leg("PE", 58, day_candles(D1, 58)))
    assert r["status"] == "closed" and len(r["trades"]) == 1 and r["position"] is None
    t = r["trades"][0]
    assert t["exit_reason"] == "SL_SAME_DAY" and t["exit_price"] == 46.5
    assert t["pnl_rupees"] == round((46.5 - 93) * 65, 2)


def test_first_side_wins_while_position_open():
    ce = day_candles(D1, 62, {(11, 0): (62, 95, 62, 95)})
    pe = day_candles(D1, 58, {(10, 0): (58, 90, 58, 90)})
    r = sim(leg("CE", 62, ce), leg("PE", 58, pe))
    assert r["status"] == "open" and r["position"]["side"] == "PE" and r["trades"] == []
    assert r["legs_info"]["CE"]["result"] == "hit, not taken"
    assert r["legs_info"]["PE"]["result"] == "bought"


def test_no_trade_and_cutoff():
    assert sim(leg("CE", 62, day_candles(D1, 62)))["status"] == "no_trade"
    late = day_candles(D1, 62, {(15, 25): (62, 100, 62, 100)})   # exactly the cut-off
    assert sim(leg("CE", 62, late))["status"] == "no_trade"
    ok = day_candles(D1, 62, {(15, 24): (62, 100, 62, 100)})     # one minute earlier
    assert sim(leg("CE", 62, ok))["status"] == "open"


def test_gap_up_fill_at_open():
    cs = day_candles(D1, 62, {(10, 30): (100, 105, 99, 102)})
    p = sim(leg("CE", 62, cs))["position"]
    assert p["entry_price"] == 100.0 and p["sl"] == 50.0


# ---- NEW in v1.3: the other side after a stop-loss -----------------------
def _dec30_like():
    # Call: needs 93, hit 9:38, stop-loss at 10:56.  Put: needs 87, hit 11:07.
    ce = day_candles(D1, 62, {(9, 38): (62, 93, 62, 93), (10, 56): (90, 90, 45, 46)})
    pe = day_candles(D1, 58, {(11, 7): (58, 90, 58, 90)})
    return ce, pe


def test_put_is_bought_after_call_stop_loss():
    ce, pe = _dec30_like()
    r = sim(leg("CE", 62, ce), leg("PE", 58, pe))
    assert r["status"] == "open"
    assert [t["side"] for t in r["trades"]] == ["CE"] and r["trades"][0]["trade_no"] == 1
    p = r["position"]
    assert p["side"] == "PE" and p["trade_no"] == 2
    assert p["entry_price"] == 87.0 and p["sl"] == 43.5 and p["entry_time"].endswith("11:07")


def test_second_trade_stop_loss_ends_the_day():
    ce, pe = _dec30_like()
    pe = day_candles(D1, 58, {(11, 7): (58, 90, 58, 90), (12, 0): (80, 80, 40, 41)})
    r = sim(leg("CE", 62, ce), leg("PE", 58, pe))
    assert r["status"] == "closed" and r["position"] is None
    assert [t["side"] for t in r["trades"]] == ["CE", "PE"]
    assert r["trades"][1]["exit_price"] == 43.5 and r["trades"][1]["trade_no"] == 2


def test_no_chasing_when_other_side_was_already_above_trigger():
    ce, _ = _dec30_like()
    stay_above = {(h, m): (100, 100, 100, 100) for h in range(10, 15) for m in range(60)}
    pe = day_candles(D1, 58, stay_above)      # crossed at 10:00 and never came back down
    r = sim(leg("CE", 62, ce), leg("PE", 58, pe))
    assert r["status"] == "closed" and len(r["trades"]) == 1 and r["position"] is None
    assert r["legs_info"]["PE"]["result"] == "hit, not taken"


def test_other_side_can_be_switched_off_in_the_card():
    ce, pe = _dec30_like()
    card = dict(CARD, allow_other_side_after_sl=False)
    r = sim(leg("CE", 62, ce), leg("PE", 58, pe), card)
    assert r["status"] == "closed" and r["position"] is None and len(r["trades"]) == 1


# ---- next day ---------------------------------------------------------
def _open_pos():
    cs = day_candles(D1, 62, {(10, 30): (62, 93, 62, 93)})
    return sim(leg("CE", 62, cs))["position"]


def test_next_day_time_exit_925():
    pos = _open_pos()
    nxt = day_candles(D2, 80, {(9, 25): (77, 79, 75, 78)})
    t = engine.resolve_exit(pos, D2, nxt, CARD)
    assert t["exit_reason"] == "TIME_EXIT" and t["exit_price"] == 77 and t["exit_time"].endswith("09:25")


def test_next_morning_sl_and_gap_down():
    pos = _open_pos()
    hit = engine.resolve_exit(pos, D2, day_candles(D2, 80, {(9, 18): (80, 80, 44, 50)}), CARD)
    assert hit["exit_reason"] == "SL_NEXT_MORNING" and hit["exit_price"] == 46.5
    gap = engine.resolve_exit(pos, D2, day_candles(D2, 40), CARD)      # opens below SL
    assert gap["exit_reason"] == "SL_NEXT_MORNING" and gap["exit_price"] == 40
    late = engine.resolve_exit(pos, D2, day_candles(D2, 80, {(9, 40): (80, 80, 10, 20)}), CARD)
    assert late["exit_reason"] == "TIME_EXIT"    # a dip after 9:25 must not count


def test_holiday_returns_none():
    assert engine.resolve_exit(_open_pos(), D2, [], CARD) is None


# ---- end-to-end with a fake Upstox -------------------------------------
class FakeAPI:
    """Nifty at 24000. Call price falls with strike; put price falls as strike falls."""
    def __init__(self, scenario):
        self.sc = scenario

    def load_options(self, underlying):
        out = []
        for exp in (date(2026, 12, 22), date(2026, 12, 29)):
            for k in range(23000, 25001, 50):
                for t in ("CE", "PE"):
                    out.append({"key": f"{t}_{exp}_{k}", "symbol": f"NIFTY {k} {t} {exp}",
                                "type": t, "strike": float(k), "expiry": exp, "lot_size": 65})
        return out

    def price(self, t, k):
        dist = (k - 24000) if t == "CE" else (24000 - k)
        return max(2.0, round(220 * 0.9965 ** max(dist, 0) if dist > 0 else 220 - dist * 0.5, 2))

    def candles(self, key, day):
        if key.startswith("NSE_INDEX"):
            return day_candles(day, 24000)
        t, exp, k = key.split("_")
        if day.weekday() >= 5 or day > date(2026, 12, 23):
            return []
        return self.sc(t, exp, int(k), self.price(t, int(k)), day)


def scenario_trade_then_sl(t, exp, k, base, day):
    mv = {}
    if t == "CE" and day == D1 and exp == "2026-12-22":
        mv = {(10, 30): (base, base * 1.6, base, base * 1.6),
              (13, 0): (base * 1.5, base * 1.5, base * 0.4, base * 0.45)}
    return day_candles(day, base, mv)


def scenario_two_trades(t, exp, k, base, day):
    mv = {}
    if day == D1 and exp == "2026-12-22":
        if t == "CE":
            mv = {(10, 30): (base, base * 1.6, base, base * 1.6),
                  (11, 0): (base * 1.5, base * 1.5, base * 0.4, base * 0.45)}
        else:
            mv = {(12, 0): (base, base * 1.6, base, base * 1.6)}
    return day_candles(day, base, mv)


def scenario_carry(t, exp, k, base, day):
    mv = {}
    if t == "PE" and day == D1 and exp == "2026-12-22":
        mv = {(11, 0): (base, base * 1.55, base, base * 1.55)}
    if t == "PE" and day == D2 and exp == "2026-12-22":
        mv = {(9, 25): (base * 1.4, base * 1.4, base * 1.3, base * 1.3)}
    return day_candles(day, base * (1.5 if day == D2 else 1.0), mv)


def _read(sd, name):
    return (sd / name).read_text().strip().splitlines()


def test_end_to_end_sl_day_then_new_expiry_next_day():
    with tempfile.TemporaryDirectory() as td:
        sd = Path(td)
        api = FakeAPI(scenario_trade_then_sl)
        s1 = process_day(api, D1, CARD, sd)
        assert s1["entry"] == "closed", s1
        rows = _read(sd, "trades.csv")
        assert len(rows) == 2 and "SL_SAME_DAY" in rows[1]           # header + ONE trade
        log = [json.loads(l) for l in _read(sd, "daily_log.jsonl")]
        assert log[0]["expiry"] == "2026-12-22" and log[0]["version"]
        for side in ("CE", "PE"):
            assert 50 <= log[0]["legs"][side]["ref"] <= 70, log[0]["legs"][side]
        assert log[0]["legs"]["CE"]["hit_time"] == "10:30"
        assert log[0]["legs"]["PE"]["hit_time"] is None
        from .report import build_rows, to_markdown
        rows_ = build_rows(sd)
        assert rows_[0]["result"] == "Stop-loss hit (same day)" and rows_[0]["bought"] == "Call"
        assert rows_[0]["cumulative"] == rows_[0]["pnl_rupees"] < 0
        md = to_markdown(rows_)
        assert "Stop-loss hit (same day)" in md and "hit 10:30 → bought" in md and "not hit" in md
        assert f"v{__import__('algo_trader.version', fromlist=['x']).VERSION}" in md
        assert process_day(api, D1, CARD, sd)["entry"] == "already processed"
        process_day(api, D2, CARD, sd)                                # expiry day
        log = [json.loads(l) for l in _read(sd, "daily_log.jsonl")]
        assert log[1]["expiry"] == "2026-12-29"                       # expiry day -> NEXT expiry


def test_end_to_end_second_trade_and_redo():
    from .report import build_rows, to_markdown
    with tempfile.TemporaryDirectory() as td:
        sd = Path(td)
        api = FakeAPI(scenario_two_trades)
        assert process_day(api, D1, CARD, sd)["entry"] == "open"
        assert len(_read(sd, "trades.csv")) == 2                      # header + Call SL trade
        st = json.loads((sd / "state.json").read_text())
        assert len(st["open"]) == 1 and st["open"][0]["side"] == "PE" and st["open"][0]["trade_no"] == 2
        rows = build_rows(sd)
        assert [r["trade_no"] for r in rows] == [1, 2]
        assert rows[0]["first_of_day"] and not rows[1]["first_of_day"]
        assert rows[1]["result"].startswith("Open")
        md = to_markdown(rows)
        assert "hit 12:00 → bought" in md and md.count("| 2026-12-21 |") == 2
        # recompute the same day: no duplicates
        redo_day(sd, D1)
        assert not (sd / "trades.csv").read_text().strip().splitlines()[1:]
        assert process_day(api, D1, CARD, sd)["entry"] == "open"
        assert len(_read(sd, "trades.csv")) == 2
        assert len(json.loads((sd / "state.json").read_text())["open"]) == 1
        assert len(_read(sd, "daily_log.jsonl")) == 1


def test_end_to_end_carry_and_925_exit():
    with tempfile.TemporaryDirectory() as td:
        sd = Path(td)
        api = FakeAPI(scenario_carry)
        assert process_day(api, D1, CARD, sd)["entry"] == "open"
        st = json.loads((sd / "state.json").read_text())
        assert len(st["open"]) == 1 and st["open"][0]["side"] == "PE"
        s2 = process_day(api, D2, CARD, sd)
        assert s2["closed_carried"] == 1
        rows = _read(sd, "trades.csv")
        assert len(rows) == 2 and "TIME_EXIT" in rows[1]
        assert json.loads((sd / "state.json").read_text())["open"] == []


def test_old_trades_file_is_upgraded():
    with tempfile.TemporaryDirectory() as td:
        sd = Path(td)
        old_cols = [c for c in TRADE_COLUMNS if c != "trade_no"]
        with (sd / "trades.csv").open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=old_cols)
            w.writeheader()
            w.writerow({c: "x" for c in old_cols} | {"entry_date": "2026-12-28"})
        _migrate_trades(sd)
        header = (sd / "trades.csv").read_text().splitlines()[0].split(",")
        assert header == TRADE_COLUMNS
        rows = list(csv.DictReader((sd / "trades.csv").open(newline="")))
        assert rows[0]["trade_no"] == "1" and rows[0]["entry_date"] == "2026-12-28"


# ---- report ------------------------------------------------------------
def test_report_open_position_and_old_log_format():
    from .report import build_rows, to_markdown
    with tempfile.TemporaryDirectory() as td:
        sd = Path(td)
        old = {"day": "2026-12-28", "expiry": "2026-12-29", "spot_at_select": 26100.0,
               "call": {"trading_symbol": "NIFTY 26500 CE 29 DEC 26", "ref": 61.5},
               "put": {"trading_symbol": "NIFTY 25700 PE 29 DEC 26", "ref": 55.0},
               "status": "open"}
        (sd / "daily_log.jsonl").write_text(json.dumps(old) + "\n")
        (sd / "state.json").write_text(json.dumps({"processed_days": ["2026-12-28"], "open": [{
            "entry_date": "2026-12-28", "side": "PE", "entry_time": "2026-12-28 11:02",
            "entry_price": 82.5, "sl": 41.25}]}))
        rows = build_rows(sd)
        assert rows[0]["result"].startswith("Open") and rows[0]["bought"] == "Put"
        assert rows[0]["call"]["strike"] == 26500 and rows[0]["buy_time"] == "11:02"
        assert "26500 @ 61.50" in to_markdown(rows)


def test_report_written_to_chosen_place():
    from .report import write_report, HERE as PKG
    with tempfile.TemporaryDirectory() as td:
        out = write_report(Path(td), Path(td) / "REPORT.csv")
        assert out.exists() and out.name == "REPORT.csv"
    assert (PKG.parent / "REPORT.csv") != (PKG / "paper_data" / "REPORT.csv")


def test_csv_report_two_trades_and_summary():
    from .report import write_report, CSV_HEAD
    with tempfile.TemporaryDirectory() as td:
        sd = Path(td)
        process_day(FakeAPI(scenario_two_trades), D1, CARD, sd)
        out = write_report(sd, sd / "REPORT.csv")
        allrows = list(csv.DictReader(out.open(newline="", encoding="utf-8-sig")))
        assert list(allrows[0].keys()) == CSV_HEAD and "Total Rs" not in CSV_HEAD
        summ = [r for r in allrows if r["Date"] == "SUMMARY"]
        rows = [r for r in allrows if r["Date"] != "SUMMARY"]
        assert allrows[:3] == summ and len(summ) == 3 and len(rows) == 2
        pnl = float(rows[0]["P&L Rs"])
        assert pnl < 0
        assert summ[0]["Result"] == "🔴 Total now" and float(summ[0]["P&L Rs"]) == pnl
        assert summ[1]["Result"] == "⚪ Before the latest trade" and float(summ[1]["P&L Rs"]) == 0
        assert summ[2]["Result"].startswith("🔴 Change") and float(summ[2]["P&L Rs"]) == pnl
        r1, r2 = rows
        assert (r1["Trade"], r2["Trade"]) == ("1", "2")
        assert r1["Bought"] == "Call" and r2["Bought"] == "Put"
        assert r1["Result"] == "Stop-loss hit (same day)" and r2["Result"].startswith("Open")
        assert r1["Put hit time"] == "12:00" and r1["Put outcome"] == "bought"
        assert r2["Date"] == r1["Date"] and r2["Exit price"] == ""


def test_summary_is_total_and_before_latest_trade():
    from .report import summary_rows, CSV_HEAD
    def r(day, n, ex, pnl):
        return {"date": day, "trade_no": n, "exit_time": ex, "pnl_rupees": pnl, "bought": "Call"}
    rows = [r("2026-12-28", 1, "2026-12-29 09:25", -2772.25),
            r("2026-12-29", 1, "2026-12-30 09:15", -3152.5),
            r("2026-12-30", 1, "2026-12-30 10:56", -2756.0),
            r("2026-12-30", 2, "2026-12-31 09:25", 7036.25),
            r("2026-12-31", 1, "", None)]                       # still open
    s = summary_rows(rows)
    vals = [x for line in s for x in line if x not in ("", "SUMMARY")]
    assert "-1644.50" in vals and "-8680.75" in vals and "+7036.25" in vals
    assert any("🟢 Change" in str(x) for x in vals) and any("🔴 Total now" in str(x) for x in vals)
    assert "No finished" in summary_rows([])[0][CSV_HEAD.index("Result")]


def test_preview_shows_only_the_two_strikes_and_saves_nothing():
    with tempfile.TemporaryDirectory() as td:
        txt = preview_day(FakeAPI(scenario_two_trades), D1, CARD)
        lines = txt.splitlines()
        assert len(lines) == 3 and lines[1].startswith("CALL:") and lines[2].startswith("PUT")
        assert "24350" in lines[1] and "23650" in lines[2]
        assert "trigger" not in txt and "Trade" not in txt
        assert list(Path(td).iterdir()) == []


def test_report_with_no_data():
    from .report import to_markdown, build_rows
    with tempfile.TemporaryDirectory() as td:
        assert "No days recorded yet" in to_markdown(build_rows(Path(td)))


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f()
        print("PASS", f.__name__)
    print(f"ALL {len(fns)} PASS")
