# Paper-trade comparing engine — specification for sign-off

Status: **report-only renderer implemented** in `analysis/paper_report_sample.py`.
It reads the recorded M16 state and, optionally, the recorded M6 state. The PDF
path itself has no live hook. The M6 runner change for delivery auditing only
persists pending/per-destination results; it does not change alert targets,
send timing, or trading behaviour.

Purpose: run every strategy stream side by side over the recorded signal tape and
emit one readable PDF (`reports/M16/paper_trades_compare_2026-12-30.pdf` for this
recorded session). This is a report path, not a live trading hook.

## Eligibility and delivery evidence

A performance/P&L row is included only when all applicable checks pass:

- its symbol is explicitly listed in `fno_universe.csv` (the default input, or
  the file supplied with `--fno-universe`);
- for M16, the event has an outbox entry and was not `movers_blocked_at_emit`;
- for M16, at least one per-destination `deliveries` result is explicitly
  `sent` (a dictionary result with `status: sent` is also accepted). Outbox
  status and emit-time flags are not delivery proof.

The PB_OPT movers exemption does not override an actual emit-time block. An
intentionally exempt PB_OPT alert remains eligible when its own outbox entry has
explicit sent evidence; this preserves the delivered MAHABANK row.

By default, M6 CHoCH entries use their own explicit per-destination
outbox/delivery map. The M6 runner writes a pending outbox record before each
scoped CHoCH send and then saves the actual `sent`, `failed`, or
`not_configured` destination result; bot tokens and raw chat IDs are not
persisted. `state6.json['alerts']`, a ledger row, an `:ENTRY` marker, an empty
outbox shell, and a pending/dry-run result are **not** delivery evidence. Under
that default rule, M6 entries without sent evidence are excluded from performance
and retained as audit-only rows with reasons.

The historical 2026-12-30 report instead uses the explicit
`--include-recorded` option. In that mode, an otherwise eligible `path=choch`
ledger entry (with its `:ENTRY` marker where present) is sufficient for the
entry record; outbox sent evidence is not required. F&O membership, an actual
emit-time block guard, a valid entry candle, and valid stop/risk plans remain
mandatory. Missing, pending, unknown, and explicitly failed delivery outcomes
remain `sent=None`, `sent=False`, or `sent=True` exactly as recorded: recorded
paper P&L is not a Telegram-delivery claim. Rows without valid simulation
inputs remain audit-only with no invented stop, exit, R, or P&L. The default
mode remains available to other callers and does not change live runner or
Telegram behaviour.

## Current recorded-session implementation (2026-12-30)

The authoritative counts below are recomputed from the supplied `state16.json`,
`state6.json`, and `fno_universe.csv`:

- M16: **119 events → 107 simulated candidates after the existing kind/bar/risk
  guards → 12 eligible delivered F&O rows**. The other **95 unique candidates**
  are eligibility exclusions. Independent checks overlap and must not be summed:
  **92** not-alerted/emit-blocked, **58** movers-blocked, **95** without a sent
  destination, and **42** non-F&O.
- M16 delivery evidence: **20 outbox entries; 17 have a sent destination**. The
  eligible book contains **12** of those alerts; the other **five** delivered
  alerts are not eligible entries (two running breaks, one close-failed, and two
  duplicates).
- M6 in the historical recorded mode: **15 CHoCH ledger entries and 15 recorded
  `:ENTRY` markers; 14 have simulator candidates**. The ledger supplies the
  entry record even though this state has no outbox map or per-destination
  delivery evidence. **14 rows are eligible recorded performance rows** and
  **one is audit-only**: MUTHOOTFIN at 11:10 lacks its entry candle in
  `state16.json['audit_bars']`. All 15 ledger entries have unknown delivery and
  zero are confirmed sent. The markers record alert attempts, not Telegram
  delivery; no historical delivery result is invented. Five M6 price
  discrepancies are retained and flagged rather than overwritten.
- Combined recorded performance book: **26 stream rows / 24 distinct entry
  candles / 15 distinct entry times** — **12 M16 rows + 14 recorded M6 rows**.
  There are **two shared M6/M16 candles**, NAVINFLUOR at 09:45 and AMBER at
  10:35; both are tagged on each stream and owned by BOS only in the pooled
  once-only statistic. MUTHOOTFIN remains outside performance/P&L.

Build the corrected historical combined report with:

```bash
python3 analysis/paper_report_sample.py state16.json \
  reports/M16/paper_trades_compare_2026-12-30.pdf --m6-state state6.json \
  --fno-universe fno_universe.csv --include-recorded
```

The two-positional-argument form remains an explicitly M16-only build and still
uses the default F&O universe. Without `--include-recorded`, an M6 state uses
the default explicit-delivery gate. Numerical tables below are historical
examples unless a section explicitly says otherwise; the PDF recomputes its
current tables from the supplied sources.

---

## 1. Why this exists

The daily EOD compare answers "did we deliver the right alerts today". It
cannot answer "which stream makes money", because it carries one exit
convention, no risk normalisation and a per-day scope. This ledger answers the
second question, using the same recorded tape, so the two cannot drift.

## 2. Signal scope

Recorded per signal, one row each:

| kind | recorded | note |
|---|---|---|
| `DIRECT_BOS_CONFIRMED` | yes | M16 BOS stream |
| `CLOSE_CONFIRMED` | yes | M16 BOS stream, close-confirmed variant |
| `CLOSE_ONLY` | yes | M16 BOS stream, close-only variant |
| `PULLBACK_EMA_RECLAIM` | yes | pullback stream |
| `PULLBACK_OPT_RECLAIM` | yes | pullback stream (movers-exempt) |
| `PULLBACK_EMA_RECLAIM_3DIP_SECTOR` | yes | pullback stream, 3-dip + sector gate |
| `RUNNING_BREAK` | **no** | provisional; repeats as `CLOSE_CONFIRMED` on the same candle. Including it inflates M16 BOS by roughly 40%. |
| `CLOSE_FAILED` | **no** | risk update, not an entry |
| `RISK-UPDATE` | **no** | risk update, not an entry |
| any `duplicate_of` | **no** | same event re-emitted |

