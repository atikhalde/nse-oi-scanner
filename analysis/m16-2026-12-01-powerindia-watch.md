# POWERINDIA — why the 09:45 label waited until 11:55, and the fix

*2026-12-01 session, branch `arena/05620e95-nse-oi-scanner`. Descriptive only: M16 is
alerts-only, so every figure below is a percentage move from an alert price, never a fill
or a P&L.*

## What happened

POWERINDIA printed its final **BUY-EX label at 09:45**. The alert went out at **11:55
@ 32,665** (`RUNNING_BREAK`, followed by `CLOSE_CONFIRMED` at 12:00 @ 32,675). The user's
report is correct: the 09:45 label was the actionable moment, and the alert was two hours late.

| time | price | what |
|---|---|---|
| 09:15–09:40 | 32,115 → 32,160 | opening drift, prior swing high **32,350** (09:20 bar) |
| **09:45** | **close 32,345, high 32,370** | final **BUY-EX** label. High cleared 32,350, close missed it by **5 points = 0.015 %** |
| 10:05 | close **32,395** | first close beyond 32,350 — 10 points, 0.14 % past the level |
| 10:35 | 32,660 | the seed's next peak (fallback pattern now needs a pullback) |
| 10:40 | 32,495–32,630 | pullback, setup arms |
| **11:55** | **32,665** | alert finally fires |
| 15:10 | 33,385 (day high 33,600) | |

Move to the 15:10 close: **label close 32,345 → +3.22 %**, the 10:05 level clear → **+3.06 %**,
the actual 11:55 alert → **+2.20 %**. The late alert cost 1.02 % against the label and 0.86 %
against the level itself.

## Why it happened

`momentum_bos` (the first-swing-break path at the end of `direct_original_bos`) is **one-shot**:
it runs when the label candle is seeded and never again. Its test is strict on purpose —
`sign * (close - level) <= 0` → no alert — so a 5-point miss is a miss. The setup then fell
back to the tracked pattern, which requires a *new* peak, a pullback and a break of that
peak; POWERINDIA's breakout never pulled back before 10:35, so the alert landed on the next
peak at 11:55.

Two ways to fix it, and they are not equivalent.

## Option A — alert on the label candle anyway (measured, rejected)

39 of the 190 final labels in the three saved sessions (11-27, 11-30, 12-01) closed short of
their 20-candle swing level. Entering at those label closes:

| cohort | n | last | median | MFE | MAE | with −0.75 % stop | up % |
|---|---|---|---|---|---|---|---|
| closed beyond the level (alerts today) | 151 | **+0.27** | +0.27 | +1.03 | −0.68 | **+0.37** | 58 |
| short, but the high traded through | 31 | −0.03 | −0.24 | +0.80 | −0.88 | −0.17 | 42 |
| short, the high never reached it | 8 | +0.99 | +0.77 | +1.54 | −0.27 | +0.95 | 88 |

Within the 31 pierced-but-short bars, every refinement stays flat or negative: closed in the
top half of its range +0.02 % (stop −0.11), top third +0.00 % (stop −0.01), BUY side −0.20 %
(stop −0.35). POWERINDIA sits in that cohort (close at 90 % of its own range) and would have
been a fine trade, but the cohort as a rule is not — it is the shape of a failed breakout.
Requiring confirmation within 3 bars is worse again: only 14 of the 39 clear in time and they
average +0.05 % (50 % up).

**The literal "alert at 09:45–09:50" therefore buys ~1 % on this one name and gives up the
strictness that has been measured to work.** Not implemented.

## Option B — keep watching the level (implemented)

Nothing about the rule changes; the level is simply asked again. `arm_swing_watch` freezes
the same 20-candle extreme at the label candle, `watch_swing_bos` re-asks the same question
on every later close: close beyond the level, previous close not beyond it, same EMA
continuity, same pre-11:00 boundary, same 30 s freshness budget. The watch runs for one hour
(12 candles) after the label and never re-judges the label candle itself.

The 16 labels that clear their level inside that window now alert:

| cohort | n | last | median | MFE | MAE | stop −0.75 % | up % |
|---|---|---|---|---|---|---|---|
| clears on its own candle (today's rule) | 151 | +0.27 | +0.27 | +1.03 | −0.68 | +0.37 | 58 |
| **clears within the watch window (new)** | **16** | **+0.44** | +0.24 | +1.18 | −0.50 | **+0.39** | **62** |

Entry lag: median 12 min, p90 30 min after the label. SELL side is the stronger half
(+0.60 % on 9 trades). The 23 labels that never clear stay silent, exactly as today.

Replaying all three sessions through the live state machine adds **3 / 6 / 6** alerts
(+15 total, no duplicates: once the watch confirms, the seed is consumed and the later
fallback peak alert never happens). POWERINDIA repeats as: **10:05 @ 32,395, observed
10:10:01, `BOS 32,350 · level cleared 20 min after the 09:45 label · Entry +0.14 % beyond BOS`**.

## Code

* `m16_model.py` — `SWING_WATCH_MINUTES = 60`, `confirm_swing_bos()` (the confirmation/emit
  block `momentum_bos` already had, now shared), `arm_swing_watch()`, `watch_swing_bos()`.
  The alert carries `direct_kind = "SWING_BOS_WATCH"` and the seed stays the original label.
* `m16_runner.py` — `apply()` arms the watch after the direct-BOS test and calls
  `watch_swing_bos` on every closed candle; the alert text says how long after the label the
  level was cleared instead of printing an empty pullback.
* `m16_audit.py` — the EOD setup section labels the watch path instead of "Pullback None".
* `m16_backtest.py` — the replay arms and watches too, and finds the saved-audit section by
  title (it still looked for "12. COMPLETE SAVED AUDIT", now section 13).
* `test_m16_runner.py` — `SwingWatchTests`: 7 tests (fires once on the clearing close, never
  on the label candle, not on a continuation, stops at 11:00, expires after an hour, a label
  that cleared is not watched, full runner path).
* `docs/m16-continuation.md` — the watch rule, its measurement and its rejection of the
  label-candle alternative.

Scripts behind the tables: `analysis/m16_near_miss.py`, `m16_near_miss_cohort.py`,
`m16_near_miss_late.py`, `m16_near_miss_confirm.py` (CSVs alongside).

## Still open

The user may also want a **plain heads-up at the label** ("09:45 BUY-EX, 5 points under the
breakout level, watching") that is explicitly *not* an entry. That needs no new data — it is
the `tracked final label` row that already exists — but it adds ~13 messages a session, so it
is not switched on without a word from the user.
