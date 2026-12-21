# M6 ⚡CHoCH path — why no CHOCH alert fired on 2026-12-21

**Answer: a real code defect, not market structure.** Every CHoCH evaluation on
21/12 threw a `TypeError` inside `m6_choch.check()`, was swallowed by a bare
`except` in `choch_scan()`, and was recorded as `choch_eval += 1` with
`event: 0`. The path could never have fired an alert on any day since the
`eng_hist` frame shape changed — the day's 94 "evaluations" are 94 crashes.

## 1. What the report said

`reports/M6/activity_M6_2026-12-21.txt:94`

```
CHOCH PATH (independent of the sector gate):
  {'eval': 94, 'event': 0, 'pass': 0, 'entries': 0, 'skips': 0}
```

- `choch_cursor`: 216 symbols, all advanced to `15:20` — bars were fetched and the scan ran every cycle.
- per-cycle `choch_eval` sums to 94 over 22 positive cycles (13, 9, 7, 4, 6, 10, 4, 5, 2, 2, 3, 2, 4, 1, 1, 3, 4, 5, 1, 6, 1, 1).
- `EVENT = 0` and `SKIPS = 0`. A genuine "no internal CHoCH on any seed bar" day produces
  `event 0, pass 0, entries 0, skips 0` — indistinguishable in the report from a crash. That is
  the first reporting gap: **a per-symbol exception in `_choch_symbol` is counted as an
  evaluation and produces no skip record.**

## 2. Root cause — the frame `dt` column becomes `index`

`m6_runner.symbol_history()` (lines 421–423) builds the history tail as:

```python
tail = hist.tail(HIST_BARS).set_index("dt")[["open", "high", "low", "close", "volume"]]
tail.index = pd.to_datetime(tail.index, utc=True).tz_convert(IST)
tail.index.name = None            # <-- line 423
```

`eng_hist` is therefore a DataFrame whose index has **no name**. `_choch_symbol`
then builds the structure frame (lines 1560–1565):

```python
hist = cache.get("eng_hist")
if hist is not None and len(hist):
    parts.append(hist.reset_index())          # <-- produces column "index", NOT "dt"
parts.append(closed)                          # today's bars from _prep(): has column "dt"
frame = pd.concat(parts, ignore_index=True)
frame = frame.drop_duplicates("dt").sort_values("dt").reset_index(drop=True)
```

`hist.reset_index()` on an unnamed index creates a column literally called
`index`, while today's `closed` has a real `dt` column. After `pd.concat` the
frame has **both** `index` (history timestamps) and `dt` (today only; `NaT` for
every history row). `drop_duplicates("dt")` then removes every history row
(they all share the single key `NaT`), leaving **only today's 75 bars** — and a
final `NaT` row survives.

`m6_choch.check()` → `frame_complete()` → `dates = dts.dt.strftime(...)` returns
a float `NaN` for that row → `sorted({d for d in dates.unique() if d < day})`
raises:

```
TypeError: '<' not supported between instances of 'float' and 'str'
```

`choch_scan()` wraps each symbol in a bare `except Exception as e:` and prints
`M6 choch {sym}: TypeError: ...` (line 1544). Three things then conspire to hide it:

1. `stats["choch_eval"] += 1` and `day["eval"] += 1` are incremented **before**
   `m6_choch.check()` (lines 1598–1599), so the crash is counted as a clean "no event".
2. `day["skips"]` is only incremented inside `_skip()`, which is never reached
   because the exception happens before any `stage` is returned → `skips: 0`.
3. Nothing is written to `st["skipped"]`, so `activity_M6_2026-12-21.txt` has no
   trace of the failure — only the CI stdout (not in the report) printed the TypeError.

The cursor advances **before** evaluation by design (`choch_scan` lines 1487–1501,
crash-safe duplicate guard), so the 15:20 cursor state is normal and does not
indicate the path worked.

## 3. Verified reproduction

Driving the real `m6_runner.symbol_history()` (CSV on disk → real function) and
then the real `m6_runner.choch_scan()` with the saved 21/12 bars:

```
symbol_history ok: True | eng_hist.index.name = None
eng_hist.reset_index() columns: ['index', 'open', 'high', 'low', 'close', 'volume']
live frame columns: ['index', 'open', 'high', 'low', 'close', 'volume', 'dt', 't']
rows before drop_duplicates: 396 | after drop_duplicates("dt"): 76   # 1 NaT last row + 75 today
unique dates in live frame: ['2026-12-21']
dt NaT rows: 1
C.check raises: TypeError: '<' not supported between instances of 'float' and 'str'
```

