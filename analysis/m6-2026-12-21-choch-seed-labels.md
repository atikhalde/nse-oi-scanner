# M6 ⚡CHoCH — why the seed labels were not on the chart (2026-12-21)

Follow-up to `m6-2026-12-21-choch-not-fired.md` (PR #172, the frame-build
TypeError). After that fix the path evaluated and produced CHoCH entries — and
you flagged four of them on the 21/12 charts:

| chart | your note | seed the engine used |
|---|---|---|
| JUBLFOOD | **no seed signal at all** | 10:50 `BUY-EX` (code 101) |
| COFORGE | **no seed signal at all** | 10:15 `SELL-EX5` (code 205) / `SELL-EX1` (201) |
| SUNPHARMA | **no seed signal at all** | 10:00 `BUY-EX` (code 101) |
| ATHERENERG | **wrong seed signal** | 09:55 `BUY-REVERSAL1` (code 103) |

**Root cause: the engine that produces the seed runs on Yahoo bars; the chart's
scanner study runs on Dhan's (TradingCharts) bars, and these exception labels
are knife-edge — a tiny aggregation difference flips them to zero.** The
`master_scanner.py` port is a line-by-line copy of the chart's v6.3 study, but
its own docstring says a 100% match needs identical input bars. M16 fixed the
same divergence on 2026-12-17 with `_scanner_closed` (broker bars when a Dhan
token is configured). **M6's seed path never got that feed.**

## 1. The seeds are genuinely knife-edge

Perturbing the 21/12 bars by only ±5 bps (keeping OHLC valid) and re-running
the engine on the causal prefix:

| symbol | seed bar | label | survives ±5 bps |
|---|---|---|---|
| JUBLFOOD | 10:50 | BUY-EX | 10/10 |
| ATHERENERG | 09:55 | BUY-REVERSAL1 | 10/10 |
| SUNPHARMA | 10:00 | BUY-EX | **4/10** |
| COFORGE | 10:15 | SELL-EX1/SELL-EX5 | **3/10** |

On the unaffected bars the exception guards sit exactly on their thresholds
(e.g. SUNPHARMA 10:00 has `baseActive == 21` and every guard true —
`isNewDayHigh`, `s_brokePreDayHigh`, `only8_11_17_Failed` — so a 0.05 % move in
one bar drops one of the 21 conditions and the label vanishes). That is why the
same engine can print a label on Yahoo's aggregation and show **nothing** on the
chart's bars, or print a *different* label.

## 2. The chart shows the study's ORB marks, not the exception labels

Cross-check of the four screenshots against the engine's own flags on the
recorded 21/12 bars:

- **ORB breaks match exactly** — JUBLFOOD 10:50, ATHERENERG 09:30 & 09:55,
  SUNPHARMA 10:00 & 15:20, COFORGE 09:40 all appear on the chart as
  `ORB break` labels.
- **`entry_buy_today` / `entry_sell_today` blue/dark candles match** —
  JUBLFOOD 09:20, ATHERENERG 09:55 & 10:05 & 13:10, SUNPHARMA 10:00,
  COFORGE 11:00.
- **Exception labels do not** — none of the four seeds has a `BUY-EX` /
  `SELL-EX` / `BUY-REVERSAL` label on the chart. The single exception-shaped
  label visible (ATHERENERG, purple `SELL-EX…` near 09:35) is **not** the seed
  the CHoCH path used (09:55 `BUY-REVERSAL1`) — that is the "wrong seed signal".
- ATHERENERG 09:55 *is* the chart's blue `ORB break` candle — the chart paints
  the ORB breakout there, but no `BUY-REVERSAL1`.

So the bar stream the chart draws is close enough that the robust signals
(ORB, entry-candle colour) agree, while the exception guards — the ones that
seed CHoCH — do not.

## 3. A second defect: `prev_close` moved mid-session

`state16.json` on 21/12 carried two contradictory `prev_close` values for the
same symbol:

| symbol | `gap_sensitivity.prev_close` (09:15) | `history_provenance.prev_close` (EOD) | 18/12 recorded close |
|---|---|---|---|
| JUBLFOOD | 434.3 | 429.4 | 436.0 |
| COFORGE | 2277.7 | 2330.0 | 2292.6 |
| ATHERENERG | 2168.0 | 2200.1 | 2176.2 |
| SUNPHARMA | 2165.7 | 2170.8 | 2163.9 |

They disagreed for **348/350 symbols** on 21/12 and **341/350** on 18/12.
Cause: `m6_runner.symbol_history()` keyed its cache on `(today, CSV mtime)`, and
workflow 2's bootstrap rewrites `data/history/*.csv` at 15:10 IST (the cache
restore fills the same path). A running session therefore read one prior-day
tail at 09:15 and a different one at the end of the day — and `cond19`
(first-5m size vs previous close) and every warm-up indicator are computed off
that value. `history_provenance` reported the tail the *report* saw, not the one
09:15's `gap_sensitivity` measured against.

## 4. Fixes applied

`m6_runner.py`

1. **`_broker_today()` / `_fetch_symbol()`** — the seed engine's today-bars now
   come from **Dhan** (the chart's broker) when `DHAN_TOKEN` and the symbol's
   id are present, falling back to Yahoo on any miss or empty frame. Mirrors
   `m16_runner._scanner_closed`. `M6_BROKER_BARS=0` pins the old Yahoo-only
   path. A 401/403 trips a process-wide breaker so one bad token costs one
   call, not 200/cycle.
2. **`symbol_history()` cache key → `(today, exists)`** — one prior-day tail per
   session; a mid-session CSV rewrite can no longer move `prev_close` or the
   1500 warm-up bars. A not-yet-present file is still re-probed (cached as
   absent) so a late bootstrap seed is picked up on the next call.
3. **`preload()`** — names the symbols with no Dhan id (6 today: ANANDRATHI,
   ATHERENERG, ENRIN, MAHABANK, SAGILITY, UJJIVANSFB). They silently stay on
   Yahoo bars and can keep the seed/label divergence; the log now says which.

`m16_runner.py`

4. **`prev_close_contradictions()`** — report-only check comparing
   `gap_sensitivity[sym].prev_close` with `history_provenance[sym].prev_close`;
   `finish()` records any mismatch as a diagnostic ("prev_close changed
   mid-session"), so a future session cannot ship a report whose two
   previous-close numbers contradict each other.

`test_m6_runner.py` / `test_m16_runner.py` — new tests for the broker-first
fetch (preferred, fallback, no-id, auth breaker, `M6_BROKER_BARS=0`), the
session-pinned history cache (rewrite ignored, new day reloads, absent re-probe),
and the contradiction helper.

## 5. Open, for your call

- **Dhan ids for the 6 blank symbols** — ANANDRATHI, ATHERENERG, ENRIN,
  MAHABANK, SAGILITY, UJJIVANSFB have no id in `dhan_security_ids.csv` /
  `fno_universe.csv`, so they cannot use the broker bars. ATHERENERG is one of
  today's four flagged symbols. Filling those ids is a data fix in the Dhan
  instrument master (the bootstrap's `DHAN IDS unresolved=` line names them).
- The broker tape has no 21/12 Dhan bars on hand to replay the four seeds on the
  exact chart bars (no token in this sandbox). Once the next live session runs
  with `DHAN_TOKEN`, the seed labels should be re-checked against your chart;
  the durable proof is the report's `scan_labels` matching the chart.
