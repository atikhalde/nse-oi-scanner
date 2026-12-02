# The movers gate: entry alerts only for a stock that is on the gainers/losers list

*2026-12-02, branch `arena/05620e95-nse-oi-scanner`. Alerts only: every figure is a
percentage move from an alert price, never a fill or a P&L.*

## The rule

An entry is delivered only when the stock is on the exchange's list for its side:

* **BUY → the gainers list, SELL → the losers list** (never the other way round);
* **F&O names against the exchange's F&O (FOSec) list; extras against a like-for-like
  reference ranked from our own bars over the scanned non-F&O universe** — the
  market-wide `allSec` board is context only (see the correction below);
* the list must be **fresh** (`M16_MOVERS_MAX_AGE`, default 15 min); the exchange's
  own F&O list wins when it answers, the own-bars ranking (M2 rule) covers the rest.

`M16_MOVERS_GATE` = `gate` (default), `advisory`, `off`. A blocked entry is recorded
(`live: false`, with rank, source and reason) and never sent; a `CLOSE_FAILED` risk
update is never suppressed. The gate is re-checked **at send time** and again between
destinations, never replayed from the emit-time verdict.

## Correction, same day: `allSec` cannot gate the non-F&O universe

The first build checked extras against `allSec`, "the category rule the stamping always
used". A replay of the 1-Dec artifacts shows that rule removes the whole curated
universe rather than filtering it:

* **75 extra-universe setups / 56 events, every one `on_list: false`**; 55 had no
  outbox item at all. Only TEJASNET's 11:50 pair was within 30 s of its candle — 54
  others were more than 15 minutes late.
* **0 of the 139 extras appeared on any of the 45 `allSec` boards sampled that day**
  (94 distinct symbols appeared in total).
* At 11:30–12:20 the approximate rank-20 threshold was **5.92–6.60 %** on allSec
  gainers and **4.93–4.98 %** on losers, against 0.02–0.26 % and 2.29–2.78 % on the
  F&O boards. A curated extra moving 2–9 % cannot reach a market-wide top 20.

So the non-F&O cell is now the top-20 of the **extra universe only**, labelled
`Movers (own bars)` and `non-F&O reference`. `allSec` is still stamped
(`movers.all_sec`) and printed as `(no. #14 on the all-securities gainers, context
only)`; it can never turn a miss into a pass. If the reference is missing, the entry
blocks — `M16_MOVERS_GATE_UNAVAILABLE` now defaults to **`block`**, because the old
`pass` default meant an unreachable exchange silently disarmed the gate for a whole
session (every 1-Dec alert read `unchecked`).

Coverage was the other half of the defect: the EOD stocks file had **63 F&O series and
zero extras** despite advertising 349 stocks, and those same 63 names fed the own-bars
ranking. `stock_block()` only walks M6 sector members; `m16_runner.universe_extras()`
and `install_own_movers(snapshot, extra_quotes)` now append the scanned extras, and
`stock_block()` installs its own quotes before ranking a non-F&O cell.

## What it does to a real session

**1-Dec, with the exchange's own 11:28 capture pinned over the morning** (the fixture
in `analysis/fixtures/nse_movers_2026-12-01.json`): **112 events → 17 delivered**,
95 blocked. The four names that mattered that day all pass:

| name | alert | rank on the F&O gainers list |
|---|---|---|
| KALYANKJIL | 10:20 @ 695.00 | **#2** |
| GLENMARK | 09:50 | **#5** |
| PAGEIND | 10:15 | **#7** |
| POWERINDIA | 10:05 @ 32,395 | **#20** |

Caveat: that list is one 11:28 snapshot applied to alerts from 09:50 to 11:00, so it
overstates how many morning alerts would pass a *live* gate (a name that is #5 at
11:28 was often smaller at 09:50).

**Causal reconstruction instead** — own-bars ranks recomputed at each alert's own
candle, previous close taken from the previous saved session (30-Nov + 1-Dec, 253 live
alerts):

| cohort | n | last | median | MFE | MAE | with −0.75 % stop | up % |
|---|---|---|---|---|---|---|---|
| all live alerts | 253 | +0.11 | −0.04 | +1.00 | −0.79 | +0.16 | 49 |
| **on the board (gate passes)** | **46** | **−0.19** | −0.34 | +0.99 | −1.06 | **−0.11** | **37** |
| off the board (gate blocks) | 207 | +0.18 | +0.03 | +1.00 | −0.74 | +0.22 | 52 |

