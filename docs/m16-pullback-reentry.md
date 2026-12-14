# The pullback re-entry — a second entry alert on the EMA9/EMA15 pair

**Task:** *"can you create another entry alert in existing m16... when in any stock
after original entry any first candle close below ema9 or ema15 and next candle
close above ema9 on that candle i want pullback entry alert.. same mirror in sell
side.. so basically instead of fib check candle close above/below ema9 or ema 15
and instead of bos entry i want entry on next candle if it close above/below ema9
regardless of buy/sell... intact original bos and all other as it is.... i want
this separate entry alert"*

New kind: **`PULLBACK_EMA_RECLAIM`**. It runs beside the BOS engine and changes
nothing about it.

---

## 1. The rule, exactly as implemented

```
after an original entry on that symbol      (original entry = the indicator
                                             SEED, the entry BOS tracks from)

  BUY   dip   = the candle's LOW pierces EMA9 or EMA15   (a wick touch)
        entry = the IMMEDIATELY NEXT candle CLOSING above EMA9

  SELL  dip   = the candle's HIGH pierces EMA9 or EMA15  (a wick touch)
        entry = the IMMEDIATELY NEXT candle CLOSING below EMA9

  the dip is a TOUCH, the reclaim is a CLOSE -- deliberately asymmetric

one re-entry per symbol per day · nothing before the original entry
```

No swing level. No fib band. No second pullback. The BOS engine's seeding,
phases, `ema_holds` continuity, 11:00 seed cutoff and 12:30 confirmation cutoff
are untouched and still govern the original entries.

## 1a. The anchor is the SEED — the same entry BOS uses

"The original entry" in this rule means the **indicator signal**, i.e. the seed
in `signal_bar` — the very entry the BOS engine tracks from. It does **not**
mean the moment the BOS confirmation was delivered.

```python
seed_t = stamp(s["signal_bar"])
if t <= seed_t:
    continue          # the dip has to be AFTER the original signal
```

So the symbol is under watch for a re-entry for the whole life of the setup,
from the seed onward. The gap between seed and reclaim is not dead time — it is
the tracking period, the window in which the pullback is allowed to happen.

The two clocks are **not** the same thing, and that is normal BOS behaviour, not
a bug in this rule:

```
MTARTECH  seeded SELL-EX1 09:35 -> BOS confirmation delivered 11:45
          dip 10:05 -> reclaim 10:10        <- a valid re-entry
```

The seed existed at 09:35 and the setup was being tracked from then, so the 10:10
pullback is a pullback after an original entry. (That MTARTECH's BOS entry only
reached the user at 11:45 — 2h10m after its own seed — is a **separate** question
about BOS delivery latency; it is not evidence about this anchor.)

Consequences:

- the anchor needs no delivered event at all — a seed in `st["setups"]` suffices;
- a dip **before** the seed is ignored;
- one re-entry per **symbol** per day, even when a symbol carries two seats;
- a re-entry is never an anchor for another re-entry (`ENTRY_KINDS` excludes it).

Replayed on 12-11 with the seed anchor this yields **80** re-entries across 80
symbols, with no symbol twice and every row satisfying `seed <= dip <= reclaim`.

### The dip is a wick touch, not a close (2026-12-14)

Ruled against the user's own 5-minute exports of the 2026-12-14 session. Both
readings were replayed through the shipped function:

| | MFSL (seed 09:45) | ANGELONE (seed 09:30) | SWIGGY (seed 09:30, SELL) |
|---|---|---|---|
| user's chart | dip 10:40 → **10:45** | dip 10:25/30 → **10:30-10:35** | dip 10:15 → **10:20** |
| close-based | 10:45 ✅ | 11:35 ❌ | 10:20 ✅ |
| wick-based | 10:05 ⚠️ | 10:35 ✅ | 10:25 ⚠️ |

**ANGELONE is the case that decides it.** Its 10:25 candle closed 402.75 against
an EMA9 of 402.71 — four paise *above* — while its low of 402.70 was one paise
below. A close-based rule cannot see that pullback at all and waits an hour for
a much deeper one at 11:30. The chart marks the touch, so the touch is the dip.

The price of that choice is visible and accepted: on MFSL the 10:00 candle
(close 1396.00, EMA9 1392.54, **low 1392.50** — half a paise through) now
qualifies, so the re-entry is 10:05 rather than 10:45, and on SWIGGY the 10:20
candle (close 207.16, EMA9 207.60, high 208.80) extends the dip by one bar so the
alert is 10:25 rather than 10:20. A touch is a touch; that is what was asked for.

Consequence on the 12-11 archive: **80 → 74** re-entries. The six that disappear
are symbols whose whole pullback lived inside the wick and never closed through,
which a close-based rule had never seen either — they were found *by* the wick
rule and then dropped when the reclaim test failed on the next close.

## 1b. Every other rule IS the BOS rule

Clarified after the first version shipped too loosely. Four rules were not
actually matching BOS and now do:

| Rule | BOS behaviour | Was | Now |
|---|---|---|---|
**Confirmation cutoff** | candle must **close** before 12:30 | re-entry had **no** cutoff — it would fire at 15:00 | `end > now or not before(end, "12:30:00")` refused, the BOS test verbatim |
**Closed candle** | a bar that has not closed is never evidence | accepted any bar handed in | refused unless `t + 5min <= now` |
**Late discovery** | timely → delivered; late → audit only | `fresh` was stored but never read | a non-fresh reclaim emits with `live=False` and the header says **"(not an entry)"**, like `CLOSE_FAILED` |
**`M16_LATE_ALERTS=0`** | turns late discovery into an audit record | ignored | enforced via `live_ok()` |