M6 CHoCH is read from `state6.json` trades with `path=choch`, through the
optional `--m6-state` report input. It is **not** an M16 event and is not inferred
from the M16 tape. In the default mode, only entries that pass the eligibility
and explicit-delivery checks above enter the common-rule book. In the historical
`--include-recorded` mode, otherwise eligible ledger entries enter that book
without sent evidence; entries failing F&O, emit-block, candle, or stop/risk
checks remain in the audit roster (see the current-session block above).

## 3. Entry rules

1. **Entry time = the signal candle's close.** Only a **closed** candle may be
   entered. A signal that fires while its candle is still forming is not an
   entry and is not recorded (this is the `RUNNING_BREAK` exclusion above).
2. **Entry price = the close of that candle**, which must equal the price the
   alert carried. A mismatch between the recorded alert price and the candle
   close is flagged in a `price_mismatch` column and **not** silently priced.
   For an M6 simulation the M6 ledger entry price is retained; the saved M16 bar
   close is shown separately. INDUSINDBK therefore keeps M6 ₹1003.55 versus M16
   ₹1003.0999756 (about ₹0.45), rather than overwriting either source.
3. **`seed_time` and `entry_time` are both frozen columns**, with
   `lag_minutes = entry_time − seed_time`. An 80-minute seed-to-entry lag is a
   strategy property and must be visible next to the P&L, not buried in it.
   M6's ledger does not store the seed bar, so the report prints `unknown` for
   M6 seed/lag rather than inventing a zero-lag value.

## 4. Risk, stop and target

Let `sign = +1` for BUY, `−1` for SELL.

```
SL        = candle_low  × 0.999     (BUY)
          = candle_high × 1.001     (SELL)
risk      = |entry − SL|
risk_pct  = risk / entry × 100
T1        = entry + sign × 2 × risk          (1:2)
```

**Risk cap.** If `risk_pct > 2%` the trade is **not entered**; it is counted in
the totals as `skipped_risk_cap` so the exclusion is visible. Rationale: one
2% risk trade moves a per-stream average further than three 0.5% ones, so
averaging percent returns across mixed widths is not like-for-like.

### 4.0 Six stop plans — three levels × absorption on/off

No plan is derived from another. The three stop *levels* are each tested twice,
plain and with absorption, so every combination stands on its own:

| plan | stop level | definition |
|---|---|---|
| **A** | entry-candle extreme ± 0.1% | BUY: `low × 0.999` · SELL: `high × 1.001` |
| **C** | entry-candle extreme − 0.5 ATR14 | BUY: `low − 0.5×ATR` · SELL: `high + 0.5×ATR` |
| **B** | prior 5-bar swing ± 0.1% | BUY: `min(low)` of the 5 bars before entry · SELL: `max(high)` |
| **A+ / C+ / B+** | the same level, with absorption | as below |

**Absorption.** A bar **after** the entry candle that wicks through the stop but
**closes back inside** moves the stop to just beyond that wick, maximum two
times, each widening capped at 2× the initial risk. A bar that *closes* through
exits at the close — no debate.

The counter starts at the bar after entry. Spikes *before* entry never widen the
stop retroactively: they are already inside the structural level, which is why
the level sits there. If the swing level lands on the wrong side of the entry,
any plan falls back to the A level so the stop is always valid.

**Historical M16-only measurement on 29/12, n=101; target fixed at 2× entry-candle risk (§5.6),
position size fixed at ₹2.5L (§4.1):**

| plan | width | ₹ risk | widened | win% | SL | T1 (1:2) | **EMA9** | EOD |
|---|---|---|---|---|---|---|---|---|
| A candle | 0.38% | ₹962 | — | 27% | −0.12 | −0.15 | −0.08 | −0.38 |
| **A+ absorb** | 0.38% | ₹962 | 32% | 33% | −0.06 | −0.09 | −0.05 | −0.38 |
| C wick | 0.42% | ₹1,060 | — | 28% | −0.11 | −0.12 | −0.04 | −0.24 |
| **C+ absorb** | 0.42% | ₹1,060 | 29% | 33% | −0.04 | −0.05 | **−0.01** | −0.24 |
| B swing | 0.59% | ₹1,480 | — | 35% | −0.21 | −0.16 | −0.12 | −0.42 |
| B+ absorb | 0.59% | ₹1,480 | 29% | 39% | −0.20 | −0.15 | −0.10 | −0.42 |

**Three findings, in order of importance:**

1. **Absorption still helps, but far less than under an EMA15 trail.** On plan A
   it lifts the EMA9 trail by **+0.03R** (−0.08 → −0.05) and on plan C by
   **+0.03R** (−0.04 → −0.01), against **+0.10R** and **+0.06R** when the trail
   was EMA15. The faster trail is doing much of the work absorption was doing:
   a 9-EMA close-through reacts within one or two bars, so the wick that
   absorption would have survived often gets you out on the next close anyway.
   **EMA9 and absorption are partly substitutes.**
2. **Absorption and width are substitutes, not complements.** On plan B it does
   nothing at all (−0.14 → −0.14). A 0.59% swing stop already sits outside most
   wicks, so there is nothing left to absorb and the extra width simply costs
   more on genuine breaks. In other words: **you cannot buy shakeout protection
   with width; you either absorb the spike or you pay for the room.**
3. **A tight stop plus absorption beats a wide stop without it** — C+ at −0.01R
   and ₹1,060 of risk against B at −0.12R and ₹1,480. The shakeout protection
   arrives without buying the extra width, which is exactly what a ₹962 risk
   budget needs.

Best plan on the day: **C wick + absorb** (−0.01R), with A+ close behind
(−0.05R). Both are roughly **breakeven gross**, so after 0.19R of friction both
still lose — the stop is now as good as this tape
allows, and the remaining gap is selection (§6.1), not stop design.

A fractal-pivot stop (last confirmed swing, 2 bars each side) was measured and
**rejected**: same ranking as plan B (BOS +0.22R vs +0.23R), two breaches of the
2% risk cap, and tighter than plan A in 30 of 101 cases.

### 4.1 Sizing — one book, position size never changes

