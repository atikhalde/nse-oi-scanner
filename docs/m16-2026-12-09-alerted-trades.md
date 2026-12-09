# M16 — 2026-12-09: every alert the bot actually delivered

Source: `activity_M16_2026-12-09.txt`, section 10 (bot delivery) and section 13 (the complete saved state, whose `outbox` holds one item per message). Reproduce with `python analysis/m16_trade_rank.py 2026-12-09 activity_M16_2026-12-09.txt --alerts --own --md docs/`.

This is the **small** list. Everything below is a message that left the engine and reached the outbox as `sent`, with the price it carried at the moment it left. The 151-entry table in `m16-2026-12-09-trade-ranking.md` is every event the engine *recorded*; this is the subset the desk could actually have acted on.

## 1. The day in one paragraph

**27 alerts delivered** between 09:45:34 and 12:05:38 — 20 SELL, 7 BUY, across 20 names (7 follow-up messages on names already alerted). Of those, **17 were entry alerts** and 10 were provisional taps or risk updates. On the EMA9 trail: **7 WIN / 14 LOSS / 6 FLAT** (26% win), mean **-0.060%**, median **-0.079%**. The average alert was good for **+0.93%** at its best point and **-0.66%** at its worst. Collapse the follow-ups and the day is **20 distinct trades**. Every one of these messages carried a conviction score and the four edge sub-signals — the only rows in the day that did — so §6 is the one honest place to read whether those scores sorted the morning.

## 2. Message clock

`sent` is when the message left the engine; `delay` is against the end of its 5-minute candle (negative = caught intrabar, positive = after the candle closed). `live` = the alert itself was flagged live, `late` = it was a DELAYED re-entry priced at discovery. `hashes` = delivery identifiers in the outbox, never credentials.

| # | sent | delay | bar | symbol | side | kind | entry | SL | SL hit | SL touch | exit time | live | late | hashes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 09:45:34 | +0.6m | 09:40 | **ETERNAL** | BUY | DIRECT_BOS_CONFIRMED | 394.55 | 389.24 | - | - | 11:00 | - | DELAYED | 2 |
| 2 | 09:50:20 | +0.3m | 09:45 | **BDL** | BUY | CLOSE_CONFIRMED | 1,157.70 | 1,140.20 | 11:40 | 11:35* | 10:25 | live | - | 2 |
| 3 | 09:51:27 | +1.5m | 09:45 | **FORCEMOT** | SELL | CLOSE_ONLY | 23,660.00 | 23,822.55 | 12:50 | 12:50* | 12:00 | - | DELAYED | 2 |
| 4 | 09:54:06 | -0.9m | 09:50 | **BANDHANBNK** | BUY | RUNNING_BREAK | 162.44 | 160.76 | 10:30 | 10:30* | 10:20 | live | - | 2 |
| 5 | 09:55:45 | +0.8m | 09:50 | **BANKINDIA** | BUY | DIRECT_BOS_CONFIRMED | 180.43 | 179.19 | - | - | 10:40 | - | DELAYED | 2 |
| 6 | 09:55:52 | +0.9m | 09:50 | **NATIONALUM** | SELL | DIRECT_BOS_CONFIRMED | 306.75 | 307.75 | 15:05 | 10:15* | 10:10 | - | DELAYED | 2 |
| 7 | 10:05:45 | +0.8m | 10:00 | **HEROMOTOCO** | SELL | DIRECT_BOS_CONFIRMED | 5,482.50 | 5,505.39 | - | - | 11:10 | - | DELAYED | 2 |
| 8 | 10:05:59 | +1.0m | 10:00 | **VBL** | SELL | DIRECT_BOS_CONFIRMED | 434.70 | 436.82 | - | - | 11:05 | - | DELAYED | 2 |
| 9 | 10:06:57 | +2.0m | 10:00 | **EICHERMOT** | SELL | CLOSE_ONLY | 8,126.50 | 8,156.28 | 11:40 | 10:20* | 10:15 | - | DELAYED | 2 |
| 10 | 10:08:15 | -1.7m | 10:05 | **AMBER** | SELL | RUNNING_BREAK | 6,940.00 | 6,988.70 | - | - | 11:05 | live | - | 2 |
| 11 | 10:11:56 | +1.9m | 10:05 | **AMBER** | SELL | CLOSE_CONFIRMED | 6,929.50 | 6,988.70 | - | - | 11:05 | - | DELAYED | 2 |
| 12 | 10:12:20 | -2.7m | 10:10 | **BLUESTARCO** | SELL | RUNNING_BREAK | 1,758.40 | 1,765.35 | 12:15 | 12:00* | 11:10 | live | - | 2 |
| 13 | 10:16:59 | +2.0m | 10:10 | **BLUESTARCO** | SELL | CLOSE_CONFIRMED | 1,758.00 | 1,765.35 | 12:15 | 12:00* | 11:10 | - | DELAYED | 2 |
| 14 | 10:20:02 | +5.0m | 10:10 | **APLAPOLLO** | BUY | DIRECT_BOS_CONFIRMED | 1,622.50 | 1,607.48 | - | - | 10:45 | - | DELAYED | 2 |
| 15 | 10:23:06 | -1.9m | 10:20 | **PIIND** | SELL | RUNNING_BREAK | 1,603.60 | 1,611.57 | - | - | 12:15 | live | - | 2 |
| 16 | 10:25:07 | +0.1m | 10:20 | **PIIND** | SELL | CLOSE_FAILED | 1,606.80 | 1,611.57 | - | - | 12:15 | live | - | 2 |
| 17 | 10:26:57 | -3.0m | 10:25 | **PGEL** | SELL | RUNNING_BREAK | 566.75 | 568.40 | - | 11:20* | 11:15 | live | - | 2 |
| 18 | 10:27:02 | -3.0m | 10:25 | **MAHABANK** | BUY | RUNNING_BREAK | 104.50 | 104.03 | 10:40 | 10:40 | 10:40 | live | - | 2 |
| 19 | 10:29:09 | -0.8m | 10:25 | **M&M** | SELL | RUNNING_BREAK | 3,349.00 | 3,360.66 | 11:00 | 11:00 | 11:00 | live | - | 2 |
| 20 | 10:31:46 | +1.8m | 10:25 | **PGEL** | SELL | CLOSE_CONFIRMED | 566.40 | 568.40 | - | 11:20* | 11:15 | - | DELAYED | 2 |
| 21 | 10:31:48 | +1.8m | 10:25 | **MAHABANK** | BUY | CLOSE_CONFIRMED | 104.76 | 104.03 | 10:40 | 10:40 | 10:40 | - | DELAYED | 2 |
| 22 | 10:31:57 | +2.0m | 10:25 | **M&M** | SELL | CLOSE_CONFIRMED | 3,350.20 | 3,360.66 | 11:00 | 11:00 | 11:00 | - | DELAYED | 2 |
| 23 | 10:34:12 | -0.8m | 10:30 | **DIXON** | SELL | RUNNING_BREAK | 13,391.00 | 13,453.30 | - | - | 11:10 | live | - | 2 |
| 24 | 10:41:10 | +11.2m | 10:25 | **PHOENIXLTD** | SELL | DIRECT_BOS_CONFIRMED | 2,235.20 | 2,246.83 | 11:50 | 11:50* | 11:15 | - | DELAYED | 2 |
| 25 | 11:45:52 | +0.9m | 11:40 | **MANAPPURAM** | SELL | CLOSE_CONFIRMED | 269.95 | 271.26 | 14:15 | 14:10* | 12:30 | - | DELAYED | 2 |
| 26 | 12:02:05 | -2.9m | 12:00 | **ADANIGREEN** | SELL | RUNNING_BREAK | 1,182.70 | 1,186.10 | 12:30 | 12:30 | 12:30 | live | - | 2 |
| 27 | 12:05:38 | +0.6m | 12:00 | **ADANIGREEN** | SELL | CLOSE_CONFIRMED | 1,183.00 | 1,186.10 | 12:30 | 12:30 | 12:30 | - | DELAYED | 2 |

