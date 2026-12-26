# Pine label parity — missing/incorrect entry labels (fixed)

Source of truth: `Indicator.txt` ("© Atik | Intraday Strength Meter v6.3",
Pine v6, 3877 lines).

## TL;DR

**No entry condition was missing.** All 33 exception entries (12 BUY + 21 SELL)
exist in `master_scanner.py` and require exactly the same guard flags as the
Pine script. The defect was in the **label text**: four BUY codes were reporting
a code-variable name instead of the text Pine paints, and `scan_code` could only
ever expose one label per bar.

## 1. Label names — 4 wrong

Pine names three BUY exhaustion/reversal exceptions `REVERSAL1/2/3` and EX9
`REVERSAL9`, even though the code variables are `exception4/5/7/9BuyEntry`.
The port used the variable name.

| code | condition | Pine text | port **was** | port **now** |
|---|---|---|---|---|
| 103 | `exception4BuyEntry` | **BUY-REVERSAL1** | BUY-EX4 | BUY-REVERSAL1 |
| 104 | `exception5BuyEntry` | **BUY-REVERSAL2** | BUY-EX5 | BUY-REVERSAL2 |
| 106 | `exception7BuyEntry` | **BUY-REVERSAL3** | BUY-EX7 | BUY-REVERSAL3 |
| 108 | `exception9BuyEntry` | **BUY-REVERSAL9** | BUY-EX9 | BUY-REVERSAL9 |

Verified against `plotshape(...)`:

```pine
plotshape(exception4BuyEntry, ..., text="BUY-REVERSAL1")
plotshape(exception5BuyEntry, ..., text="BUY-REVERSAL2")
plotshape(exception7BuyEntry, ..., text="BUY-REVERSAL3")
plotshape(exception9BuyEntry, ..., text="BUY-REVERSAL9")
```

Codes 101 (BUY-EX), 102 (BUY-EX17), 105 (BUY-EX6), 107 (BUY-EX8) and
109–112 (BUY-EX10–EX13) were already correct. All 21 SELL labels
(`label.new` ternary chain, 201–220) were already correct, including
206 = SELL-EX5S.

### There were two copies of the map

The same code→label table exists **twice**:

| module | map | used by |
|---|---|---|
| `master_scanner.py` | `SCAN_CODE_NAME` | M16 (live) |
| `nse_scanner/stock.py` | `SIGNAL_NAME` | M15 `run_once` → `nse_scanner/pipeline.py` (live workflow `15_live_m15.yml`) |

Only the first was fixed in the initial commit; `nse_scanner/stock.py` still
said `BUY-EX4/5/7/9` and would have kept sending the old names from M15. Both
now carry the Pine text, and `assert_signal_name_maps_agree()` fails the scanner
test if they ever drift apart again. `report.py`'s ghost-table footnote said
"EX9 = BUY-EX9" and now says "EX9 = BUY-REVERSAL9".

## 2. Multi-label — the bigger defect

Pine paints **every** exception that fires on a bar. `scan_code` is a single
`elif` chain, so only the highest-priority code survived. On SWIGGY 2026-12-11
09:50 the chart shows five labels and the port recorded one:

```
scan_code  = 101                      → "BUY-EX"
scan_labels = BUY-EX, BUY-EX17, BUY-REVERSAL2, BUY-REVERSAL3, BUY-EX11
```

New `scan_labels` column (comma separated, `""` when none) restores the full
set, in Pine's plotshape order so it is stable. `scan_code`/`scan_name` are
unchanged in behaviour.

## 3. Codes 90 / 290 kept deliberately

`ENTRY BUY` / `ENTRY SELL` are **not** Pine labels — Pine's
`plotshape(entry_buy_today, text="BUY")` is commented out at line 369. They are
port-only measurement codes so M16 can see the 09:45 breakout window
(`scannerBefore0945`). Left exactly as they were, per "intact all other as it is".

## 4. What was verified unchanged

A structural diff of every entry's guard set was run Pine-vs-port:

* **BUY 101–112** — identical guard flags, only the `enableBuyExN` →
  `p.enable_buy_exN` rename.
* **SELL 201–220** — identical, including `sellException5` (the extractor first
  flagged a false diff because Pine writes it as a multi-line assignment with
  comments inside; token-by-token it matches).
* `sellException2` uses `sbaseActiveExcept8 >= sexceptionThreshold1` in Pine and
  `sbaseActiveExcept8 >= 21` in the port; `sexceptionThreshold1 = 21`
  (line 1752), so the two are equal.

## 5. Live routing is not affected

`live_runner.EX_WEAK_CODES` / `EX_RAZOR_CODES` are keyed on **code**, so
renaming 103/104/106/108 does not move any symbol between routing classes.
Code 108 stays in the weak set (`BUY-REVERSAL9` == the old `BUY-EX9`) — that is
intentional. Comments in `live_runner.py` and `EXIT_ENGINE_V2.md` were updated
to the new names. `trader.evaluate(signal=...)` stores the name for display
only; `classify_setup` derives the setup class from price action, not the name.

