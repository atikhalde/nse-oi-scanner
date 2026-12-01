# Combining the exchange's gainers/losers board with the M16 entry

*Question: GLENMARK (sector score 33, rank 16), PAGEIND (34/13) and POWERINDIA (27/11) were the best trades of
2026-12-01, and all three sat on NSE's F&O gainers list. What if we combine the top-gainers board with the entry?*

Every number below is reproduced by `analysis/m16_movers_combo.py` from the three archived sessions
(27-Nov, 30-Nov, 01-Dec — 189 delivered alerts) and from the exchange's own capture and telemetry of 01-Dec.

---

## 1. You were right about the three names, and here is the proof

From the afternoon telemetry (real NSE lists, 14:25–15:10, ten candles):

| symbol | alert | candles on F&O gainers | rank | day % at 14:25 → 15:10 | result |
|---|---|---|---|---|---|
| GLENMARK | 09:45 | **10 of 10** | 3 → 4 | +4.83% → +5.19% | +2.19% |
| PAGEIND | 10:00 | **10 of 10** | 8 → 9 | +3.45% → +3.71% | +2.11% |
| POWERINDIA | 11:55 | **10 of 10** | 4 → 7 | +4.42% → +4.12% | +2.20% |

At the 11:28 capture they were ranks **5, 7 and 20**. All three stayed on the board for every single candle of the
afternoon and their day % kept rising. That is not luck — it is persistence, and it is the property worth trading.

## 2. But "on the list when we alerted" is not an edge — measured, not assumed