## 3. Sorted by Ema9Trail — biggest trail result first

`Rank` is the sort key: **Ema9Trail**, best to worst, ties broken by symbol then entry time. Every table below keeps that order.

Same rule as the full table: stop = the entry candle's EMA9, exit on the first completed candle closing beyond that candle's own EMA9, otherwise square off at the last recorded close. `Full-day Best` is the wick excursion in the trade's direction from the entry candle to 15:25. `Hit` is +1R (1R = |entry − entry-candle EMA9|), ticked when it paid before the trail exit.

| Rank | Symbol | Side | Entry time | Entry | SL (EMA9) | SL hit (close) | SL touch | Exit time | Hold | Ema9Trail | Full-day Best | Hit | Hit Time | Conv | Sector | Best | Worst | Last | W/L | msg |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **ETERNAL** | BUY | 09:40 | 394.55 | 389.24 | - | - | 11:00 | 16 | +1.65% | +2.80% | 5p | 10:05 ✓ | 0.713 | NEWAGE | +2.80% | -0.23% | +2.08% | WIN | DB |
| 2 | **FORCEMOT** | SELL | 09:45 | 23,660.00 | 23,822.55 | 12:50 | 12:50* | 12:00 | 27 | +0.91% | +1.01% | 163p | 11:10 ✓ | 0.594 | AUTO | +1.01% | -2.09% | -1.61% | WIN | CO |
| 3 | **PIIND** | SELL | 10:20 | 1,606.80 | 1,611.57 | - | - | 12:15 | 23 | +0.88% | +1.12% | 5p | 10:40 ✓ | 0.593 | CHEMICALS | +1.12% | +0.18% | +0.42% | WIN | CF† |
| 4 | **PIIND** | SELL | 10:20 | 1,603.60 | 1,611.57 | - | - | 12:15 | 23 | +0.68% | +0.92% | 8p | 11:30 ✓ | 0.693 | CHEMICALS | +0.92% | -0.02% | +0.22% | WIN | RB† |
| 5 | **HEROMOTOCO** | SELL | 10:00 | 5,482.50 | 5,505.39 | - | - | 11:10 | 14 | +0.42% | +1.32% | 23p | 10:40 ✓ | 0.417 | AUTO | +1.32% | -0.02% | +1.23% | WIN | DB |
| 6 | **BANKINDIA** | BUY | 09:50 | 180.43 | 179.19 | - | - | 10:40 | 10 | +0.34% | +1.97% | 1p | 10:15 ✓ | 0.412 | PSUBK | +1.97% | -0.34% | +0.19% | WIN | DB |
| 7 | **VBL** | SELL | 10:00 | 434.70 | 436.82 | - | - | 11:05 | 13 | +0.14% | +0.71% | 2p | 10:35 ✓ | 0.669 | FMCG | +0.71% | -0.18% | +0.41% | WIN | DB |
| 8 | **MANAPPURAM** | SELL | 11:40 | 269.95 | 271.26 | 14:15 | 14:10* | 12:30 | 10 | -0.00% | +0.41% | - | - | 0.328 | FIN | +0.41% | -0.63% | -0.43% | FLAT | CC |
| 9 | **DIXON** | SELL | 10:30 | 13,391.00 | 13,453.30 | - | - | 11:10 | 8 | -0.01% | +4.29% | - | - | 0.492 | CDUR | +4.29% | +0.01% | +4.30% | FLAT | RB† |
| 10 | **PGEL** | SELL | 10:25 | 566.75 | 568.40 | - | 11:20* | 11:15 | 10 | -0.02% | +1.53% | - | - | 0.596 | CDUR | +1.53% | +0.02% | +1.50% | FLAT | RB† |
| 11 | **BLUESTARCO** | SELL | 10:10 | 1,758.40 | 1,765.35 | 12:15 | 12:00* | 11:10 | 12 | -0.02% | +0.34% | - | - | 0.634 | CDUR | +0.34% | -0.77% | -0.65% | FLAT | RB† |
| 12 | **AMBER** | SELL | 10:05 | 6,940.00 | 6,988.70 | - | - | 11:05 | 12 | -0.04% | +0.76% | - | - | 0.501 | CDUR | +0.76% | -0.04% | +0.12% | FLAT | RB† |
| 13 | **BLUESTARCO** | SELL | 10:10 | 1,758.00 | 1,765.35 | 12:15 | 12:00* | 11:10 | 12 | -0.05% | +0.32% | - | - | 0.621 | CDUR | +0.32% | -0.80% | -0.68% | FLAT | CC |
| 14 | **PGEL** | SELL | 10:25 | 566.40 | 568.40 | - | 11:20* | 11:15 | 10 | -0.08% | +1.47% | - | - | 0.617 | CDUR | +1.47% | -0.04% | +1.44% | LOSS | CC |
| 15 | **AMBER** | SELL | 10:05 | 6,929.50 | 6,988.70 | - | - | 11:05 | 12 | -0.19% | +0.61% | - | - | 0.359 | CDUR | +0.61% | -0.19% | -0.03% | LOSS | CC |
| 16 | **NATIONALUM** | SELL | 09:50 | 306.75 | 307.75 | 15:05 | 10:15* | 10:10 | 4 | -0.21% | +0.59% | - | - | 0.513 | MET | +0.59% | -0.99% | -0.86% | LOSS | DB |
| 17 | **PHOENIXLTD** | SELL | 10:25 | 2,235.20 | 2,246.83 | 11:50 | 11:50* | 11:15 | 10 | -0.27% | +0.27% | - | - | 0.261 | REALTY | +0.27% | -0.74% | -0.71% | LOSS | DB |
| 18 | **ADANIGREEN** | SELL | 12:00 | 1,183.00 | 1,186.10 | 12:30 | 12:30 | 12:30 | 6 | -0.31% | -0.02% | - | - | 0.511 | GREEN | -0.02% | -0.39% | +0.13% | LOSS | CC |
| 19 | **ADANIGREEN** | SELL | 12:00 | 1,182.70 | 1,186.10 | 12:30 | 12:30 | 12:30 | 6 | -0.34% | -0.04% | - | - | 0.460 | GREEN | -0.04% | -0.41% | +0.10% | LOSS | RB† |
| 20 | **EICHERMOT** | SELL | 10:00 | 8,126.50 | 8,156.28 | 11:40 | 10:20* | 10:15 | 3 | -0.34% | +0.10% | - | - | 0.467 | AUTO | +0.10% | -1.03% | -0.91% | LOSS | CO |
| 21 | **M&M** | SELL | 10:25 | 3,350.20 | 3,360.66 | 11:00 | 11:00 | 11:00 | 7 | -0.34% | -0.13% | - | - | 0.464 | AUTO | -0.13% | -0.56% | -0.50% | LOSS | CC |
| 22 | **M&M** | SELL | 10:25 | 3,349.00 | 3,360.66 | 11:00 | 11:00 | 11:00 | 7 | -0.38% | -0.16% | - | - | 0.453 | AUTO | -0.16% | -0.60% | -0.53% | LOSS | RB† |
| 23 | **APLAPOLLO** | BUY | 10:10 | 1,622.50 | 1,607.48 | - | - | 10:45 | 7 | -0.39% | +0.57% | - | - | 0.242 | MET | +0.57% | -0.73% | +0.46% | LOSS | DB |
| 24 | **BDL** | BUY | 09:45 | 1,157.70 | 1,140.20 | 11:40 | 11:35* | 10:25 | 8 | -0.75% | +0.43% | - | - | 0.230 | DEF | +0.43% | -2.95% | -2.66% | LOSS | CC |
| 25 | **MAHABANK** | BUY | 10:25 | 104.50 | 104.03 | 10:40 | 10:40 | 10:40 | 3 | -0.86% | +1.92% | - | - | 0.408 | BANK | +1.92% | -1.15% | +1.44% | LOSS | RB† |
| 26 | **BANDHANBNK** | BUY | 09:50 | 162.44 | 160.76 | 10:30 | 10:30* | 10:20 | 6 | -0.91% | +0.19% | - | - | 0.454 | BANK | +0.19% | -1.80% | -1.35% | LOSS | RB† |
| 27 | **MAHABANK** | BUY | 10:25 | 104.76 | 104.03 | 10:40 | 10:40 | 10:40 | 3 | -1.11% | +1.67% | - | - | 0.259 | BANK | +1.67% | -1.39% | +1.18% | LOSS | CC |

