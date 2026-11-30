# M16 — 2026-11-30: every entry, F&O vs non-F&O, and what price did afterwards

Source: `audit_M16_2026-11-30.pdf` / `activity_M16_2026-11-30.txt` (sections 5, 7, 8, 9 of the audit).
Machine-readable: `analysis/m16-2026-11-30-trades.csv` (one row per entry candle, 60 rows), `analysis/m16-2026-11-30-observations.csv` (all 102 alert observations). Both are reproducible with `python analysis/m16_trade_split.py activity_M16_2026-11-30.txt`.

## 1. What is counted, and what is not

- The audit tracked **229 indicator signals**, of which **102 continuation observations** reached the outbox stage (delivered 80, duplicate-suppressed 14, no outbox item 8, undelivered 0), over 20300 recorded 5-minute candles across 400 symbols.
- Those 102 observations collapse to **60 distinct entry candles** — one alert per symbol/side/candle — of which 50 are entries and 10 are failed-candle risk updates.
- **50 of them are entries**: 32 `CLOSE_CONFIRMED`, 10 `DIRECT_BOS_CONFIRMED`, 8 `CLOSE_ONLY`. The other 10 are `CLOSE_FAILED` — the engine labels these *"CANDLE CLOSE — BOS FAILED (not an entry)"*, so they are risk updates, kept in the CSV with `is_entry=0` and listed separately in §6.
- **Timing.** `BOS set` is when the pre-breakout extreme that became the BOS was printed (audit §5); `breakout window` is the 5-minute candle that broke it; `first alert` is the first message emitted for that candle with its delay against the end of the window — **negative = caught intrabar** (provisional `RB`), positive = emitted after the candle closed (the 30 `DELAYED` re-entries sit at +0.6 to +11.5 min). `confirmed` is the follow-up `CC`/`DB`/`CO` message when there was one. Codes: RB running break (provisional) · CC close confirmed · DB direct-BOS close · CO close only · CF close failed.
- "After entry" = the audit's own later-price record: the event candle is excluded, every following **5-minute** candle is used, `best`/`worst` are directional extrema (favourable / adverse) and `last` is the final recorded candle. No fills, stops, targets or fees — price behaviour, not P&L.
- Groups: **F&O** = `fno_universe.csv` (210 names); **non-F&O** = the extra universe scanned via `M16_EXTRA_UNIVERSE=1`. Entry rule, board handling and alert format are identical for both.

## 2. Headline

- **50 entries: 33 F&O, 17 non-F&O.** Non-F&O was the better half: median favourable excursion **+1.20% vs +0.49%**, median close **+0.42% vs -0.18%**.
- **F&O follow-through is the weak spot**: 17/33 never went +0.5% in their direction, and only 4/33 finished with best ≥ 1% and close ≥ +0.5%.
- **Non-F&O**: 9/17 reached ≥ +1% favourable, 7/17 kept it to the close, 1/17 closed below −1% (F&O: 6/33).
- **Downside is comparable**: median worst -0.51% (F&O) vs -0.61% (non-F&O); a −1% touch in 8/33 and 6/17. The difference is the upside, not the risk.
- **30/50 entries were DELAYED re-entries** and they were not worse than the timely ones — F&O: delayed median close -0.10% vs -0.26% timely; non-F&O: +0.49% vs +0.27%.

## 3. Side by side

| group | entries | BUY/SELL | best: mean / median | last: mean / median | reached +0.5% | closed > 0 | touched −1% | held to close |
|---|---|---|---|---|---|---|---|---|
| F&O (210) | 33 | 21/12 | +0.66% / +0.49% | -0.25% / -0.18% | 16/33 (48%) | 12/33 (36%) | 8/33 (24%) | 4/33 (12%) |
| non-F&O (extra universe) | 17 | 7/10 | +1.27% / +1.20% | +0.43% / +0.42% | 11/17 (65%) | 11/17 (65%) | 6/17 (35%) | 7/17 (41%) |
| all | 50 | 28/22 | +0.87% / +0.55% | -0.02% / -0.13% | 27/50 (54%) | 23/50 (46%) | 14/50 (28%) | 11/50 (22%) |

`held` = favourable ≥ 1% and close ≥ +0.5%.

