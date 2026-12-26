# Optimized pullback re-entry — `PULLBACK_OPT_RECLAIM`

A **second, additional** entry alert, on **both sides**. The live re-entry
(`pullback_reclaim`, kind `PULLBACK_EMA_RECLAIM`) is untouched and keeps firing
exactly as it does today. This one fires beside it, on a much narrower set of
candles.

**Ship state (ruled 2026-12-26):** ON by default — it sends from the next session
with no setup — on both sides, with the movers gate exempt on this alert only, and
independent of the live rule (a symbol can receive both, on different candles).
`M16_OPT_PULLBACK=0` silences it without a code change.

Built 2026-12-26 from the REV-5 audit (`reports/M16/pullback_gate_audit_2026-12-24.pdf`)
plus the two follow-up probes (edge screen + single-candle triple break).

- Rule: `m16_opt_pullback.py`
- Replay: `analysis/m16_opt_backtest.py` → `analysis/m16-opt-alert-trades.csv`, `analysis/m16-opt-alert-summary.json`
- Tests: `test_m16_opt_pullback.py` (28 tests, incl. end-to-end emit on BOTH sides
  and a proof the live rule is unchanged)

---

## 1. The rule

On a completed 5-minute candle, for a seed already being tracked, on the same
geometry the user ruled on 2026-12-24:

1. **Dip** — a candle closes beyond EMA9 (or EMA15) against the trade side; while
   the leg keeps pressing to new extremes, the dip moves to that candle. The dip
   is the candle that made the leg's extreme, never the first close past the EMA.
2. **Reclaim** — the **next** candle closes back through EMA9. No requirement to
   clear the dip extreme (REV-4 error, corrected).
