# Algo Trade - version history

Use these names when we talk, e.g. "in Algo Trade v1.3 the Put trade appeared".

## v1.3 (30 Dec 2026)
- FIX: after the first trade's stop-loss hits the same day, the OTHER side (Call or Put)
  can now be bought if it crosses its trigger afterwards. Each side trades at most once a
  day, never two positions at once. If that second trade's stop-loss also hits, the day is over.
- The second side is bought only if it CROSSES its trigger after the first trade ended
  (no chasing a price that was already above the trigger).
- The report now has one row per trade (a day can have two) and shows the version.
- New: type a date like `2026-12-30 redo` in the workflow to recompute a day with the
  current rules.
- trades.csv gets a `trade_no` column (old files are upgraded automatically).

## v1.2 (29 Dec 2026)
- REPORT.md moved to the top folder of the repo.

## v1.1 (29 Dec 2026)
- Date-wise table (REPORT.md) with call/put picks, trigger levels and times, buy, stop-loss,
  result and P&L.

## v1.0 (28 Dec 2026)
- First paper trader for strategy card 1 (Nifty option breakout). Log files only.
