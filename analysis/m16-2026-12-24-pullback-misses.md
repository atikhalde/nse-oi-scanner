# Why the pullback re-entry missed the clean trends of 2026-12-24

245 setups over 219 symbols were tracked that session. The shipped `pullback_reclaim` rule fired on **25 symbols**, retired **155** outright at the single-dip rule, and hit 11:35 on the rest. Along the way the dip-extreme test ate a dip on 41 symbols and the VWAP test on 0. The two charts in question are not movers-gate losses and not sector-gate losses — they never got out of the rule.

Both were refused for *shape*, not for context: OFSS by the single-dip rule, which retired the symbol one candle before the reclaim it was built to find; COFORGE by the dip-extreme test, which asked a reclaim that closed 4 rupees above a wick the market had already left to clear that wick. The newer OPT re-entry refuses them too, on adjacency and on R:R (§6), and that is the useful finding: **every re-entry path here prices the trade against the dip it just left**, so the cleaner the trend, the more certainly it is refused.

Context for everything priced below: 2026-12-24 was a **broad down session** — median symbol -0.57% against the previous close, 248 down against 102 up out of 350. A hold-to-close model on SELL entries is therefore flattered by the tape, and a target model is not. Neither number is a verdict on the rule.

## 1. The two charts, bar by bar

### OFSS SELL — seed 09:30 (SELL-EX8), BOS 9510.50, engine phase `confirmed`

| bar | close | EMA9 | EMA15 | VWAP | what the rule did |
|---|---|---|---|---|---|
| 09:35 | 9549.50 | 9612.14 | 9635.70 | 9589.93 |  |
| 09:40 | 9539.00 | 9597.51 | 9623.61 | 9585.26 |  |
| 09:45 | 9534.00 | 9584.81 | 9612.41 | 9582.31 |  |
| 09:50 | 9539.00 | 9575.65 | 9603.23 | 9576.92 |  |
| 09:55 | 9522.00 | 9564.92 | 9593.08 | 9572.45 |  |
| 10:00 | 9526.00 | 9557.13 | 9584.69 | 9569.02 |  |
| 10:05 | 9535.00 | 9552.71 | 9578.48 | 9567.81 |  |
| 10:10 | 9536.00 | 9549.37 | 9573.17 | 9566.42 |  |
| 10:15 | 9541.50 | 9547.79 | 9569.21 | 9565.05 |  |
| 10:20 | 9555.50 | 9549.33 | 9567.50 | 9564.34 | dip — closes beyond EMA9 |
| 10:25 | 9553.00 | 9550.07 | 9565.69 | 9564.06 | **VOID** — dip candle #2 beyond EMA9, limit 1; symbol retired |
| 10:30 | 9543.00 | 9548.65 | 9562.85 | 9563.23 |  |
| 10:35 | 9531.00 | 9545.12 | 9558.87 | 9562.28 |  |
| 10:40 | 9524.00 | 9540.90 | 9554.51 | 9561.38 |  |
| 10:45 | 9518.00 | 9536.32 | 9549.95 | 9560.74 |  |
| 10:50 | 9504.00 | 9529.85 | 9544.20 | 9558.43 |  |
| 10:55 | 9490.00 | 9521.88 | 9537.43 | 9552.45 |  |
| 11:00 | 9490.50 | 9515.61 | 9531.56 | 9550.72 |  |
| 11:05 | 9490.00 | 9510.49 | 9526.37 | 9549.89 |  |
| 11:10 | 9485.50 | 9505.49 | 9521.26 | 9548.14 |  |
| 11:15 | 9485.50 | 9501.49 | 9516.79 | 9546.98 |  |
| 11:20 | 9495.00 | 9500.19 | 9514.06 | 9545.66 |  |
| 11:25 | 9478.00 | 9495.75 | 9509.56 | 9542.97 |  |
| 11:30 | 9471.00 | 9490.80 | 9504.74 | 9540.96 |  |

The market gate was never the problem: on the exchange's losers list at 10:25: rank 18 of 20 (-1.54%), the cut being -1.53%.

