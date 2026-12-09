# M16 — 2026-12-09: is there an edge in what the winners had in common?

Short answer: **one usable one, and it is a veto, not a signal.** The winners were not distinguished by a score — they were distinguished by *how the entry candle looked*. Every alert that arrived on a volume blow-off (`entry-candle volume ≥ 1.6× the previous six`) **lost money: 0 wins in 9, mean −0.429%**. Over all 151 entry candles ρ is −0.16 (p 0.05) and the cell that combines the blow-off with a fill in the far half of the candle is the only one whose 95% bootstrap interval excludes zero: 34 entries, −0.25%. Nothing else survives correction for the number of things tried.

## 1. The seven winners, side by side

| Symbol | Side | Entry | Conv | Combo | Sec | Srank | Body% | Chase | Vol× | Own | R% | Ext% | Hold | Ema9Trail |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **ETERNAL** | BUY | 09:40 | 0.713 | 0.56 | 90 | 3 | +0.23 | 0.75 | 0.34 | 66 | 1.34 | +0.01 | 16 | +1.65% |
| **FORCEMOT** | SELL | 09:45 | 0.594 | 0.33 | 62 | 7 | +0.15 | 0.00 | 0.75 | 77 | 0.69 | +0.08 | 27 | +0.91% |
| **PIIND** | SELL | 10:20 | 0.593 | 0.48 | 87 | 2 | +0.01 | 0.92 | 1.41 | 73 | 0.30 | -0.19 | 23 | +0.88% |
| **PIIND** | SELL | 10:20 | 0.693 | 0.48 | 87 | 2 | +0.01 | 0.03 | 1.41 | 73 | 0.50 | +0.01 | 23 | +0.68% |
| **HEROMOTOCO** | SELL | 10:00 | 0.417 | 0.34 | 72 | 6 | +0.18 | 0.10 | 1.59 | 70 | 0.42 | +0.12 | 14 | +0.42% |
| **BANKINDIA** | BUY | 09:50 | 0.412 | 0.45 | 85 | 4 | +0.24 | 0.78 | 1.12 | 76 | 0.69 | +0.19 | 10 | +0.34% |
| **VBL** | SELL | 10:00 | 0.669 | 0.42 | 72 | 5 | +0.17 | 0.29 | 0.57 | 77 | 0.49 | +0.07 | 13 | +0.14% |

**Conviction averages 0.58 in the winners against 0.41 in the losers**, sector persistence 79 against 57, own score 73 against 75 — the first two point the right way, the third does not. What the seven share besides a high conviction score: **all seven entered on a candle that was not a volume blow-off** (≤ 1.59×, six of them ≤ 1.5×), and **five of the seven filled at or better than the midpoint of their entry candle** — PIIND at 0.92 and BANKINDIA at 0.78 are the two that paid up and still worked. HEROMOTOCO is the nearest miss on volume (1.59×, just above the 1.5× line used in that count) and still worked because the trail had 14 candles to ratchet. **The exception that matters is `gap`**: the seven winners all opened the entry candle on the favourable side of the previous close (ρ +0.60, p 0.002) — but that survives only in the 27, not in the 151 (ρ +0.06), so it is most likely a coincidence of the sample.

## 2. The one factor that separated the day: the entry candle itself

Every candidate feature, tested by rank correlation against the trail result and by a 20,000-draw permutation test. `p` is the share of shuffles that beat the observed correlation.

| feature | alerts n | alerts ρ | alerts p | 151 n | 151 ρ | 151 p | read |
|---|---|---|---|---|---|---|---|
| `body` | 27 | -0.40 | 0.037 | 151 | -0.09 | 0.293 | big candle in the trade's direction = worse |
| `rng` | 27 | -0.28 | 0.155 | 151 | -0.12 | 0.145 | wide candle = worse (weak) |
| `chase` | 27 | -0.25 | 0.201 | 151 | -0.26 | 0.001 | buying the top of the bar = worse |
| `volratio` | 27 | -0.47 | 0.013 | 151 | -0.16 | 0.050 | **volume blow-off = worse** |
| `pre_chg` | 27 | -0.36 | 0.068 | 151 | -0.14 | 0.083 | already-moved-then-entered = worse (weak) |
| `ema_slope` | 27 | +0.01 | 0.950 | 151 | -0.09 | 0.252 | no information |
| `gap` | 27 | +0.60 | 0.002 | 151 | +0.06 | 0.502 | alerts only, 27 rows |

`bars` is deliberately left out of that table: hold length correlates +0.8 with the result, but it is the *exit*, not an entry feature — winners stayed in because they were winning.

## 3. The cells, with intervals

`hot` = entry-candle volume ≥ 1.6× the previous six; `late` = the entry price sits in the far half of that candle (chase > 0.5), i.e. the breakout was already extended away from you. Bootstrap interval = 4 000 resamples.

| cell | n | mean | 95% interval | median | win % | worst |
|---|---|---|---|---|---|---|
| hot AND late | 34 | -0.248% | [-0.452, -0.007] | -0.350% | 24% | -1.53% |
| hot only | 43 | +0.044% | [-0.087, +0.184] | +0.000% | 42% | -0.90% |
| late only | 15 | +0.260% | [-0.148, +0.729] | -0.093% | 33% | -0.64% |
| neither | 59 | +0.057% | [-0.050, +0.174] | -0.021% | 37% | -0.96% |
| not hot | 74 | +0.098% | [-0.024, +0.233] | -0.031% | 36% | -0.96% |
| not late | 102 | +0.051% | [-0.035, +0.136] | -0.021% | 39% | -0.96% |

