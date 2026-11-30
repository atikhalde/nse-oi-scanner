# M16 — 2026-11-30 (Monday): every entry, F&O vs non-F&O, and what price did afterwards

Source: `audit_M16_2026-11-30.pdf` / `activity_M16_2026-11-30.txt` (sections 5, 7, 8, 9 of the 30-Nov audit).
Machine-readable: `analysis/m16-2026-11-30-trades.csv` (one row per entry candle, 60 rows), `analysis/m16-2026-11-30-observations.csv` (all 102 alert observations). Both are reproducible with `python analysis/m16_trade_split.py activity_M16_2026-11-30.txt`.

## 1. What is counted, and what is not

- The audit recorded **229 tracked signals**, of which **102 alert observations** reached the outbox stage (80 delivered, 14 duplicate-suppressed, 8 with no outbox item, 0 undelivered). Those 102 collapse to **60 distinct entry candles** (one alert per symbol/side/candle).
- **50 of the 60 are entries**: 32 `CLOSE_CONFIRMED`, 10 `DIRECT_BOS_CONFIRMED`, 8 `CLOSE_ONLY`. The other 10 are `CLOSE_FAILED` — the engine labels these *"CANDLE CLOSE — BOS FAILED (not an entry)"*, so they are risk updates, listed separately in §6 and excluded from the trade stats.
- "After entry" = the audit's own later-price record for that alert: the event candle is excluded, every following **5-minute** candle on 30-Nov is used, and `best`/`worst` are the raw extrema **in the trade's direction** (favourable / adverse), `last` is the 15:10–15:25 close. No fills, no stop, no target, no fees — this is price behaviour, not P&L.
- Groups: **F&O** = the 210 names in `fno_universe.csv`; **non-F&O** = the 196-name extra universe (`m16_extra_universe.csv`, `M16_EXTRA_UNIVERSE=1`). Nothing about the sector board, the entry rule or the alert format changes between the two groups — only the universe does.

## 2. Headline

- **50 entries: 33 F&O, 17 non-F&O.** The non-F&O half was clearly the better half on 30-Nov: median favourable excursion **+1.20% vs +0.49%**, median close **+0.42% vs -0.18%**.
- **F&O entries mostly died**: 17 of 33 (52%) never went even +0.5% in their direction, and only 4/33 finished with best ≥ 1% *and* close ≥ +0.5%.
- **Non-F&O hit rate**: 9/17 reached ≥ +1% favourable, and 7/17 held it to the close; only 1/17 finished below −1% (F&O: 6/33).
- **Risk side is similar in both halves**: median adverse excursion -0.51% (F&O) vs -0.61% (non-F&O); a −1% touch happened in 8/33 and 6/17. The difference is in the upside, not the downside.
- **60% of entries were DELAYED re-entries** (30/50, priced at discovery, labelled DELAYED). They were not worse than the timely ones — F&O: delayed median close -0.10% vs -0.26% timely; non-F&O: +0.49% vs +0.27%.

## 3. Side by side

| group | entries | BUY/SELL | best: mean / median | last: mean / median | reached +0.5% | closed > 0 | touched −1% | held to close |
|---|---|---|---|---|---|---|---|---|
| F&O (210) | 33 | 21/12 | +0.66% / +0.49% | -0.25% / -0.18% | 16/33 (48%) | 12/33 (36%) | 8/33 (24%) | 4/33 (12%) |
| non-F&O (196 extras) | 17 | 7/10 | +1.27% / +1.20% | +0.43% / +0.42% | 11/17 (65%) | 11/17 (65%) | 6/17 (35%) | 7/17 (41%) |
| all | 50 | 28/22 | +0.87% / +0.55% | -0.02% / -0.13% | 27/50 (54%) | 23/50 (46%) | 14/50 (28%) | 11/50 (22%) |

`held` = favourable ≥ 1% and close ≥ +0.5%. Full label split:

| group | held | gave back | mixed | no follow-through (<+0.5%) | bled (≤−1%, never +0.5%) |
|---|---|---|---|---|---|
| F&O | 4 | 6 | 6 | 10 | 7 |
| non-F&O | 7 | 1 | 3 | 3 | 3 |
| all | 11 | 7 | 9 | 13 | 10 |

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

| # | time | symbol | side | how it confirmed | delayed | entry px | BOS | best after | worst after | last (15:1x) | read |
|---|------|--------|------|------------------|---------|----------|-----|-----------|------------|--------------|------|
| 1 | 09:35 | **DMART** | BUY | direct BOS close | yes | 3,593.30 | 3,575.80 | +0.55% | -0.25% | +0.21% | mixed |
| 2 | 09:40 | **APLAPOLLO** | BUY | close confirmed | — | 1,582.20 | 1,575.00 | +0.41% | -1.37% | -0.27% | bled |
| 3 | 09:40 | **GODREJPROP** | BUY | close confirmed | — | 2,000.60 | 1,999.50 | +0.13% | -2.13% | -1.83% | bled |
| 4 | 09:40 | **PRESTIGE** | BUY | direct BOS close | — | 1,839.60 | 1,839.00 | +0.36% | -0.87% | -0.14% | no follow-through |
| 5 | 09:50 | **COFORGE** | SELL | close confirmed | — | 2,005.10 | 2,008.00 | +1.15% | -2.37% | -2.24% | gave back |
| 6 | 09:55 | **TORNTPHARM** | SELL | direct BOS close | yes | 4,950.00 | 4,965.60 | +0.25% | -1.68% | -1.26% | bled |
| 7 | 10:00 | **RVNL** | SELL | close only | — | 189.90 | 189.96 | +0.07% | -0.51% | -0.26% | no follow-through |
| 8 | 10:15 | **PNB** | BUY | close confirmed | yes | 149.81 | 149.47 | +0.06% | -1.25% | -0.80% | bled |
| 9 | 10:15 | **UNIONBANK** | BUY | close only | — | 217.20 | 216.83 | +0.06% | -2.50% | -2.19% | bled |
| 10 | 10:20 | **BAJAJ-AUTO** | SELL | close confirmed | yes | 10,356.00 | 10,371.00 | +1.19% | -0.53% | +0.19% | mixed |
| 11 | 10:20 | **MARUTI** | SELL | direct BOS close | yes | 13,729.00 | 13,730.00 | +0.55% | -0.46% | -0.23% | gave back |
| 12 | 10:20 | **OIL** | BUY | close only | yes | 437.35 | 435.70 | +0.72% | -0.55% | +0.08% | mixed |
| 13 | 10:30 | **SHRIRAMFIN** | BUY | close confirmed | yes | 948.50 | 947.30 | +0.47% | -2.51% | -1.55% | bled |
| 14 | 10:30 | **TMPV** | BUY | close confirmed | yes | 263.00 | 262.85 | +0.42% | -0.49% | -0.15% | no follow-through |
| 15 | 10:35 | **APOLLOHOSP** | SELL | close confirmed | — | 9,076.00 | 9,085.00 | +0.12% | -0.46% | -0.13% | no follow-through |
| 16 | 10:35 | **COALINDIA** | SELL | direct BOS close | yes | 387.45 | 387.70 | +0.63% | -0.50% | -0.18% | gave back |
| 17 | 10:45 | **KAYNES** | SELL | close confirmed | — | 2,720.30 | 2,724.10 | +0.11% | -0.80% | -0.59% | no follow-through |
| 18 | 10:45 | **MANKIND** | BUY | close confirmed | yes | 2,719.00 | 2,716.00 | +0.81% | -0.85% | -0.70% | gave back |
| 19 | 10:45 | **MUTHOOTFIN** | SELL | close confirmed | yes | 2,585.20 | 2,586.50 | +2.20% | -0.09% | +2.00% | held |
| 20 | 10:50 | **BANKBARODA** | BUY | close confirmed | yes | 279.20 | 278.70 | +0.41% | -0.29% | +0.11% | no follow-through |
| 21 | 10:50 | **BDL** | BUY | close confirmed | yes | 1,116.40 | 1,113.95 | +1.13% | -0.05% | +0.42% | mixed |
| 22 | 10:55 | **MAZDOCK** | BUY | close confirmed | yes | 1,929.00 | 1,924.00 | +1.56% | -0.28% | -0.05% | gave back |
| 23 | 11:00 | **MOTHERSON** | BUY | close confirmed | — | 165.46 | 164.44 | +1.84% | -0.22% | +1.53% | held |
| 24 | 11:05 | **SUNPHARMA** | BUY | close only | yes | 1,926.80 | 1,926.10 | +0.69% | -0.35% | -0.25% | gave back |
| 25 | 11:20 | **HAL** | BUY | close only | yes | 5,233.10 | 5,232.20 | +1.39% | -0.15% | +0.76% | held |
| 26 | 11:25 | **INFY** | BUY | close confirmed | — | 1,179.20 | 1,177.00 | +1.31% | -0.39% | +0.88% | held |
| 27 | 11:25 | **UNITDSPR** | SELL | close only | — | 1,470.40 | 1,471.00 | +0.50% | -0.23% | +0.03% | mixed |
| 28 | 11:30 | **HINDZINC** | SELL | close confirmed | — | 541.85 | 542.25 | +0.49% | -0.78% | -0.21% | no follow-through |
| 29 | 11:30 | **INDUSINDBK** | SELL | close confirmed | yes | 950.45 | 951.50 | +1.02% | -0.27% | +0.20% | mixed |
| 30 | 11:35 | **NYKAA** | BUY | close confirmed | — | 357.85 | 357.75 | +0.39% | -0.88% | -0.52% | no follow-through |
| 31 | 11:50 | **BHARATFORG** | BUY | close confirmed | yes | 1,844.60 | 1,838.90 | +0.21% | -1.60% | -1.12% | bled |
| 32 | 12:00 | **ITC** | BUY | close confirmed | — | 309.40 | 309.30 | +0.48% | -0.26% | +0.40% | no follow-through |
| 33 | 12:00 | **TRENT** | BUY | close confirmed | — | 3,346.50 | 3,344.80 | +0.25% | -0.88% | -0.55% | no follow-through |