**Times are all candle clocks (IST, 5-minute bars).**

| column | what it is |
|---|---|
| **Entry time** | the candle that broke the level and whose close the alert was priced at. The message itself left 0.3–11.2 min later — that clock is in §2. |
| **SL (EMA9)** | the stop: the entry candle's own EMA9, below entry for a BUY and above it for a SELL. |
| **SL hit (close)** | the candle that **closed** through that frozen level — the actual stop-out, and the price the `EMA9 fixed at entry` rule in §5 of the full report would have exited at. `-` = price never closed through it all session. |
| **SL touch** | the first candle whose **wick** reached the level, i.e. the earliest the stop could have been grazed. A `*` means that touch came *after* the trail had already closed the trade — the stop was never live at that point. |
| **Exit time** | the candle this table's ratcheting EMA9 trail closed the position on. |
| **Hold** | 5-minute candles from the entry candle to the exit candle. |

`msg`: **DB** direct-BOS close · **CC** close confirmed · **CO** close only · **RB** provisional running break (intrabar tap) · **†** the message was a risk update, not an entry — shown for completeness because it was still sent. A `RB` and its later `CC` are the same candle twice: both were sent, both are shown, and the trail is run from each message's own price. `R%` is the 1R distance, `sp` in the `Hit` column.

## 4. Every score these alerts carried

| Rank | Symbol | Side | sent | Conv | Rank/total | Breakout | Combo | OI | Vol | Flow | Struct | Sec | Srank | 15m | >70 | Mv | Mv% | Own | R% | Ext% | SL hit | Exit |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **ETERNAL** | BUY | 09:45:34 | 0.713 | 1/1 | fresh breakout | 0.56 | 58 | 0 | 86 | 62 | 90 | 3 | +12.2 | 4 | 2/20 | +3.82 | 66 | 1.35 | +0.01 | - | 11:00 |
| 2 | **FORCEMOT** | SELL | 09:51:27 | 0.594 | 1/1 | fresh breakout | 0.33 | 3 | 0 | 24 | 38 | 62 | 7 | +8.4 | 4 | 6/20 | -1.84 | 77 | 0.69 | +0.08 | 12:50 | 12:00 |
| 3 | **PIIND** | SELL | 10:25:07 | 0.593 | 1/1 | confirmed breakout | 0.48 | 28 | 0 | 45 | 75 | 87 | 2 | -0.4 | 5 | 3/20 | -2.81 | 73 | 0.30 | -0.19 | - | 12:15 |
| 4 | **PIIND** | SELL | 10:23:06 | 0.693 | 1/1 | fresh breakout | 0.48 | 28 | 0 | 45 | 75 | 87 | 2 | -0.4 | 5 | 3/20 | -2.81 | 73 | 0.50 | +0.01 | - | 12:15 |
| 5 | **HEROMOTOCO** | SELL | 10:05:45 | 0.417 | 1/1 | confirmed breakout | 0.34 | 2 | 0 | 68 | 99 | 72 | 6 | +9.3 | 7 | 14/20 | -1.46 | 70 | 0.42 | +0.12 | - | 11:10 |
| 6 | **BANKINDIA** | BUY | 09:55:45 | 0.412 | 1/1 | confirmed breakout | 0.45 | 8 | 0 | 82 | 63 | 85 | 4 | -5.7 | 5 | 17/20 | +2.44 | 76 | 0.69 | +0.19 | - | 10:40 |
| 7 | **VBL** | SELL | 10:05:59 | 0.669 | 1/1 | fresh breakout | 0.42 | 7 | 0 | 61 | 94 | 72 | 5 | +6.8 | 7 | 2/20 | -2.66 | 77 | 0.49 | +0.07 | - | 11:05 |
| 8 | **MANAPPURAM** | SELL | 11:45:52 | 0.328 | 1/1 | confirmed breakout | 0.23 | 4 | 63 | 91 | 97 | 26 | 20 | -9.3 | 5 | 12/20 | -2.16 | 78 | 0.49 | +0.24 | 14:15 | 12:30 |
| 9 | **DIXON** | SELL | 10:34:12 | 0.492 | 1/1 | fresh breakout | 0.38 | 2 | 0 | 29 | 97 | 82 | 4 | +8.3 | 8 | 18/20 | -1.54 | 79 | 0.47 | +0.01 | - | 11:10 |
| 10 | **PGEL** | SELL | 10:26:57 | 0.596 | 1/1 | fresh breakout | 0.39 | 15 | 0 | 72 | 81 | 79 | 4 | +5.1 | 5 | 9/20 | -1.85 | 77 | 0.29 | +0.01 | - | 11:15 |
| 11 | **BLUESTARCO** | SELL | 10:12:20 | 0.634 | 1/1 | fresh breakout | 0.39 | 1 | 0 | 80 | 54 | 73 | 5 | +7.2 | 7 | 5/20 | -2.17 | 76 | 0.40 | +0.02 | 12:15 | 11:10 |
| 12 | **AMBER** | SELL | 10:08:15 | 0.501 | 1/1 | confirmed breakout | 0.37 | 17 | 0 | 83 | 70 | 70 | 7 | +3.8 | 7 | 7/20 | -2.00 | 78 | 0.70 | +0.25 | - | 11:05 |
| 13 | **BLUESTARCO** | SELL | 10:16:59 | 0.621 | 1/1 | fresh breakout | 0.40 | 1 | 0 | 74 | 98 | 73 | 5 | +6.4 | 5 | 6/20 | -2.28 | 76 | 0.42 | +0.04 | 12:15 | 11:10 |
| 14 | **PGEL** | SELL | 10:31:46 | 0.617 | 1/1 | fresh breakout | 0.41 | 5 | 0 | 67 | 87 | 82 | 4 | +8.3 | 8 | 8/20 | -2.12 | 77 | 0.35 | +0.07 | - | 11:15 |
| 15 | **AMBER** | SELL | 10:11:56 | 0.359 | 1/1 | extended breakout | 0.38 | 18 | 0 | 83 | 95 | 73 | 5 | +7.2 | 7 | 7/20 | -2.00 | 78 | 0.85 | +0.40 | - | 11:05 |
| 16 | **NATIONALUM** | SELL | 09:55:52 | 0.513 | 1/1 | fresh breakout | 0.29 | 5 | 0 | 14 | 33 | 55 | 10 | +7.0 | 3 | 11/20 | -1.62 | 73 | 0.33 | +0.02 | 15:05 | 10:10 |
| 17 | **PHOENIXLTD** | SELL | 10:41:10 | 0.261 | 1/1 | extended breakout | 0.43 | 0 | 0 | 68 | 37 | 94 | 1 | +1.5 | 7 | 19/20 | -1.66 | 82 | 0.52 | +0.33 | 11:50 | 11:15 |
| 18 | **ADANIGREEN** | SELL | 12:05:38 | 0.511 | 1/1 | fresh breakout | 0.33 | 10 | 30 | 92 | 68 | 54 | 12 | +6.4 | 5 | 11/20 | -2.26 | 74 | 0.26 | +0.03 | 12:30 | 12:30 |
| 19 | **ADANIGREEN** | SELL | 12:02:05 | 0.460 | 1/1 | fresh breakout | 0.32 | 10 | 0 | 76 | 69 | 54 | 10 | +8.1 | 5 | 15/20 | -2.10 | 74 | 0.29 | +0.06 | 12:30 | 12:30 |
| 20 | **EICHERMOT** | SELL | 10:06:57 | 0.467 | 1/1 | fresh breakout | 0.32 | 3 | 0 | 74 | 88 | 72 | 6 | +9.3 | 7 | 18/20 | -1.24 | 73 | 0.37 | +0.10 | 11:40 | 10:15 |
| 21 | **M&M** | SELL | 10:31:57 | 0.464 | 1/1 | fresh breakout | 0.33 | 2 | 0 | 66 | 73 | 71 | 8 | +2.9 | 8 | 18/20 | -1.47 | 69 | 0.31 | +0.05 | 11:00 | 11:00 |
| 22 | **M&M** | SELL | 10:29:09 | 0.453 | 1/1 | fresh breakout | 0.32 | 2 | 0 | 68 | 75 | 66 | 8 | -6.7 | 5 | 18/20 | -1.47 | 69 | 0.35 | +0.09 | 11:00 | 11:00 |
| 23 | **APLAPOLLO** | BUY | 10:20:02 | 0.242 | 1/1 | extended breakout | 0.29 | 1 | 0 | 83 | 61 | 17 | 17 | +14.3 | 5 | 5/20 | +3.49 | 88 | 0.93 | +0.53 | - | 10:45 |
| 24 | **BDL** | BUY | 09:50:20 | 0.230 | 1/1 | extended breakout | 0.44 | 0 | 100 | 100 | 94 | 87 | 3 | +25.7 | 4 | 20/20 | +2.25 | 69 | 1.51 | +0.61 | 11:40 | 10:25 |
| 25 | **MAHABANK** | BUY | 10:27:02 | 0.408 | 1/1 | confirmed breakout | 0.31 | 38 | 0 | 53 | 68 | 18 | 16 | -6.9 | 5 | 4/20 | +3.79 | 74 | 0.45 | +0.11 | 10:40 | 10:40 |
| 26 | **BANDHANBNK** | BUY | 09:54:06 | 0.454 | 1/1 | fresh breakout | 0.32 | 0 | 57 | 14 | 91 | 46 | 8 | +5.0 | 5 | 14/20 | +2.49 | 75 | 1.03 | +0.05 | 10:30 | 10:20 |
| 27 | **MAHABANK** | BUY | 10:31:48 | 0.259 | 1/1 | extended breakout | 0.34 | 43 | 0 | 89 | 75 | 14 | 16 | -11.7 | 5 | 3/20 | +4.45 | 74 | 0.70 | +0.36 | 10:40 | 10:40 |