And the real `choch_scan` on the same cache shape:

```
  M6 choch APLAPOLLO: TypeError: '<' not supported between instances of 'float' and 'str'
stats: {'choch_eval': 1, 'choch_event': 0, 'choch_pass': 0, 'choch_entries': 0, 'choch_skips': 0}
choch_day: {'eval': 1, 'event': 0, 'pass': 0, 'entries': 0, 'skips': 0}
```

The same shape reproduces on every one of the 83 21/12 FNO seeds: **83/83 crash**
with the live frame, **0 exceptions** when the frame is built with a named index.

## 4. Why the tests didn't catch it

`tests/fixtures/choch_SUNPHARMA_20261214-18_5m.csv` keeps its index named `dt`:

```
test fixture _hist index.name = 'dt'
reset_index columns with fixture: ['dt', 'open', 'high', 'low', 'close', 'volume']
```

The test builds `eng_hist` with `set_index("dt")` and never sets
`index.name = None`, unlike the live `symbol_history()`. So `reset_index()`
produces `dt` in the test and `index` in production. `test_m6_choch.py` (all
tests pass, verified) never exercises the production frame shape. `test_m6_runner.py`
has parity tests that disable the CHoCH path (`M.CHOCH_PATH = 0`) — line 776 of
test_m6_runner.py: "Parity = the SCORE path alone" — so no test covers the live
`eng_hist` shape end to end.

## 5. What the path would have done on 21/12 with the frame fixed

Rebuilding the frame correctly (`hist.rename_axis("dt").reset_index()`) from the
8-session M16 audit bars (350 symbols), M16 21/12 FNO seeds in the 09:40–11:35
window (83 seeds / 79 symbols), with the real `m6_choch.check`:

| stage | count |
|---|---|
| evals (incl. 1-bar grace re-look on 44 seeds) | 128 |
| no_event | 89 |
| gap (incomplete prior session in the *audit* frames) | 31 |
| filters (ANGELONE 10:50 — close not beyond ORH15) | 1 |
| **ok (pass)** | **7** |

The 7 passing CHoCH events (all SELL/BUY at the seed bar, no grace needed):

| seed | symbol | side | signal | CHoCH level |
|---|---|---|---|---|
| 09:40 | APLAPOLLO | SELL | SELL-EX8 | 1639.50 |
| 09:40 | GAIL | SELL | SELL-EX8 | 187.02 |
| 09:45 | NAM-INDIA | BUY | BUY-REVERSAL3 | 1011.50 |
| 09:55 | ATHERENERG | BUY | BUY-REVERSAL1 | 2187.40 |
| 10:00 | SUNPHARMA | BUY | BUY-EX | 2177.10 |
| 10:15 | COFORGE | SELL | SELL-EX1 | 2276.60 |
| 10:50 | JUBLFOOD | BUY | BUY-EX | 435.00 |

Notes on this counterfactual:
- These are computed on the **M16 audit bars**, which contain many truncated
  prior sessions (the `gap` rows). The live M6 `eng_hist` comes from
  `data/history/*.csv` (complete sessions), where those 31 gap seeds would likely
  evaluate instead of being skipped. Ignoring the gap guard entirely the same seed
  set yields **10** CHoCH events: the 7 above plus ABCAPITAL 10:10 SELL 405.00,
  BHARTIARTL 10:50 BUY 2008.30, INDHOTEL 10:55 BUY 902.15.
- Seeds are also slightly different: M6's own engine seeds (`_signal_rows` on
  `engine_res`) vs M16's `signal_audit` — 94 M6 evals vs 83 M16-derived seeds.
  The list above is a "would-have-fired" estimate, not a replay of the M6 engine.
- The 1-bar seed grace (`pending`) works as designed and adds no extra alerts here.

With the fix applied to the real `choch_scan` for one symbol (APLAPOLLO 09:40 SELL):

```
>>> M6 CHOCH ENTRY APLAPOLLO SELL @ 1639.0999755859375 [SELL-EX8 @ 09:40] (+1.0s)
stats: {'choch_eval': 1, 'choch_event': 1, 'choch_pass': 1, 'choch_entries': 1, 'choch_skips': 0}
trade: {'APLAPOLLO': ('SELL', 1639.1, 'SELL-EX8', 'choch')}
alert sent: True
```

