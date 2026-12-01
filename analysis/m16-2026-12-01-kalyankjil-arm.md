# KALYANKJIL — the arm band was too deep for a fast leader

*2026-12-01 session, branch `arena/05620e95-nse-oi-scanner`. Alerts only: every figure is a
percentage move from an alert price, never a fill or a P&L. Companion note:
`analysis/m16-2026-12-01-powerindia-watch.md`.*

## What the chart says, and what the engine did

The chart marks the day's first **BOS** above the 10:15–10:30 candles at ≈ **697**, the second
above the 11:30–12:15 candles at ≈ **701**. Our recorded candles agree exactly:

| time | high | low | close | what |
|---|---|---|---|---|
| 09:30 | 682.30 | 673.80 | **681.45** | final **BUY-EX** label (board published it at 09:46:15 — 16 min late) |
| 09:45 | **693.50** | 689.95 | 690.60 | the swing high the chart draws |
| 10:10 | 691.10 | **688.70** | 689.30 | the pullback low |
| 10:15 | 693.80 | 689.40 | 693.00 | wick tests 693.50 from below |
| **10:20** | **697.20** | 692.75 | **695.00** | **first close beyond 693.50 — the chart's first BOS** |
| 12:20 | 701.20 | 698.45 | 700.75 | the second BOS |

**Nothing was alerted all day.** The seed reached `rally` at 09:46 and stayed there until it
expired at 12:30. Why it never armed:

```
anchor 662.05 (09:15 low) → peak 693.50 (09:45) = leg 31.45
arm band, Fib 0.236–0.382  = 686.08 … 681.49     ← 0.236 of this leg is 7.4 points
actual pullback low        = 688.70  → 0.153 of the leg, ABOVE the band
EMA9/10 on 09:50–10:15     = 681.4 … 688.0       ← 6–7 points below the bar lows, so the
                                                   EMA-touch arm could not fire either
```

A fast leader pulls back less than 23.6 % of its leg. The engine's Fib floor assumed a deeper
retracement than these charts produce, and its EMA leg is blind precisely when price has run
away from the averages — so the two arm conditions both failed on a textbook first break.

## The fix: arm band floor 0.236 → 0.15

One constant, `FIB_BAND = (0.15, 0.382)` in `m16_model.py`. The 50 % retracement safeguard,
the rally-quality gate, the EMA continuity rule, the frozen BOS, the pre-11:00 boundary and the
freshness budget are all untouched — only how shallow a pullback may be is widened.

KALYANKJIL now alerts on the 10:20 candle, from the normal tracked pattern:

```
M16 · CANDLE CLOSE — BOS confirmed; running crossing was not observed
KALYANKJIL · BUY @ 695.00
BOS 693.50 · pullback FIB_0.150_0.382 · BUY-EX (seed 09:30) · tier B
Entry +0.22% beyond BOS
Breakout candle 10:20 · observed 10:25:01 IST
```

+1.63 % to the 15:10 close, MFE +1.87 %, MAE −0.63 %.

## The measurement (replay of 11-27 / 11-30 / 12-01 through the live state machine)

| arm-band floor | alerts | added | added: last | with −0.75 % stop | up % | KALYANKJIL |
|---|---|---|---|---|---|---|
| 0.236 (before) | 319 | — | — | — | — | missed |
| 0.200 | 328 | +12 | −0.52 | −0.23 | 17 | still missed |
| **0.150 (shipped)** | **342** | **+27** | **+0.01** | **+0.16** | **41** | **10:20 @ 695.00** |
| 0.120 | 350 | +37 | −0.09 | +0.10 | 43 | 10:20 @ 695.00 |
| 0.100 | 353 | +40 | −0.09 | +0.04 | 42 | 10:20 @ 695.00 |

Per session at 0.15: 11-27 **80 → 89** (+10, added −0.18 %), 11-30 **135 → 141** (+7, +0.18 %),
12-01 **104 → 112** (+10, +0.07 %). Pooled mean to the close is unchanged (+0.07 % → +0.08 %);
six late alerts become earlier, better ones.

**Honest reading:** the floor buys *coverage*, not edge. The added cohort is flat (41 % up), so
this is a deliberate choice to stop missing first breaks of fast leaders, not a discovery of
profitability. 0.20 is measurably worse *and* still misses this chart; 0.10 adds 13 more flat
alerts for no gain.

## The alternatives that were measured and rejected

* **Watch the rolling 20-bar extreme for every unarmed seed** (a generalisation of last turn's
  frozen-level watch): catches KALYANKJIL at 10:20 as well, but adds **105** alerts over the
  three sessions at **−0.09 %** (41 % up) — +34 % alert volume for a slightly negative cohort.
* **Watch the high since the seed**: worse structure (it fires on the continuation of the
  seed's own rally — KALYANKJIL would "break out" at 09:40 @ 691.90, not at the chart's BOS),
  and adds **113** at **−0.16 %** (39 % up).
* **Alert on the label first and sort it out later** (a non-entry heads-up at 09:30): still
  unanswered by the user; it does not replace the 10:20 entry either way.

## Code

* `m16_model.py` — `FIB_BAND = (0.15, 0.382)` with the measurement recorded as a comment; the
  band is now a named constant instead of two inline literals, and the `pullback` label is
  rendered from it (`FIB_0.150_0.382`).
* `m16_audit.py`, `m16_runner.py` — the report rule text and the sample alert read the band.
* `test_m16_runner.py` — `ShallowPullbackArmTests`: a 0.182-of-leg pullback arms and confirms on
  the next close beyond the peak (one `CLOSE_ONLY` alert), 0.127 and 0.055 do not arm, and a
  0.545 retracement is still invalidated by the 50 % safeguard.
* `docs/m16-continuation.md` — the band and the reason its floor is 0.15.

Replay of the saved 12-01 audit with the shipped code: **112** live alerts (was 99), including
KALYANKJIL 10:20 @ 695.00 and POWERINDIA 10:05 @ 32,395 (`SWING_BOS_WATCH`).