## 6. Regression tests

`test_master_scanner.py` gains two guards:

* `assert_labels_match_pine()` — holds the Pine text for all 33 conditions,
  asserts each firing bar's `scan_labels` contains that exact text, and rejects
  duplicate labels on a bar.
* `assert_signal_name_maps_agree()` — fails if `nse_scanner.stock.SIGNAL_NAME`
  and `master_scanner.SCAN_CODE_NAME` disagree on any code.

## 7. Tests

17/17 suites pass (487 tests). Four suites failed on the first run only
because the rebuilt venv lacked `reportlab`; after installing it all pass.
`state16.json` was restored to `git`'s copy after the test runs.

## 8. Not changed, flagged only

`model.TIER_A_SIGNALS = {"BUY-EX17", "SELL-EX1", "NORMAL SELL"}` — unaffected,
since none of those four renamed labels is in it. If you ever want
BUY-REVERSAL1/2/3/9 tiered, that is a separate evidence question.

## 9. The M16 seeder still read the single cell — fixed 2026-12-26

`scan_labels` fixed the *column*, but the M16 runner kept seeding from
`scan_code` alone. `m16_runner.analyze()` took `res.iloc[-1]["scan_code"]` and
`apply()` turned that one code into one setup, so on every bar with simultaneous
labels the engine recorded the engine's priority winner and silently dropped the
rest. The setup's **label and bar could therefore disagree with the chart**: the
chart paints the whole stack, the cell carries one code chosen by an `elif`
chain, and the dropped label could only ever appear on a later bar (or not at
all).

The 2026-12-24 charts, against the tape of the same session:

| symbol | chart (app) | tape (`signal_audit`) |
|---|---|---|
| TRENT | BUY-REVERSAL2 + BUY-REVERSAL3 + BUY-EX10 + BUY-EX11 stacked on one candle | one code: BUY-EX11 on 09:40 only, straight to `expired` |
| NESTLEIND | SELL-EX5 | SELL-EX1 on 09:30 only |
| INDUSINDBK | BUY-REVERSAL3 + BUY-EX12 | no row at all |
| VMM / SONACOMS | BUY-EX12 10:20 / BUY-EX 10:10 | identical — one label on the bar |

