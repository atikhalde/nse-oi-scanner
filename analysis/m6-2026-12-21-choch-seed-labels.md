# M6 ⚡CHoCH — phantom seeds and the wrong seed (2026-12-21)

> Historical note (2026-12-23): the table-cell rule below was the earlier
> experiment. The default is now painted `scan_labels`; see
> `m6-2026-12-23-choch-painted-labels.md`. The table helper remains only as an
> explicit legacy rollback.

Follow-up to `m6-2026-12-21-choch-not-fired.md` (PR #172, the frame-build
TypeError). After that fix the CHoCH path evaluated the engine seeds — and you
flagged four of them on the 21/12 charts:

| chart | your note | seed the engine used | scanner-table label |
|---|---|---|---|
| JUBLFOOD | no seed signal at all | 10:50 `BUY-EX` (101) | 10:20 `SELL-EX2` (202) |
| ATHERENERG | **wrong seed** | 09:55 `BUY-REVERSAL1` (103) | 09:30 `SELL-EX8` (209) |
| SUNPHARMA | no seed signal at all | 10:00 `BUY-EX` (101) | 10:00 `BUY-EX` (101) |
| COFORGE | no seed signal at all | 10:15 `SELL-EX1`/`SELL-EX5` | 10:15 `SELL-EX5` (205) |

Two distinct defects, both visible in that table.

## 1. The fix — seed only on the scanner TABLE label

The chart's MASTER SECTOR BATCH SCANNER study does not paint every per-bar
engine row: its table cell (`scanCodeToday`) is the day's **first** exception,
replaced only when a strictly **higher-rank** exception prints later, with
90/290 ENTRY previews wiped once the bar is >= 09:45. `m6_runner._signal_rows`
returned **every** per-bar row, so the CHoCH path could seed on a label the
chart never showed at that bar:

* **JUBLFOOD 10:50** — the 10:20 `SELL-EX2` already owned the cell; the 10:50
  `BUY-EX` row is a per-bar stack blip, not a table label.
* **ATHERENERG 09:55** — the 09:30 `SELL-EX8` already owned the cell; 09:55
  `BUY-REVERSAL1` is not a table label. That is the "wrong seed".

Both are now rejected. `m6_runner.py` gains `_choch_table_seeds()` (the Pine
`scanCodeToday` running pick) and `_choch_symbol()` seeds only from it when
`M6_CHOCH_TABLE_SEED=1` (default). The rule reproduces the chart's single-cell
semantics: the 09:20/09:25 90/290 preview is the cell before 09:45 and is
wiped at 09:45, which is why ATHERENERG 09:30 EX8 — not the 09:25 preview —
is the cell at 09:55.

`_choch_table_seeds()` on the 21/12 audit bars removes exactly the two phantom
seeds and leaves the other eleven candidates untouched:

```
APLAPOLLO/Gail/BHEL/BHARTIARTL/THERMAX/DMART/SHYAMMETL/INDUSTOWER/WOCKPHARMA
  -> same single table seed, unchanged
JUBLFOOD   10:50 dropped (table cell = 10:20 SELL-EX2)
ATHERENERG 09:55 dropped (table cell = 09:30 SELL-EX8)
```

## 2. Residual — SUNPHARMA 10:00 and COFORGE 10:15

Both **are** the scanner-table label on Yahoo bars (the `BUY-EX` / `SELL-EX5`
the stack produced), so the table gate cannot reject them; the chart shows no
exception there. This is the Yahoo-vs-broker bar divergence, and it cannot be
fixed from Yahoo alone:

* **Knife-edge stack.** Every exception guard sits on its threshold: at
  SUNPHARMA 10:00 `cond12` margin +1.18 % / `cond13` +0.24 %; COFORGE 10:15
  `cond13` -0.11 % / `cond17` -0.24 %; a ±5 bps per-bar perturbation already
  flips SUNPHARMA 10:00 in 4/10 trials and COFORGE 10:15 in 3/10.
* **No deterministic Yahoo-only gate separates them.** Measured on all 13
  candidates + the 18/12 reference seed: uniform seed-bar scale margin
  (ATHERENERG 44 bps, THERMAX 60 bps — flags and non-flags overlap), ±5/10/20
  bps scope sweeps (no threshold removes all 4 flags without killing unflagged
  seeds), day-close stress to the running low/high (kills 9/13 incl. verified
  good ones), final-close sweep survival, and causal daily-EMA / adverse-close
  margin (flags overlap non-flags). Perturbation robustness passes for
  ATHERENERG and JUBLFOOD (the two the table gate now removes) and fails for
  SUNPHARMA/COFORGE — the same partition the table gate gives.
* **Hist-final (`lookahead_on`) is not a drop-in replacement.** Making the
  daily block day-final blanks SUNPHARMA 10:00 and COFORGE 10:15, but also
  changes APLAPOLLO/THERMAX/INDUSTOWER/WOCKPHARMA/GAIL/BHEL/BHARTIARTL/DMART
  and adds a JUBLFOOD 10:20 SELL-EX2 — it moves the divergence, not removes it.

So the two remaining cases are the irreducible part of the Yahoo-only
constraint: the seed exists on Yahoo's aggregation and not on the chart's
broker bars. The chart-parity path is the broker feed (`M6_BROKER_BARS=1` with
`DHAN_TOKEN`, dormant by default — see §3).

## 3. Broker bars are now opt-in (Yahoo-only deployment)

`M6_BROKER_BARS` now defaults to **0**. The deployment has no `DHAN_TOKEN`, so
the seed path is Yahoo-only; the broker-first path from the previous commit is
kept but runs only when `M6_BROKER_BARS=1` is set alongside a valid token.
When enabled it still prefers Dhan bars and falls back to Yahoo on any miss,
lag, missing id or 401/403 (breaker trips after one call).

## 4. Kept from the previous commit

* `symbol_history()` cache key is `(today, exists)` — one prior-day tail per
  session; a mid-session workflow-2 rewrite can no longer move `prev_close`
  (21/12: `gap_sensitivity` vs `history_provenance` disagreed for 348/350
  symbols; now pinned).
* `m16_runner.prev_close_contradictions()` — report-only diagnostic when the
  two previous-close sources disagree.
* `preload()` names symbols with no Dhan id (only logged when broker bars are
  enabled).

## 5. Tests

* `test_m6_choch.py::test_choch_table_seeds` — the table pick reproduces all
  four 21/12 stacks: JUBLFOOD 10:50 and ATHERENERG 09:55 are not table labels;
  SUNPHARMA 10:00 and the rank-upgrade / preview-wipe rules hold.
* `test_m6_runner.py::test_broker_bars_primary` — asserts `M6_BROKER_BARS`
  default OFF; the path stays dormant even with a token; when enabled it
  prefers Dhan and falls back to Yahoo (lag / no-id / 401 breaker / flag).
* `test_m6_choch.py`, `test_m6_runner.py`, `test_m16_runner` (271 tests) and
  `test_master_scanner.py` all pass.
