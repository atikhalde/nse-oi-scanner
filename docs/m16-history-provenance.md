# History provenance — making a stale prior day visible

Follow-up to `m16-2026-12-11-swiggy-would-it-alert.md`. That analysis proved
SWIGGY *would* have alerted on correct inputs, and identified exactly one input
that can suppress the label entirely: the previous day's close. It also had to
admit the miss could not be proven after the fact, because the report recorded
no `prev_close`.

This closes that gap. **Report-only. `m16_runner.py` +131 lines, 0 deletions.**

## The blind spot

| instrument | what it actually asks | can it see a history that skips one session? |
|---|---|---|
| `history_health[sym]` | `bool(rec["ok"])` — did a CSV parse? | **no** — a week-old file is `True` |
| `dormant_members(stale_days=7)` | is it >7 days behind peers? | **no** — 1 day behind is inside the window |
| `readiness_check().ready` | includes `not stale_prior_day` | sees it, but runs `continue-on-error` and only prints |

So a history file ending on the wrong day was invisible in the live path and
advisory-only in readiness. On 2026-12-11 SWIGGY had the strongest headline move
of the universe (+12.9%) and produced no label at all, with every health flag
green.

## Why one stale day is enough to erase a setup

`cond19` is one of the 21 base BUY conditions, and every exception entry needs
**all 21**:

```python
cond19 = 1 if _b(first5mSizePct_new < 4) else 0
first5mSizePct_new = (max(first5mHigh, pdc) - min(first5mLow, pdc)) / pdc * 100
```

`pdc` is the previous day's close. SWIGGY's real 09:15 bar was 192.00–197.25:

| `pdc` | source | first-5m size | `cond19` | labels that day |
|---|---|---|---|---|
| 193.58 | correct (12-10) | 2.71% | pass | `09:30`, `09:50` |
| 183.00 | stale (12-09) | **7.79%** | **fail** | **none** |

One wrong number, whole session silent, no other symptom.

## What was added

### 1. Provenance on record — `st["history_provenance"]`

Per symbol, written once at session start:

```json
"history_provenance": {
  "SWIGGY": {"last_day": "2026-12-10", "prev_close": 193.58, "eng_bars": 75}
}
```

`last_day` and `prev_close` are exactly the two inputs the earlier
investigation could not recover. A future "why did X not fire" is now a grep.

### 2. Stale is loud, and separate from missing — `history_provenance_warnings()`

Warns when a history that *did* parse ends before `expected_prior_session()`.
Missing history stays on its own existing diagnostic — the two are different
problems and must not be merged (an extra-universe name with no file yet is
dormant by design, not stale).

Live path prints:

```
M16 history stale prior day for 1 symbol(s): SWIGGY
```

…and appends a diagnostic with the expected prior session. **It does not block
the session**: a stale history still lets the engine run, it just can't fire.

### 3. Readiness summary — `history_freshness` block

`--readiness-check` now reports, additively alongside the existing
`universe.stale_prior_day`:

```json
"history_freshness": {
  "expected_prior_session": "2026-12-10",
  "checked": 351,
  "stale_count": 1,
  "stale_symbols": ["SWIGGY"],
  "active_last_days": ["2026-12-09", "2026-12-10"],
  "note": "1 symbol(s) will evaluate every previous-close condition against a stale print"
}
```

`expected_prior_session()` uses the existing calendar resolver
(`previous_regular_session_day`), not a weekday guess, so a holiday does not
raise a false alarm.

### 4. Gap sensitivity before the open — `gap_sensitivity`

`annotate_gap_sensitivity()` runs on the 09:15 close and records, per symbol:

```json
"SWIGGY": {"prev_close": 183.0, "first5m_size_pct": 7.787,
           "cond19": "fail", "margin_pct": -3.787, "at": "2026-12-11T09:15:00+05:30"}
```

This is the number that decides whether the symbol can reach `baseActive 21` at
all, available **before the first signal would have fired** instead of being
reconstructed days later. Cached per symbol, wrapped in `try/except` — a
diagnostic must never break a cycle.

## The alert path is untouched

Verified three ways:

1. **Diff:** `m16_runner.py | 131 +++…`, **131 insertions, 0 deletions**. Every
   added line is a new function or a new dict key.
2. **Grep:** no changed line contains `emit`, `seed`, `live =`, `gate[`,
   `outbox`, `sector_gate`, `movers_gate` or `scan_code`.
3. **Behaviour:** replaying SWIGGY 2026-12-11 09:50 through the live path gives
   the same result as before the change:

```
setups : 1   BUY BUY-EX   phase=confirmed  bos=198.15
events : [('DIRECT_BOS_CONFIRMED', True)]
outbox : 1
```

New state keys (`history_provenance`, `history_stale_prior_day`,
`gap_sensitivity`) are additive; nothing reads them for a decision.

## Verification

* **17/17 suites, 493 tests pass** (487 before; 6 new in
  `HistoryProvenanceTests`).
* Readiness exercised end-to-end against **planted** `data/history` (350 files
  generated from the 12-10 report, SWIGGY deliberately truncated to 12-09):

| scenario | `stale_count` | `stale_symbols` |
|---|---|---|
| SWIGGY stale | 1 | `["SWIGGY"]` |
| SWIGGY fresh | 0 | `[]` |

  `missing_history` names stayed out of `stale_symbols` in both runs.
  `data/history` was removed afterwards — it stays out of git.
* `cond19` reproduced at 09:15 for both closes: 2.712% pass (193.58) versus
  7.787% fail (183.00).

## What is still not proven

The original miss is **not** explained with certainty. This change makes the
cause checkable next session and records the evidence either way; it does not
retroactively prove SWIGGY's history was stale on 2026-12-11. If
`history_provenance` for that date had existed, the question would have been
answered in one line.

Nothing here wires a veto, a gate or a clock into the alert path. `cond19` is
still `cond19`, `baseActive` still needs 21, and no symbol is suppressed by
being gap-sensitive — it is only reported.