Capital **₹50,000**, leverage **5×**, **₹2,50,000 notional per trade**, `qty =
floor(2,50,000 / entry)`, held constant across every plan and every stream.
Position size does not shrink when the stop widens and does not grow when it
tightens. This is deliberate: it is a comparison experiment, and adjusting size
per plan would make the plans incomparable.

The accepted consequence, recorded once so nobody rediscovers it as a surprise:
rupee risk per trade is **not** constant.

| plan | width | ₹ risk at ₹2.5L | as % of ₹50,000 |
|---|---|---|---|
| A candle | 0.38% | ₹962 | 1.9% |
| C wick cluster | 0.42% | ₹1,060 | 2.1% |
| B swing / D swing+absorb | 0.59% | ₹1,480 | 3.0% |

So a fixed notional means the wider-stop plans carry two to three times the
rupee risk of a conventional 1% scalping stop, and a run of losses costs more on
B and D than on A. That is a property of the comparison, not a defect in it —
but it is why every table prints R next to ₹.

Costs are charged on both legs, per trade, at NSE intraday equity rates as
published for 2026 (exchange charge moved to 0.00307% from 1 Mar 2026; STT on
intraday equity unchanged at 0.025% sell-side):

| line | rate | basis |
|---|---|---|
| Brokerage | 0.03% or ₹20 per order, whichever is **lower** | both sides |
| STT | 0.025% | sell side only |
| Exchange transaction | 0.00307% | both sides |
| SEBI turnover | ₹10 / crore | both sides |
| Stamp duty | 0.003% | buy side only |
| GST | 18% of (brokerage + exchange + SEBI) | — |
| Slippage | 0.01% per side | declared, not modelled from depth |

**Per round trip at ₹2.5L: ₹185.90** (₹40 brokerage + ₹62.50 STT + ₹15.35
exchange + ₹0.50 SEBI + ₹7.50 stamp + ₹10.05 GST + ₹50 slippage) = 0.074% of
notional, and **0.19R at the day's mean risk**. Friction is a function of trade
count and notional, never of skill, so it is identical across all four plans.

**Risk-normalised reporting.** Every trade carries `risk_pct`, and every total is
printed **three times**: `R` (P&L ÷ risk), `%` (P&L ÷ entry) and `₹`.

### 4.2 No margin constraint

This is a paper experiment to find out **which strategy works best**, not a
broker simulation. Every signal is taken at ₹2.5L of notional with unlimited
margin; no position blocks another, no capital is shared, no order is skipped
because a slot is busy. Margin, buying power and concurrent-slot limits are
deliberately out of scope — they would make streams incomparable by making
some of them un-tradeable for reasons that have nothing to do with signal
quality.

For information only, the ledger still records the number of positions open
when each trade is taken, and the report prints peak concurrency. On 29/12 that
peaks at **46 simultaneous positions at 10:55**; it is a property of the signal
tape, not a constraint on the comparison.

## 5. Exit rules — all four recorded per trade

Each trade carries four independent exit outcomes, each with its own price,
time and reason:

| rule | exit condition | fallback |
|---|---|---|
| `SL` | stop touched | 15:25 close |
| `T1` | target touched, with the stop still protecting | 15:25 close |
| `EMA9` | first **close** through EMA9 against the position | 15:25 close |
| `EOD` | 15:25 close, always | — |

Consequences of that table, stated plainly:

- The `SL` column is "stop, **or** square-off at 15:25". A trade whose stop was
  never touched therefore shows its square-off result in that column, and the
  two columns can coincide. This is intended: no trade is left "open" and
  silently dropped from the totals.
- Under the `T1` rule the stop still applies, so a trade that stops out before
  reaching 2R scores −1R in **both** the `SL` and `T1` columns.

### 5.1 Intrabar order (declared, not defaulted)

A 5-minute candle can touch the stop and the target in the same bar. This is
unresolvable from OHLC and the repo says so repeatedly. **Declared convention:
the stop fills first** (conservative). Such trades are flagged `ambiguous=true`
and the count is printed in the header — currently **1 trade in 101** on
29/12/2026, so the choice moves the day by hundredths of an R, but it is
declared rather than assumed.

### 5.2 Gap fills

If a bar opens beyond the stop, the fill is **the open**, not the stop level;
symmetrically for the target. Without this every gapped loser is understated.

### 5.3 EMA9 basis

The trail is the engine's **warmed EMA9** — prior-day history plus today's
prefix, exactly what `analyze()` puts on the chart and what is stored as `ema9`
on every `audit_bar`. This is not a preference: the live replay convention is
already EMA9. `analysis/m16_replay_1217.py:520` records that entries use *"the
same rule (first close through EMA9 after the entry)"*, and the tape carries
`ema9`, `ema10` and `ema15` on every bar. Using EMA15 put the paper trail on a
different indicator than the one the alerts are actually generated and validated
against.

A session-only EMA would be wrong for the same reason — it would not match the
chart the signals came from.

### 5.4 How the four rules combine with the two stops

The matrix is **2 stop plans × 3 stop-dependent rules, plus one shared time
exit** — seven distinct cells, because the time exit does not depend on the
stop:

| column | stop applies? | exit |
|---|---|---|
| `A-SL` / `B-SL` | is the stop | stop, else 15:25 |
| `A-T1` / `B-T1` | yes, protects | 1:2 target, else stop, else 15:25 |
| `A-EMA9` / `B-EMA9` | yes, protects | first close through EMA9, else stop, else 15:25 |
| `EOD` (shared) | **no** | 15:25 close, full stopless hold |

The `EOD` column is the naive baseline: no stop at all, hold to the bell. It has
to be stopless or it collapses into the `SL` column — with a 0.38% stop, every
one of the 101 trades on 29/12 hits its stop before 15:25, so a stop-protected
"EOD" rule and the `SL` rule would be the identical trade.

The three stop-dependent rules **are** protected, because each is a complete
system: a fixed target with no stop protecting it is not a strategy anyone
trades, and an EMA9 trail without a disaster stop is a different experiment.

### 5.5 Consequence worth knowing before the first PDF

