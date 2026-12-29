"""Scenario tests with made-up prices. Run:  python3 -m algo_trader.test_rules"""
import json
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import engine
from .engine import Candle
from .paper_runner import process_day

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


def test_pick_strike():
    p = {24000: 90, 24050: 71, 24100: 62, 24150: 58.5, 24200: 49}
    assert engine.pick_strike(p, 50, 70, 60) == 24150          # 58.5 is closer than 62
    assert engine.pick_strike({1: 80, 2: 45}, 50, 70, 60) is None
    assert engine.pick_strike({1: 58, 2: 62}, 50, 70, 60) == 1  # tie -> cheaper


def test_expiry_rule():
    ex = [date(2026, 12, 22), date(2026, 12, 29)]
    assert engine.pick_expiry(ex, date(2026, 12, 21)) == date(2026, 12, 22)
    assert engine.pick_expiry(ex, date(2026, 12, 22)) == date(2026, 12, 29)  # expiry day


def test_user_example_call_62_to_93():
    cs = day_candles(D1, 62, {(10, 30): (62, 93, 62, 93)})
    r = engine.simulate_entry_day(D1, {"CE": leg("CE", 62, cs), "PE": None}, CARD)
    assert r["status"] == "open"
    p = r["position"]
    assert p["trigger"] == 93.0 and p["entry_price"] == 93.0 and p["sl"] == 46.5


def test_sl_same_day_and_no_second_trade():
    cs = day_candles(D1, 62, {(10, 30): (62, 93, 62, 93), (11, 0): (90, 90, 45, 46)})
    r = engine.simulate_entry_day(D1, {"CE": leg("CE", 62, cs), "PE": None}, CARD)
    assert r["status"] == "closed" and r["trade"]["exit_reason"] == "SL_SAME_DAY"
    assert r["trade"]["exit_price"] == 46.5
    assert r["trade"]["pnl_rupees"] == round((46.5 - 93) * 65, 2)


def test_first_side_wins_one_side_only():
    ce = day_candles(D1, 62, {(11, 0): (62, 95, 62, 95)})
    pe = day_candles(D1, 58, {(10, 0): (58, 90, 58, 90)})
    r = engine.simulate_entry_day(D1, {"CE": leg("CE", 62, ce), "PE": leg("PE", 58, pe)}, CARD)
    assert r["status"] == "open" and r["position"]["side"] == "PE"


def test_no_trade_and_cutoff():
    quiet = day_candles(D1, 62)
    assert engine.simulate_entry_day(D1, {"CE": leg("CE", 62, quiet), "PE": None}, CARD)["status"] == "no_trade"
    late = day_candles(D1, 62, {(15, 25): (62, 100, 62, 100)})   # exactly the cut-off
    assert engine.simulate_entry_day(D1, {"CE": leg("CE", 62, late), "PE": None}, CARD)["status"] == "no_trade"
    ok = day_candles(D1, 62, {(15, 24): (62, 100, 62, 100)})     # one minute earlier
    assert engine.simulate_entry_day(D1, {"CE": leg("CE", 62, ok), "PE": None}, CARD)["status"] == "open"


def test_gap_up_fill_at_open():
    cs = day_candles(D1, 62, {(10, 30): (100, 105, 99, 102)})
    p = engine.simulate_entry_day(D1, {"CE": leg("CE", 62, cs), "PE": None}, CARD)["position"]
    assert p["entry_price"] == 100.0 and p["sl"] == 50.0


def _open_pos():
    cs = day_candles(D1, 62, {(10, 30): (62, 93, 62, 93)})
    return engine.simulate_entry_day(D1, {"CE": leg("CE", 62, cs), "PE": None}, CARD)["position"]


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
    # a dip after 9:25 must NOT count: position is already sold at 9:25
    late = engine.resolve_exit(pos, D2, day_candles(D2, 80, {(9, 40): (80, 80, 10, 20)}), CARD)
    assert late["exit_reason"] == "TIME_EXIT"


def test_holiday_returns_none():
    assert engine.resolve_exit(_open_pos(), D2, [], CARD) is None