## 5. Every non-F&O entry (17)

| # | time | symbol | side | how it confirmed | delayed | entry px | BOS | best after | worst after | last (15:1x) | read |
|---|------|--------|------|------------------|---------|----------|-----|-----------|------------|--------------|------|
| 1 | 09:50 | **FIRSTCRY** | BUY | direct BOS close | yes | 163.71 | 163.22 | +4.04% | -0.54% | +3.05% | held |
| 2 | 10:00 | **NAZARA** | BUY | close confirmed | — | 393.65 | 392.55 | +0.45% | -1.45% | -0.89% | bled |
| 3 | 10:05 | **DCXINDIA** | SELL | direct BOS close | — | 144.00 | 144.05 | +0.97% | -0.89% | +0.72% | mixed |
| 4 | 10:15 | **ARVIND** | BUY | direct BOS close | yes | 527.45 | 525.30 | +1.53% | -2.09% | -1.59% | gave back |
| 5 | 10:15 | **PARAS** | BUY | close confirmed | — | 1,383.80 | 1,378.00 | +2.22% | -0.61% | +1.18% | held |
| 6 | 10:20 | **THOMASCOOK** | SELL | close confirmed | yes | 125.23 | 125.95 | +1.62% | -0.69% | +0.57% | held |
| 7 | 10:25 | **PVRINOX** | SELL | direct BOS close | yes | 1,631.40 | 1,633.00 | +0.09% | -1.23% | -0.74% | bled |
| 8 | 10:35 | **KPIGREEN** | SELL | close confirmed | yes | 312.05 | 312.15 | +2.44% | -1.04% | +2.24% | held |
| 9 | 10:45 | **CREDITACC** | SELL | close confirmed | yes | 990.00 | 994.10 | +1.20% | -0.08% | +0.73% | held |
| 10 | 10:45 | **NEWGEN** | SELL | direct BOS close | yes | 414.60 | 415.25 | +0.18% | -0.60% | +0.01% | no follow-through |
| 11 | 10:55 | **GLAND** | BUY | close confirmed | yes | 3,439.90 | 3,428.70 | +1.65% | -0.33% | +0.62% | held |
| 12 | 11:00 | **NATCOPHARM** | SELL | close confirmed | yes | 795.90 | 796.05 | +0.14% | -1.61% | -0.95% | bled |
| 13 | 11:05 | **APTUS** | SELL | close confirmed | — | 183.90 | 184.96 | +0.35% | -0.53% | -0.19% | no follow-through |
| 14 | 11:05 | **HONAUT** | BUY | close only | — | 29,695.00 | 29,680.00 | +1.38% | -0.12% | +0.27% | mixed |
| 15 | 11:40 | **ABBOTINDIA** | BUY | close confirmed | yes | 27,795.00 | 27,755.00 | +0.45% | -0.58% | -0.18% | no follow-through |
| 16 | 11:40 | **SAREGAMA** | SELL | close confirmed | yes | 606.50 | 608.50 | +0.58% | -1.23% | +0.42% | mixed |
| 17 | 11:50 | **INTELLECT** | SELL | close only | yes | 576.35 | 577.15 | +2.23% | -0.38% | +2.05% | held |