Still inherited by going through the same `emit()`: the sector gate, the movers
gate, duplicate suppression, the non-F&O block, and the offline-replay guard.

One BOS rule is deliberately **not** shared: `expire()`. It retires an
unfinished *setup* at 12:30, which is the BOS tracking deadline — but a
re-entry is a fresh 5-minute event that may legitimately land after the original
setup stopped being tracked. Before this was handled, expiry made the setup
terminal and silently discarded its pending dip; now the dip survives to its
next close and the expiry records why anything was dropped.

### The effect on the real tape

| Reading | Re-entries/day |
|---|---:|
First version (no cutoff) | 94 |
**With the BOS cutoff** | **80** — 14 post-12:30 reclaims correctly refused |
Emitted after 12:30 | **0** (was 0 by luck, now by rule) |

## 2. EMA15 did not exist — it does now

The engine computed only **EMA9** and **EMA10** (`m16_runner.analyze`). Every one
of the three supplied charts draws **EMA9 + EMA15**, so `span=15` is now computed
alongside them and carried on the bar and the pattern context.

`ema15` is used **only** by this new rule. `ema_holds`, `rally_metrics` and the
whole BOS path still read EMA9/EMA10 — pinned by
`test_the_bos_engine_still_uses_ema9_and_ema10`.

## 3. Why the dip is "either EMA" but the reclaim is EMA9

This is not an arbitrary reading; it comes from the charts.

On **ANGELONE 2026-12-11** the 10:00 candle closed **381.20** — below EMA15
(381.24) but still *above* EMA9 (381.44). If the dip required EMA9 as well, that
chart would not exist. So the dip triggers on **either** EMA.

In all three examples the reclaim is a close back through **EMA9** specifically,
so that is the trigger. A stock that dips below EMA15 only still has to clear
EMA9 to count as reclaimed.

## 4. What the alert looks like

Rendered by the production `alert_text()` from the real 12-11 MFSL candle:

```
M16 · PULLBACK RE-ENTRY — EMA9 RECLAIMED
MFSL · BUY @ 1368.00
Signal
Pullback after the 09:25 original entry · EMA9 1365.74 / EMA15 1367.23 · BUY-EX11 · tier B
Dip 12:15 closed 1364.50 below EMA9+EMA15 · reclaimed by the next close 1368.00 back above EMA9
Timing
Reclaim candle 12:20 · observed 12:21:00 IST
Feed-polled observation, not a guaranteed tick-time fill. Alerts only; no live order.
```

No `BOS` figure and no `beyond BOS` line appear — there is no BOS in this setup,
and claiming one would be false. The `Signal` line says which original entry it
followed so the two alerts can be paired.

## 5. Volume on the real tape

Replaying every 12-11 symbol that had an original entry, through the real
`apply()` path:

| Reading | Alerts/day |
|---|---:|
**Every recross** (not implemented) | 718 |
**One-shot, as specified and shipped** | **94** — exactly one per originally-alerted symbol |

The literal every-recross reading would have been ~8 alerts per symbol. Your
"only first" instruction collapses that to one, which the code enforces with
`pb_done`.

## 6. Guards

| Case | Behaviour | Test |
|---|---|---|
Dip before the original entry | ignored | `test_a_dip_before_the_original_entry_is_ignored` |
No dip, just a rally | no alert | `test_no_dip_means_no_reentry` |
Dip, then a 15-min gap | **not** a reclaim | `test_a_feed_gap_is_not_a_reclaim` |
Several closes below, then a reclaim | one alert, dip = the last one | `test_a_second_dip_before_the_reclaim_extends_the_same_pullback` |
Reclaims after the first alert | never fires again | `test_only_the_first_reclaim_fires_then_the_symbol_is_done` |
Missing EMA data | no alert, no exception | `test_missing_ema_data_does_not_raise_or_emit` |
Bar from another session | ignored | `test_a_bar_from_another_session_is_ignored` |

The adjacency guard matters: `closed_bar` already invalidates a setup when a
completed candle is more than 5 minutes after the last one, and the re-entry
applies the same discipline — two closes 15 minutes apart are never read as
"the next candle".

## 7. Wiring

The new kind had to be taught to every place that enumerates entry kinds, or it
would have been recorded but never treated as a trade:

| Place | Change |
|---|---|
`m16_model.ALL_ENTRY_KINDS` | new set = the four originals + `PULLBACK_EMA_RECLAIM` |
`m16_model.duplicate_twin` | reads `ALL_ENTRY_KINDS` |
`m16_runner.ENTRY_KINDS` | now `model.ALL_ENTRY_KINDS` |
`m16_eod_compare.ENTRY_KINDS` | includes the new kind (compare sheet row) |
`m16_audit` | movers-entry filter includes it; rules text documents it |
`m16_runner.alert_text` | own header, Signal line, Entry line, Timing label |

## 8. Verified

```
./m16_regressions.sh   ->  Ran 655 tests, OK (skipped=3), exit 0
test_m16_pullback.py   ->  32 tests, OK
```

623 existing tests still pass unchanged — the BOS engine is provably unaffected.
`test_m16_pullback` was added to `m16_regressions.sh`, so CI runs it and the
readiness check's module-count assertion stays satisfied.

## 9. Open question, not yet decided

**Does the re-entry require the original entry to have been *delivered*, or is
any original *signal* enough?** Today the rule follows any original setup on the
symbol — including one the movers gate blocked. That matches "same as you are
using for bos", but if you want re-entries only for stocks you actually got an
alert on, it is a one-line check against `st["outbox"]`.
