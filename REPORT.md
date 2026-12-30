# Paper trading report - Nifty option breakout (card 1)

**Algo Trade v1.3**. Paper trading only: no real orders. Prices are one-minute candles from Upstox.

- Days logged: **3**  |  Trades finished: **3**  |  Open now: **1**
- Winning trades: **0** (0%)
- Total P&L (1 lot, before brokerage and charges): **Rs -8,680.75**

| Date | Trade | Expiry | Nifty 9:20 | Call (strike @ 9:20 price) | Put (strike @ 9:20 price) | Bought | Buy time | Buy price | Stop-loss | Result | Exit time | Exit price | P&L Rs | Total Rs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-30 | 1 | 2027-01-05 | 25403 | 25700 @ 56.55 (needs 84.80; hit 09:38 → bought) | 25200 @ 56.75 (needs 85.10; hit 11:07 → bought) | Call | 09:38 | 84.80 | 42.40 | Stop-loss hit (same day) | 2026-12-30 10:56 | 42.40 | -2,756.00 | -8,680.75 |
| 2026-12-30 | 2 |  |  |  |  | Put | 11:07 | 85.10 | 42.55 | Open (carried to next day) | - |  |  |  |
| 2026-12-29 | 1 | 2027-01-05 | 25333 | 25650 @ 65.40 (needs 98.10; not hit) | 25100 @ 64.65 (needs 97.00; hit 12:24) | Put | 12:24 | 97.00 | 48.50 | Stop-loss hit (next morning) | 2026-12-30 09:15 | 48.50 | -3,152.50 | -5,924.75 |
| 2026-12-28 | 1 | 2026-12-29 | 25185 | 25300 @ 68.95 | 25150 @ 57.50 | Call | 10:19 | 103.40 | 51.70 | Sold at 9:25 next day | 2026-12-29 09:25 | 60.75 | -2,772.25 | -2,772.25 |

_Each side (Call, Put) trades at most once a day and there is never more than one open position. After a stop-loss, the other side is bought only if it crosses its trigger afterwards. Buy price = trigger level (or the open if the minute opened above it). Total = running total in the order trades were entered._
