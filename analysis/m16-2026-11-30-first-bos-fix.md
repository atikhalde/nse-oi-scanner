# 30-Nov-2026 — first direct BOS: what was wrong and what changed

Two separate defects, from your 15 annotated charts.

**1. The alert fired on the 2nd (or 3rd) BOS instead of the first.** The engine seeded a
setup from the signal candle (`seed()`, `m16_model.py`) and then required
rally → pullback → armed → close beyond the frozen BOS. A fast breakout never leaves a
pullback behind it, so the label's own candle could never confirm: the seed armed on the
*next* dip and alerted on the *next* higher peak.

**2. The printed BOS was that later peak, not the level you draw.** `seed()` anchors on the
last-5-candle low/high and freezes `peak` at the signal bar's own extreme, so `BOS` walked
forward with the move instead of staying on the structural swing.

The retrospective rescue (`direct_original_bos`) that was supposed to catch case 1 fired
**0 of 5** on the annotated names (`analysis/m16_direct_bos_audit.py`): BDL and PARAS never
armed at all, HAL/MAZDOCK/MOTHERSON died `invalid` while reconstructing a pullback that
never existed.

## The fix

`m16_model.momentum_bos()` — a fallback inside `direct_original_bos`, so it only ever runs
for a **real indicator label** on its own candle:

* level = the extreme of the preceding **20 completed candles** on the signal's day
  (highest high for a BUY, lowest low for a SELL) — the swing the chart draws;
* the candle must **close beyond** it, and the **previous** candle must not already be
  beyond it (a close that continues an earlier break is a continuation, not a first BOS);
* EMA continuity is unchanged and strict (the entry close must hold EMA9/EMA10);
* the seed window (before 11:00) and the freshness budget (`M16_MAX_LAG`) are unchanged, so
  this can never turn into historical backfill;
* `bos` freezes to that swing level, `pullback` stays empty, and the alert says
  `BOS 1101.05 · first swing break, no pullback` instead of `pullback None`.

Alert format is untouched: the bold symbol is still the Dhan chart deep link and the
`📱 open in Dhan app` line is still there.

## Verification — your 15 charts

`new` = replay of 30-Nov with the fix (`analysis/m16_day_dump.py … --timed`), `old` = the
live list from the same session.

| symbol | your level | old alert | old BOS | **new alert** | **new BOS** | level vs yours |
|---|---|---|---|---|---|---|
| BDL | 1,101.00 | 10:50 | 1,113.95 | **09:50** | **1,101.05** | +0.01 % |
| HAL | 5,170.22 | 11:20 | 5,232.20 | **10:20** | **5,167.30** | −0.06 % |
| MAZDOCK | 1,906.90 | 10:55 | 1,924.00 | **10:20** | **1,906.80** | −0.01 % |
| MOTHERSON | 163.16 | 11:00 | 164.44 | **10:40** | **163.31** | +0.09 % |
| PARAS | 1,345.26 | 10:15 | 1,378.00 | **09:45** | **1,345.00** | −0.02 % |
| ARVIND | 525.30 | 10:15 | 525.30 | 10:15 | 525.30 | 0.00 % |
| FIRSTCRY | signal 09:55 | 09:50 | 163.22 | 09:50 | 163.22 | 0.00 % |
| INFY | 1,177.00 | 11:25 | 1,177.00 | 11:25 | 1,177.00 | 0.00 % |
| GLAND | 3,428.70 | 10:55 | 3,428.70 | 10:55 | 3,428.70 | 0.00 % |
| COFORGE | 2,008.00 | 09:50 | 2,008.00 | 09:50 | 2,008.00 | 0.00 % |
| INTELLECT | 577.76 | 11:50 | 577.15 | 11:50 | 577.15 | −0.10 % |
| KPIGREEN | 311.95 | 10:35 | 312.15 | **10:00** | **315.75** | see below |
| BAJAJ-AUTO | 10,371.00 | 10:20 | 10,371.00 | **09:45** | **10,533.00** | see below |
| THOMASCOOK | 125.95 | 10:20 | 125.95 | **10:05** | **127.54** | see below |
| MUTHOOTFIN | 2,586.50 | 10:45 | 2,586.50 | **09:50** | **2,605.90** | see below |

Eleven of fifteen now print the level you mark, to within the **0.1 %** that separates our
Yahoo 5-minute bars from TradingCharts ticks. The five you flagged for a missed first BOS
all alert on the right candle: 60 min earlier on BDL and HAL, 35 on MAZDOCK, 20 on
MOTHERSON, 30 on PARAS. Their outcomes from the earlier entry: BDL +0.42 % → **+1.62 %**,
HAL +0.76 % → **+1.58 %**, MAZDOCK −0.05 % → **+0.96 %**, MOTHERSON +1.53 % → **+5.70 %**,
PARAS +1.18 % → **+3.61 %** (close vs entry, event candle excluded — excursions, not P&L).