So the two BUY trades of the day were seeded correctly, and the names whose
labels disagreed were the ones the collapse had thinned out. `m6_runner` had
already ruled for the CHoCH path that the painted set is the seed set
(`_choch_painted_seeds`, "the scanner TABLE is a single running cell, not the
complete set of labels painted on a bar"); M16 now does the same:

* `m16_runner.painted_label_set(row)` maps `scan_labels` to `(code, name)` pairs
  in Pine's plotshape order. A frame without the column returns `None`, which
  keeps the old single-cell behaviour for older engine doubles.
* `analyze()` returns the painted set as a fifth row field;
  `m16_runner.row_labels(row)` is the one place that decides what a row seeds
  (legacy four-field rows still mean one label).
* `apply()` seeds **every** painted label on the bar, each with its own
  `symbol:bar:code` setup id, and writes one `signal_audit` row per label — so
  the tape now records the same label set the chart draws, and a future
  disagreement is visible in the tape itself.
* Nothing else moves: a bar with one painted label behaves exactly as before;
  `m16_model.emit()` already collapses simultaneous seeds into one alert
  (`coincident_original_signals`), `m16_opt_pullback` keeps one OPT alert per
  symbol per day, and `analysis/opt_buy_sweep.setup_seeds()` already dedupes on
  `(symbol, signal_bar, side)`. Codes 90/290 are never painted, so a preview cell
  still produces the audit row `seed()` rejects.

Re-derivation of the three chart names on the recorded candles
(`python3 analysis/m16_painted_seed_recheck.py`) shows the seed moving onto the
painted candle: TRENT gains BUY-EX10 / BUY-REVERSAL2 / BUY-REVERSAL3 setups on
the 09:35 candle, NESTLEIND gains SELL-EX5 on the 09:20 candle, INDUSINDBK gains
BUY-EX12 + BUY-REVERSAL3 (10:10 puts both in `rally`, 10:15 in `invalid` — the
screenshot pins the candle to the 5-minute grid only). The script prints the
`±1` candle neighbourhood for exactly that reason.

Not fixed here, flagged only: INDUSINDBK's tape has 21 recorded candles, a
healthy feed and no label of any kind, so the port's flags did not fire where
the app painted two. The painted set cannot be validated from a session-only
replay — `engine_frame` prepends the multi-day history, and without it even
VMM/SONACOMS reproduce zero labels — so that is a separate condition-parity
question that needs the live history, not a label-map question.

`test_m16_runner.PaintedLabelSeedTests` (8 tests) locks the behaviour: the
painted set and its order, the SELL-side pair, the legacy four-field row, the
preview code, one setup + one audit row per label on one candle, and the TRENT
regression (BUY-EX11 stays on the candle the chart shows it on instead of
appearing one bar later).

## The chart overlay for a session the tape already stored (2026-12-24)

The painted-label fix changes what a *future* session records. It cannot rewrite
a session already on disk, and on 2026-12-24 two symbols still disagree with the
app's own chart:

| symbol | the tape holds | the chart paints |
|---|---|---|
| VMM | `BUY-EX12` 10:20 (the only row for the name) | `SELL-EX15` 11:15 |
| SONACOMS | `BUY-EX` 10:10 | `BUY-EX` 10:15 |

The tape stores one code per bar — the scanner table cell the old runner seeded
from — so a chart that paints a different label, or the same label on a
different candle, cannot be reconciled from `state16.json`. The chart is the
reference, so the readings live in their own file and are applied as an overlay:

* `analysis/m16-chart-seeds-2026-12-24.json` — each reading with its symbol,
  side, code, candle, the tape row it replaces and why. Session-pinned: a file
  whose `session` is not the session being swept is refused.
* `analysis/opt_buy_sweep.load_chart_overrides()` reads it (returns `{}, {}` when
  no file exists, so a session nobody has read the chart for sweeps unchanged)
  and `apply_chart_overrides()` replaces **every** tape seed of that symbol on
  both sides with the chart's. Dropping both sides matters: the tape's VMM long
  is a label the chart never paints, and keeping it would keep a phantom seat
  alive while adding the chart's short.
* Every seed, alert row and audit entry carries `seed_source` (`"tape"` or
  `"chart"`), and `meta.chart_seeds` records the file, the readings, the tape
  rows they replaced and the symbols overridden — so a report can say where a
  seed came from instead of implying the tape always holds it.

What it does to 2026-12-24: SONACOMS keeps its trade (dip 10:55, entry 11:00
@977.20, SL 969.87, TP 984.53, EOD — the levels are unchanged because the candles
after the seed are the same ones), VMM leaves (its chart seed is a SELL after
the entry window, so the sweep refuses it with *no candidate reclaim after the
seed*), and the set goes from 8 alerts to 7: BUY 1, SELL 6.

`test_m16_chart_seeds.py` (17 tests) locks it: the file's shape and session pin,
both readings, both-sides replacement, the moved candle, untouched symbols,
purity, the empty-file no-op, the three refusals, and the committed sweep — no
row keeps a tape seed the chart overrides, VMM has no alert, SONACOMS carries
the chart's candle.

## The shape of a disagreement, and why `EX` is where it lives (2026-12-24)

`analysis/m16-seed-drift.py` takes every chart reading on record for the session
— the two in the seed file and the three screenshot stacks — and classifies each
against the label rows the tape stored for that symbol. The point is that
"disagrees" is not one thing:

| shape | what it means |
|---|---|
| `moved` | the same code on a different candle: nothing about the rule changed, only the stamp |
| `renumbered` | the same family with a different exception index (`SELL-EX1` → `SELL-EX5`) |
| `swapped_side` | the chart's label is on the other side from every tape row (VMM) |
| `other_family` | a family the tape never stored — held open on purpose, because the one-code cell can lose labels |
| `chart_only` | the symbol has no seed row at all, so absence really is evidence (INDUSINDBK) |

The nine readings on 2026-12-24 come out 0 agreed, 6 EX-family. And where only
the candle moved, the drift runs **both ways** (`-2`, `-1`, `+1`) — a fixed
sampling lag can only push one way, so a spread across signs is the signature of
re-evaluation, not of the engine reading a bar late. That is the user's repaint
read of the defect, and it is what the data shows.

`EX` is where it lives because a code is chosen by the *index* of the exception
leg (`BUY-EX`, `BUY-EX6`, `BUY-EX8`, `BUY-EX10`…`BUY-EX13`, `SELL-EX1`…`SELL-EX19`
in `scanner.SCAN_CODE_NAME`). An index counts what the session has already seen,
so any re-evaluation that changes the count renumbers the leg without the rule
having changed at all.

Consequence for the port: the tape stays the honest live record (at 10:10 the
engine could only know the 10:10 bar) and the chart stays the settled picture
(which is why the two readings are applied as an overlay). The durable fix is on
the chart side — draw a label only on a confirmed bar (`barstate.isconfirmed`),
never on the forming bar, and never renumber one already drawn. `preview` cell
codes (`ENTRY BUY` 90 / `ENTRY SELL` 290) are excluded from every class, as the
sweep excludes them from the seeds.

`test_m16_seed_drift.py` (23 tests) pins the vocabulary on synthetic rows, then
on all nine committed readings: SONACOMS `+1` moved, TRENT EX11 `-1` moved with
EX10 renumbered beside it, NESTLEIND EX1→EX5 `-2`, VMM the one `swapped_side`,
INDUSINDBK `chart_only`, and the both-ways spread that rules out a lag.
