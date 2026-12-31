# Algo Trade (paper trader)

**Current version: v1.5** (see CHANGELOG.md for every version)

Paper trading only: nothing here places a real order. It reads Upstox prices
with the read-only Analytics Token and writes a table of what the strategy
would have done.

## Strategy card #1 - Nifty option breakout (cards/nifty_option_breakout.json)
1. 9:20 AM: pick one Call and one Put priced 50-70, closest to 60 (current expiry; on an expiry day, the next expiry).
2. Buy whichever side first rises 50% above its 9:20 price (62 -> 93). Entries allowed until 3:25 PM.
3. Stop-loss = 50% of the buy price. One position at a time, 1 lot.
4. If the stop-loss is hit the same day, that trade is closed. The OTHER side may then be bought, but only on a fresh cross of its trigger (no chasing a price that is already above it). Each side trades at most once a day. After a second stop-loss, the day ends.
5. If the stop-loss is not hit, exit next trading day at 9:25 AM at whatever price.
   (Set `"allow_other_side_after_sl": false` in the card to go back to one trade per day.)

## Where to look
- `REPORT.csv` (top folder): the date-wise table, newest day first, trade 1 and trade 2 on separate rows. GitHub shows it as a table.
- `algo_trader/paper_data/`: raw files (trades.csv, daily_log.jsonl, state.json).

## Running it
GitHub -> Actions -> "Paper trader" -> Run workflow. Leave the date box empty for today (after 3:35 PM IST), or type a date.
To look at today's picks while the market is open (saves nothing), type `preview`.
To recompute a day (for example after a version upgrade), type `YYYY-MM-DD redo`, e.g. `2026-12-30 redo`.
Data for expired contracts is not available on the free token, so redo only works until the end of that contract's expiry day.

## Tests
`python3 -m algo_trader.test_rules`