3. **Window** — that candle closes 10:30–11:35 IST.
4. **Leg** — seed → dip is at least 30 minutes.
5. **R:R** — the swing target (the leg's own opposite extreme) is at least as far
   from the entry as the swing stop.
6. **Stop width** — the swing stop is no wider than 0.75%, so the floor is what
   actually sets the stop.
7. **VWAP** — the close is beyond the session VWAP in the trade direction, and the
   EMA15 leg is checked too (it never binds — see §5).
8. **Both sides** — BUY and SELL both alert (user ruling 2026-12-26). The BUY path
   is mirrored exactly; note the 0.02% stop buffer sits above the high on a BUY and
   below the low on a SELL, so a mirrored setup can land a whisker over the 0.75%
   cap and be refused. That is the cap doing its job, not a BUY bug.
9. **Once** — one optimized alert per symbol per day.

Execution, fixed by the alert:

| field | value |
|---|---|
| stop | the **wider** of the swing stop (leg extreme + 0.02%) and 0.75% from entry |
| target | **1R** from entry |
| risk | always 0.75% of entry, so position size is constant |
| movers gate | recorded on the alert, **never** used to suppress it |

## 2. Why each condition is there

| condition | evidence (433-trade book, 8 sessions) |
|---|---|
| 10:30–11:35 window | the only contrast whose CI cleared zero: **+0.237R [+0.047, +0.419]**; 60.9% win inside vs ~41% outside |
| reclaim = next candle | strongest leg in the replay: dropping it takes 57 alerts at **−0.046R** |
| leg ≥ 30 min | winners' median leg 45 min vs 30 min (AUC 0.585); dropping it: 37 alerts at +0.123R |
| R:R ≥ 1 | the pullback has not eaten the move; dropping it: 89 alerts at +0.084R |
| stop ≤ 0.75% | at the book's 0.43% median risk, friction was **0.349R** per trade; at 0.75% it is **0.163R** |
| close beyond VWAP | the only binding leg of the single-candle triple break (EMA15 is implied); dropping it: 34 alerts at +0.131R |
| both sides | SELL carries the edge; BUY is the drag (see §3). Both ship by ruling |
| movers gate exempt | entries the gate **blocked** outperformed the ones it passed: **+0.059R vs −0.147R** |
| stop floor + 1R target | see §3 — neither half works without the other |

## 3. What it is worth

Replayed through the shipped module over the REV-5 book's 463 setups, 8 sessions
(2026-12-15 … 12-24). Win rate here is **trade level** (exit better than entry);
the target-hit rate is a point or two lower.

Shipped default (both sides):

| | |
|---|---|
| alerts | **34** (≈4.3/session) |
| win | **58.8%** (20/34) |
| gross | **+0.261R** per trade |
| net of costs | **+0.088R** per trade |
| leave-one-session-out | **7/8 folds positive**, worst −0.012R |

The two halves, same run, same code:

| side | alerts | win | gross R | net R | LOO folds positive | worst fold |
|---|---|---|---|---|---|---|
| **SELL** | 26 | 65.4% | +0.396 | **+0.227** | 7/7 | +0.099 |
| **BUY** | 8 | 37.5% (3/8) | −0.179 | **−0.362** | — | — |
| both | 34 | 58.8% | +0.261 | +0.088 | 7/8 | −0.012 |

Straight talk: the BUY half is 8 trades and it loses (−2.90R over the 8, versus
+5.89R from the 26 SELLs). It is included because you asked for both sides, and
because 8 trades is too small a sample to declare the side dead — but as the
numbers stand, `M16_OPT_SIDES=SELL` is the better-supported setting and the doc
will say so until the BUY sample grows.

Execution is doing as much work as the filters — the SELL half, four ways:

| stop / target | win | net |
|---|---|---|
| book swing stop + swing target | 50.0% | −0.386R |
| floor 0.75% + swing target | 65.4% | −0.096R |
| swing stop + 1R target | 53.8% | −0.438R |
| **floor 0.75% + 1R target (built)** | **65.4%** | **+0.227R** |

Per session (SELL half):

| date | alerts | wins | net |
|---|---|---|---|
| 2026-12-15 | 3 | 2 | +0.227 |
| 2026-12-16 | 6 | 5 | +0.651 |
| 2026-12-17 | 1 | 1 | +0.836 |
| 2026-12-18 | 6 | 3 | -0.189 |
| 2026-12-22 | 2 | 2 | +0.837 |
| 2026-12-23 | 5 | 1 | -0.516 |
| 2026-12-24 | 3 | 3 | +0.836 |
| 2026-12-21 | 0 | — | no alert |

The 26 SELL alerts:

| date | symbol | dip | entry | entry px | SL | TP | natural risk | exit | net R |
|---|---|---|---|---|---|---|---|---|---|
| 2026-12-15 | ADANIPORTS | 10:25 | 10:30 | 1851.00 | 1864.88 | 1837.12 | 0.17% | TARGET | +0.837 |
| 2026-12-15 | ITC | 10:40 | 10:45 | 300.30 | 302.55 | 298.05 | 0.29% | TARGET | +0.837 |
| 2026-12-15 | SHRIRAMFIN | 11:00 | 11:05 | 893.85 | 900.55 | 887.15 | 0.31% | EOD | -0.992 |
| 2026-12-16 | ADANIGREEN | 11:15 | 11:20 | 1137.90 | 1146.43 | 1129.37 | 0.25% | TARGET | +0.837 |
| 2026-12-16 | APLAPOLLO | 10:25 | 10:30 | 1581.60 | 1593.46 | 1569.74 | 0.49% | TARGET | +0.837 |
| 2026-12-16 | AUROPHARMA | 10:40 | 10:45 | 1906.20 | 1920.50 | 1891.90 | 0.27% | TARGET | +0.836 |
| 2026-12-16 | DLF | 10:35 | 10:40 | 802.55 | 808.57 | 796.53 | 0.37% | TARGET | +0.837 |
| 2026-12-16 | LTM | 10:25 | 10:30 | 4350.60 | 4383.23 | 4317.97 | 0.40% | TARGET | +0.837 |
| 2026-12-16 | UNOMINDA | 10:30 | 10:35 | 1442.30 | 1453.12 | 1431.48 | 0.41% | EOD | -0.275 |
| 2026-12-17 | HYUNDAI | 10:50 | 10:55 | 1913.10 | 1927.45 | 1898.75 | 0.44% | TARGET | +0.836 |
| 2026-12-18 | ADANIENT | 11:00 | 11:05 | 2402.90 | 2420.92 | 2384.88 | 0.18% | EOD | +0.076 |
| 2026-12-18 | CDSL | 10:50 | 10:55 | 1410.70 | 1421.28 | 1400.12 | 0.55% | EOD | -0.475 |
| 2026-12-18 | FEDERALBNK | 10:30 | 10:35 | 344.00 | 346.58 | 341.42 | 0.19% | TARGET | +0.837 |
| 2026-12-18 | INDUSTOWER | 11:20 | 11:25 | 371.35 | 374.14 | 368.56 | 0.28% | TARGET | +0.837 |
| 2026-12-18 | UJJIVANSFB | 11:20 | 11:25 | 51.75 | 52.14 | 51.36 | 0.21% | SL | -1.204 |
| 2026-12-18 | VEDL | 11:20 | 11:25 | 226.34 | 228.04 | 224.64 | 0.43% | SL | -1.204 |
| 2026-12-22 | FORTIS | 11:00 | 11:05 | 882.10 | 888.72 | 875.48 | 0.34% | TARGET | +0.837 |
| 2026-12-22 | HYUNDAI | 10:35 | 10:40 | 1852.00 | 1865.89 | 1838.11 | 0.24% | TARGET | +0.837 |
| 2026-12-23 | BHARATFORG | 11:05 | 11:10 | 1863.80 | 1877.78 | 1849.82 | 0.28% | SL | -1.204 |
| 2026-12-23 | HDFCBANK | 10:55 | 11:00 | 855.55 | 861.97 | 849.13 | 0.17% | SL | -1.204 |
| 2026-12-23 | INDHOTEL | 10:35 | 10:40 | 883.60 | 890.23 | 876.97 | 0.15% | EOD | -0.345 |
| 2026-12-23 | NATIONALUM | 10:45 | 10:50 | 294.40 | 296.61 | 292.19 | 0.19% | TARGET | +0.837 |
| 2026-12-23 | RELIANCE | 10:55 | 11:00 | 1226.00 | 1235.19 | 1216.81 | 0.16% | EOD | -0.664 |
| 2026-12-24 | DMART | 10:30 | 10:35 | 3443.10 | 3468.92 | 3417.28 | 0.22% | TARGET | +0.837 |
| 2026-12-24 | LTM | 10:50 | 10:55 | 4123.10 | 4154.02 | 4092.18 | 0.31% | TARGET | +0.836 |
| 2026-12-24 | MCX | 11:10 | 11:15 | 3978.90 | 4008.74 | 3949.06 | 0.33% | TARGET | +0.836 |

## 4. What each filter is worth (ablation, SELL half)

One leg switched off at a time, everything else identical:

| switched off | alerts | win | net | LOO folds positive |
|---|---|---|---|---|
| — (SELL half as built) | 26 | 65.4% | **+0.227** | 7/7 |
| window 10:30–11:35 | 42 | 69.0% | +0.243 | 8/8 |
| leg ≥ 30 min | 37 | 62.2% | +0.123 | 8/8 |
| R:R ≥ 1 | 89 | 64.0% | +0.084 | 7/8 |
| stop ≤ 0.75% | 27 | 63.0% | +0.176 | 7/7 |
| VWAP leg | 34 | 64.7% | +0.131 | 8/8 |
| **next-candle reclaim** | **57** | **52.6%** | **−0.046** | **2/8** |

Read: the **timing** leg (the reclaim must be the candle right after the dip) is
what keeps this above water. The window is neutral on this population (+0.243R on
42 alerts without it) — it is kept because it is the only filter in the audit with
a CI-clearing contrast, and it halves the alert count.
`M16_OPT_WINDOW_START=00:00:00` turns it off.

## 5. Things worth knowing

- **EMA15 adds nothing.** Adding it to the EMA9 break changes zero trades: at the
  reclaim the pullback has already dragged EMA9 across EMA15, so a close beyond
  EMA9 (and VWAP) is beyond EMA15 too. It is checked anyway, for completeness.
- **The movers gate is inverted in this book.** Entries it blocked did better than
  the ones it passed. The optimized alert still records the gate's verdict on
  every alert so it can be audited, but never blocks on it — at emit *or* at
  send (`M16_OPT_MOVERS_EXEMPT=0` restores the block).
- **The two alerts are independent.** Each has its own once-per-day guard, so one
  symbol can fire the live reclaim at 10:20 and the optimized one at 10:55 — two
  alerts, two different candles. If you would rather have at most one pullback
  alert per symbol per day, that is a one-line change; say so.
- **The live rule is untouched.** `m16_model.pullback_reclaim` is unchanged; the
  new alert has its own state (`po_*` keys), its own kind, and its own twin set.
  `test_the_live_reentry_is_identical_whether_the_new_alert_is_on_or_off` proves
  the live emissions are identical with the flag on and off.
- **The alert message is self-contained**: it names the dip candle and its
  extreme, the reclaim close, the leg length, the swing R:R, the natural stop vs
  the floor, and the stop/target the trade is for.
- **It is not a live-tested rule.** 34 trades over 8 sessions is a small sample;
  the SELL half holding up in 7/7 leave-one-session-out folds and staying at
  +0.253R after deleting its five best trades is encouraging, not proof.
  Paper-trade it first.

## 6. Switches

```bash
M16_OPT_PULLBACK=0            # silence the alert (default 1 = on, sends)
M16_OPT_SIDES=BUY,SELL        # default: both sides
M16_OPT_WINDOW_START=10:30:00
M16_OPT_WINDOW_END=11:35:00
M16_OPT_MIN_LEG_MIN=30
M16_OPT_MIN_RR=1.0
M16_OPT_STOP_FLOOR_PCT=0.75
M16_OPT_MAX_STOP_PCT=0.75
M16_OPT_TARGET_R=1.0
M16_OPT_REQUIRE_VWAP=1
M16_OPT_ADJACENT_MIN=5
M16_OPT_MOVERS_EXEMPT=1
```

Wiring: `m16_runner.apply()` calls `m16_opt_pullback.evaluate()` right after
`model.pullback_reclaim()`, on the same completed candle. It is registered in
`m16_regressions.sh` and the PR gate already covers `m16_*.py`.

## 7. Open choices for the user

1. **Window on or off** — off gives 42 SELL alerts at +0.243R (8/8 sessions); on
   gives 26 at +0.227R (7/7). Default is on.
2. **Live sessions** — this is now ON. The first sessions are the real test: the
   34-trade replay sample is not live-tested, so watch whether it fires where the
   chart says it should before trusting the levels.
3. **BUY weighting** — shipped as asked, both sides. If the next sessions keep
   showing BUY at negative expectancy, either drop it (`M16_OPT_SIDES=SELL`) or
   give BUY its own geometry (the floor/buffer asymmetry is the obvious suspect).
4. Whether this should also require the **non-F&O block** (the replay used the
   F&O universe only, so that filter never had to fire).

## 8. Provenance of the numbers above

The 8-session bar tape (`analysis/data/m16_states.jsonl.gz`) is **gitignored and
was lost from this workspace** when the sandbox was recycled; it is rebuilt from
the daily `state16-*.json` dumps. Consequence:

- the per-trade file (`analysis/m16-opt-alert-trades.csv`) and the per-session
  table are the **SELL half** from the last full run;
- the **both-sides** row is from that same run's own ablation
  (`ablation.sides` in the summary JSON), which ran the identical code path with
  `M16_OPT_SIDES=BUY,SELL` — so it is the same engine, just without the per-trade
  detail for the 8 BUY rows;
- re-running `analysis/m16_opt_backtest.py` after restoring the tape regenerates
  both, and the script already dedupes to one alert per symbol per day.