At each alert candle the list was rebuilt **from the bars recorded at that moment** (session change since 09:15,
the same construction as the runner's own-bars fallback), so nothing from the future leaks in:

| | n | win | loss | chop | win % | expectancy | mean close | MAE |
|---|---|---|---|---|---|---|---|---|
| on its side's top-20 **at the alert** | 63 | 30 | 32 | 1 | **48.4%** | −0.016% | −0.19% | −0.93% |
| off it | 126 | 55 | 50 | 21 | **52.4%** | +0.023% | +0.02% | −0.67% |

By side: BUY on-list **40.0%** vs off-list 48.3%; SELL on-list 59.3% vs off-list 57.4%.

**Membership at entry is neutral-to-negative.** A breakout that is already on the board has already paid the
move; that is the same "late, not early" that the sector score above 70 showed in the main review.

Deduped to one alert per symbol-day (152 unique): on-list 48.9% vs off-list 49.5%. Same answer.

## 3. Streak: being *newly* on the list is the worst place to be

| consecutive candles already on the list when the alert fired | n | win % | expectancy |
|---|---|---|---|
| never on it | 126 | 52.4% | +0.023% |
| first candle on it | 21 | 47.6% | −0.024% |
| 2–3 candles on it | 15 | **35.7%** | −0.135% |
| 4+ candles on it | 27 | 55.6% | +0.056% |

The middle band — just arrived, not yet confirmed — is the trap. A name that has *held* the board for four or more
candles behaves better than a name that just appeared.

Rank band, same idea from the other direction:

| rank at the alert | n | win % | expectancy |
|---|---|---|---|
| 1–5 | 16 | 53.3% | +0.030% |
| **6–10** | 8 | **87.5%** | +0.375% |
| 11–20 | 39 | 38.5% | −0.115% |

Eight observations is not a finding, but it points the same way as the streak table: the useful signals are in the
middle of the board, not at the top.

## 4. The bigger, cleaner separator behind your three names: liquidity

Your three names are ₹2,867, ₹31,575 and ₹32,595 stocks with heavy turnover. That, not the list, is what
separates today's winners:

| price at the alert | n | win % | mean close | MAE |
|---|---|---|---|---|
| < 250 | 26 | 47.8% | −0.11% | −0.77% |
| 250–1,000 | 67 | **38.3%** | −0.17% | −0.93% |
| 1,000–3,000 | 62 | 56.1% | −0.11% | −0.75% |
| **> 3,000** | 34 | **70.4%** | +0.34% | **−0.44%** |

| rupees traded before the alert | n | win % | expectancy | MAE |
|---|---|---|---|---|
| < 5 cr | 14 | 38.5% | −0.110% | −1.04% |
| 5–25 cr | 77 | 39.7% | −0.090% | −0.85% |
| **25–100 cr** | 50 | **69.0%** | +0.167% | −0.62% |
| > 100 cr | 48 | 54.5% | +0.042% | −0.69% |

Turnover is not a clock in disguise: its correlation with time-of-day is +0.13, and the effect survives inside the
09:30–10:15 window alone (turnover 25 cr+: 61–63% vs 36% under 5 cr). Expressed as a rate, > 40 cr/hour is 58.3%
against 43.2% at 2–10 cr/hour.

Deduped to one alert per symbol-day: price > 3,000 → 65.0% (13W-7L), turnover 25–100 cr → 65.7% (23W-12L). It holds.

**Mechanism.** Expensive, heavily traded names have tighter spreads, deeper books and no tick-size drag; a 5-minute
breakout there is a statement about flow, not about noise. That is exactly the profile of GLENMARK, PAGEIND and
POWERINDIA — and it is why they trended instead of chopping while cheaper names bled.

## 5. The part that *is* an edge: staying on the list after the alert

For the 63 alerts that were on their side's list at entry, follow the list forward and ask what happened:

| | n | exit when it leaves the list | hold to the close |
|---|---|---|---|
| stayed on the list to the close | 22 | **+0.34%** | +0.34% |
| fell off at some point | 41 | −0.38% | −0.47% |
| all listed alerts | 63 | −0.130% | −0.185% |

A listed alert that keeps its place earns **+0.34%**; one that drops off loses **−0.38%** — a 0.72% spread, and the
rule "leave when it leaves the list" is worth 0.05–0.21% on the drop-outs alone (BUY: −0.17% vs −0.38%).

That is the combination you are describing, but the sign of the timing is the opposite of a filter: **the board is
useful after the entry, not as a condition of it.**

## 6. What the exchange's list actually is (correcting an earlier note)

The FOSec gainers board at 11:28 is sorted **purely by percentage change** — Spearman correlation between rank
and % change is exactly −1.00; between rank and rupee change it is only +0.23. So the board is not a
"big rupee movers" list, and expensive names do not get on it for free: PAGEIND needed +2.72% (₹835) to be #7.

(Correction to the earlier session note that said the board ranks by absolute rupee change — that was read off
rounded percentages; the unrounded series is strictly ordered by % change.)

## 7. What I would build from this

The evidence supports three separate, cheap pieces — none of them a hard filter at alert time:

1. **A conviction stamp that uses the *streak*, not the membership.** The alert line already prints
   `NSE movers: #k of 20 …`. Add how long it has held that place: `#5 of 20 F&O gainers, on the board 6 candles`.
   A name that has just arrived (1–3 candles) is the 35.7% cohort; one that has held (4+) is the 55.6% one.
2. **A leave-the-list stand-down.** When a listed name drops off its side's board before 12:30, send one short
   follow-up ("M16 · movers dropped — momentum gone") and treat it as an exit signal. Measured worth: +0.09% on
   today's drop-outs, +0.21% on the BUY side, and it is the rule that would have got you out of the
   "gave it back" cohort early.
3. **A liquidity floor on selection** — not a gate, a preference: rank or tag alerts by rupees traded before the
   alert (25–100 cr = 69% win vs 40% below 25 cr). This is the piece that actually separates your three names from
   the losers of the day, and it needs no exchange data at all.

The honest caveats: three sessions, 189 alerts, no costs, and the strongest single numbers (rank 6–10, 87.5%) rest
on eight observations. Everything above is a hypothesis worth one week of forward measurement, not a fitted rule —
and the forward measurement is now cheap, because the movers telemetry records every 5-minute board and the 08:45
probe tells us each morning whether the board will exist.

---

*Reproduce: `python analysis/m16_movers_combo.py` — writes `analysis/m16-movers-combo-trades.csv` and
`analysis/m16-movers-persistence.csv`.*