Per session the passing cohort is 20 of 141 on 30-Nov (−0.42 %, 35 % up) and 26 of 112
on 1-Dec (−0.01 %, 38 % up). **Stated plainly: this gate filters against the pool's
measured edge — the names it keeps did worse than the names it drops.** It is a
discipline filter the user asked for, not an edge. It also has a real behavioural cost:
a name that is moving but not yet in the top 20 (GLENMARK at 09:50 was around +1.5 %)
loses its alert entirely, because the confirmation consumes the setup.

## Why there is no "wait for the list" retry

Of the 207 blocked entries, only **8 (4 %)** were on the board 15 minutes later and
**14 (7 %)** within 30 minutes. For those 14, entering at the 30-minute price returned
**+0.00 %** to the close (43 % up) against **+0.63 %** from the alert price — the later
entry is the worse one. A retry queue would rarely fire and would fire late.

## Files

* `m16_movers.py` — `gate_mode()`, `unavailable_policy()`, `source_policy()`,
  `decision()`; the module docstring no longer claims "never suppresses".
* `m16_model.py` — `emit()` applies the decision to entry kinds, records `movers_gate`
  on the event, and leaves risk updates alone.
* `m16_runner.py` — the alert prints `Movers gate: passed unchecked — …` when the list
  was missing, and marks advisory mode.
* `m16_audit.py` — a `Movers gate:` line per session (mode, policy, counts, how many
  entries were suppressed) plus the gate action on each entry's movers line.
* `test_m16_movers.py` — `GateTests` (10) and `GateInTheAlertPathTests` (8).
* `docs/m16-continuation.md` — the rule, the settings and the measurement.

Replay of the saved 1-Dec audit with no lists installed (an outage): under the current
`block` policy every entry is `block_unchecked` and nothing is sent; under
`M16_MOVERS_GATE_UNAVAILABLE=pass` every entry passes and the alert says `passed
unchecked`, exactly as before the gate existed. `pass` is now an explicit opt-in, not
the default.

## Why the gate was toothless on the morning of 2026-12-02

Two separate reasons, and only the first is about this branch.

**1. The gate is not deployed.** PR #102 is still open; the live workflow runs `main`,
which has the stamping but no gate. What the alerts showed was the stamping line —
`Movers: unchecked (no NSE list and no own-bars reference yet)`.

**2. The own-bars fallback has never worked in the live process.** This one is a real
bug, and it would have made the gate *silently* pass everything even after it shipped:

* `m16_sector.refresh()` runs in a `ProcessPoolExecutor` worker. Its `stock_block()`
  called `m16_movers.note_quotes(...)` — which installs the ranking in that **worker's**
  memory.
* The alert path, the gate and the telemetry all read the list in the **parent**
  process, whose `_derived` snapshot was therefore always `None`.
* So with NSE refusing the runners (TLS reset), every alert read "no own-bars
  reference yet" on a day the sector board itself was warm from 09:20 — 72/72
  candles on 1-Dec — and `telemetry_M16_2026-12-01_movers.json` holds only the ten
  afternoon candles where the exchange fetch happened to succeed.

**The fix.** The board now hands its `(last, prev_close)` pairs back with the snapshot
(`own_quotes`), and `m16_runner.install_own_movers()` installs them **in the parent**
before the candle is recorded — popped out of the dict first, so the state and the
telemetry JSONL never carry 349 extra pairs per candle. Verified end to end: a board
result with prices now yields `source: own-bars` in the parent's telemetry block, and
`decision()` answers `pass` / `block` without NSE.

**And it says when it cannot judge.** If the gate is armed but there is still no usable
list at 09:50, one line per session is printed and recorded in `diagnostics`:
`M16 movers gate: still no usable gainers/losers list today …; entries block until a
list is available under policy block.` `m16_movers.health()` also carries
`gate.enforceable` / `gate.own_bars_installed`, so `--readiness-check` and the EOD can be
read at a glance.

## How to verify it on the next session

1. `python m16_runner.py --readiness-check` — the `nse_movers.gate` block shows
   `mode: gate`, and after the first board refresh `own_bars_installed: true`.
2. In the EOD: `Movers gate: mode gate | … N pass, M block — M entries suppressed and
   never sent`, and each entry's line reads
   `NSE movers: #7 of 20 F&O gainers …` or `Movers (own bars): #…`.
3. If NSE is up, prefer it: `M16_MOVERS_GATE_SOURCE=exchange` refuses to satisfy the
   gate from our own bars at all.