With an EMA15 trail, the `A` column used to land exactly on `A-SL` (−0.12R
both): a 0.38% stop hit before any EMA15 close-through, so the trail did no work
at all. **EMA9 changes that.** On plan A the trail now beats the stop alone by
**+0.04R** (−0.08R vs −0.12R) and on plan B by **+0.09R** (−0.12R vs −0.21R).
A faster average reacts inside the noise band instead of sitting outside it,
which is the whole reason a scalper trails on 9 rather than 15.

The counter-intuitive part: on the **absorbed** plans a faster trail is slightly
*worse* (A+ −0.05R against −0.02R on EMA15; C+ −0.01R against +0.00R). A trail
quick enough to exit on a wick-and-close-back leaves less for absorption to
rescue, and the two mechanisms start competing rather than stacking.

### 5.6 One target, strictly 1:2 from the entry candle

There is exactly one target: `T1 = entry ± 2 × |entry − entry_candle_stop|`.
It is a **single price per trade, identical under all four stop plans**, so that
the stop is the only thing that varies between them. No target ladder, no
per-plan reward:risk, no discretionary extension.

That choice has a consequence worth stating plainly rather than discovering in
the totals: **a fixed target is only 1:2 on plan A.** Because 1R is defined by
the stop actually used, the same target price is worth less as the stop widens:

| plan | stop width | target worth |
|---|---|---|
| A candle | 0.38% | **2.00R** |
| C wick cluster | 0.42% | 1.79R |
| B swing | 0.59% | **1.28R** |
| D swing + absorb | 0.59% → up to 1.18% | 1.28R, less after a widening |

So plans B and D are being asked to pay 2:1 on paper while only offering 1.28:1
in fact. If the intent was "hold 2:1 whatever the stop", the target must be
`2 × that plan's own risk` instead, and the columns become three genuinely
different trades rather than one trade under four stops. The report prints the
fixed-target number as primary; the per-plan 2R is available as a secondary
column because the difference between those two readings is itself the finding.

## 6. Reporting

### 6.1 Cohorts — the finding that drives the layout

For the current 2026-12-30 historical recorded report, the performance
population is **not** every recorded signal. Of 107 M16 simulator candidates,
only **12** pass the F&O, actual-alert, emit-block and per-destination-delivery
checks. The other **95** unique candidates remain visible in the funnel. Of 17
M16 outbox alerts with a sent destination, 12 became eligible entries and five
did not (two running breaks, one close-failed and two duplicates).

The M6 input is handled by the explicit historical recorded mode. Fourteen of
its 14 simulator candidates become recorded CHoCH performance rows; MUTHOOTFIN
is audit-only because its entry candle is absent. Thus the combined book has
**26 stream rows**, **24 distinct entry candles**, and **15 distinct entry
times**, with two M6/M16 overlaps. The audit-only row has no P&L.

**Definition, and it is not the emit-time flag.** M16 delivery counts only when
some destination in its outbox `deliveries` map recorded `sent`. The outbox
`status` field is *not* used because it tracks the mirror retry loop. An M6
ledger entry or `:ENTRY` marker does **not** prove delivery. In recorded mode it
supplies historical entry provenance for paper performance; the report keeps
`sent` unknown/failed/sent separate and labels the source and delivery class.

| current population | count / status |
|---|---|
| M16 simulator candidates | 107 |
| eligible delivered M16 performance rows | 12 |
| M6 simulator candidates | 14 |
| recorded M6 CHoCH performance rows | 14; 0 confirmed sent, 14 delivery unknown |
| M6 CHoCH audit-only rows | 1; MUTHOOTFIN missing entry candle |
| combined performance stream rows | 26 |
| distinct eligible entry candles | 24 |
| shared M6/M16 candles | 2 — NAVINFLUOR 09:45 and AMBER 10:35 |

Every performance table uses the same eligible F&O population. §11 combines
confirmed-sent M16 rows and recorded M6 rows with a **Source / delivery**
column; it is not a second all-signals cohort and does not call recorded rows
Telegram-delivered. Excluded signals are counted in §6 and invalid M6 rows are
listed in the §11 audit roster; they are not silently converted into
zero-performance trades.

### 6.2 Columns per trade — one scan row plus two detail lines

The first draft used three separate global logs (identity / levels / exits). It was
rejected twice: pooling every stream into one log read as a single book and hid
which stream owned a trade. The layout is now **one group per stream**, and inside
a group each trade is **one scan row plus two labelled detail lines**:

**Row — 17 columns, 6.6pt:** Date · Symbol · Sd · Signal · Setup · **Mover** ·
Entry time · Entry ₹ · Qty (+ `wN` widenings) · Capital ₹ · Stop ₹ (final, after
absorption) · T1 ₹ (the fixed 1:2 target) · Exit (the rule that booked it) ·
P&L ₹ · P&L % · R · Net P&L ₹ — this is the **EMA9 book**.

**Detail line 1:** the three stop prices with their names (candle / wick / swing),
the chosen stop and how many times it widened, rupee risk and %, costs, seed candle
+ lag, sector + rank, persistence, delivery, and `also` (the twin stream).

**Detail line 2:** all four exits on that same entry — price @ time · trigger · R ·
rupees — each coloured by sign, with `◂ booked` on the rule the row uses.

Why the split: 31 columns at 5.8pt was a data dump that could not be scanned (it
came back twice). The row carries what is read at a glance; the detail lines carry
the audit trail with labels instead of column widths. Every money and R figure is
coloured — green when that rule or column made money, red when it lost — and each
trade is tinted by its own net.

Where each field comes from, because several are easy to fake:

| field | source |
|---|---|
| sector, rank, score, boards above 70 | `sector_gate` on the event |
| persist_bull / persist_bear | `sector_snapshots`, the last board at or before the entry bar — the same number the 3-dip stream gates on |
| movers state, rank, reason | `movers_gate` on the event |
| OI % / RVOL | `edge_latest`, a per-symbol *latest* snapshot: it can post-date a 09:45 entry, so it is context, not a gate |
| `sent` | any destination in `state['outbox'][id]['deliveries']` equal to `sent`; `outbox_present` separately records membership |
| ATR14 at entry | `audit_bars`, prior 14 bars |

### 6.2.1 One entry, several streams — twins are tagged, never double-counted