# ---- end-to-end with a fake Upstox -------------------------------------
class FakeAPI:
    """Nifty at 24000. Call price falls with strike; put price falls as strike falls."""
    def __init__(self, scenario):
        self.sc = scenario
        self.calls = 0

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
        self.calls += 1
        if key.startswith("NSE_INDEX"):
            return day_candles(day, 24000)
        t, exp, k = key.split("_")
        if day.weekday() >= 5 or day > date(2026, 12, 23):
            return []
        base = self.price(t, int(k))
        return self.sc(t, exp, int(k), base, day)


def scenario_trade_then_sl(t, exp, k, base, day):
    cs_moves = {}
    if t == "CE" and day == D1 and exp == "2026-12-22":
        cs_moves = {(10, 30): (base, base * 1.6, base, base * 1.6),
                    (13, 0): (base * 1.5, base * 1.5, base * 0.4, base * 0.45)}
    return day_candles(day, base, cs_moves)


def test_end_to_end_sl_day_then_new_expiry_next_day():
    with tempfile.TemporaryDirectory() as td:
        sd = Path(td)
        api = FakeAPI(scenario_trade_then_sl)
        s1 = process_day(api, D1, CARD, sd)
        assert s1["entry"] == "closed", s1
        rows = (sd / "trades.csv").read_text().strip().splitlines()
        assert len(rows) == 2 and "SL_SAME_DAY" in rows[1]           # header + ONE trade
        log = [json.loads(l) for l in (sd / "daily_log.jsonl").read_text().splitlines()]
        assert log[0]["expiry"] == "2026-12-22"                       # day before expiry -> current
        for side in ("CE", "PE"):
            assert 50 <= log[0]["legs"][side]["ref"] <= 70, log[0]["legs"][side]
        assert log[0]["legs"]["CE"]["hit_time"] == "10:30"            # call touched +50%
        assert log[0]["legs"]["PE"]["hit_time"] is None               # put never did
        from .report import build_rows, to_markdown
        rows = build_rows(sd)
        assert rows[0]["result"] == "Stop-loss hit (same day)" and rows[0]["bought"] == "Call"
        assert rows[0]["cumulative"] == rows[0]["pnl_rupees"] < 0
        md = to_markdown(rows)
        assert "Stop-loss hit (same day)" in md and "hit 10:30" in md and "not hit" in md
        s1b = process_day(api, D1, CARD, sd)                          # second run same day
        assert s1b["entry"] == "already processed"
        process_day(api, D2, CARD, sd)                                # expiry day
        log = [json.loads(l) for l in (sd / "daily_log.jsonl").read_text().splitlines()]
        assert log[1]["expiry"] == "2026-12-29"                       # expiry day -> NEXT expiry


def scenario_carry(t, exp, k, base, day):
    mv = {}
    if t == "PE" and day == D1 and exp == "2026-12-22":
        mv = {(11, 0): (base, base * 1.55, base, base * 1.55)}
    if t == "PE" and day == D2 and exp == "2026-12-22":
        mv = {(9, 25): (base * 1.4, base * 1.4, base * 1.3, base * 1.3)}
    return day_candles(day, base * (1.5 if day == D2 else 1.0), mv)


def test_end_to_end_carry_and_925_exit():
    with tempfile.TemporaryDirectory() as td:
        sd = Path(td)
        api = FakeAPI(scenario_carry)
        assert process_day(api, D1, CARD, sd)["entry"] == "open"
        st = json.loads((sd / "state.json").read_text())
        assert len(st["open"]) == 1 and st["open"][0]["side"] == "PE"
        s2 = process_day(api, D2, CARD, sd)
        assert s2["closed_carried"] == 1
        rows = (sd / "trades.csv").read_text().strip().splitlines()
        assert len(rows) == 2 and "TIME_EXIT" in rows[1]
        assert json.loads((sd / "state.json").read_text())["open"] == []


def test_report_open_position_and_old_log_format():
    from .report import build_rows, to_markdown
    with tempfile.TemporaryDirectory() as td:
        sd = Path(td)
        # a log line written by the first version (no "legs" key) plus an open position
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
