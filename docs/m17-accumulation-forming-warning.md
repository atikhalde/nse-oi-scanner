# M17 provisional forming-candle accumulation warning

## Status and purpose

This is a **separate, non-authoritative early-warning path** for the first large
running/forming 5m candle after a quiet, tight completed base. It is intended to
reduce the wait for the existing completed-bar Early/Core alerts; it does not
replace them and is not a paper-entry claim.

**Validation is offline and synthetic only.** The supplied OSWALPUMPS charts are
problem context, not point-in-time forming-tick data. No real OSWALPUMPS replay,
real forming-row availability test, real-market latency measurement, dedicated
Telegram end-to-end send, or performance validation has been performed. The
numerical defaults below are implementation proposals, not fitted or independently
validated parameters. M17 still sends no orders.

## Causal sequence

1. At boundary `B`, the authoritative scanner still requires and truncates to the
   exact completed `B-5m` candle. Later rows cannot leak into that scan.
2. `m17/accumulation.py` can anchor a watch to that completed candle only when the
   exact intraday daily context and configured entry window are available. The
   anchor must be quiet: RVOL below the applicable Early/Core thresholds (and below
   Early's previous-bar 5x ignition threshold), volume acceleration below 1.5x,
   and ATR multiple below Early's 4x expansion threshold.
3. The completed 12-bar base must have range at most **3%**, the applicable coil
   spread must pass Early's **0.7%** limit, and the close must be within **2%** below
   the buffered breakout/session trigger area. These 3%, 2%, and quiet-base rules
   select watches; they do not alter completed-bar qualification.
4. At most **32 watches per boundary** are polled. Ranking is deterministic by
   breakout distance, base range, coil spread, symbol, and forming timestamp.
   This is a best-effort provisional subset, not full-universe warning coverage.
5. After the boundary cycle, the existing provisional monitor polls only the exact
   forming row for `B`, normally once per second with the shared feed pacing. A
   warning needs at least **60 seconds of elapsed candle time** and must be observed
   before `B+5m`. Missing, stale, future, duplicate, malformed, non-finite, or wrong
   symbol/timeframe rows fail closed. Forming rows never enter the completed-bar
   buffer.
6. Detection dispatches immediately to the provisional outbox; it does not wait for
   the authoritative candidate batch. Claim/dedup removes that symbol from further
   accumulation polling for the day. The monitor is stopped before the next boundary
   and joined before Telegram shutdown.

Normal boundary fetches begin around +0.3s, before the 60-second evidence gate, so
the inter-boundary monitor is the first eligible polling path. Starting it still
depends on completion of the preceding bounded boundary cycle; no latency guarantee
is made. Provisional requests consume shared feed and CPU headroom.

## Projection and rule scope

For an observation `t` seconds into a 300-second candle:

```text
projected full-bar volume = observed cumulative volume / (t / 300)
```

Projected RVOL, turnover, volume acceleration, local RVOL, and daily-volume ratios
are estimates, not final values. Price, VWAP/EMA, ATR, candle-quality, breakout, and
stop/target inputs use only the completed history plus the currently observed forming
row. A prior-only volume baseline is required; `sma_inclusive` is rejected because it
would mix observed and projected volume.

The warning applies Early's current-bar gates but intentionally does **not** require
the previous completed bar to have RVOL >= 5. Instead, it requires the quiet completed
base above plus current projected expansion. Same-session previous-bar history,
close above the previous high and buffered breakout/session lines, projected volume
acceleration >= 1.5x, and the configured previous-bar VWAP/EMA9/EMA15 gates remain
explicit. Other applicable price, volume, liquidity, trend, history, time, and risk
filters still run. Thus this is not merely the authoritative Early scanner run on a
forming row.

The indicative stop first applies the existing structural actual-price risk rejection,
then the live **2.5% hybrid cap**. The final indicative risk drives TP1, breakeven,
trail-arm, and momentum levels. These values can change as the forming row changes;
they are not fills or orders.

## Authority, dedup, and follow-up

- Warning key: `ACCUMULATION|SYMBOL|5m|YYYY-MM-DD`, in the separate `provisional`
  state collection.
- At most one accumulation warning per symbol/timeframe/day, including across a
  restart with persisted state.
- It never calls the authoritative entry claim, consumes the three-entry daily cap
  or one-entry-per-symbol gate, changes candidate ordering, or suppresses a later
  completed-bar alert.
- A later authoritative Early alert remains independent and is labeled as an
  accumulation follow-up when the daily warning record exists. Core provisional
  follow-up linkage remains separate.
- State and delivery failures remain fatal and visible. Final health checks include
  accumulation records; dry runs record that no transport was attempted.

Telegram wording says **FORMING 5m, NOT CONFIRMED**, labels projected volume/RVOL and
turnover as estimates, shows observed versus projected values, and states that no
entry-cap slot was consumed.

## Controls

Accumulation warnings are **on by default for `--session`** in this implementation;
the older Core provisional notice remains off by default.

```bash
python -u m17_runner.py --session --dry-run
python -u m17_runner.py --session --dry-run --no-accumulation-alerts
python -u m17_runner.py --session --dry-run --accumulation-alerts
```

Environment controls:

- `M17_ACCUMULATION_ALERTS` (strict Boolean, default `true`)
- `M17_ACCUMULATION_MIN_ELAPSED_SECONDS` (default `60`, must be in `(0, 300)`)
- `M17_ACCUMULATION_MAX_WATCH` (default `32`, positive integer)
- `M17_PROVISIONAL_POLL_SECONDS` (shared Core/accumulation monitor, default `1.0`)

The live workflow exposes an `accumulation_alerts` Boolean input, default `true`.
Scheduled runs use the runner default when no manual input exists. `--once` is
intentionally completed-bar-only: it does not build watches or start a forming
monitor, and audits that choice. Use `--session` for this warning path.

## Evidence boundary

Synthetic/fake-feed regressions cover a quiet-to-forming-break sequence, minimum
elapsed time, changing forming snapshots, future-row exclusion, malformed and
cross-symbol rows, exact previous-bar gates, deterministic watch bounding, immediate
provisional dispatch and dedup, fatal state handling, no authoritative cap consumption,
and a later scanner-generated Early follow-up. Fake-transport coverage also checks
send-attempt persistence and restart dedup. These tests do not establish real feed
availability, alert latency, fill quality, profitability, or real Telegram delivery.