## 6. Proposed fix (one line, not applied)

In `m6_runner._choch_symbol` (line 1562), give the reset history index the `dt` name:

```python
if hist is not None and len(hist):
    parts.append(hist.rename_axis("dt").reset_index())   # was: hist.reset_index()
```

That single change is sufficient:
- `hist.rename_axis("dt").reset_index()` yields a `dt` column whether or not
  `symbol_history` named the index (`index.name = None` is unchanged).
- `engine_frame()` (the other `eng_hist` consumer) is unaffected — verified
  `engine_frame` output is identical for an index named `None` vs `"dt"`
  (index is set from `sort_index` regardless).
- Add a defensive guard in `_choch_symbol`/`choch_scan`: move the `choch_eval`
  counter after a successful `check`, and record exceptions as a skip (or a
  distinct `choch_errors` counter) so a crash can never again masquerade as
  "event 0".

Optional test hardening:
- In `test_m6_choch._hist`, set `h.index.name = None` to match `symbol_history`,
  or add a test that calls the real `M.symbol_history()` on a temp CSV and then
  `M.choch_scan`.
- Add a regression test asserting `choch_day` has no `error` count when a frame is
  built from an unnamed index.

## 7. Scope of the impact

- **21/12 looks like the first live session of the CHoCH path, and it fired zero
  alerts because every evaluation crashed.** No earlier M6 activity report
  (12-10 … 12-18) contains `choch_day`, `CHOCH PATH` or a `path: choch` trade —
  the report line was added to `m6_runner` after 12-18; the one-bar seed grace
  comment cites a user rule dated 2026-12-19. So the path went live on 12-21
  and its first (only) session was this crash.
- Today's 94 `eval` = 94 crashed checks (83 of them reproduced on the M16
  signal-audit seed set; the live M6 engine seeds differ slightly in count as
  noted in §5). The counters `event 0 / pass 0 / entries 0 / skips 0` are
  crash artifacts, not evidence of "no structure".
- The score path (BREA) is unaffected; today's 9 M6 trades all went through BREA.
- The 12-18 offline study `analysis/m6_choch_1218.py` was built from M16 audit
  bars directly (`pd.to_datetime(t["dt"])`), not through `symbol_history`, which
  is why its numbers were valid but the live path was not.
- Diagnosis only — no code changed in this task. The one-line fix in §6 is
  proposed.

## 8. Fix applied (2026-12-21, branch `arena/7c831feb-nse-oi-scanner`)

`m6_runner.py`

1. `_choch_symbol` frame build: `hist.rename_axis("dt").reset_index()` (plus a
   `pd.to_datetime(...).dt.tz_convert(IST)` normalisation and `dropna(subset=["dt"])`
   before `drop_duplicates("dt")`) so the history rows keep their `dt` column
   whatever the `eng_hist` index is named.
2. `choch_scan` / `_choch_symbol` error accounting: `choch_errors` stat and
   `choch_day["errors"]` are incremented when a per-symbol evaluation raises,
   and `choch_eval` is now incremented only after `m6_choch.check()` returns —
   a crash can no longer present as a clean `event: 0` day.

`test_m6_choch.py`

- `_hist()` now mirrors `symbol_history()` (`index.name = None`) so the fixture
  reproduces the production frame shape.
- New `test_hook_error_is_counted` (crash → `choch_errors == 1`, `eval == 0`).
- New `test_real_symbol_history_shape` (real `symbol_history()` on a temp CSV →
  real `choch_scan()` fires the CHoCH entry).
- Verified both new tests fail against the pre-fix `m6_runner.py` (the fixture
  shape change makes `test_hook_entry_fires` fail with the exact TypeError) and
  pass with the fix.

Replay of the fixed `choch_scan` over the 21/12 session (M16-derived engine
seeds, 8 close cycles): `{'eval': 82, 'event': 9, 'pass': 8, 'entries': 8,
'skips': 1, 'errors': 0}` — entries APLAPOLLO 09:40 SELL, GAIL 09:40 SELL, BHEL
09:45 SELL, ATHERENERG 09:55 BUY, SUNPHARMA 10:00 BUY, COFORGE 10:15 SELL,
BHARTIARTL 10:50 BUY, JUBLFOOD 10:50 BUY. (Replay estimate, not live fills.)