* **counterfactual (dip = leg, no add-on tests), the audit's target model** — entry 9543.00 at 10:30, stop 9601.42 (0.61% risk), target 9510.50, R:R 0.56, exit `TARGET` at 10:50 → **0.56R gross / 0.43R net** (MFE 0.72R)
* **counterfactual (dip = leg, no add-on tests), hold to close** — entry 9543.00 at 10:30, stop 9601.42 (0.61% risk), no target, exit `EOD` at 15:25 → **3.44R gross / 3.32R net** (MFE 3.69R)

### COFORGE SELL — seed 09:30 (SELL-EX1), BOS 2252.20, engine phase `confirmed`

| bar | close | EMA9 | EMA15 | VWAP | what the rule did |
|---|---|---|---|---|---|
| 09:35 | 2257.90 | 2269.55 | 2272.93 | 2265.41 |  |
| 09:40 | 2259.00 | 2267.44 | 2271.19 | 2264.91 |  |
| 09:45 | 2252.70 | 2264.49 | 2268.88 | 2264.05 |  |
| 09:50 | 2248.60 | 2261.31 | 2266.34 | 2260.86 |  |
| 09:55 | 2246.60 | 2258.37 | 2263.87 | 2259.89 |  |
| 10:00 | 2249.40 | 2256.58 | 2262.06 | 2259.11 |  |
| 10:05 | 2251.00 | 2255.46 | 2260.68 | 2258.80 |  |
| 10:10 | 2249.20 | 2254.21 | 2259.25 | 2258.63 |  |
| 10:15 | 2246.30 | 2252.63 | 2257.63 | 2257.29 |  |
| 10:20 | 2247.50 | 2251.60 | 2256.36 | 2257.11 |  |
| 10:25 | 2248.80 | 2251.04 | 2255.42 | 2256.85 |  |
| 10:30 | 2248.10 | 2250.45 | 2254.50 | 2256.66 |  |
| 10:35 | 2250.50 | 2250.46 | 2254.00 | 2256.48 | dip — closes beyond EMA9 |
| 10:40 | 2249.50 | 2250.27 | 2253.44 | 2256.37 | refused by the dip-extreme rule — close 2249.50 / wick 2248.40 vs the dip extreme 2245.50 |
| 10:45 | 2248.70 | 2249.96 | 2252.85 | 2256.26 |  |
| 10:50 | 2245.10 | 2248.98 | 2251.88 | 2256.12 |  |
| 10:55 | 2238.20 | 2246.83 | 2250.17 | 2253.49 |  |
| 11:00 | 2237.10 | 2244.88 | 2248.53 | 2251.78 |  |
| 11:05 | 2234.50 | 2242.81 | 2246.78 | 2250.74 |  |
| 11:10 | 2236.30 | 2241.50 | 2245.47 | 2250.41 |  |
| 11:15 | 2237.40 | 2240.68 | 2244.46 | 2249.93 |  |
| 11:20 | 2239.20 | 2240.39 | 2243.80 | 2249.46 |  |
| 11:25 | 2235.50 | 2239.41 | 2242.77 | 2249.18 |  |
| 11:30 | 2228.20 | 2237.17 | 2240.95 | 2248.33 | cutoff — 11:35, nothing pending |

The market gate was never the problem: on the exchange's losers list at 10:40: rank 17 of 20 (-1.73%), the cut being -1.64%.

* **counterfactual (dip = leg, no add-on tests), the audit's target model** — entry 2249.50 at 10:40, stop 2272.25 (1.01% risk), target 2241.10, R:R 0.37, exit `TARGET` at 10:55 → **0.37R gross / 0.29R net** (MFE 0.57R)
* **counterfactual (dip = leg, no add-on tests), hold to close** — entry 2249.50 at 10:40, stop 2272.25 (1.01% risk), no target, exit `EOD` at 15:25 → **2.88R gross / 2.80R net** (MFE 3.09R)

## 2. What the rule asks for, and why a trend cannot give it

For a SELL the rule wants: a seed, then a candle that CLOSES above EMA9 or EMA15 (the dip), then **the very next candle** closing back below EMA9, clearing that dip candle's low by close or wick, and closing below the session VWAP — all before 11:35.