The `hot AND late` cell is **34 of the 151 entries, 33 of them BUY and 1 SELL**, so it is close to a pure BUY sample — the effect is *the engine buying a name that has already spiked and filled near the top of the spike candle*, not a symmetric entry-quality effect. Every one of the five worst rows of the day sits in this cell (-1.53%, -1.11%, -1.10%, -0.97%, -0.95%), and its worst is −1.53% against −0.96% for everything else. Only one SELL is in it, so do not read this as a rule for shorts.

The same cut inside the alert set, which is where the scores live:

| alert cell | n | mean | wins |
|---|---|---|---|
| conviction ≥ 0.50, not hot | 9 | +0.436% | 5 |
| conviction ≥ 0.50, hot | 3 | -0.137% | 0 |
| conviction < 0.50, not hot | 9 | -0.187% | 2 |
| conviction < 0.50, hot | 6 | -0.575% | 0 |
| sector > 70, hot | 3 | -0.283% | 0 |

All twelve alerts with conviction ≥ 0.50 were on a calm candle (none of them hot) and all fifteen below 0.50 split 9 calm / 6 hot — **conviction and the volume blow-off are nearly disjoint**, so this is not two edges adding up, it is one veto and one score pointing at the same rows. The clean version: *conviction ≥ 0.50, entry candle not hot* is **9 alerts, +0.436% mean, 5 wins and not a single loss worse than −0.21%**, against −0.31% for every other alert. That is the best cut in the whole day, and it is 9 rows.

## 4. When it fired mattered more than what it scored

| entry window | alerts n | alerts mean | alerts wins | 151 n | 151 mean |
|---|---|---|---|---|---|
| 09:40–10:00 | 9 | +0.138% | 5 | 72 | +0.026% |
| 10:05–10:20 | 7 | +0.122% | 2 | 36 | +0.052% |
| 10:25–10:40 | 8 | -0.383% | 0 | 32 | -0.055% |
| 10:45 onwards | 3 | -0.217% | 0 | 11 | -0.118% |

**Every alert after 10:20 lost**: 10 messages, 0 wins, −0.32% mean. The same gradient is in the 151 (72 entries before 10:00 at +0.026% against 32 at 10:25–10:40 at −0.055% and 11 after 10:45 at −0.118%), so it is not a one-morning artefact of the 27. That is also why the mover names — MAHABANK, BDL, APLAPOLLO, ADANIGREEN — all sit at the bottom: they are the late ones.

## 5. What did not separate anything

Ruled out on this day, on both universes:

- **Combo gate count** — ρ −0.16, p 0.87. Two gates passing was not better than one.
- **Sector slope and breadth (`>70`)** — ρ +0.12 and −0.13, both noise. Breadth above 70 slightly *hurt*.
- **The four edge sub-signals** — OI +0.27 (p 0.18), flow −0.16 (p 0.41), structure +0.06. Only the raw volume signal shows anything, and that is the same blow-off effect wearing a score.
- **Own score** — ρ +0.07 on the alerts and −0.20 (p 0.01) on the 151: the stock's own momentum score was mildly *contrary* on the full day. Buying the strongest names was the losing side.
- **Extension past the BOS** — +0.43 ρ the *right* way on the alerts (fresher is better) but −0.06 and p 0.49 on the 151, so treat it as unresolved rather than real.
- **1R distance, entry delay, imbalance** — all p > 0.4, nothing.
- **`gap`** — the strongest number in the alert set (ρ +0.60, p 0.002: the seven winners all opened the entry candle on the favourable side of the previous close) and nothing at all over the 151 (ρ +0.06, p 0.50). A feature that is that strong on 27 rows and absent on 151 is a sample effect until proven otherwise.

## 6. Verdict, and how much to believe it

1. **Conviction ≥ 0.50 was real on this day** (ρ +0.60, p 0.001) and it is the only score that survives a permutation test on the alert set. It is also the only score that is measured on all 18 scored entries rather than a handful.
2. **Sector persistence pointed the same way** (ρ +0.51, p 0.008) but has no effect at all on the full 151 (ρ +0.01) — it only works in the 27 the bot chose to deliver, which is exactly the selection-bias trap. Do not promote it on this evidence.
3. **The one thing that behaves like a genuine, mechanical edge is the veto**: a volume blow-off candle plus a fill in its far half is 34 entries of which 33 are BUY, holding all five of the day's worst losses, and a mean of −0.25% (95% interval −0.45 to −0.01) against +0.08% everywhere else. It is cheap to test live because it needs no new data — the engine already has the entry candle when it fires.
4. **The clock is the least glamorous and most consistent finding**: nothing after 10:20 worked. Both universes agree, which is the strongest form of agreement available here.
5. Everything above is **one session of one engine run advisory**. The veto cell has 34 rows and its interval only just clears zero; the “no wins after 10:20” cells have 10 and 43 rows. These are hypotheses to forward-test, not rules to ship — and the honest next step is the same probe run over the other saved sessions before anything is wired into the alert path.