## 5. Every factor, side by side, in ranking order

All of the alert's own numbers, one row each. `conv` = the conviction score the engine printed, `ConvRk` its rank among the alerts live at that moment; `combo`/`Gates` the pooled best-combo score and how many of its gates passed; `sec`/`Srank`/`Slope15`/`>70` the M6 sector board (persistence score for the trade's side, its rank, that score's 15-minute slope, and how many of the ~30 sectors were above 70); `OI/Vol/Flow/Struct` the four OI-edge sub-signals; `Mv`/`Mv%` the exchange movers rank and the day change on that list; `Own` the stock score recomputed from the recorded bars; `R%` the 1R distance; `Ext%` how far the entry sits past the frozen BOS.

| Rank | Symbol | Side | Entry time | Conv | ConvRk | Breakout | Combo | Gates | Sec | Srank | Slope15 | >70 | OI | Vol | Flow | Struct | Mv | Mv% | Own | R% | Ext% | Flags | Ema9Trail | W/L |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **ETERNAL** | BUY | 09:40 | 0.713 | 1/1 | fresh breakout | 0.56 | 2 | 90 | 3 | +12.2 | 4 | 58 | 0 | 86 | 62 | 2/20 | +3.82 | 66 | 1.35 | +0.01 | CKSRFM | +1.65% | WIN |
| 2 | **FORCEMOT** | SELL | 09:45 | 0.594 | 1/1 | fresh breakout | 0.33 | 1 | 62 | 7 | +8.4 | 4 | 3 | 0 | 24 | 38 | 6/20 | -1.84 | 77 | 0.69 | +0.08 | C···FM | +0.91% | WIN |
| 3 | **PIIND** | SELL | 10:20 | 0.593 | 1/1 | confirmed breakout | 0.48 | 2 | 87 | 2 | -0.4 | 5 | 28 | 0 | 45 | 75 | 3/20 | -2.81 | 73 | 0.30 | -0.19 | CKSRFM | +0.88% | WIN |
| 4 | **PIIND** | SELL | 10:20 | 0.693 | 1/1 | fresh breakout | 0.48 | 2 | 87 | 2 | -0.4 | 5 | 28 | 0 | 45 | 75 | 3/20 | -2.81 | 73 | 0.50 | +0.01 | CKSRFM | +0.68% | WIN |
| 5 | **HEROMOTOCO** | SELL | 10:00 | 0.417 | 1/1 | confirmed breakout | 0.34 | 1 | 72 | 6 | +9.3 | 7 | 2 | 0 | 68 | 99 | 14/20 | -1.46 | 70 | 0.42 | +0.12 | ··S·F· | +0.42% | WIN |
| 6 | **BANKINDIA** | BUY | 09:50 | 0.412 | 1/1 | confirmed breakout | 0.45 | 2 | 85 | 4 | -5.7 | 5 | 8 | 0 | 82 | 63 | 17/20 | +2.44 | 76 | 0.69 | +0.19 | ·KS·F· | +0.34% | WIN |
| 7 | **VBL** | SELL | 10:00 | 0.669 | 1/1 | fresh breakout | 0.42 | 2 | 72 | 5 | +6.8 | 7 | 7 | 0 | 61 | 94 | 2/20 | -2.66 | 77 | 0.49 | +0.07 | CKS·FM | +0.14% | WIN |
| 8 | **MANAPPURAM** | SELL | 11:40 | 0.328 | 1/1 | confirmed breakout | 0.23 | 1 | 26 | 20 | -9.3 | 5 | 4 | 63 | 91 | 97 | 12/20 | -2.16 | 78 | 0.49 | +0.24 | ····F· | -0.00% | FLAT |
| 9 | **DIXON** | SELL | 10:30 | 0.492 | 1/1 | fresh breakout | 0.38 | 1 | 82 | 4 | +8.3 | 8 | 2 | 0 | 29 | 97 | 18/20 | -1.54 | 79 | 0.47 | +0.01 | ··S·F· | -0.01% | FLAT |
| 10 | **PGEL** | SELL | 10:25 | 0.596 | 1/1 | fresh breakout | 0.39 | 1 | 79 | 4 | +5.1 | 5 | 15 | 0 | 72 | 81 | 9/20 | -1.85 | 77 | 0.29 | +0.01 | C·S·FM | -0.02% | FLAT |
| 11 | **BLUESTARCO** | SELL | 10:10 | 0.634 | 1/1 | fresh breakout | 0.39 | 2 | 73 | 5 | +7.2 | 7 | 1 | 0 | 80 | 54 | 5/20 | -2.17 | 76 | 0.40 | +0.02 | C·S·FM | -0.02% | FLAT |
| 12 | **AMBER** | SELL | 10:05 | 0.501 | 1/1 | confirmed breakout | 0.37 | 1 | 70 | 7 | +3.8 | 7 | 17 | 0 | 83 | 70 | 7/20 | -2.00 | 78 | 0.70 | +0.25 | C·S·FM | -0.04% | FLAT |
| 13 | **BLUESTARCO** | SELL | 10:10 | 0.621 | 1/1 | fresh breakout | 0.40 | 2 | 73 | 5 | +6.4 | 5 | 1 | 0 | 74 | 98 | 6/20 | -2.28 | 76 | 0.42 | +0.04 | C·S·FM | -0.05% | FLAT |
| 14 | **PGEL** | SELL | 10:25 | 0.617 | 1/1 | fresh breakout | 0.41 | 2 | 82 | 4 | +8.3 | 8 | 5 | 0 | 67 | 87 | 8/20 | -2.12 | 77 | 0.35 | +0.07 | CKS·FM | -0.08% | LOSS |
| 15 | **AMBER** | SELL | 10:05 | 0.359 | 1/1 | extended breakout | 0.38 | 1 | 73 | 5 | +7.2 | 7 | 18 | 0 | 83 | 95 | 7/20 | -2.00 | 78 | 0.85 | +0.40 | ··S··M | -0.19% | LOSS |
| 16 | **NATIONALUM** | SELL | 09:50 | 0.513 | 1/1 | fresh breakout | 0.29 | 1 | 55 | 10 | +7.0 | 3 | 5 | 0 | 14 | 33 | 11/20 | -1.62 | 73 | 0.33 | +0.02 | C···F· | -0.21% | LOSS |
| 17 | **PHOENIXLTD** | SELL | 10:25 | 0.261 | 1/1 | extended breakout | 0.43 | 1 | 94 | 1 | +1.5 | 7 | 0 | 0 | 68 | 37 | 19/20 | -1.66 | 82 | 0.52 | +0.33 | ··SR·· | -0.27% | LOSS |
| 18 | **ADANIGREEN** | SELL | 12:00 | 0.511 | 1/1 | fresh breakout | 0.33 | 2 | 54 | 12 | +6.4 | 5 | 10 | 30 | 92 | 68 | 11/20 | -2.26 | 74 | 0.26 | +0.03 | C···F· | -0.31% | LOSS |
| 19 | **ADANIGREEN** | SELL | 12:00 | 0.460 | 1/1 | fresh breakout | 0.32 | 2 | 54 | 10 | +8.1 | 5 | 10 | 0 | 76 | 69 | 15/20 | -2.10 | 74 | 0.29 | +0.06 | ····F· | -0.34% | LOSS |
| 20 | **EICHERMOT** | SELL | 10:00 | 0.467 | 1/1 | fresh breakout | 0.32 | 1 | 72 | 6 | +9.3 | 7 | 3 | 0 | 74 | 88 | 18/20 | -1.24 | 73 | 0.37 | +0.10 | ··S·F· | -0.34% | LOSS |
| 21 | **M&M** | SELL | 10:25 | 0.464 | 1/1 | fresh breakout | 0.33 | 1 | 71 | 8 | +2.9 | 8 | 2 | 0 | 66 | 73 | 18/20 | -1.47 | 69 | 0.31 | +0.05 | ··S·F· | -0.34% | LOSS |
| 22 | **M&M** | SELL | 10:25 | 0.453 | 1/1 | fresh breakout | 0.32 | 1 | 66 | 8 | -6.7 | 5 | 2 | 0 | 68 | 75 | 18/20 | -1.47 | 69 | 0.35 | +0.09 | ····F· | -0.38% | LOSS |
| 23 | **APLAPOLLO** | BUY | 10:10 | 0.242 | 1/1 | extended breakout | 0.29 | 1 | 17 | 17 | +14.3 | 5 | 1 | 0 | 83 | 61 | 5/20 | +3.49 | 88 | 0.93 | +0.53 | ·····M | -0.39% | LOSS |
| 24 | **BDL** | BUY | 09:45 | 0.230 | 1/1 | extended breakout | 0.44 | 2 | 87 | 3 | +25.7 | 4 | 0 | 100 | 100 | 94 | 20/20 | +2.25 | 69 | 1.51 | +0.61 | ·KSR·· | -0.75% | LOSS |
| 25 | **MAHABANK** | BUY | 10:25 | 0.408 | 1/1 | confirmed breakout | 0.31 | 1 | 18 | 16 | -6.9 | 5 | 38 | 0 | 53 | 68 | 4/20 | +3.79 | 74 | 0.45 | +0.11 | ····FM | -0.86% | LOSS |
| 26 | **BANDHANBNK** | BUY | 09:50 | 0.454 | 1/1 | fresh breakout | 0.32 | 2 | 46 | 8 | +5.0 | 5 | 0 | 57 | 14 | 91 | 14/20 | +2.49 | 75 | 1.03 | +0.05 | ····F· | -0.91% | LOSS |
| 27 | **MAHABANK** | BUY | 10:25 | 0.259 | 1/1 | extended breakout | 0.34 | 1 | 14 | 16 | -11.7 | 5 | 43 | 0 | 89 | 75 | 3/20 | +4.45 | 74 | 0.70 | +0.36 | ·····M | -1.11% | LOSS |

