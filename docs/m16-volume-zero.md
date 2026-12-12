# Why every alert showed `Vol 0`

Reported: the volume figure is 0 in every alert.

## Where the number comes from

The alert's `Context` block carries one edge line built by
`m16_edge.alert_edge_line()`, from four independent 0-100 sub-scores:

```
Edge · OI 100 · Vol 0 · Flow 75 · Struct 55 · OI ↑
                    ^^^^^
```

`Vol` is `volume_component()` — RVOL confirmation of the breakout bar:

```python
rvol = mean(volume of last 3 bars) / mean(volume of the earlier bars)
```

## Root cause: the scale floored everything below average

The old formula was

```python
confirmation = _clamp((rvol - 1.0) / 1.5 * 100.0)   # 2.5x RVOL = full marks
```

`_clamp` bottoms out at 0, and `rvol <= 1.0` makes the whole expression
negative. So **any breakout bar trading at or below the session's average
volume scored exactly 0.0** — which is not a broken reading, it is the common
case. Measured over the 2026-12-11 telemetry tape:

| | value |
|---|---|
| symbol-candles with a volume score | 1226 |
| median RVOL | **0.87** |
| bars with RVOL < 1.0 | **720 (59%)** |
| volume score exactly 0.0 | **727 (59.3%)** |

Compare the other three sub-scores on the same tape:

| sub-score | exact-0 rate | distinct values |
|---|---|---|
| `volume` | **59.3%** | 286 |
| `flow` | 0.0% | 612 |
| `structure` | 0.0% | 445 |
| `oi` | 0.0% | 266 |

`flow` and `structure` are averages of 0-100 parts and can never return 0,
and `oi` is never exactly 0 either. So `Vol 0` was the only zero in the line —
which is why it read as a dead field instead of as "this bar was quiet".

Real examples, 2026-12-11:

| symbol | RVOL | old score | new score |
|---|---|---|---|
| SWIGGY | 0.51 | **0.00** | 28.08 |
| CDSL | 0.69 | **0.00** | 11.40 |
| KARURVYSYA | 1.30 | 20.00 | 58.57 |
| ADANIGREEN | 1.51 | 34.00 | 63.47 |
| TORNTPOWER | 2.33 | 88.67 | 77.71 |

## Fix 1 — spread the realistic RVOL band over 0-100

The scale is now log-normalised around RVOL 1.0, with 0 reserved for a tape
where nothing traded:

```python
VOL_RVOL_MIDPOINT = 1.0
VOL_RVOL_SPREAD   = 2.2     # octaves to either side
confirmation = _clamp(50.0 + 50.0 * math.log(rvol / VOL_RVOL_MIDPOINT, 2) / VOL_RVOL_SPREAD)
```

| RVOL | score | meaning |
|---|---|---|
| 0.00 | **0** | nothing traded — the only way to score 0 |
| 0.25 | 4.6 | very quiet |
| 0.50 | 27.3 | quiet |
| 0.87 | 45.4 | the median 2026-12-11 bar |
| 1.00 | **50.0** | average volume = neutral midpoint |
| 1.50 | 63.3 | expanding |
| 2.50 | 80.0 | strong |
| 4.50 | 99.3 | exceptional |

Effect on the real tape:

| | old | new |
|---|---|---|
| zeros | 59.6% | **1.1%** |
| mean | 19.82 | 46.68 |
| median | 0.00 | 45.43 |
| distinct values | 129 | 264 |

Unchanged: ordering (monotonic), the 30% penalty for a candle pointing against
the trade side, the return signature `(score, rvol)`, and every caller.

### This is a display rescale, not a new judgement

The entry gate **never reads these fields**. Verified:

```
grep -rn "edge_signals\|volume_component" m16_model.py m16_sector.py m16_movers.py master_scanner.py
→ (no matches)
```

`edge_signals` reaches only the alert text, the telemetry tape and the edge
PDF. Nothing in `seed()`, `emit()`, the sector gate or the movers gate consults
it. The stored values change, so past comparisons against the *old* scale are
not like-for-like — that is the one real consequence.

## Fix 2 — say when a reading is not from this candle

The alert did not always show the *signal candle's* edge numbers. `emit()`
attaches whatever `st["edge_latest"]` last held, and that store carried no
timestamp. On 2026-12-11 a GODREJCP 09:45 alert recorded `Vol 100`, while the
engine's own 09:45 frame scores `0` — the alert had picked up a different
candle's reading and presented it as this one's.

* The store now records `bar` for every entry.
* `emit()` copies `edge_bar` and `edge_stale_minutes` onto the event.
* The alert line states the age when it is not zero:

```
Edge · OI 100 · Vol 49 · Flow 75 · Struct 55 · OI ↑ (rvol 0.87x)
Edge · OI 100 · Vol 49 · ... (rvol 0.87x) (reading from the 09:35 candle, 10 min before this signal)
```

The RVOL is now printed next to the score, so `Vol 5 (rvol 0.25x)` reads as a
quiet bar rather than a broken number.

## Tests

`test_m16_telemetry.VolumeSubScoreTests` — 6 new tests. **The volume sub-score
had no test coverage at all**, which is how the 0-floor survived:

* average volume is the midpoint (50), not zero
* the median quiet bar (rvol 0.87) still scores
* 0 is reserved for a dead tape and small scales never go negative
* the scale is monotonic and bounded to 0-100
* the 30% opposed-candle penalty is unchanged by the rescale
* the alert line shows rvol and the stale-candle provenance

**17/17 suites, 499 tests pass** (493 before).

## Scope

`m16_edge.py` (+54/-1), `m16_runner.py` (+26/-1), `test_m16_telemetry.py` (+68).
Both deletions are the two lines being replaced. No gate, cursor, phase, outbox,
sector or movers logic was touched.
