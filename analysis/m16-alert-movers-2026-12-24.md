# Where the seven alerts stood on the movers ranking when they fired

Session 2026-12-24. `reports/M16/movers_tape_2026-12-24.jsonl.gz` keeps one NSE snapshot per five-minute bucket, so the ranking below is the list the engine was actually holding at that minute. Each row prints the snapshot's own `as_of` clock — the exchange had published it a couple of minutes earlier — so this is the list that existed when the signal printed, not a list rebuilt from today's tape.

## 1. At the minute the pullback signal fired

| # | alert | side | seed | signal | % chg at the signal | NSE list then (as of) | 20th row of that side | name vs the cut | own-bars rank on the side | among F&O only |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | <b>DMART</b> | SELL | 10:00 | <b>10:35</b> | -0.36% | not on it, 0 of 20 (as of 10:32:21) | KFINTECH -1.64% | +1.28% | 154 of 350 | 88 of 216 |
| 2 | <b>LTM</b> | SELL | 09:30 | <b>10:55</b> | -1.00% | not on it, 0 of 20 (as of 10:52:26) | OBEROIRLTY -1.71% | +0.71% | 87 of 309 | 53 of 199 |
| 3 | <b>SONACOMS</b> | BUY | 10:15† | <b>11:00</b> | +0.37% | not on it, 0 of 20 (as of 10:57:27) | TATAELXSI +0.60% | -0.23% | 52 of 244 | 32 of 172 |
| 4 | <b>MARUTI</b> | SELL | 10:15 | <b>11:15</b> | -0.10% | not on it, 0 of 20 (as of 11:12:31) | VOLTAS -1.80% | +1.70% | 150 of 244 | 109 of 172 |
| 5 | <b>MCX</b> | SELL | 10:40 | <b>11:15</b> | -0.25% | not on it, 0 of 20 (as of 11:12:31) | VOLTAS -1.80% | +1.55% | 140 of 244 | 102 of 172 |
| 6 | <b>AMBER</b> | SELL | 10:15 | <b>11:25</b> | -0.82% | not on it, 0 of 20 (as of 11:22:33) | MAHABANK -1.77% | +0.95% | 75 of 244 | 50 of 172 |
| 7 | <b>MARICO</b> | SELL | 10:45 | <b>11:25</b> | -0.49% | not on it, 0 of 20 (as of 11:22:33) | MAHABANK -1.77% | +1.28% | 110 of 244 | 77 of 172 |

**0 of the 7 were on the exchange's list on their own side.** The list is 20 rows a side and the cut is hard:

* the 20th loser ran between -1.80% and -1.64%;
* the 20th gainer was +0.60%;

"Name vs the cut" is the alert's own % change minus the 20th row's, both on the same side: a positive number means the name was simply not moving enough yet to be on the list, however clean its pullback was. On the short side the whole book sat between -1.00% and -0.10% while the list cut sat around -1.75%.

## 2. At the seed, which is a different decision

| # | alert | seed | setup phase at the seed | emission | movers gate at the seed | NSE list at the seed | setup's % chg then |
|---|---|---|---|---|---|---|---|
| 1 | <b>DMART</b> | 10:00 | confirmed — SWING_BOS | emitted at 10:00 | block — not on the losers list (NSE, 20 rows); entry suppressed | not on it, 0 of 20 (as of 09:57:12) | -0.48% |
| 2 | <b>LTM</b> | 09:30 | expired — confirmation cutoff reached (11:35 IST) | never emitted | never asked | not on it, 0 of 20 (as of 09:27:06) | -1.27% |
| 3 | <b>SONACOMS</b> | 10:15 | chart seed — the tape has no setup at this bar | emitted at 10:10 | block — not on the gainers list (NSE, 20 rows); entry suppressed | not on it, 0 of 20 (as of 10:12:16) | +0.73% |
| 4 | <b>MARUTI</b> | 10:15 | expired — confirmation cutoff reached (11:35 IST) | never emitted | never asked | not on it, 0 of 20 (as of 10:12:16) | -0.15% |
| 5 | <b>MCX</b> | 10:40 | invalid — pullback retraced more than 50% during running candle | never emitted | never asked | not on it, 0 of 20 (as of 10:37:22) | -0.24% |
| 6 | <b>AMBER</b> | 10:15 | expired — confirmation cutoff reached (11:35 IST) | never emitted | never asked | not on it, 0 of 20 (as of 10:12:16) | -0.59% |
| 7 | <b>MARICO</b> | 10:45 | expired — confirmation cutoff reached (11:35 IST) | never emitted | never asked | not on it, 0 of 20 (as of 10:42:23) | -0.66% |

Only **2 of 7 seeds ever reached an emission**, and both of those were blocked by the gate (SONACOMS, DMART). The other 5 never got that far — expired: 4, invalid: 1 — so the movers list was never consulted for them at all. The table above is the first moment in the session at which each of these seven names was put up against the exchange's board.

## 3. What that does and does not mean

* **The OPT path is movers-exempt on purpose** (`M16_OPT_MOVERS_EXEMPT=1`). The gate is stamped on the alert and never used to suppress it: `m16_opt_pullback.py`'s own header records that on the 8-session replay the blocked-by-movers trades beat the ones the gate passed, which is why the exemption is on. A 0-of-7 off-list result is therefore the design working, not a defect.
* **Being off the list is not a symbol defect, it is what a top-20 of the whole F&O market means.** The engine's own-bars columns show these names were mid-board, not absent: SONACOMS stood 32 of 172 among F&O names on its side at that minute, the closest any of them came.
* **The list itself was fresh** — 7 of the 7 snapshots used here are `status = OK`, aged 159–207 s, well inside the 900 s window — so an off-list reading cannot be blamed on a stale board. The 1 stale bucket on this tape (09:15) falls before or outside these signals.
* **The denominators are printed** because the tape does not carry every symbol at every bucket: the rank is against the names that can be priced at that minute, so the all-names column runs 244–350 and the F&O column 172–216 rather than a fixed number.

† the seed is the chart's reading, not the tape's (`analysis/m16-chart-seeds-2026-12-24.json`).

## Reproduce

```
python3 analysis/m16-alert-movers.py
```