## 6. The 10 `CLOSE_FAILED` risk updates (not entries)

These candles broke the BOS but closed back through EMA9/EMA10 — the engine sent a risk update, counted nothing as an entry. Their later behaviour is shown for completeness:

| time | symbol | group | side | best after | worst after | last |
|---|---|---|---|---|---|---|
| 09:55 | PRUDENT | NON-F&O | BUY | +0.16% | -2.79% | -2.35% |
| 10:00 | FORCEMOT | F&O | BUY | +1.23% | -0.88% | -0.46% |
| 10:00 | SBICARD | F&O | BUY | +0.48% | -0.34% | +0.01% |
| 10:05 | SJVN | NON-F&O | SELL | +0.95% | -0.28% | +0.40% |
| 10:15 | ESCORTS | NON-F&O | BUY | +0.36% | -1.06% | -0.36% |
| 10:45 | IEX | F&O | SELL | +1.29% | -1.53% | +0.66% |
| 11:10 | ONGC | F&O | SELL | +0.34% | -0.69% | -0.62% |
| 11:15 | ALKEM | F&O | BUY | +0.45% | -0.23% | +0.45% |
| 11:35 | ASTRAL | F&O | BUY | +0.34% | -0.39% | -0.29% |
| 11:40 | COROMANDEL | NON-F&O | BUY | +0.42% | -1.13% | -0.96% |

## 7. What stands out

**Best six by close** — FIRSTCRY (BUY, NON-F&O, entry 09:50) best +4.04% → close +3.05%; KPIGREEN (SELL, NON-F&O, entry 10:35) best +2.44% → close +2.24%; INTELLECT (SELL, NON-F&O, entry 11:50) best +2.23% → close +2.05%; MUTHOOTFIN (SELL, F&O, entry 10:45) best +2.20% → close +2.00%; MOTHERSON (BUY, F&O, entry 11:00) best +1.84% → close +1.53%; PARAS (BUY, NON-F&O, entry 10:15) best +2.22% → close +1.18%.

