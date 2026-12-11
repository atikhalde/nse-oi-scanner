# Why SWIGGY produced no M16 alert — 2026-12-11

> **Correction notice.** An earlier version of this document claimed the engine
> never formed a setup, citing a replay that produced zero labels. **That
> replay was wrong** — it fed a synthetic flat prior that mis-set the previous
> day's close. Given SWIGGY's real 12-10 bars the engine fires the setup, and
> the TradingView chart is correct. The retraction and the corrected analysis
> are below.

## 1. The chart is right and the engine agrees

The Pine chart shows **BUY-EX, BUY-EX17, BUY-REVERSAL2, BUY-REVERSAL3 and
BUY-EX11** painted on the 09:50–09:55 candles.

Running the production code path (`m16_runner.analyze()`, not a hand-rolled
replay) on SWIGGY's recorded 12-11 bars with its real 12-10 bars as prior
history:

```
rows returned: 39
labels: [('09:30', 90, 'ENTRY BUY'), ('09:50', 101, 'BUY-EX')]
```

`master_scanner.run_symbol` sets, on the **09:50** bar:

```
buy_exceptionEntry     → BUY-EX       ✓ chart
buy_newExceptionEntry  → BUY-EX17     ✓ chart
buy_exception5         → BUY-EX5
buy_exception7         → BUY-EX7
buy_exception11        → BUY-EX11     ✓ chart
allActive_new
```

So the chart and the port **agree on the setup**. I was wrong to say the engine
had nothing to trade.

Two real, separate findings fall out of this:

* **The port has no `BUY-REVERSAL2` / `BUY-REVERSAL3` at all.** `SCAN_CODE_NAME`
  in `master_scanner.py` (lines 587–597) contains every `BUY-EX*` and `SELL-EX*`
  code but zero REVERSAL codes. Those two Pine labels are simply not ported —
  expected if they are chart-side annotations rather than entry conditions, but
  it means "label parity with the chart" is not currently true.
* **The port emits one `scan_code` per bar** (priority order), while Pine paints
  every simultaneous label. That is why the chart shows five and the audit rows
  can only ever show one.

## 2. So why did production record nothing?

Production's `signal_audit` contains **zero** SWIGGY rows for 12-11, and
`audit_bars['SWIGGY']` holds only 39 candles (09:15→12:25) marked
`discovery-only`. Since the engine demonstrably does fire on these candles, the
difference has to be in what the engine was *given*, not in the engine.

I could not pin the exact input difference from the report alone. Here is what
I ruled out and what remains.

### Ruled out

| Candidate | Evidence |
|---|---|
| Candles missing / feed outage | 39 bars 09:15→12:25, `absent expected bars: none`; `history_health['SWIGGY'] = True`; feed `ok`, `latest` = 12:11:25, transport errors `[]` |
| Symbol not in the universe | in `fno_universe.csv` (id 27066), sector NEWAGE |
| Dormant / excluded | `inactive_symbols = ['HEG', 'ICICIPRULI']` only |
| Sector gate | NEWAGE was rank 1 of 30 on the bull board (76–99) through the window |
| Movers gate | a gate cannot act on a setup that does not exist; no event was created |
| Label window cutoff | irrelevant — the setup needs 09:50, well inside 11:00 |

### The remaining candidate, and why it is plausible

Every exception entry requires **`baseActive == 21`** (all 21 base conditions).
One of those 21, `cond19`, is:

```python
cond19 = 1 if _b(first5mSizePct_new < 4) else 0
# first5mSizePct_new = (max(first5mHigh, pdc) - min(first5mLow, pdc)) / pdc * 100
```

`pdc` is the **previous day's close** from the history file. For SWIGGY:

| prior history | `pdc` | first-5m size | `cond19` | labels |
|---|---|---|---|---|
| real 12-10 bars | 193.58 | 2.71% | PASS | `09:30` 90, `09:50` 101 |
| stale (12-09, skipping 12-10) | 183.00 | 7.79% | **FAIL** | **none** |
| two days 12-09+12-10 | 193.58 | 2.71% | PASS | `09:30` 90, `09:50` 101 |

A **single stale prior-day history file eliminates the entire setup**, because
the 09:15 bar's 192.00–197.25 range measured against a 183.00 close is 7.79%,
and `cond19` fails on every bar of the day. That is a knife-edge: `cond19` is a
gap-size guard, and it silently doubles as a history-freshness guard.

**The health flag cannot see this.** `m16_runner.py:2822`:

```python
st["history_health"] = {sym: bool(rec.get("ok")) for sym, rec in cache.items() ...}
```

`rec["ok"]` is set at `m6_runner.py:411` purely by "a CSV was read and parsed".
A file whose last row is a week old is still `ok=True`. `dormant_members` filters
at `stale_days=7`, so a history that skips only the most recent session is
neither dormant nor unhealthy — it is invisible.

### What I did not prove

I cannot show from the report that SWIGGY's history was actually stale. **The
report does not record each symbol's `last_day` or `prev_close`**, so the one
number that decides `cond19` is missing from the evidence. That is a real gap in
the audit, and it is why this question is hard to answer after the fact.

To settle it on the next session, the audit should record per symbol:

```python
dict(symbol=sym, last_day=cache[sym]["last_day"],
     prev_close=cache[sym]["prev_close"],
     eng_hist_bars=len(cache[sym]["eng_hist"]),
     today_first_bar=bars["dt"].iloc[0])
```

With `last_day < today - 1 trading day` flagged, a stale history becomes loud
instead of silent.

## 3. What this means for the earlier "no pullback" narrative

The "price never returned to EMA9" statistics are factually correct — close was
above EMA9 on all 39 bars, minimum gap +1.22% in the window — but they were
never the reason for a missed alert, because the engine *did* label the bar.
The pullback question is downstream of a label that never made it into the
state. Discard that part of the earlier answer.

## Reproduce

```bash
python analysis/repro_swiggy_1211.py   # see below
```

```python
import pandas as pd, m16_runner as R

bars = <SWIGGY 12-11 bars, normalize()ed>
cache = dict(ok=True, eng_hist=<12-10 bars indexed by tz-aware dt>,
             yd=<12-10 bars>, prev_close=193.58, last_day='2026-12-10')
R.analyze(('SWIGGY', bars, cache, None, pd.Timestamp('2026-12-11 12:30', tz='Asia/Kolkata')))
# → labels 90 @ 09:30, 101 @ 09:50
```