| group | held | gave back | mixed | no follow-through (<+0.5%) | bled (≤−1%, never +0.5%) |
|---|---|---|---|---|---|
| F&O | 4 | 6 | 6 | 10 | 7 |
| non-F&O | 7 | 1 | 3 | 3 | 3 |
| all | 11 | 7 | 9 | 13 | 10 |

### By breakout type

`direct BOS` = the final indicator label itself landed on a qualifying BOS close. `BOS close confirmed` = a pulled-back setup broke its frozen BOS and closed beyond it — every one of these first printed a provisional `RUNNING_BREAK` inside the candle (`+RB`). `BOS close-only` = no intrabar cross was seen, the entry exists only at the close.

| breakout type | entries | F&O / non-F&O | best median | worst median | close median | close mean | held |
|---|---|---|---|---|---|---|---|
| direct BOS | 10 | 5/5 | +0.55% | -0.74% | -0.16% | -0.01% | 1/10 |
| BOS close confirmed | 32 | 22/10 | +0.49% | -0.65% | -0.14% | -0.04% | 8/32 |
| BOS close-only | 8 | 6/2 | +0.70% | -0.37% | +0.05% | +0.06% | 2/8 |

All 32 `BOS close confirmed` entries had a provisional intrabar alert first; the 18 direct-BOS and close-only entries never did — they were emitted after their candle closed (8 of the 10 direct-BOS alerts were the DELAYED kind).


### By side and by time of day

| slice | n | best median | last median | last mean |
|---|---|---|---|---|
| F&O BUY | 21 | +0.47% | -0.15% | -0.27% |
| F&O SELL | 12 | +0.52% | -0.20% | -0.22% |
| non-F&O BUY | 7 | +1.53% | +0.27% | +0.35% |
| non-F&O SELL | 10 | +0.77% | +0.49% | +0.49% |
| F&O ≤10:45 | 19 | +0.42% | -0.26% | -0.53% |
| F&O >10:45 | 14 | +0.59% | +0.07% | +0.12% |
| non-F&O ≤10:45 | 10 | +1.36% | +0.64% | +0.53% |
| non-F&O >10:45 | 7 | +0.58% | +0.27% | +0.29% |

## 4. Every F&O entry (33)

