# The change in open interest, shown as a % everywhere

**Task:** *"Can you also check the change in open interest"* → *"Should check the
changed in oi %"* → *"Fix everything and use this OI% everywhere and replace with
old oi, in alert, audit, compare etc"*.

Two things shipped together: the OI **alignment bug** is fixed, and the raw signed
**% change in OI** now replaces the 0-100 sub-score everywhere a person reads it.

---

## 1. The bug: rising OI was scored as opposed on every SELL

`m16_edge.oi_component` used to read

```python
aligned = (pct > 0) if side == "BUY" else (pct < 0)
```

i.e. a SELL was aligned only when open interest **fell**. NSE's own Change in
Open Interest table for **2026-12-11, 15:45** settles what that costs: every
symbol on the alert list rose against the previous close —

| Symbol | OI 11-Dec | OI 10-Dec | % change |
|---|---:|---:|---:|
| PIIND | 1,30,675 | 80,358 | **+62.62%** |
| PATANJALI | — | — | +38.67% |
| KARURVYSYA | 15,038 | 11,671 | **+28.85%** |
| INDIGO | — | — | +20.26% |
| SWIGGY | — | — | +12.70% |
| NIFTY | 1,02,16,211 | 92,52,085 | +10.42% |
| GVT&D | 35,208 | 33,109 | **+6.34%** |
| COROMANDEL | 5,095 | 4,781 | **+6.57%** |
| MAHABANK | 16,385 | 15,535 | **+5.47%** |
| ADANIGREEN | 83,262 | 80,022 | **+4.05%** |

Rising OI means positions were **added**. On a SELL that is textbook short
build-up — the reading the setup is looking for — yet the old rule scored it
**opposed** and cut it to 30%. On 12-11 that hit **24 of 25 SELL alerts**.

The rule is now symmetric: **rising OI is aligned on both sides**, falling OI is
opposed (on a SELL that is shorts covering). A reading of exactly 0 returns
`(0.0, "flat")` instead of being scored as aligned.

Corroboration: the penalised trades were the ones that worked (6/14 vs 0/6) —
they were the strongest short builds, scored as if they were the weakest.

> **Retraction.** An earlier headline in this task — `corr(|OI%|, MAE) = +0.415`
> — is **withdrawn**. It was computed from scores that had already been through
> the `÷0.3` penalty and from a **point-in-time** reading rather than the
> session figure NSE publishes. It must not be cited. The `10 aligned / 26
> opposed` split and the aligned/opposed performance figures from that analysis
> are likewise stale: they used the inverted rule.

## 2. What a reader now sees

| Surface | Before | Now |
|---|---|---|
| Alert text | `Edge · OI 14 ↑ · Vol 0 · Flow 29` | `Edge · OI +6.8% · Vol 0 · Flow 29` |
| Audit ledger | *(no OI at all)* | `… \| OI +6.80% \| ext +0.05%` |
| EOD compare | `OI` (0-100) | `OI%` **and** `OIscore`, side by side |
| Edge tape PDF | `OI best` / `OI avg` only | plus `OI% last` / `OI% avg` |
| Edge tape JSON | `oi.best` / `oi.avg` | plus `oi_pct` / `oi_pct_avg` |

The first real alert sent with this will read the raw figure. KARURVYSYA's 09:46
SELL on 12-11, previously `OI 14 ↑`, renders `OI +6.8%`: the same trade, now
telling the truth about how much OI moved.

`OI%` is the **point-in-time** reading at the alert candle. NSE's column is the
**close**. PIIND scored 2.06% at 10:40 and finished at +62.62% — both correct,
different questions. **Do not validate one against the other.**

## 3. The score is still there, but no longer read as a quantity

`OIscore` remains an input to conviction (`m16_conviction._oi_score`). It is
retained in the compare sheet, labelled `OIscore` rather than `OI`, so it cannot
be mistaken for the displayed figure. It is `min(|OI%|, 15) / 15 * 100`, cut to
30% when opposed.

## 4. Legacy days

Events recorded before **2026-12-12** carry only the score and direction. They
are rebuilt by `m16_edge.oi_pct_from_score(score, direction, side)`, one shared
helper used by the alert line, the audit and the compare sheet so the three
cannot drift. Two details that only show up on real data:

- **Which rule produced the score?** The old one. `fall 60` on a SELL was
  *aligned* (9%) but on a BUY *opposed* (15%-capped) — the event's `side` is
  load-bearing, and without it the rebuild is ambiguous.
- **Saturate before dividing.** The 15% cap was applied to the raw magnitude,
  before the 30% cut, so the rebuild must clamp `score / 0.3`. Clamping after
  the division invented `-30.00%` from a score of 60.

A rebuilt `±15.00` means "15% or more"; the audit marks it `(capped)`.

## 5. Verified

- **575 tests**, exit 0 (`m16_regressions.sh --quiet`, skipped=3); the new
  `test_m16_oi.py` carries 24 of them, registered in both the local runner and
  the PR gate. The previous 551-test suite passed **without** covering this
  path at all — which is how the inverted SELL branch shipped.
- All 12-11 alerts re-rendered from the real activity log; every rebuilt value
  is **positive**, matching the sign of NSE's published figure.
- The 12-11 audit PDF (2,421 pages) contains 12 `OI ±x.xx%` tokens, one per
  alerted candle.
- The tape PDF renders all six NSE values intact (`+62.62%` … `+4.05%`); the two
  new columns fit 426pt inside the 439pt page.

## 6. Nothing else moved

`seed()`, `emit()`, gating, dedupe and delivery are untouched. The OI change
alters **display and score**, never whether an alert fires. `scan_code` is
byte-identical and no gate was retuned.

## 7. Fixed along the way

Cell padding in the edge tape table was the ReportLab default of 6pt a side,
which cost 12pt of every column and broke `+62.62%` across two lines in a 34pt
column. Padding is now 2pt and the two OI% columns are 36pt.
