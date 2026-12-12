# M16 EOD factor comparison — every alert, every factor, one table

**What it is.** One row per alert that actually reached the bot, with every factor
the scheme records in its own column, so factors can be compared side by side
across a day and across days instead of re-reading the activity text by hand.

**Why it exists.** The Task 14/14b reports answered one question each: "which
trail was best" and "what did the alerted trades do". Neither let a factor be
compared against another factor on the same trade. This sheet is that view.

**Status.** Additive and read-only. Nothing in the alert path imports it, and it
runs only after every alert for the day has been sent.

---

## 1. What counts as an alert

This was the first thing that had to be settled, and the first version of this
report got it wrong.

`event['live']` is **not** the delivered set. It only means "not suppressed at
emit". Two things break the shortcut in opposite directions:

* a message can be **delivered with `live=False`** — a follow-up on a position
  already alerted. On 2026-12-09 sixteen messages went out that way;
* a delivered message can be **`CLOSE_FAILED`** — the candle closed back through
  EMA9/10 after a running break. NTPC on 2026-12-11 is exactly this.

The only definition that matches the operator's phone is the **delivery ledger**:
`status == 'sent'`, or a `'sent'` value in `deliveries`. The operator said nine
alerts arrived on 2026-12-11; the ledger says nine. Checked, and adopted.

| Day | Delivered alerts | Entries | Distinct entry positions |
|---|---|---|---|
| 2026-12-09 | 27 | 26 | 26 |
| 2026-12-10 | 2 | 2 | 2 |
| 2026-12-11 | **9** | 8 | 8 |

The 12-11 nine, for the record — this is the sheet's first column set:

```
09:46 KARURVYSYA  SELL  RUNNING_BREAK
09:56 M&M         BUY   RUNNING_BREAK
10:01 MAHABANK    SELL  RUNNING_BREAK
10:07 NTPC        BUY   RUNNING_BREAK
10:10 NTPC        BUY   CLOSE_FAILED      <- risk update, labelled RISK-UPDATE
10:20 ADANIGREEN  SELL  DIRECT_BOS_CONFIRMED
10:20 GVT&D       SELL  DIRECT_BOS_CONFIRMED
10:40 PIIND       SELL  DIRECT_BOS_CONFIRMED
10:40 COROMANDEL  SELL  DIRECT_BOS_CONFIRMED
```

A `MsgType` column separates `ENTRY` from `RISK-UPDATE` so a follow-up is never
mistaken for a fresh entry, and the header states both counts.

## 2. The columns

| Column | Source |
|---|---|
| `Time`, `Symbol`, `Side`, `MsgType` | event `observed`, `symbol`, `side`, `kind` |
| `Rank` | stock rank **inside its sector** for this side, recomputed at the alert's own candle |
| `Srank` | the sector **board's** rank among all boards, from the recorded gate |
| `Entry`, `Coverage` | event `price`; recorded 5-minute bars that day |
| `Conv`, `Combo` | `conviction_score`, `best_combo_score` (0-1), as attached at alert time |
| `Breakout` | event `kind` |
| `Gates` | `sector_gate.status` + `movers_gate.action` |
| `Sec`, `Slope15`, `>70`, `SectorPersist`, `SecGate` | `sector_gate.sector`, `.slope15`, `.boards_above70`, `.score`, `.status` |
| `OI%`, `OIscore`, `Vol`, `Flow`, `Struct` | `edge_detail.oi_pct` (signed % change since the previous close); `edge_signals` for the score and the other three |
| `Mover`, `Mv%`, `Own` | `movers.rank`/`.of`, `.per_change`, `.source` |
| `MvSnap` | candles on the **recorded exchange tape** |
| `MvSnapAll` | candles on a **full-session rebuild** from our own bars |
| `MvChg%` | signed move from the first snap to the last |
| `R%` | `rally.progress_pct` |
| `Ext%` | entry beyond BOS, signed for the direction |
| `Flags` | `EXTENDED`, `EARLY`, `UNDERCUT`, `LATE` — the alert text's own warnings |
| `Ema9Trail`, `Exit`, `W/L` | first close through EMA9 after the entry bar |

### OI% is not OIscore

`OI%` is the signed **% change in open interest since the previous close** — the
number NSE publishes in its own Change-in-Open-Interest table, so a reader can
check it against the exchange. `OIscore` is the internal 0-100 sub-score that
still feeds conviction; it is `min(|OI%|, 15) / 15 * 100`, cut to 30% when the
reading is judged opposed to the side. It is kept in the sheet, labelled
separately, because it is an *input*, not a quantity worth reading.

The two can never be compared across columns: on 12-11 PIIND showed 2.06% at its
10:40 alert and finished the session at **+62.62%**. The alert reads a
**point in time**; NSE's table reads the **close**. Both are correct, they answer
different questions. Days recorded before 2026-12-12 carry no raw `oi_pct`, so
`OI%` is rebuilt from the score under the rule that produced it — and a rebuilt
±15.00 means "15% or more", not a precise figure.

### Rank is not Srank

They are different questions and are not supposed to agree. On 12-11, NTPC was
**rank 1 of 6** inside its sector for BUY while its sector, ENE, was only
**rank 11** among boards. KARURVYSYA was 2 of 8 in BANK while BANK was rank 11.