`Flags` — six gates, one letter each, `·` where the gate fails: **C** conviction ≥ 0.50 · **K** combo ≥ 0.40 with ≥ 2 gates · **S** sector score > 70 · **R** sector rank ≤ 3 · **F** extension ≤ 0.30% (fresh/confirmed breakout) · **M** movers rank ≤ 10. These are the thresholds the repo's own studies used (`m16_conviction.py` for C/K, the old fail-closed board for S/R, the freshness study for F, the movers combo for M). They are applied here only as *description* — M16 ran advisory today and none of them filtered the alerts.

## 6. Each factor against the outcome

Every factor cut into its own quartiles over these alerts; the cells are the **median Ema9Trail %** of each quartile (≈ 7 alerts per bucket) and `edge` is the monotonic direction — ↑ higher factor did better, ↓ lower factor did better, ~ no order. With 27 alerts this is a hypothesis, not a result.

| factor | Q1 (low) | Q2 | Q3 | Q4 (high) | best bucket | edge |
|---|---|---|---|---|---|---|
| Conviction score | -0.39% | -0.34% | -0.03% | -0.02% | Q4 (-0.02%) | ↑ |
| Best-combo score | -0.38% | -0.31% | -0.03% | +0.34% | Q4 (+0.34%) | ↑ |
| Sector persistence score | -0.39% | -0.21% | -0.02% | +0.51% | Q4 (+0.51%) | ↑ |
| Sector rank (lower is better) | -0.01% | -0.03% | -0.34% | -0.34% | Q1 (-0.01%) | ~ |
| Sector 15-min slope | -0.00% | -0.27% | -0.08% | +0.04% | Q4 (+0.04%) | ~ |
| OI signal | -0.27% | -0.08% | -0.11% | -0.04% | Q4 (-0.04%) | ~ |
| Flow signal | -0.01% | -0.08% | -0.04% | -0.31% | Q1 (-0.01%) | ~ |
| Structure signal | -0.02% | -0.34% | -0.05% | -0.01% | Q4 (-0.01%) | ~ |
| Movers day % at the alert | -0.00% | -0.08% | -0.28% | -0.75% | Q1 (-0.00%) | ↓ |
| Own recomputed score | +0.42% | -0.34% | -0.02% | -0.12% | Q1 (+0.42%) | ~ |
| Extension beyond the BOS % | -0.01% | -0.31% | -0.00% | -0.27% | Q3 (-0.00%) | ~ |
| EMA9 risk (1R as % of price) | -0.31% | -0.05% | +0.24% | -0.39% | Q3 (+0.24%) | ~ |

