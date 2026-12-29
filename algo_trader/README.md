# Paper trader - strategy card 1 (Nifty option breakout)

PAPER trading only. It never sends an order. It reads prices from Upstox and
writes down what the strategy *would* have done.

## The rules (all numbers live in `cards/nifty_option_breakout.json`)
1. At 9:20 AM take the Call and the Put (current expiry; on an expiry day the
   next expiry) priced 50-70, closest to 60.
2. Buy the first one that rises 50% above its 9:20 price. One side, one trade a day.
3. Stop-loss = 50% of the buy price (rounded to the 0.05 tick).
4. SL hit the same day -> done, no more trades that day.
   Otherwise sell at 9:25 AM next trading day at market. SL stays active until then.
5. No entries at or after 3:25 PM. 1 lot.

## What it produces (folder `paper_data/`)
- `REPORT.md`       **the easy table**: one row per day (call and put picked, trigger
                    levels and times, buy time and price, stop-loss, result, P&L).
                    Open it on GitHub and it shows as a table. The same table is also
                    shown at the bottom of every run's page in the Actions tab.
- `trades.csv`      one row per finished trade, with profit/loss in points and rupees
- `daily_log.jsonl` what it picked each day, and why
- `state.json`      the position being carried overnight (if any)

## How it runs
GitHub runs it every weekday at 3:45 PM India time (see
`.github/workflows/paper_trader.yml`). To run it by hand: GitHub -> Actions ->
"Paper trader (card 1)" -> Run workflow (optionally type a date).

## Assumptions to confirm
- Price "at 9:20" = open of the 9:20 one-minute candle.
- A trigger counts when a minute's HIGH reaches +50%. If a minute opens above the
  trigger, the fill is at that open. Slippage and brokerage are 0 for now.
- If both sides trigger in the same minute, the bigger mover is taken.
- SL is checked from the minute after entry. SL = 50% of the real fill price
  (so a 93 buy gives 46.50, not 46).
- Exit at 9:25 = open of the 9:25 candle.
- One-minute candles cannot show the order of moves inside a minute.

## Tests
`python3 -m algo_trader.test_rules` (12 scenarios, made-up prices, no internet)
