# M17 2.5% hybrid SL — paired research and live activation

## Status

**The approved 2.5% hybrid SL is now active for live Core and Early through
`m17.live_f19_config()`.** The original `pdf_f19_config()` remains uncapped so
the completed paired backtest experiment and CSV comparison runner are
preserved. Live activation is a code/configuration change, not a claim of
validated performance or live readiness: the real paired dataset, real market
session, and dedicated-Telegram end-to-end evidence remain unavailable.

The approved rule for both Core and Early is:

```text
structural_stop = signal_candle_low * (1 - sl_buffer_pct)
final_stop      = max(structural_stop, actual_entry * (1 - 0.025))
risk            = actual_entry - final_stop
```

Thus a structural stop tighter than 2.5% is never loosened. The cap raises the
stop only when the otherwise-valid trade's actual entry-to-structural-stop risk
exceeds 2.5%.

Example: Early entry ₹100 with structural SL ₹96 becomes SL ₹97.50, risk ₹2.50,
and TP1 ₹105 at the existing 2R setting. If structural SL were ₹98, it would
remain ₹98 rather than being moved down to ₹97.50.

## Guards and execution parity

The experiment does not relax signal qualification or rescue an otherwise
rejected trade:

1. Core and Early signal masks are unchanged, including their existing risk
   prefilters (Core 3.2%, Early 4.5%).
2. Entry timing and actual fill rules are unchanged. Core still requires the
   next completed bar to break the signal high and rejects an open above 102%
   of that high; Early still enters at the completed signal close.
3. The existing actual-fill risk rejection is evaluated against the
   **structural** stop before the hybrid cap. A gap-up trade rejected by the
   current strategy cannot become eligible merely because the cap would reduce
   its final risk.
4. Only then is the optional 2.5% cap applied. TP1, breakeven, trail-arm, and
   momentum-target prices are all recalculated from the final risk.
5. Same-entry-bar exits remain ignored (`entry_idx + 1` remains the first exit
   evaluation), as do stop-first handling, costs, EOD rules, deterministic
   entry-time/RVOL ordering, one-entry-per-symbol/day dedup, and the daily cap.

This is a price-risk rule, not position sizing and not a guaranteed maximum
realized loss. Gaps, slippage, costs, and unavailable liquidity can produce a
worse fill. M17 remains alert/backtest research software and places no orders.

## Monetary-risk and strategy trade-offs

For an otherwise-valid ₹100 Early entry with a ₹96 structural stop, the old
planned entry-to-stop risk is ₹4.00 per share and the capped stop is ₹97.50,
or ₹2.50 per share; at the existing 2R setting TP1 moves from ₹108 to ₹105.
For a Core actual fill of ₹102 with a ₹99 structural stop, planned risk falls
from ₹3.00 to ₹2.55 per share and TP1 becomes ₹107.10. These are arithmetic
examples, not realized-performance results. Raising a wide stop can reduce
planned rupee risk and R-based target distances, but it can also increase
stop-out frequency, change trail/timeout outcomes, and alter expectancy. An
already-tighter stop is left unchanged. Position size is not inferred from the
cap, and no monetary loss limit is guaranteed across gaps or illiquid fills.
A valid paired completed-candle dataset must quantify these trade-offs before
any performance claim; wording and synthetic fixtures cannot do that.

## Implementation

- `m17/hybrid_sl.py`: validated pure stop-cap helper shared by research and
  live adapters.
- `m17/config.py` / `m17/__init__.py`: the optional config field defaults to
  `None`; `live_f19_config()` explicitly sets `0.025`, and Early's overlay
  inherits it. The runner uses this live preset.
- `m17/scanner.py` / `m17/execution.py`: Early completed-close and Core
  actual-fill paths apply the same structural-rejection-then-cap order and
  recalculate R-based levels. Core's authoritative path still requires a
  completed confirming bar.
- `m17/backtest.py`: the config field controls the shared calculation; the
  legacy keyword-only `hybrid_sl_risk_pct` remains as an explicit research
  override. `None` preserves the previous trade schema, values, and metrics
  keys. An enabled run adds structural-stop and R-level audit columns plus
  `hybrid_sl_risk_pct` and `sl_cap_applied_trades` metrics.
- `m17_hybrid_sl_backtest.py`: paired baseline/hybrid CSV comparison runner;
  it explicitly disables the cap for the baseline leg and enables it for the
  hybrid leg even if given a live config.
- `test_m17_hybrid_sl.py` and `test_m17_runner.py`: synthetic correctness,
  live activation, provisional-alert, cap-independence, and fake-delivery
  regressions.

Only `candle_low` structural stops are accepted for this approved variant;
other stop modes fail instead of being silently reinterpreted.

## Running a real paired comparison

Use a CSV containing **completed** candles only, with naive-IST candle-start
timestamps and these columns:

```text
timestamp,symbol,timeframe,open,high,low,close,volume
```

Then run:

```bash
python m17_hybrid_sl_backtest.py /path/to/completed_ohlcv.csv \
  --output-dir /tmp/m17-hybrid-sl-result \
  --risk-cap-percent 2.5
```

The runner writes:

- `baseline_trades.csv`
- `hybrid_sl_trades.csv`
- `comparison.json` with baseline/hybrid metrics, deltas, maximum observed
  risk, cap-application count, input row/symbol counts, and input SHA-256.

Missing columns, empty input, invalid or non-finite OHLCV, blank symbols or
timeframes, duplicate symbol/timeframe/timestamp keys, invalid price ordering,
negative volume, and timezone-aware timestamps fail loudly rather than being
silently dropped. The caller must ensure the input contains completed candles;
the CSV format alone cannot prove point-in-time formation status.

## Validation status and limitation

The focused synthetic tests cover both research and live tracks, wide and
tighter structural stops, the exact cap boundary, all recalculated R levels,
default-versus-explicit-`None` parity, direct live-versus-backtest numeric
comparison for both tracks, empty-run audit behavior, invalid settings,
preservation of actual-fill risk rejection, paired-runner wiring,
fail-closed CSV input, live preset inheritance, Core actual fills, Early live
scanning, and the legacy override. Runner tests additionally cover faster
defaults, opt-in/provisional dedup, cap independence, later-forming-break
monitoring, monitor shutdown, authoritative follow-up, and exact fake-transport
attempt timestamps. These are correctness checks,
**not historical performance evidence**. A separate CLI smoke test verified
artifact creation on a six-row zero-signal fixture; it is not an evaluation.

The final monitor-inclusive isolated suite passed **30/30 files**, comprising
22 unittest modules and 8 standalone scripts, with **836 raw unittest cases**
and **96/96 M17 tests**. There were zero failing files and no M17 skips; the
five known local `data/history` skips were three M16 and two M15 cases. Each
unittest module ran with `python -m unittest -v`, and the eight scripts ran
directly. The 836 figure is this run's raw per-module count, not a baseline
delta. Compileall, JSON/workflow YAML validation, 20 pinned hashes, CLI help,
paired CLI smoke, and `git diff --check` also passed. Exact logs, hashes, and
the earlier 826-case/86-M17 backtest-only result are retained separately in
`m17/provenance.json`.

The original full F19 OHLCV dataset and its provenance remain unavailable in
this checkout, so no real baseline-versus-hybrid performance comparison has
been claimed. Live activation was explicitly selected despite that limitation;
it must not be described as performance-validated or live-certified until real
paired results, a real market-session bounded cycle, and dedicated-Telegram
end-to-end evidence exist.