The numeric table below is a **historical 29/12/2026 example**, not the current
2026-12-30 recorded-mode population.

The tape emits **two events on the same candle at the same price** when a PB_EMA
reclaim also qualifies as the 3DIP sector variant. On 29/12/2026:

The report's §7 table prints four quantities per stream so the group headers, the
funnel and the pooled statistic all reconcile:

| stream | own book | shared with a twin | unique to it | rows it owns in the 96 |
|---|---|---:|---:|---:|
| BOS | 36 | CHoCH (1) | 35 | 36 |
| CHoCH | 15 | BOS (1) | 14 | 14 |
| PB_EMA | 19 | 3DIP (19) | 0 | 0 |
| PB_OPT | 5 | — | 5 | 5 |
| 3DIP | 41 | PB_EMA (19) | 22 | 41 |
| **all five** | **116** | **20 candles alerted twice** | **76** | **96** |

M16's 115 events produce 101 rows for 82 candles. M6 adds 15 simulated CHoCH
rows; the four recorded-only entries are not in this simulated table. Combined,
116 rows resolve to **96 distinct simulated entry candles**. AUBANK BUY 09:45 is
the BOS/CHoCH overlap; it is tagged on both rows but owned by BOS only in the
pooled statistic. The 19 PB_EMA/3DIP shared candles remain in both complete
pullback books.

For the **current 2026-12-30 recorded report**, the corresponding §7 counts are:

| stream | own book | shared with a twin | unique to it | owned candles |
|---|---:|---|---:|---:|
| BOS | 7 | CHoCH (2) | 5 | 7 |
| CHoCH | 14 | BOS (2) | 12 | 12 |
| PB_EMA | 0 | — | 0 | 0 |
| PB_OPT | 5 | — | 5 | 5 |
| 3DIP | 0 | — | 0 | 0 |
| **all five** | **26** | **2 candles alerted twice** | **22** | **24** |

NAVINFLUOR 09:45 and AMBER 10:35 are tagged `BOS + CHoCH` on both rows. BOS owns
both candles for the pooled statistic; the CHoCH stream still reports its own
14-row P&L. The one missing-candle MUTHOOTFIN ledger row is audit-only and is
not in any of these counts.

"Rows it owns" is the precedence attribution used for the pooled statistic; it
is not the same number as "unique to it" (3DIP owns the 19 shared candles because
it outranks PB_EMA, yet only 22 of its 41 are not shared). An earlier draft
printed a one-column overlap table with a stray yes/no column and no PB_EMA row —
rejected as unreadable.

**All three pullback streams keep a separate eligible book.** PB_EMA · PB_OPT ·
3DIP are the three pullback detectors and each is measured on every eligible
F&O entry it alerted — signals excluded by the eligibility rule are not
reintroduced into a stream book. Rules:

- a group lists **every eligible F&O entry its own stream alerted**; a
  row a second eligible stream also claimed carries the twin's tag in `also` and
  a `shared rows` count in its header;
- pullback books can overlap, and the current report calculates and discloses
  that overlap in the group header, funnel and summary page — the books must
  never be summed (the 19-candle overlap above is a historical 29/12 example);
- the one place a candle is counted once is the **report-wide eligible-book**
  total, attributed by precedence **BOS > CHoCH > 3DIP > PB_OPT > PB_EMA** so
  the pooled statistic cannot double-count. Audit-only M6 entries are outside
  that P&L book.

Without the disclosure the book double-counted 19 trades and invented about
₹28,000 of losses; with the earlier netting, PB_EMA was reported as ₹0 and could
not be compared at all. Both were rejected — the books are complete and the
overlap is printed.

### 6.2.2 One basis per table