* A real retest is **two or three candles** long: the bounce has to travel up to the EMA and come back. The single-dip rule voids the symbol at the second close beyond the EMA, permanently, for the rest of the day — so the third candle, which is usually the clean reclaim, is never even evaluated.
* The retest often closes only a few ticks through the EMA, which leaves the *dip candle's own low* below the reclaim close. The dip-extreme rule then refuses a reclaim that closed exactly where the trader would want it.
* Both of those are decided inside the rule at the reclaim candle. `emit()` — and with it the movers gate, the sector board and the non-F&O block — was never reached, which is why relaxing any market gate would not have produced these alerts.

## 3. What each edge costs, counted on this session

| variant | entries | hit target % | gross R (target model) | net R (target model) | net R (hold to close) | long / short | symbols it adds |
|---|---|---|---|---|---|---|---|
| shipped (1-candle dip, extreme + VWAP) | 21 | 57.1 | -4.64 | -8.70 | 0.96 | 9L / 12S | — |
| dip may be 2 candles | 43 | 62.8 | -4.63 | -12.01 | 1.89 | 19L / 24S | BAJAJ-AUTO, BALRAMCHIN, BRITANNIA, BSOFT, ETERNAL, FEDERALBNK… |
| dip may be 3 candles | 52 | 65.4 | -4.28 | -13.16 | 5.73 | 22L / 30S | BAJAJ-AUTO, BALRAMCHIN, BRITANNIA, BSOFT, ETERNAL, FEDERALBNK… |
| dip unlimited (a whole leg) | 63 | 66.7 | -2.83 | -13.27 | 5.31 | 27L / 36S | APLAPOLLO, ASTRAMICRO, BAJAJ-AUTO, BALRAMCHIN, BIOCON, BRITANNIA… |
| 3 candles, no dip-extreme test | 111 | 63.1 | 6.46 | -20.78 | 8.66 | 39L / 72S | AARTIIND, ABB, APLAPOLLO, ASHOKLEY, BAJAJ-AUTO, BAJAJFINSV… |
| 3 candles, no VWAP test | 53 | 64.2 | -4.25 | -13.88 | 2.70 | 23L / 30S | BAJAJ-AUTO, BALRAMCHIN, BRITANNIA, BSOFT, ETERNAL, FEDERALBNK… |
| 3 candles, neither add-on test | 117 | 60.7 | 5.73 | -23.50 | 2.90 | 43L / 74S | AARTIIND, ABB, ADANIPOWER, APLAPOLLO, ASHOKLEY, BAJAJ-AUTO… |
| 3 candles, no add-ons, no 11:35 cut | 136 | 64.0 | 10.61 | -20.84 | 1.64 | 48L / 88S | AARTIIND, ABB, ADANIPOWER, APLAPOLLO, APTUS, ASHOKLEY… |

`target model` is the gate audit's: stop at the pullback leg's extreme, target where the dip started, first touch decides. `hold to close` keeps the same stop and rides to the 15:15 close — the exit the two screenshots are actually describing. Both charge round-trip costs at ₹1,00,000 risk. One session: read the direction.

## 4. The diagnosis

* **The single-dip rule is the dominant refusal** — 155 of 245 setups were retired by it, 63% of the book. It is not filtering noise: it is deleting the multi-candle retest, which is the normal shape of a retest in a trend.
* **The dip-extreme rule is the second.** Added 2026-12-16 to stop reclaims that only poke through the EMA, it also refuses the reclaim that closes just inside the dip candle's own extreme while the trend is already resuming.
* **The 11:35 cutoff is structural.** Both screenshots make their money between 11:00 and 15:00. No re-entry rule that stops confirming at 11:35 can participate, however clean the setup.
* **The market gates are innocent.** Both names were on the exchange's losers list on the minute the rule said no (§1, grey line), and both are F&O, so the movers gate, the non-F&O block and the sector board would all have passed them. Relaxing a market gate cannot produce these two alerts; the refusal happened before `emit()`.

## 5. What I would change, and what it costs