| # | BOS set | breakout window | symbol | side | breakout type | BOS level | first alert (delay) | confirmed | best after | worst after | last (15:1x) | read |
|---|---------|-----------------|--------|------|---------------|-----------|---------------------|-----------|-----------|------------|--------------|------|
| 1 | 09:25 | 09:35–09:40 | **DMART** | BUY | direct BOS | 3,575.80 | 09:51:30 DB (+11.5m) | — | +0.55% | -0.25% | +0.21% | mixed |
| 2 | 09:30 | 09:40–09:45 | **APLAPOLLO** | BUY | BOS close confirmed + intrabar RB | 1,575.00 | 09:42:07 RB (-2.9m) | 09:45:10 CC (+0.2m) | +0.41% | -1.37% | -0.27% | bled |
| 3 | 09:30 | 09:40–09:45 | **GODREJPROP** | BUY | BOS close confirmed + intrabar RB | 1,999.50 | 09:44:12 RB (-0.8m) | 09:45:02 CC (+0m) | +0.13% | -2.13% | -1.83% | bled |
| 4 | 09:25 | 09:40–09:45 | **PRESTIGE** | BUY | direct BOS | 1,839.00 | 09:51:37 DB (+6.6m) | — | +0.36% | -0.87% | -0.14% | no follow-through |
| 5 | 09:40 | 09:50–09:55 | **COFORGE** | SELL | BOS close confirmed + intrabar RB | 2,008.00 | 09:54:02 RB (-1m) | 09:55:07 CC (+0.1m) | +1.15% | -2.37% | -2.24% | gave back |
| 6 | 09:25 | 09:55–10:00 | **TORNTPHARM** | SELL | direct BOS | 4,965.60 | 10:06:53 DB (+6.9m) | — | +0.25% | -1.68% | -1.26% | bled |
| 7 | 09:40 | 10:00–10:05 | **RVNL** | SELL | BOS close-only | 189.96 | 10:05:20 CO (+0.3m) | — | +0.07% | -0.51% | -0.26% | no follow-through |
| 8 | 09:45 | 10:15–10:20 | **PNB** | BUY | BOS close confirmed + intrabar RB | 149.47 | 10:19:09 RB (-0.8m) | 10:20:50 CC (+0.8m) | +0.06% | -1.25% | -0.80% | bled |
| 9 | 09:45 | 10:15–10:20 | **UNIONBANK** | BUY | BOS close-only | 216.83 | 10:20:03 CO (+0.1m) | — | +0.06% | -2.50% | -2.19% | bled |
| 10 | 09:55 | 10:20–10:25 | **BAJAJ-AUTO** | SELL | BOS close confirmed + intrabar RB | 10,371.00 | 10:23:06 RB (-1.9m) | 10:27:23 CC (+2.4m) | +1.19% | -0.53% | +0.19% | mixed |
| 11 | 10:05 | 10:20–10:25 | **MARUTI** | SELL | direct BOS | 13,730.00 | 10:27:17 DB (+2.3m) | — | +0.55% | -0.46% | -0.23% | gave back |
| 12 | 09:30 | 10:20–10:25 | **OIL** | BUY | BOS close-only | 435.70 | 10:26:37 CO (+1.6m) | — | +0.72% | -0.55% | +0.08% | mixed |
| 13 | 09:40 | 10:30–10:35 | **SHRIRAMFIN** | BUY | BOS close confirmed + intrabar RB | 947.30 | 10:33:00 RB (-2m) | 10:36:23 CC (+1.4m) | +0.47% | -2.51% | -1.55% | bled |
| 14 | 09:40 | 10:30–10:35 | **TMPV** | BUY | BOS close confirmed + intrabar RB | 262.85 | 10:32:15 RB (-2.8m) | 10:36:41 CC (+1.7m) | +0.42% | -0.49% | -0.15% | no follow-through |
| 15 | 10:10 | 10:35–10:40 | **APOLLOHOSP** | SELL | BOS close confirmed + intrabar RB | 9,085.00 | 10:38:09 RB (-1.9m) | 10:40:17 CC (+0.3m) | +0.12% | -0.46% | -0.13% | no follow-through |
| 16 | 10:05 | 10:35–10:40 | **COALINDIA** | SELL | direct BOS | 387.70 | 10:42:10 DB (+2.2m) | — | +0.63% | -0.50% | -0.18% | gave back |
| 17 | 10:10 | 10:45–10:50 | **KAYNES** | SELL | BOS close confirmed + intrabar RB | 2,724.10 | 10:47:07 RB (-2.9m) | 10:50:09 CC (+0.1m) | +0.11% | -0.80% | -0.59% | no follow-through |
| 18 | 09:50 | 10:45–10:50 | **MANKIND** | BUY | BOS close confirmed + intrabar RB | 2,716.00 | 10:47:11 RB (-2.8m) | 10:51:00 CC (+1m) | +0.81% | -0.85% | -0.70% | gave back |
| 19 | 10:05 | 10:45–10:50 | **MUTHOOTFIN** | SELL | BOS close confirmed + intrabar RB | 2,586.50 | 10:48:04 RB (-1.9m) | 10:50:56 CC (+0.9m) | +2.20% | -0.09% | +2.00% | held |
| 20 | 09:45 | 10:50–10:55 | **BANKBARODA** | BUY | BOS close confirmed + intrabar RB | 278.70 | 10:54:11 RB (-0.8m) | 10:55:43 CC (+0.7m) | +0.41% | -0.29% | +0.11% | no follow-through |
| 21 | 10:25 | 10:50–10:55 | **BDL** | BUY | BOS close confirmed + intrabar RB | 1,113.95 | 10:53:03 RB (-1.9m) | 10:56:00 CC (+1m) | +1.13% | -0.05% | +0.42% | mixed |
| 22 | 10:25 | 10:55–11:00 | **MAZDOCK** | BUY | BOS close confirmed + intrabar RB | 1,924.00 | 10:59:09 RB (-0.8m) | 11:00:56 CC (+0.9m) | +1.56% | -0.28% | -0.05% | gave back |
| 23 | 10:50 | 11:00–11:05 | **MOTHERSON** | BUY | BOS close confirmed + intrabar RB | 164.44 | 11:01:43 RB (-3.3m) | 11:05:19 CC (+0.3m) | +1.84% | -0.22% | +1.53% | held |
| 24 | 10:20 | 11:05–11:10 | **SUNPHARMA** | BUY | BOS close-only | 1,926.10 | 11:10:39 CO (+0.7m) | — | +0.69% | -0.35% | -0.25% | gave back |
| 25 | 11:05 | 11:20–11:25 | **HAL** | BUY | BOS close-only | 5,232.20 | 11:25:33 CO (+0.6m) | — | +1.39% | -0.15% | +0.76% | held |
| 26 | 09:35 | 11:25–11:30 | **INFY** | BUY | BOS close confirmed + intrabar RB | 1,177.00 | 11:28:06 RB (-1.9m) | 11:30:23 CC (+0.4m) | +1.31% | -0.39% | +0.88% | held |
| 27 | 10:10 | 11:25–11:30 | **UNITDSPR** | SELL | BOS close-only | 1,471.00 | 11:30:10 CO (+0.2m) | — | +0.50% | -0.23% | +0.03% | mixed |
| 28 | 10:15 | 11:30–11:35 | **HINDZINC** | SELL | BOS close confirmed + intrabar RB | 542.25 | 11:33:09 RB (-1.9m) | 11:35:16 CC (+0.3m) | +0.49% | -0.78% | -0.21% | no follow-through |
| 29 | 10:15 | 11:30–11:35 | **INDUSINDBK** | SELL | BOS close confirmed + intrabar RB | 951.50 | 11:32:05 RB (-2.9m) | 11:35:41 CC (+0.7m) | +1.02% | -0.27% | +0.20% | mixed |
| 30 | 11:10 | 11:35–11:40 | **NYKAA** | BUY | BOS close confirmed + intrabar RB | 357.75 | 11:38:12 RB (-1.8m) | 11:40:03 CC (+0.1m) | +0.39% | -0.88% | -0.52% | no follow-through |
| 31 | 11:15 | 11:50–11:55 | **BHARATFORG** | BUY | BOS close confirmed + intrabar RB | 1,838.90 | 11:51:27 RB (-3.5m) | 11:55:36 CC (+0.6m) | +0.21% | -1.60% | -1.12% | bled |
| 32 | 11:05 | 12:00–12:05 | **ITC** | BUY | BOS close confirmed + intrabar RB | 309.30 | 12:02:21 RB (-2.6m) | 12:05:17 CC (+0.3m) | +0.48% | -0.26% | +0.40% | no follow-through |
| 33 | 10:35 | 12:00–12:05 | **TRENT** | BUY | BOS close confirmed + intrabar RB | 3,344.80 | 12:04:15 RB (-0.8m) | 12:05:09 CC (+0.1m) | +0.25% | -0.88% | -0.55% | no follow-through |