**Worst six by close** — COFORGE (SELL, F&O, 09:50) best +1.15% → close -2.24%; UNIONBANK (BUY, F&O, 10:15) best +0.06% → close -2.19%; GODREJPROP (BUY, F&O, 09:40) best +0.13% → close -1.83%; ARVIND (BUY, NON-F&O, 10:15) best +1.53% → close -1.59%; SHRIRAMFIN (BUY, F&O, 10:30) best +0.47% → close -1.55%; TORNTPHARM (SELL, F&O, 09:55) best +0.25% → close -1.26%.

- **COFORGE** is the day's clearest reversal: a SELL that went +1.15% favourable, then closed **−2.24%** against the trade (worst −2.37%). **SHRIRAMFIN** (BUY, +0.47% → −1.55%), **UNIONBANK** (BUY, +0.06% → −2.19%) and **GODREJPROP** (BUY, +0.13% → −1.83%) are the same story — confirmed entries with almost no favourable follow-through that bled all session.
- **FIRSTCRY** (non-F&O, DIRECT_BOS at 09:50) was the single best trade: +4.04% favourable, closed +3.05%. **KPIGREEN** (SELL, +2.44% → +2.24%), **INTELLECT** (SELL, +2.23% → +2.05%), **MUTHOOTFIN** (F&O SELL, +2.20% → +2.00%), **PARAS** (+2.22% → +1.18%) and **MOTHERSON** (F&O BUY, +1.84% → +1.53%) round out the winners.
- **The F&O bucket's problem is follow-through, not direction**: 9 entries reached ≥ +1% but only 4 of those finished ≥ +0.5%. The non-F&O bucket kept 7 of 9.
- **Noon is not the problem, 09:35–10:45 is**: F&O entries up to 10:45 (19) closed a median −0.26% (mean −0.53%), the ones after (14) −0.07% median / +0.12% mean. On this day the early breakouts were the ones that faded — typical of a gap-and-fill morning.
- **Delayed re-entries earned their keep**: 12 of the 17 non-F&O entries were DELAYED and still closed a median +0.49%; the delayed F&O ones (−0.10% median) also beat the timely F&O ones (−0.26%).

## 8. Bonus — did the sector board pick the winners? (context only, it filtered nothing)

The board is advisory: every alert above went out regardless of what it said. Its own verdict is still recorded per alert, so it can be scored after the fact:

| board verdict at alert | entries | best median | last median | last mean | held to close |
|---|---|---|---|---|---|
| pass | 9 | +0.39% | -0.13% | -0.20% | 1/9 |
| block | 34 | +0.57% | -0.17% | +0.05% | 8/34 |
| unknown | 7 | +1.38% | +0.03% | -0.13% | 2/7 |
| score ≥ 70 | 11 | +0.39% | -0.13% | -0.29% | 2/11 |
| score < 70 | 38 | +0.57% | -0.07% | +0.10% | 9/38 |

On this day the board had **no edge**: the 5 entries it would have *passed* were the worst cohort (0/5 held, mean -0.20%), while the 22 it would have *blocked* were fine (5/22 held, mean +0.05%), and a score ≥ 70 was no better than < 70. That is one 50-entry day, not a backtest — but it points the same way as 27-Nov (the gate blocked 10 of that day's best breakouts) and supports keeping `M16_SECTOR_MODE=advisory` rather than re-enabling the filter.

## 9. Caveats

- Five-minute bars cannot order wicks: `best` and `worst` may have happened in either order, so no "stopped out before the move" claim can be made from this data.
- `last` is the last recorded candle (15:10–15:25 depending on the symbol), not a 15:30 close.
- Extrema are raw and unclipped, exactly as the audit prints them — no MFE/MAE capping.
- ALERTED ≠ FILLED: prices are feed-polled observations; a real fill would differ, especially for the 30 delayed entries.
- The 6 dormant names (ATHERENERGY, GSPL, GUJGASLTD, HEG, ICICIPRULI, JBCHEPHARM) contribute no entries; provider health on the day was 353 usable / 47 unusable of 400 polled.

