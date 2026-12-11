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