## 5. Every non-F&O entry (17)

| # | BOS set | breakout window | symbol | side | breakout type | BOS level | first alert (delay) | confirmed | best after | worst after | last (15:1x) | read |
|---|---------|-----------------|--------|------|---------------|-----------|---------------------|-----------|-----------|------------|--------------|------|
| 1 | 09:30 | 09:50–09:55 | **FIRSTCRY** | BUY | direct BOS | 163.22 | 10:01:21 DB (+6.3m) | — | +4.04% | -0.54% | +3.05% | held |
| 2 | 09:45 | 10:00–10:05 | **NAZARA** | BUY | BOS close confirmed + intrabar RB | 392.55 | 10:03:22 RB (-1.6m) | 10:05:10 CC (+0.2m) | +0.45% | -1.45% | -0.89% | bled |
| 3 | 09:40 | 10:05–10:10 | **DCXINDIA** | SELL | direct BOS | 144.05 | 10:16:39 DB (+6.7m) | — | +0.97% | -0.89% | +0.72% | mixed |
| 4 | 09:35 | 10:15–10:20 | **ARVIND** | BUY | direct BOS | 525.30 | 10:31:21 DB (+11.3m) | — | +1.53% | -2.09% | -1.59% | gave back |
| 5 | 09:55 | 10:15–10:20 | **PARAS** | BUY | BOS close confirmed + intrabar RB | 1,378.00 | 10:16:40 RB (-3.3m) | 10:20:01 CC (+0m) | +2.22% | -0.61% | +1.18% | held |
| 6 | 10:05 | 10:20–10:25 | **THOMASCOOK** | SELL | BOS close confirmed + intrabar RB | 125.95 | 10:24:20 RB (-0.7m) | 10:26:18 CC (+1.3m) | +1.62% | -0.69% | +0.57% | held |
| 7 | 10:10 | 10:25–10:30 | **PVRINOX** | SELL | direct BOS | 1,633.00 | 10:32:12 DB (+2.2m) | — | +0.09% | -1.23% | -0.74% | bled |
| 8 | 10:20 | 10:35–10:40 | **KPIGREEN** | SELL | BOS close confirmed + intrabar RB | 312.15 | 10:38:35 RB (-1.4m) | 10:40:58 CC (+1m) | +2.44% | -1.04% | +2.24% | held |
| 9 | 10:25 | 10:45–10:50 | **CREDITACC** | SELL | BOS close confirmed + intrabar RB | 994.10 | 10:46:23 RB (-3.6m) | 10:51:05 CC (+1.1m) | +1.20% | -0.08% | +0.73% | held |
| 10 | 10:10 | 10:45–10:50 | **NEWGEN** | SELL | direct BOS | 415.25 | 10:52:04 DB (+2.1m) | — | +0.18% | -0.60% | +0.01% | no follow-through |
| 11 | 10:40 | 10:55–11:00 | **GLAND** | BUY | BOS close confirmed + intrabar RB | 3,428.70 | 10:57:33 RB (-2.5m) | 11:00:43 CC (+0.7m) | +1.65% | -0.33% | +0.62% | held |
| 12 | 10:20 | 11:00–11:05 | **NATCOPHARM** | SELL | BOS close confirmed + intrabar RB | 796.05 | 11:03:20 RB (-1.7m) | 11:06:10 CC (+1.2m) | +0.14% | -1.61% | -0.95% | bled |
| 13 | 10:15 | 11:05–11:10 | **APTUS** | SELL | BOS close confirmed + intrabar RB | 184.96 | 11:07:17 RB (-2.7m) | 11:10:22 CC (+0.4m) | +0.35% | -0.53% | -0.19% | no follow-through |
| 14 | 10:25 | 11:05–11:10 | **HONAUT** | BUY | BOS close-only | 29,680.00 | 11:10:15 CO (+0.2m) | — | +1.38% | -0.12% | +0.27% | mixed |
| 15 | 10:40 | 11:40–11:45 | **ABBOTINDIA** | BUY | BOS close confirmed + intrabar RB | 27,755.00 | 11:42:09 RB (-2.9m) | 11:45:40 CC (+0.7m) | +0.45% | -0.58% | -0.18% | no follow-through |
| 16 | 10:10 | 11:40–11:45 | **SAREGAMA** | SELL | BOS close confirmed + intrabar RB | 608.50 | 11:44:24 RB (-0.6m) | 11:45:37 CC (+0.6m) | +0.58% | -1.23% | +0.42% | mixed |
| 17 | 11:40 | 11:50–11:55 | **INTELLECT** | SELL | BOS close-only | 577.15 | 11:55:33 CO (+0.6m) | — | +2.23% | -0.38% | +2.05% | held |