| symbol | smallest change that admits it | entry it would have taken | audit model | hold to close |
|---|---|---|---|---|
| OFSS | dip = 2 candles (single-dip rule relaxed) | 9543.00 at 10:30 | 0.56R / 0.43R net | 3.44R |
| COFORGE | dip = 2 candles + no dip-extreme test | 2249.50 at 10:40 | 0.37R / 0.29R net | 2.88R |

That ordering matters: the single-dip rule alone is enough for OFSS — the bounce spent two candles above EMA9 and the third closed back through it, which is exactly the reclaim the rule is built to find. COFORGE needs the dip-extreme test softened as well, because its dip candle wicked to 2245.50 and the reclaim closed 2249.50, four rupees short: the rule asks the reclaim to clear a low the market had already left.

1. **Let the dip be a leg, not a candle** — 2-3 consecutive closes beyond the EMA are one dip, and the reclaim is the first close back through EMA9 after the leg ends. This is the change that unlocks OFSS and (with #2) COFORGE, and it deletes a rule that retires 63% of the day's book on the first bounce.
2. **Judge the dip-extreme against the leg, or drop it** — the current test compares the reclaim with a single candle's wick, which in a trend is the wick of the candle that started the bounce.
3. **Reconsider the 11:35 cutoff for re-entries** — the afternoon is where the evidence in this repo says these trends pay.

## 6. The newer OPT re-entry refuses them too, on its own screens

`m16_opt_pullback` (the optimized re-entry, live from 2026-12-26 and therefore not present on this session) already treats the whole leg as the dip — the fix §5 asks for. It still refuses both charts:

| symbol | OPT path | first candidate | screen it failed |
|---|---|---|---|
| OFSS | refused | 10:30 | the reclaim was not the candle right after the dip (gap_min 10.00) |
| COFORGE | refused | 10:45 | target too close for the stop (rr 0.32) |

Adjacency is the trap for OFSS: the OPT module puts the dip at the candle that made the leg's extreme (10:20) and then demands the reclaim be the very next candle, so the 10:30 reclaim is 10 minutes late by construction. COFORGE gets further and dies on `target too close for the stop` (R:R 0.32): the swing target — where the dip started — sits a third of the way to the stop, so the trade pays 0.32R for 1R of risk by construction.

That is the deeper diagnosis, and it is the same one as §4: **every re-entry path in the repo prices the trade against the dip it just left.** A trend-continuation entry needs a target on the *other* side — the next leg, the session extreme, an ATR or measured-move objective — and until one exists, the cleaner the trend, the more certainly the engine refuses it twice over.

## 7. And the first entry was late too

| symbol | seed | first engine alert (BOS path) | lag |
|---|---|---|---|
| OFSS | 09:30 | 10:50, 10:50 | 80 min |
| COFORGE | 09:30 | 10:55, 10:55 | 85 min |

Across the day 41 symbols got a BOS alert at all. Half of them alerted on the seed bar itself (median lag 0 min) — but the tail is what hurts: the 90th percentile is 80 min and the worst 90 min. The same shapes that starve the pullback rule also starve the BOS confirmation: a one-way trend never gives the clean retest-then-close-beyond-BOS structure the confirmation wants, so the alert arrives at the top of the second leg instead of the start of it. Worth its own audit — the two latenesses have the same root.

The honest caveat is in §3: on this session the relaxed variants add a lot of entries, and under the audit's tight target model most of them lose. The two screenshots are the tail of that distribution — the variant entries that did run 2-3% to the close are invisible to a model whose target is where the dip started. So the trade-off cannot be settled on one day or one exit model; it needs the 8-session replay (`analysis/pullback_gate_audit.py`, which needs `analysis/data/m16_states.jsonl.gz`, not committed here) with both exit models.

## 8. Selfcheck

Replay vs engine on 2026-12-24: clean — replay fires on exactly the 25 symbols the engine fired on, and retires exactly the 155 symbols its `pb_done` flag retired.

## Reproduce

```
python3 analysis/pullback_miss_audit.py --date 2026-12-24 --trace OFSS,COFORGE
```