**Sector rank is inverted**: rank 1 is the strongest board in the market, so a ↓ on that row means *lower rank did better* — and this morning the mid-table sectors beat the top-ranked ones. The four edge signals and conviction/combo cover only the 27 delivered alerts; the sector columns cover all 27; movers covers the 24 that were on its lists.

## 7. A composite rank, and whether combining the factors ordered the morning

Each factor normalised 0–1 over these alerts (inverted for rank and risk) and averaged with the weights the repo's own study produced — sector persistence is the strongest separator (`m16_conviction.py` docstring: d=1.43), conviction next (d=0.63 / 0.57), freshness weakest (d=0.28): sector score 0.30, sector rank 0.15, sector slope 0.10, conviction 0.20, combo 0.10, OI 0.05, flow 0.05, freshness 0.05. It is a **description of this morning, not a live rule** — the weights come from other sessions.

**Spearman of the composite against the trail result: +0.63** — against conviction alone +0.60 and sector score alone +0.52. Combining the factors did not beat conviction on its own today.

| C-rank | Symbol | Side | Composite | Conv | Combo | Sec | Srank | Slope | OI | Flow | Fresh | Ema9Trail | W/L |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **ETERNAL** | BUY | 0.91 | 0.713 | 0.56 | 90 | 3 | +12.2 | 58 | 86 | +0.01 | +1.65% | WIN |
| 2 | **PIIND** | SELL | 0.79 | 0.693 | 0.48 | 87 | 2 | -0.4 | 28 | 45 | +0.01 | +0.68% | WIN |
| 3 | **PIIND** | SELL | 0.76 | 0.593 | 0.48 | 87 | 2 | -0.4 | 28 | 45 | -0.19 | +0.88% | WIN |
| 4 | **PGEL** | SELL | 0.72 | 0.617 | 0.41 | 82 | 4 | +8.3 | 5 | 67 | +0.07 | -0.08% | LOSS |
| 5 | **PGEL** | SELL | 0.70 | 0.596 | 0.39 | 79 | 4 | +5.1 | 15 | 72 | +0.01 | -0.02% | FLAT |
| 6 | **VBL** | SELL | 0.69 | 0.669 | 0.42 | 72 | 5 | +6.8 | 7 | 61 | +0.07 | +0.14% | WIN |
| 7 | **BLUESTARCO** | SELL | 0.68 | 0.634 | 0.39 | 73 | 5 | +7.2 | 1 | 80 | +0.02 | -0.02% | FLAT |
| 8 | **BLUESTARCO** | SELL | 0.67 | 0.621 | 0.40 | 73 | 5 | +6.4 | 1 | 74 | +0.04 | -0.05% | FLAT |
| 9 | **DIXON** | SELL | 0.63 | 0.492 | 0.38 | 82 | 4 | +8.3 | 2 | 29 | +0.01 | -0.01% | FLAT |
| 10 | **BDL** | BUY | 0.62 | 0.230 | 0.44 | 87 | 3 | +25.7 | 0 | 100 | +0.61 | -0.75% | LOSS |
| 11 | **BANKINDIA** | BUY | 0.62 | 0.412 | 0.45 | 85 | 4 | -5.7 | 8 | 82 | +0.19 | +0.34% | WIN |
| 12 | **PHOENIXLTD** | SELL | 0.61 | 0.261 | 0.43 | 94 | 1 | +1.5 | 0 | 68 | +0.33 | -0.27% | LOSS |
| 13 | **AMBER** | SELL | 0.59 | 0.501 | 0.37 | 70 | 7 | +3.8 | 17 | 83 | +0.25 | -0.04% | FLAT |
| 14 | **EICHERMOT** | SELL | 0.58 | 0.467 | 0.32 | 72 | 6 | +9.3 | 3 | 74 | +0.10 | -0.34% | LOSS |
| 15 | **FORCEMOT** | SELL | 0.56 | 0.594 | 0.33 | 62 | 7 | +8.4 | 3 | 24 | +0.08 | +0.91% | WIN |
| 16 | **AMBER** | SELL | 0.56 | 0.359 | 0.38 | 73 | 5 | +7.2 | 18 | 83 | +0.40 | -0.19% | LOSS |
| 17 | **HEROMOTOCO** | SELL | 0.56 | 0.417 | 0.34 | 72 | 6 | +9.3 | 2 | 68 | +0.12 | +0.42% | WIN |
| 18 | **M&M** | SELL | 0.54 | 0.464 | 0.33 | 71 | 8 | +2.9 | 2 | 66 | +0.05 | -0.34% | LOSS |
| 19 | **ADANIGREEN** | SELL | 0.50 | 0.511 | 0.33 | 54 | 12 | +6.4 | 10 | 92 | +0.03 | -0.31% | LOSS |
| 20 | **M&M** | SELL | 0.49 | 0.453 | 0.32 | 66 | 8 | -6.7 | 2 | 68 | +0.09 | -0.38% | LOSS |
| 21 | **ADANIGREEN** | SELL | 0.48 | 0.460 | 0.32 | 54 | 10 | +8.1 | 10 | 76 | +0.06 | -0.34% | LOSS |
| 22 | **NATIONALUM** | SELL | 0.46 | 0.513 | 0.29 | 55 | 10 | +7.0 | 5 | 14 | +0.02 | -0.21% | LOSS |
| 23 | **BANDHANBNK** | BUY | 0.42 | 0.454 | 0.32 | 46 | 8 | +5.0 | 0 | 14 | +0.05 | -0.91% | LOSS |
| 24 | **MAHABANK** | BUY | 0.25 | 0.408 | 0.31 | 18 | 16 | -6.9 | 38 | 53 | +0.11 | -0.86% | LOSS |
| 25 | **APLAPOLLO** | BUY | 0.17 | 0.242 | 0.29 | 17 | 17 | +14.3 | 1 | 83 | +0.53 | -0.39% | LOSS |
| 26 | **MAHABANK** | BUY | 0.17 | 0.259 | 0.34 | 14 | 16 | -11.7 | 43 | 89 | +0.36 | -1.11% | LOSS |
| 27 | **MANAPPURAM** | SELL | 0.17 | 0.328 | 0.23 | 26 | 20 | -9.3 | 4 | 91 | +0.24 | -0.00% | FLAT |