## 6. The 10 `CLOSE_FAILED` risk updates (not entries)

These candles broke the BOS but closed back through EMA9/EMA10 — a risk update was sent and no entry was counted.

| breakout window | symbol | group | side | best after | worst after | last |
|---|---|---|---|---|---|---|
| 09:55–10:00 | PRUDENT | NON-F&O | BUY | +0.16% | -2.79% | -2.35% |
| 10:00–10:05 | FORCEMOT | F&O | BUY | +1.23% | -0.88% | -0.46% |
| 10:00–10:05 | SBICARD | F&O | BUY | +0.48% | -0.34% | +0.01% |
| 10:05–10:10 | SJVN | NON-F&O | SELL | +0.95% | -0.28% | +0.40% |
| 10:15–10:20 | ESCORTS | NON-F&O | BUY | +0.36% | -1.06% | -0.36% |
| 10:45–10:50 | IEX | F&O | SELL | +1.29% | -1.53% | +0.66% |
| 11:10–11:15 | ONGC | F&O | SELL | +0.34% | -0.69% | -0.62% |
| 11:15–11:20 | ALKEM | F&O | BUY | +0.45% | -0.23% | +0.45% |
| 11:35–11:40 | ASTRAL | F&O | BUY | +0.34% | -0.39% | -0.29% |
| 11:40–11:45 | COROMANDEL | NON-F&O | BUY | +0.42% | -1.13% | -0.96% |