Section 3 (streams side by side) and §14 (all five streams, final page) must agree
digit for digit: same plan (the renderer's pooled headline, **A** for this build),
same exit (EMA9), same wins definition (**net > 0 after friction**, including §1),
and the same eligible F&O population. For the current recorded report that is
26 stream rows across 24 candles. Audit-only M6 rows have no P&L and are excluded
from all totals; CHoCH is ranked on its 14 valid recorded simulator candidates,
while the one missing-candle audit row remains outside the sample. In the default
delivery-proven mode, a CHoCH sample with eligible rows below simulator candidates
is still labelled partial and is not ranked as a complete book.
An earlier draft let §3 pick each stream's favourite plan, so
PB_EMA read `−0.34R (B+)` and `−9,265` in one table and `−0.37R` and `−9,449` in
another, with win% 50 vs 44 for BOS. Rejected: a report may not quote two
different numbers for the same stream in the same document. Plan sensitivity
lives in the §4 grid, labelled as such.

Section numbering is contiguous 1–14 (an earlier build jumped 11 → 14 because the
delivery page was inserted after the rules page had been numbered).

### 6.3 Per-stream totals (end of report)

Two tables, not one.

**Exit-rule table — the same entries under each rule:** exit rule · entries ·
mean R · gross ₹ · costs ₹ · NET ₹ · wins · net per entry, with one row each for
SL, T1, EMA9 (marked `◂ booked`) and EOD. This is what makes the exit choice a
comparison instead of an assertion: on 29/12 BOS booked ₹7,007 on EMA9 against
₹17,448 on a plain stop, while 3DIP booked −₹18,188 on EMA9 against −₹25,321 on
the plain stop. One session, 21 distinct entry times (a clustering diagnostic) — a description, not a verdict.

**Book totals:** notional · trade count · mean risk ₹ · gross ₹ · costs+slip ₹ ·
NET ₹ · mean R · wins/n · the EMA9 exit mix (close-through / stop first / squared
off) · the additive contribution when a group shares candles.

Sample size and the day-clustered CI sit beside the totals (§6.5) so a small lead
is not read as an edge.

### 6.3.1 Final page — all five streams side by side

The last page of the PDF exists to answer one question: **which stream did
best**. One table, one row per stream (BOS · CHoCH · PB_EMA · PB_OPT · 3DIP):

rank by NET ₹ · rank by mean R · entries · gross ₹ · costs ₹ · **NET ₹** ·
NET per entry · **mean R (EMA9)** · 95% CI · win% · best exit rule on that
stream · NET on that rule · **shared rows** (how much of the book another
stream also alerted).

Below it, a stream × rule grid of NET ₹ for all four exits, so a stream that
wins only because of one exit rule is visible rather than averaged away. Then the
two orderings in plain words and why they are not yet a verdict: one session,
within-day intervals, and any overlap in the eligible books. On the current
2026-12-30 recorded tape there are **26 performance rows for 24 distinct candles
and 15 distinct entry times**. CHoCH contributes **14 recorded rows** and is
ranked on those valid simulator candidates; MUTHOOTFIN is the single audit-only
row and has no P&L. The two BOS/CHoCH overlaps are disclosed, and the pooled
once-only book counts each shared candle once. The verdict stays **UNDECIDED**
until §12 is satisfied. Older numeric rankings in this document are historical
examples, not current results.

### 6.3.2 Page 11 — delivery evidence and recorded CHoCH performance

The historical recorded report's §11 lists **26 eligible performance rows**, not
only Telegram-delivered rows. It contains the **12 eligible M16 rows with explicit
sent destinations** plus **14 recorded M6 CHoCH rows**. The M6 state has zero
confirmed-sent CHoCH rows; all 14 performance rows are labelled `M6 ledger ·
unknown`. The Source / delivery column prevents those paper-P&L rows from being
mistaken for delivery proof. MUTHOOTFIN is separately listed as the one audit-only
row because its entry candle is absent.

M16 delivery still means a destination in the outbox `deliveries` map recorded
`sent`; the outbox `status`, emit-time flag, ledger entry and `:ENTRY` marker are
never used as M16 delivery proof. In recorded M6 mode, ledger provenance supports
paper performance without inventing a send. Matching remains by durable event ID
so a duplicate alert cannot be attached to another row with the same symbol and
time.

1. count table: stream · performance rows · sent-confirmed · mean R (EMA9) · NET ₹.
   On the current tape: BOS **7 / 7 sent**, CHoCH **14 / 0 sent**, PB_OPT
   **5 / 5 sent**, total **26 / 12 sent**. The displayed NET ₹ values are BOS
   **+7,691**, CHoCH **+10,638**, PB_OPT **−1,554**, and the combined stream-row
   total **+16,774** (rounded display values).
2. the roster: all 26 in time/symbol order with time, symbol, side, alert type,
   entry ₹, qty, EMA9 exit ₹, R, NET ₹, and Source / delivery. Each M6 row is
   explicitly labelled as recorded ledger performance, not as a sent alert.
3. proof of sending: the M16 per-destination map remains separate from recorded
   CHoCH performance. The current map has **34 sent** and **17 failed**
   destination results across the 17 M16 alerts with a sent destination; no M6
   send result is inferred.
4. exclusions: five delivered M16 alerts did not become eligible entries (two
   running breaks, one close-failed and two duplicates), and MUTHOOTFIN remains
   in the no-P&L audit roster for a missing entry candle. Unknown or failed M6
   delivery outcomes are not relabelled as sent or as confirmed unsent.

### 6.4 What "ranking basis" means

Three separate choices hide behind that phrase, so here they are in plain words:

1. **Which column decides the order of the streams?** Of the seven cells, one
   has to be the headline or the reader picks whichever flatters a stream. The
   default is **`A-EMA9`** — stop at the entry-candle extreme, trailed out on
   an EMA9 close-through — because that is the rule as it is actually traded.
2. **Which trades does that number use?** M16 rows pass the F&O, actual-alert,
   emit-block and explicit per-destination sent checks above. In the historical
   recorded mode, otherwise eligible M6 CHoCH ledger rows also enter without
   requiring sent evidence, while their delivery provenance stays separate.
   There is no all-signals performance cohort; excluded candidates and invalid
   M6 rows remain in the funnel and audit roster.
3. **What else is printed so nothing is hidden?** The plan/exit grid and the
   exclusion audit, so a stream that ranks first on `A-EMA9` but last on `B-T1`
   is visibly that, not silently that. Ineligible signals are not relabelled as
   zero-performance trades.

The ranking is a **sort order for reading**, not a verdict. With roughly five
independent events a day, two weeks is fifty samples; the sample size and the
day-clustered CI sit next to each stream precisely so a lead of a few hundredths
of an R is not read as an edge.

### 6.5 Statistical honesty

Roughly five independent events per day means two weeks is about fifty real
samples. Every stream prints its **sample size** and a **day-clustered
confidence interval** beside its totals, so a three-day lead is not read as an
edge. No stream is declared better than another on a week of data.

## 7. Storage and delivery — current report-only boundary

- **Inputs:** `state16.json`, optional `state6.json`, and `fno_universe.csv` are
  read-only report sources (`--fno-universe` selects another explicit CSV). The
  renderer never writes either state file or the universe.
- **Output:** `reports/M16/paper_trades_compare_2026-12-30.pdf` is regenerated
  from those sources with the git SHA and recorded-session scope in the header.
- **No live hook in the renderer:** there is no EOD append, Telegram send, or
  change to `eod_done` in this report path. The separate M6 runner audit fix
  only persists CHoCH delivery evidence; it does not change notification targets,
  send timing, or trading behaviour.
- **Historical design:** the JSONL/EOD production design described in earlier
  drafts is not claimed as implemented by this renderer.

## 8. Open decisions

| # | question | answer |
|---|---|---|
| 1 | P&L units | **locked** — ₹50,000 capital at 5× (₹2.5L exposure), full brokerage + STT + exchange + SEBI + stamp + GST + slippage stack, with R and % alongside (§4.1) |
| 2 | stream layout | **locked** — five stream columns: BOS · CHoCH · PB_EMA · PB_OPT · 3DIP |
| 3 | ranking basis | **current historical recorded report** — EMA9 on eligible F&O rows only: 12 delivery-proven M16 rows plus 14 recorded CHoCH rows; excluded signals and the missing-candle audit row remain outside performance; CHoCH is ranked on its valid recorded candidates |
| 4 | stop plans | **locked** — six independent plans: A · C · B, each plain and with absorption (§4.0); pivot rejected on evidence |
| 6 | sizing | **locked** — one book, flat ₹2.5L notional, size never changes (§4.1) |
| 7 | target | **locked** — single target, strictly 1:2 from the entry candle, identical under all stops (§5.6) |
| 8 | absorption scope | **locked** — post-entry spikes only; pre-entry spikes are already inside the structural stop and never widen it retroactively |
| 5 | margin / concurrency | **closed** — no constraint, paper experiment (§4.2) |
| 9 | decision rule | **locked** — paired ΔR, day-clustered CI, DECIDED/LEANING/UNDECIDED verdicts, plateau + parsimony guards (§12) |
| 10 | report layout | **locked** — one group page per stream, one scan row + two labelled detail lines per trade, all four exits per trade, green/red by sign (§6.2). Renderer: `analysis/paper_report_sample.py`; recorded-session PDF: `reports/M16/paper_trades_compare_2026-12-30.pdf` |
| 11 | PB_EMA group | **decided** — all three pullback streams keep separate eligible books; any shared eligible candles are disclosed and never netted away (§6.2.1) |
| 12 | cumulative page budget | **open** — three lines per trade means a full-detail cumulative book grows fast. Proposal: current session in full detail, the last five sessions detail-level, older sessions rolled into the summary + exit-rule tables, JSONL always complete |
| 13 | delivery vs recorded performance cohort | **decided for this historical build** — no all-signals cohort; §6.3.2 contains 12 sent M16 rows plus 14 recorded M6 rows, with Source / delivery labels, five delivered-but-ineligible M16 alerts and one missing-candle M6 audit row accounted separately |
| 14 | final summary page | **locked with recorded-mode scope** — all five streams side by side, eligible books ranked by NET ₹ and mean R, stream × rule grid and UNDECIDED note; CHoCH is ranked on its 14 valid recorded candidates, while invalid audit rows have no P&L (§6.3.1) |
| 15 | page 11 provenance | **locked for recorded mode** — 26-row performance roster with M16 sent evidence and M6 ledger/unknown labels kept separate; default mode remains delivered-only (§6.3.2) |
| 16 | section numbering | **locked** — contiguous 1–14; the delivery page is §11, rules §12, data quality §13, all-five-streams §14 (§6.2.2) |
| 17 | one wins definition | **locked** — wins = net > 0 after friction in §1, §3, stream totals and §14; §3 and §14 must match digit for digit (§6.2.2) |

## 9. Implementation status

- `analysis/paper_report_sample.py` — offline entry adaptation, eligibility
  filtering, common-rule simulation, overlap ownership, delivery/audit rosters
  and PDF rendering.
- `test_m16_paper_report.py` — synthetic offline fixtures for F&O and delivery
  eligibility, PB_OPT exemptions, M6 pending/unknown/failed/sent/non-F&O
  evidence, historical recorded-mode inclusion and provenance, emit-block and
  missing-candle guards, duplicate alert matching, overlap ownership, net-based
  wins, and the optional CLI/PDF paths (including `--include-recorded`). It is
  included in `m16_regressions.sh`.
- `m6_runner.py` — the CHoCH hook persists a pending outbox record before send
  and the actual per-destination result afterward; `test_m6_choch.py` covers
  sent, failed, unconfigured, and credential-safe persistence. `m16_runner.py`
  and Telegram destination behaviour are unchanged by the report renderer.

## 10. Evidence

**Historical M16-only dry run** (not the combined current total):

Dry run reproducing §2–§5 against `state16.json` for 2026-12-29: 101 entry
signals, 0 skipped by the 2% cap (widest risk 1.15%), 1 ambiguous candle,
peak concurrency 46 at 10:55. Widest risk being 1.15% means the cap is inert in
practice and acts only as a guard — worth keeping, not worth tuning.

With the money model and both stop plans applied, 29/12 reads:

| plan | stop | rule | n | mean R | gross ₹ | friction ₹ | net ₹ |
|---|---|---|---|---|---|---|---|
| A | candle extreme 0.38% | SL | 101 | −0.12 | −6,621 | −18,710 | −25,331 |
| A | | T1 (1:2) | 101 | −0.15 | −6,066 | −18,719 | −24,785 |
| A | | EMA9 | 101 | −0.08 | — | — | — |
| B | 5-bar swing 0.59% | SL | 101 | −0.21 | −10,784 | −18,704 | −29,488 |
| B | | T1 (1:2) | 101 | −0.08 | **+5,940** | −18,708 | **−12,768** |
| B | | EMA9 | 101 | −0.12 | — | — | — |
| — | shared | EOD (no stop) | 101 | −0.38 | −28,806 | −18,695 | −47,501 |

Three things in that table matter more than the ranking they produce:

1. **Friction is ₹18,700 whatever the rule** — it depends on trade count, not on
   skill. It is 2.04× the gross P&L of the best stop-dependent rule. No stream
   clears its own costs on the full-signal book at 101 signals a day.
2. **`B-T1` is the only cell with positive gross ₹ (+5,940) and it still shows a
   negative mean R (−0.08).** A few wide-stop trades carry the rupee total while
   the typical trade loses. Printing ₹ without R would call that the best
   strategy; printing R without ₹ would call it a loser. Both are required.
3. **The EMA9 trail earns +0.04R on plan A and +0.09R on plan B** (§5.5) — it is
   no longer inert, which it was under EMA15.

Per-stream, plan A `A-EMA9`: `BOS` **+0.51R** (n=36), `3DIP` −0.41R (n=41),
`PB_EMA` −0.61R (n=19), `PB_OPT` −0.41R (n=5). Under plan B the same streams
are BOS +0.23R, 3DIP −0.27R, PB_EMA −0.55R, PB_OPT −0.21R — BOS is the only
positive stream under either stop, and it gives back nearly half its R when the
stop is widened to the 5-bar swing.

The engine's job is to make all of that visible, not to pick a winner on one
day.

## 11. Proposed additions — not agreed, recommended

Four things the dry run says are worth more than the layout choices:

1. ~~A third stop plan (C, fractal pivot).~~ **Withdrawn.** Measured, not
   guessed: the pivot ranks the streams identically to the 5-bar swing (+0.22R
   vs +0.23R for BOS), breaches the 2% cap twice, and is tighter than plan A in
   30 of 101 cases. It adds a definition and drops trades without changing a
   conclusion. Two plans are enough.

   What the measurement *did* settle: the stream order is **identical under all
   three stops** — BOS first, then PB_OPT ≈ 3DIP, PB_EMA last. Only the
   magnitude moves; BOS gives back half its edge when the stop widens. So the
   header should say "ranking is stop-independent, magnitude is not" rather than
   the stop-dependence warning proposed earlier.
2. **Break-even edge printed per stream.** Friction is ~0.19R per trade, so any
   stream whose gross edge is below that is dead before it starts. Each stream
   gets "must average > +0.19R gross to be tradeable" beside its mean R.
3. **Friction in R, not only ₹.** ₹185.90 is unreadable against a mean R; 0.19R
   is directly comparable to the edge it has to beat.
4. **A stop-dependence flag in the header**: one line stating that the stream
   order holds across both stop plans while the magnitudes do not — measured, so
   it can be stated as fact rather than warned about as risk.

Build order — deliberately risk-averse:

- **Step 1, offline only.** `m16_paper.py` + `test_m16_paper.py`, backfill the 11
  gold-set days, render the PDF from the JSONL. No hook in `finish()`, no
  delivery, nothing that can touch `eod_done` or the red M16 state.
- **Step 2, after the PDF has been read once.** Wire the EOD append and the
  non-fatal delivery ledger.

## 12. The decision protocol — how any of this gets called "best"

A grid of 5 streams × 6 stops × 4 exits × 2 cohorts × 2 books produces 960
numbers. Eyeballing the biggest one is how people talk themselves into a
strategy. So the report does not present a leaderboard; it presents a **verdict
per question**, with the evidence for the verdict attached.

### 12.1 Three questions, one axis at a time

Never vary two axes together — the interaction is unmeasurable at this sample
size. Each question is answered with everything else held at the incumbent:

| question | varies | held fixed |
|---|---|---|
| **Which entry model?** | stream (BOS / CHoCH / PB_EMA / PB_OPT / 3DIP) | stop = A, target = 1:2, exit = EMA9 |
| **Which stop?** | the six plans, entries pooled across streams | target = 1:2, exit = EMA9 |
| **Which target?** | *cannot be asked while the target is pinned at 1:2* (§5.6) | — |

The third line is a real limitation, not a formality: fixing the target at 1:2
makes the target question unanswerable. The rule as traded stays 1:2; the ladder
(0.5R / 1R / 1.5R / 3R) is recorded as a **diagnostic column that never ranks
anything**, so the question can be answered later without weakening discipline
in the meantime.

### 12.2 Compare paired, never side-by-side

The same trade under two rules removes the market from the comparison. The
current combined simulated book (116 rows, one session) gives these within-day
diagnostics; they are not day-clustered verdicts:

| comparison | ΔR per trade | 95% CI | z | verdict |
|---|---|---|---|---|
| A+ absorb vs A | +0.026 | [+0.001, +0.050] | +2.06 | **UNDECIDED — one day** |
| C+ absorb vs C | +0.026 | [−0.010, +0.063] | +1.41 | **UNDECIDED — one day** |
| B+ absorb vs B | +0.012 | [−0.005, +0.029] | +1.42 | **UNDECIDED — one day** |
| C vs A | +0.036 | [+0.013, +0.059] | +3.11 | **UNDECIDED — one day** |
| C+ vs A+ | +0.037 | [+0.003, +0.071] | +2.13 | **UNDECIDED — one day** |

A within-day interval clearing zero does not satisfy §12.4: there is still only
one session, and the report's intervals are understated by clustering. The PDF
recomputes §9 from the supplied states rather than copying this historical
table. The earlier M16-only paired example is retained only as design history.

### 12.3 How many sessions until it is decidable

Two effects fight against you:

- **Effect size.** Deciding a 0.05R difference needs ~770 paired trades (~9
  sessions at 82–116/day); a 0.03R difference needs ~2,100 (~23 sessions).
- **Clustering.** The combined simulated book has 116 rows, 96 distinct entry
  candles, 82 symbols and **21 distinct five-minute entry times** (09:40–11:20).
  Entry times are a clustering diagnostic, not a formal count of independent
  bets. Trades sharing a bar are one market move wearing several tickers, so the
  effective sample must be estimated with day/time clustering; it is not 116
  independent bets. The historical M16-only diagnostic was 20 entry times and 74
  symbols before M6 was added.

Realistic answer: **6–10 weeks of sessions** before a 0.05R difference separates
from noise, and the 60-session history store is what makes that possible at all.
Any conclusion drawn from three days is a coin flip with a story attached.

### 12.4 The verdict rule, fixed in advance

Declared before the data arrives, so it cannot be bent afterwards:

| verdict | condition |
|---|---|
| **DECIDED** | day-clustered 95% CI of ΔR excludes 0 **and** the sign holds on ≥70% of days |
| **LEANING** | CI includes 0 but the sign holds on ≥60% of days, with ≥20 days |
| **UNDECIDED** | anything else — the default, and the expected state for the first month |

Two guards on top:

- **Plateau, not a peak.** A stop that wins at 0.5 ATR and loses at 0.4 and 0.6
  is noise. The winning parameter must survive a sweep of ±20% to count.
- **Parsimony.** If two rules are inside each other's CI, report the simpler one
  as the lead and say so. Extra parameters must buy a measurable effect.

### 12.5 What the reader sees

At the top of every PDF, three lines and a date:

```
ENTRY   BOS            ΔR +0.41  CI [-0.09,+0.91]  z=1.61  UNDECIDED  (n=17 days)
STOP    C + absorb     ΔR +0.08  CI [-0.04,+0.19]  z=1.34  UNDECIDED  (n=17 days)
TARGET  pinned 1:2     ladder recorded, never ranked
DATA    1,742 trades   effective independent bets ~22/day   6 of 45 days for a verdict
```

No stream gets called "best" until its CI separates. Until then the report's job
is to say **"still undecided, current lead X by Y.R"** — and to stop anyone,
including the person reading it at 15:30 after a good day, from promoting a
one-day leader into a rule.