### The four SELLs whose level moves

For a SELL the engine now takes the first close below the prior 20-candle **swing low**.
On these four names the low you drew formed later in the same leg, so your level sits
deeper and the alert now comes earlier, on an earlier swing low that our own bars really
did break:

| symbol | new alert | new BOS | your level | entry | close |
|---|---|---|---|---|---|
| KPIGREEN | 10:00 | 315.75 | 311.95 (10:35 low) | 314.40 | +3.31 % |
| BAJAJ-AUTO | 09:45 | 10,533.00 | 10,371.00 (09:55 low) | 10,490.00 | −0.57 % |
| THOMASCOOK | 10:05 | 127.54 | 125.95 (10:05 low) | 126.33 | +1.53 % |
| MUTHOOTFIN | 09:50 | 2,605.90 | 2,586.50 (10:05 low) | 2,605.50 | +2.67 % |

Three of the four improve (KPIGREEN +2.24 %→+3.31 %, THOMASCOOK +0.57 %→+1.53 %,
MUTHOOTFIN +2.00 %→+2.67 %); BAJAJ-AUTO is worse by 0.76 pp. If you would rather keep
alerting on the deeper leg low, say so and I will restrict the swing window to the leg
that starts at the last opposite swing instead of the fixed 20 candles.

## Day-level before / after (same bars, same universe)

| | old model | **new model** |
|---|---|---|
| direct-BOS alerts | 10 | **100** |
| close-only alerts | 42 | **23** |
| alert spread | 09: 8 · 10: 31 · 11: 19 · 12: 2 | 09: 35 · 10: 80 · 11: 6 · 12: 2 |
| entries in the locked 349 | 48 | **123** (69 F&O / 54 non-F&O) |
| green by close | 22/48 (46 %) | **65/123 (53 %)** |
| median entry vs BOS | +0.14 % | +0.15 % |
| direct-BOS median close | — | **+0.35 %** (57 % green) |
| close-only median close | — | −0.26 % (35 % green) |

The first-break alerts are the *better* half of the day: they are earlier, they pay more,
and they consume none of the 15-minute discovery budget that produced the old late
close-only alerts. Volume goes from 48 to 123 alerts, front-loaded into 09:30–11:00, which
is where the breakouts were.

## Rejected variant (measured, not assumed)

Requiring a ≥0.15 % retracement behind the swing extreme, with at least one closed candle
between it and the signal, cut the fires from 100 to 75, **lost MOTHERSON** (10:40, BOS
163.31, +5.70 % to the close) and THOMASCOOK, and made the median worse (+0.35 % →
+0.26 %). Tight consolidations break out of the previous candle's high, so a first break
must not be asked for a pullback. Recorded in `swing_level()`'s docstring.

## What did not change

* Alert format, chart deep link and the `📱 open in Dhan app` line.
* One outcome per setup, one alert per symbol/side/candle, duplicate suppression.
* Sector board stays `advisory` (pass 5 / block 22 / unknown 23 on 30-Nov).
* 12:30 entry cutoff, 11:00 seed window, freshness/late-discovery rules.
* `best`/`worst`/`close` remain excursions, never a P&L.

## Residual limitations

* Our 5-minute bars come from a different vendor than TradingCharts. The residual 0.1 %
  decides marginal breaks — your KPIGREEN low is 311.95, ours is 312.15, so a close of
  312.05 is below our level and above yours. Nothing in the model can reconcile that; the
  alert now shows the level it used, so the difference is visible.
* The replay's `first alert` column is a floor, not a promise: it assumes one poll per
  closed candle (the sweep's 3 s cadence). Live latency with provider throttling was
  measured in #93 (median +0.1 min, worst +43 min on a throttled name).

## Reproduce

```
python analysis/m16_direct_bos_audit.py 2026-11-30 BDL HAL MAZDOCK MOTHERSON PARAS   # 0/5 -> 5/5
python analysis/m16_day_dump.py 2026-11-30 /tmp/timed.txt --timed                    # whole-day replay
python analysis/m16_trade_split.py /tmp/timed/activity_M16_2026-11-30.txt /tmp/timed
python analysis/m16_trade_table.py 2026-11-30 --sort best --csv /tmp/timed/m16-2026-11-30-trades.csv
```

Rewritten list from the fix: `analysis/m16-2026-11-30-day-trades-349-by-best-first-bos.md`
(123 entries, F&O and non-F&O separated, best → worst).

Tests: `test_m16_runner.FirstSwingBreakTests` (6 new) — first break freezes the swing
high/low, an already-broken swing is a continuation, short context and EMA violations do
not fire, and the alert/EOD render never prints `None`. Full suite: 187 tests,
`test_m16_audit` and 11 other modules OK.