## 7. What stands out

**Best six by close** — FIRSTCRY (BUY, NON-F&O, breakout 09:50) best +4.04% → close +3.05%; KPIGREEN (SELL, NON-F&O, breakout 10:35) best +2.44% → close +2.24%; INTELLECT (SELL, NON-F&O, breakout 11:50) best +2.23% → close +2.05%; MUTHOOTFIN (SELL, F&O, breakout 10:45) best +2.20% → close +2.00%; MOTHERSON (BUY, F&O, breakout 11:00) best +1.84% → close +1.53%; PARAS (BUY, NON-F&O, breakout 10:15) best +2.22% → close +1.18%.

**Worst six by close** — COFORGE (SELL, F&O, breakout 09:50) best +1.15% → close -2.24%; UNIONBANK (BUY, F&O, breakout 10:15) best +0.06% → close -2.19%; GODREJPROP (BUY, F&O, breakout 09:40) best +0.13% → close -1.83%; ARVIND (BUY, NON-F&O, breakout 10:15) best +1.53% → close -1.59%; SHRIRAMFIN (BUY, F&O, breakout 10:30) best +0.47% → close -1.55%; TORNTPHARM (SELL, F&O, breakout 09:55) best +0.25% → close -1.26%.

- **Gave it all back** (≥ +1% favourable, closed ≥ 1% against): COFORGE +1.15% → -2.24%, ARVIND +1.53% → -1.59%.
- **Worst adverse excursion** (≤ −2%): SHRIRAMFIN -2.51%, UNIONBANK -2.50%, COFORGE -2.37%, GODREJPROP -2.13%, ARVIND -2.09%.

- **F&O's problem is follow-through, not direction**: 9 entries reached ≥ +1% but 4 of those kept ≥ +0.5% to the close; non-F&O kept 7 of 9.
- **Early breakouts faded**: F&O entries up to 10:45 closed a median -0.26% (mean -0.53%), the later ones +0.07% / +0.12%.
- **Delay cost little**: the 30 delayed entries were emitted 0.6–11.5 min after their breakout candle and still closed a median +0.05%, versus -0.20% for the timely ones.

## 8. Bonus — did the sector board pick the winners? (context only, it filtered nothing)

| board verdict at alert | entries | best median | last median | last mean | held to close |
|---|---|---|---|---|---|
| pass | 9 | +0.39% | -0.13% | -0.20% | 1/9 |
| block | 34 | +0.57% | -0.17% | +0.05% | 8/34 |
| unknown | 7 | +1.38% | +0.03% | -0.13% | 2/7 |
| score ≥ 70 | 11 | +0.39% | -0.13% | -0.29% | 2/11 |
| score < 70 | 38 | +0.57% | -0.07% | +0.10% | 9/38 |

The board had no edge on this day: the 9 entries it would have *passed* were the worst cohort (mean -0.20%), while the 34 it would have *blocked* were fine (mean +0.05%). One day is not a backtest, but it points the same way as 27-Nov and supports keeping `M16_SECTOR_MODE=advisory` rather than re-enabling the filter.

## 9. Caveats

- Five-minute bars cannot order wicks: `best` and `worst` may have happened in either order.
- `last` is the final recorded candle (15:10–15:25 depending on the symbol), not the 15:30 close.
- Extrema are raw and unclipped, exactly as the audit prints them.
- ALERTED ≠ FILLED: prices are feed-polled observations; a real fill would differ, especially for the delayed entries.
- Provider health on the day: {'unusable': 47, 'usable': 353} (latest response, not a latency guarantee).
- Dormant names ['ATHERENERGY', 'GSPL', 'GUJGASLTD', 'HEG', 'ICICIPRULI', 'JBCHEPHARM'] contribute nothing — they have no feed.