Top third by composite: **+0.352%** mean, 4 WIN / 1 LOSS. Bottom third: **-0.502%** mean, 0 WIN / 8 LOSS. Riding all 27 to the bell instead: +0.160%.

## 8. One line per name — the first message for each

A name that got an `RB` tap and then a `CC` confirmation was one trade, not two. This is the first message per symbol/side/candle, so it reads as the number of distinct trades the alerts actually opened. `first msg` is what that first message was.

**20 distinct alerted trades.** Mean trail **-0.021%**, median **-0.033%**, **6 WIN / 9 LOSS / 5 FLAT**.

| # | symbol | side | first msg | entry time | entry | SL | SL hit | exit time | hold | trail | full-day best | worst | last | conv | W/L |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **ETERNAL** | BUY | DB | 09:40 | 394.55 | 389.24 | - | 11:00 | 16 | +1.65% | +2.80% | -0.23% | +2.08% | 0.713 | WIN |
| 2 | **FORCEMOT** | SELL | CO | 09:45 | 23,660.00 | 23,822.55 | 12:50 | 12:00 | 27 | +0.91% | +1.01% | -2.09% | -1.61% | 0.594 | WIN |
| 3 | **PIIND** | SELL | RB† | 10:20 | 1,603.60 | 1,611.57 | - | 12:15 | 23 | +0.68% | +0.92% | -0.02% | +0.22% | 0.693 | WIN |
| 4 | **HEROMOTOCO** | SELL | DB | 10:00 | 5,482.50 | 5,505.39 | - | 11:10 | 14 | +0.42% | +1.32% | -0.02% | +1.23% | 0.417 | WIN |
| 5 | **BANKINDIA** | BUY | DB | 09:50 | 180.43 | 179.19 | - | 10:40 | 10 | +0.34% | +1.97% | -0.34% | +0.19% | 0.412 | WIN |
| 6 | **VBL** | SELL | DB | 10:00 | 434.70 | 436.82 | - | 11:05 | 13 | +0.14% | +0.71% | -0.18% | +0.41% | 0.669 | WIN |
| 7 | **MANAPPURAM** | SELL | CC | 11:40 | 269.95 | 271.26 | 14:15 | 12:30 | 10 | -0.00% | +0.41% | -0.63% | -0.43% | 0.328 | FLAT |
| 8 | **DIXON** | SELL | RB† | 10:30 | 13,391.00 | 13,453.30 | - | 11:10 | 8 | -0.01% | +4.29% | +0.01% | +4.30% | 0.492 | FLAT |
| 9 | **PGEL** | SELL | RB† | 10:25 | 566.75 | 568.40 | - | 11:15 | 10 | -0.02% | +1.53% | +0.02% | +1.50% | 0.596 | FLAT |
| 10 | **BLUESTARCO** | SELL | RB† | 10:10 | 1,758.40 | 1,765.35 | 12:15 | 11:10 | 12 | -0.02% | +0.34% | -0.77% | -0.65% | 0.634 | FLAT |
| 11 | **AMBER** | SELL | RB† | 10:05 | 6,940.00 | 6,988.70 | - | 11:05 | 12 | -0.04% | +0.76% | -0.04% | +0.12% | 0.501 | FLAT |
| 12 | **NATIONALUM** | SELL | DB | 09:50 | 306.75 | 307.75 | 15:05 | 10:10 | 4 | -0.21% | +0.59% | -0.99% | -0.86% | 0.513 | LOSS |
| 13 | **PHOENIXLTD** | SELL | DB | 10:25 | 2,235.20 | 2,246.83 | 11:50 | 11:15 | 10 | -0.27% | +0.27% | -0.74% | -0.71% | 0.261 | LOSS |
| 14 | **ADANIGREEN** | SELL | RB† | 12:00 | 1,182.70 | 1,186.10 | 12:30 | 12:30 | 6 | -0.34% | -0.04% | -0.41% | +0.10% | 0.460 | LOSS |
| 15 | **EICHERMOT** | SELL | CO | 10:00 | 8,126.50 | 8,156.28 | 11:40 | 10:15 | 3 | -0.34% | +0.10% | -1.03% | -0.91% | 0.467 | LOSS |
| 16 | **M&M** | SELL | RB† | 10:25 | 3,349.00 | 3,360.66 | 11:00 | 11:00 | 7 | -0.38% | -0.16% | -0.60% | -0.53% | 0.453 | LOSS |
| 17 | **APLAPOLLO** | BUY | DB | 10:10 | 1,622.50 | 1,607.48 | - | 10:45 | 7 | -0.39% | +0.57% | -0.73% | +0.46% | 0.242 | LOSS |
| 18 | **BDL** | BUY | CC | 09:45 | 1,157.70 | 1,140.20 | 11:40 | 10:25 | 8 | -0.75% | +0.43% | -2.95% | -2.66% | 0.230 | LOSS |
| 19 | **MAHABANK** | BUY | RB† | 10:25 | 104.50 | 104.03 | 10:40 | 10:40 | 3 | -0.86% | +1.92% | -1.15% | +1.44% | 0.408 | LOSS |
| 20 | **BANDHANBNK** | BUY | RB† | 09:50 | 162.44 | 160.76 | 10:30 | 10:20 | 6 | -0.91% | +0.19% | -1.80% | -1.35% | 0.454 | LOSS |

## 9. What these scores said

With 27 rows this is a description of the morning, not a backtest. Rank correlation with the trail result: conviction **+0.60**, best-combo **+0.51**, OI **+0.27**, volume **-0.27**, flow **-0.17**, structure **+0.06**, sector score **+0.52**, sector slope **+0.11**, own score **+0.07**, BOS extension **-0.43**. Treat every one of them as noise below ±0.4 at this sample size.

**Conviction**

| bucket | n | median trail | mean trail | win % | mean full-day best |
|---|---|---|---|---|---|
| <0.40 | 6 | -0.33% | -0.45% | 0% | +0.66% |
| 0.40-0.50 | 9 | -0.34% | -0.27% | 22% | +1.05% |
| 0.50-0.60 | 6 | -0.03% | +0.20% | 33% | +0.83% |
| >0.60 | 6 | +0.06% | +0.39% | 50% | +1.09% |

**Sector persistence score**

| bucket | n | median trail | mean trail | win % | mean full-day best |
|---|---|---|---|---|---|
| <40 | 4 | -0.63% | -0.59% | 0% | +1.14% |
| 40-55 | 3 | -0.34% | -0.52% | 0% | +0.04% |
| 55-70 | 3 | -0.21% | +0.11% | 33% | +0.48% |
| >70 | 17 | -0.02% | +0.12% | 35% | +1.11% |

**Day change on the movers list at the alert**