`Rank` is recomputed at **that alert's own candle**, never at the end of the day:
scoring a 09:46 alert against the 15:25 board would leak the whole session into
the reading.

### A blank Rank is a fact, not a gap

`m6_runner.rank_sector_stocks` removes a stock from its own sector ranking when it
gapped or moved more than `BIG_MOVE_PCT` (2%) without two follow-through closes.
So a stock that entered on a 4% move genuinely had no rank that candle.

GVT\&D on 12-11 is the example: 8 SELL peers in CAPGOODS, and it is not one of
them, because it was down 4.26% at the entry. The blank reproduces the scanner's
own decision rather than papering over it.

The same rule governs `MvSnapAll` and `MvChg%`: when no previous close is
recorded they are **blank, never `0/75`**. A zero would read as "never on the
list" when the truth is "not measured".

## 3. The two mover-persistence columns, and why both

The operator asked for "most numbers of snaps" and "from the first snap, stock
should rally in the same direction, continues increasing/decreasing price value in
rally direction". Both are delivered:

* **`MvSnap`** — exact, but the movers tape only covers the **last ten candles**
  (14:25-15:10). A 09:46 entry scores against a window it was never in. M&M reads
  `0/10` here and that is honest: it left the gainers list long before 14:25.
* **`MvSnapAll`** — full session, rebuilt from our own bars, top 20 each side by
  change against the previous close. Measured against the real exchange tape on
  12-11 it agreed on **50% of top-20 membership** and **2% of exact rank**. So it
  is context, not evidence, and the header says so on every sheet.

**`MvChg%`** is the persistence payoff: the signed move from the first snap to the
last, positive when price kept moving in the trade's direction. A SELL that kept
falling scores positive. It uses the exchange's own `per_change` when the symbol is
on the tape and our bars otherwise, so it needs no direction guess.

## 4. What was verified

`Mv%` was checked against the activity text's own alert lines — **8 of 8 match
exactly**:

| Symbol | Sheet | Alert line |
|---|---|---|
| KARURVYSYA | -1.95 | -1.95 |
| M&M | 1.16 | 1.16 |
| MAHABANK | -2.09 | -2.09 |
| NTPC (10:07) | 2.07 | 2.07 |
| ADANIGREEN | -2.62 | -2.62 |
| GVT\&D | -4.26 | -4.26 |
| PIIND | -2.58 | -2.58 |
| COROMANDEL | -2.18 | -2.18 |

The ninth row is NTPC's 10:10 risk update, which correctly carries its own later
`2.44`, matching the 10:10 line rather than the 10:07 one.

Row counts were checked against the delivery ledger for all three days (27/2/9).

## 5. Honest limits

* **`Ema9Trail` / `W/L` is a rule verdict, not a P&L.** The exit is a *close*
  through EMA9, not a fill, and there are no costs. Read the win/loss split as
  "how often the trail rule finished positive", nothing more.
* **Unverifiable is not held.** If the bars carry no EMA at all, `W/L` is blank.
  The continuation rule fails closed on missing EMA data, so reporting `HOLD`
  there would claim the trail held when it could not be checked.
* **Conviction and combo are scores, not ranks.** The stored ranks are always
  "1 of N" because only the pending outbox is ever ranked — that is a recording
  defect, not a finding. The 0-1 score is reported instead. A blank means *not
  scored*, never zero, and only 12 of 104 events on 12-11 carry them.
* **`Vol` scale break.** `Vol` is the log-normalised sub-score introduced after
  the 12-11 `Vol 0` fix. Values recorded before the 2026-12-12 session are on a
  different scale and must not be compared with these.
* **`R%` is a rally-quality reading at signal time**, not a return.

## 6. Where it runs, and what it cannot break

* `m16_runner.finish()` calls `deliver_eod_compare()` after the audit TXT/PDF, the
  telemetry, the movers tape and the edge tape — i.e. after every alert is sent.
* It writes `reports/M16/eod_compare_M16_<date>.md` and `.csv`, sends both to
  Telegram on its own delivery ledger (`eod_compare_deliveries`,
  `eod_compare_csv_deliveries`), uploads them as a workflow artifact and commits
  them with the other EOD documents.
* It is its own retry ledger: a failure there cannot take the audit documents
  down, and cannot mark the day done.
* `python m16_eod_compare.py <date>` rebuilds any day by hand from the saved
  state.

Three guards prove the isolation, in `test_m16_eod_compare.IsolationTests`:

1. no signal-path module (`m16_model`, `m16_sector`, `m16_movers`, `m16_edge`,
   `m16_conviction`) references it at all;
2. `m16_runner` references it **only inside** `deliver_eod_compare()`, never at
   module level, so importing the runner for a live session does not pull it in;
3. `finish()` is the only caller and `eod_done` is gated on its result, so it
   cannot run before delivery or twice in a day.

## 7. Test results

**17/17 suites, 547 tests, exit 0** via `./m16_regressions.sh`.
`test_m16_eod_compare` contributes 31, including two that caught real bugs during
development:

* a bar with no EMA was reported as `HOLD` (claims the trail held when it could
  not be verified) — now blank;
* `MvSnapAll` rendered `0/75` with no previous close — now blank.

Adding the module also surfaced a latent staleness in the readiness guard, which
hardcoded "the suite has 10" modules. It now derives the count from the suite on
disk, so adding a test module no longer requires editing the guard.