| bucket | n | median trail | mean trail | win % | mean full-day best |
|---|---|---|---|---|---|
| flat/negative | 20 | -0.04% | +0.02% | 25% | +0.77% |
| 2-4% | 6 | -0.57% | -0.16% | 33% | +1.31% |
| >4% | 1 | -1.11% | -1.11% | 0% | +1.67% |

**EMA9 risk (R as % of price)**

| bucket | n | median trail | mean trail | win % | mean full-day best |
|---|---|---|---|---|---|
| <=0.30% | 4 | -0.17% | +0.05% | 25% | +0.65% |
| 0.30-0.60% | 14 | -0.06% | -0.09% | 21% | +0.88% |
| 0.60-1.20% | 7 | -0.19% | -0.20% | 29% | +0.97% |
| >1.20% | 2 | +0.45% | +0.45% | 50% | +1.62% |

## 10. The list in the order the desk saw it

| sent | symbol | side | entry time | entry | SL | SL hit | exit time | trail | best | worst | last | read |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 09:45:34 | **ETERNAL** | BUY | 09:40 | 394.55 | 389.24 | - | 11:00 | +1.65% | +2.80% | -0.23% | +2.08% | paid |
| 09:50:20 | **BDL** | BUY | 09:45 | 1,157.70 | 1,140.20 | 11:40 | 10:25 | -0.75% | +0.43% | -2.95% | -2.66% | bled |
| 09:51:27 | **FORCEMOT** | SELL | 09:45 | 23,660.00 | 23,822.55 | 12:50 | 12:00 | +0.91% | +1.01% | -2.09% | -1.61% | paid |
| 09:54:06 | **BANDHANBNK** | BUY | 09:50 | 162.44 | 160.76 | 10:30 | 10:20 | -0.91% | +0.19% | -1.80% | -1.35% | bled |
| 09:55:45 | **BANKINDIA** | BUY | 09:50 | 180.43 | 179.19 | - | 10:40 | +0.34% | +1.97% | -0.34% | +0.19% | gave it back |
| 09:55:52 | **NATIONALUM** | SELL | 09:50 | 306.75 | 307.75 | 15:05 | 10:10 | -0.21% | +0.59% | -0.99% | -0.86% | chopped |
| 10:05:45 | **HEROMOTOCO** | SELL | 10:00 | 5,482.50 | 5,505.39 | - | 11:10 | +0.42% | +1.32% | -0.02% | +1.23% | gave it back |
| 10:05:59 | **VBL** | SELL | 10:00 | 434.70 | 436.82 | - | 11:05 | +0.14% | +0.71% | -0.18% | +0.41% | chopped |
| 10:06:57 | **EICHERMOT** | SELL | 10:00 | 8,126.50 | 8,156.28 | 11:40 | 10:15 | -0.34% | +0.10% | -1.03% | -0.91% | chopped |
| 10:08:15 | **AMBER** | SELL | 10:05 | 6,940.00 | 6,988.70 | - | 11:05 | -0.04% | +0.76% | -0.04% | +0.12% | chopped |
| 10:11:56 | **AMBER** | SELL | 10:05 | 6,929.50 | 6,988.70 | - | 11:05 | -0.19% | +0.61% | -0.19% | -0.03% | chopped |
| 10:12:20 | **BLUESTARCO** | SELL | 10:10 | 1,758.40 | 1,765.35 | 12:15 | 11:10 | -0.02% | +0.34% | -0.77% | -0.65% | chopped |
| 10:16:59 | **BLUESTARCO** | SELL | 10:10 | 1,758.00 | 1,765.35 | 12:15 | 11:10 | -0.05% | +0.32% | -0.80% | -0.68% | chopped |
| 10:20:02 | **APLAPOLLO** | BUY | 10:10 | 1,622.50 | 1,607.48 | - | 10:45 | -0.39% | +0.57% | -0.73% | +0.46% | chopped |
| 10:23:06 | **PIIND** | SELL | 10:20 | 1,603.60 | 1,611.57 | - | 12:15 | +0.68% | +0.92% | -0.02% | +0.22% | paid |
| 10:25:07 | **PIIND** | SELL | 10:20 | 1,606.80 | 1,611.57 | - | 12:15 | +0.88% | +1.12% | +0.18% | +0.42% | paid |
| 10:26:57 | **PGEL** | SELL | 10:25 | 566.75 | 568.40 | - | 11:15 | -0.02% | +1.53% | +0.02% | +1.50% | gave it back |
| 10:27:02 | **MAHABANK** | BUY | 10:25 | 104.50 | 104.03 | 10:40 | 10:40 | -0.86% | +1.92% | -1.15% | +1.44% | bled |
| 10:29:09 | **M&M** | SELL | 10:25 | 3,349.00 | 3,360.66 | 11:00 | 11:00 | -0.38% | -0.16% | -0.60% | -0.53% | chopped |
| 10:31:46 | **PGEL** | SELL | 10:25 | 566.40 | 568.40 | - | 11:15 | -0.08% | +1.47% | -0.04% | +1.44% | gave it back |
| 10:31:48 | **MAHABANK** | BUY | 10:25 | 104.76 | 104.03 | 10:40 | 10:40 | -1.11% | +1.67% | -1.39% | +1.18% | bled |
| 10:31:57 | **M&M** | SELL | 10:25 | 3,350.20 | 3,360.66 | 11:00 | 11:00 | -0.34% | -0.13% | -0.56% | -0.50% | chopped |
| 10:34:12 | **DIXON** | SELL | 10:30 | 13,391.00 | 13,453.30 | - | 11:10 | -0.01% | +4.29% | +0.01% | +4.30% | gave it back |
| 10:41:10 | **PHOENIXLTD** | SELL | 10:25 | 2,235.20 | 2,246.83 | 11:50 | 11:15 | -0.27% | +0.27% | -0.74% | -0.71% | chopped |
| 11:45:52 | **MANAPPURAM** | SELL | 11:40 | 269.95 | 271.26 | 14:15 | 12:30 | -0.00% | +0.41% | -0.63% | -0.43% | chopped |
| 12:02:05 | **ADANIGREEN** | SELL | 12:00 | 1,182.70 | 1,186.10 | 12:30 | 12:30 | -0.34% | -0.04% | -0.41% | +0.10% | chopped |
| 12:05:38 | **ADANIGREEN** | SELL | 12:00 | 1,183.00 | 1,186.10 | 12:30 | 12:30 | -0.31% | -0.02% | -0.39% | +0.13% | chopped |

## 11. Limits

- **27 messages**, of which 17 are classed as entries (final confirmation, close-only or direct BOS); the rest are `RUNNING_BREAK` provisional taps and `CLOSE_FAILED` risk updates ("CANDLE CLOSE - BOS FAILED, not an entry") and provisional `RUNNING_BREAK` taps that were later confirmed or superseded. A name can legitimately appear twice (RB then CC) and both are shown, because both were sent.
- One `CLOSE_CONFIRMED` for DIXON was **duplicate-suppressed** (the RUNNING_BREAK for the same candle had already gone out) and so is not in this list — it is the 28th outbox item.
- Prices are the message price, not a fill. No costs, no slippage, no sizing, no P&L claim; the trail exit is filled at the triggering close and the last bar is 15:25.
- "Why only 27" — the audit records 183 events and 151 entry candles, but only the alerts that passed the outbox were sent. Everything else stayed internal; the full 151-row view is in `m16-2026-12-09-trade-ranking.md`.
