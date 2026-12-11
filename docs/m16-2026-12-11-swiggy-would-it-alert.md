# Would SWIGGY have alerted at 09:50–09:55 on 2026-12-11?

Short answer: **yes, at 09:50, on BUY-EX — and the alert would have been sent
about one minute later.** Every gate passes. The one thing that changes with the
label rename is the *name in the message*, not whether it is sent.

Verified against `main` @ `c2e74b1` (PR #135 merged) using the live code path
`m16_runner.analyze()` → `m16_runner.apply()` → `m16_model.seed()` /
`direct_original_bos()` / `emit()`.

## 1. The label: identical for 09:50 and 09:55

| signal bar (09:15–09:55) | `scan_code` | `scan_labels` |
|---|---|---|
| 09:30 | 90 ENTRY BUY | *(none — measurement code only)* |
| **09:50** | **101 BUY-EX** | `BUY-EX, BUY-EX17, BUY-REVERSAL2, BUY-REVERSAL3, BUY-EX11` |

The exception flags are set on the **09:50 bar**, so 09:50 is the only
breakout bar. 09:55 carries no new entry label — Pine's labels are still visible
over the 09:50–09:55 candles because `plotshape` draws them under the bar, which
is how the TradingView screenshot reads. There is no 09:55 alert to lose.

The 09:30 `ENTRY BUY` (code 90) is **not** a Pine label — `plotshape(entry_buy_today,
text="BUY")` is commented out at line 369 of `Indicator.txt`. It remains a
port-only measurement code so M16 can see the 09:45 breakout window.

## 2. A setup is created — `seed()` no longer skips it

```
setups: 1
  BUY BUY-EX @ 09:50  phase=confirmed
  bos=198.15  price=199.08  direct_kind=SWING_BOS
signal_audit: ('09:50', 101, 'BUY-EX', 'confirmed',
               'original signal confirmed directly on BOS')
```

`m16_model.seed()` accepts every final chart code in `{80,280}` or
`101–112` / `201–220`. Code 101 was always in that set, so the rename did not
change acceptance — but this is what proves the setup is real rather than a
phantom label.

Note the sequence is **direct**: the 09:50 label *is* the first break of the
prior 5-bar swing (198.15). There is no pullback phase to wait for, which is why
the alert lands on the label bar rather than several candles later.

## 3. Every gate passes

| gate | verdict at the alert moment |
|---|---|
| seed window (`t+5m ≤ 11:00`) | pass — 09:50 |
| EMA9/10 hold on the label close | pass — 199.08 vs EMA9 194.66 |
| `direct_original_bos` | pass — BOS 198.15 cleared |
| **sector gate** | **pass** — NEWAGE `persist_bull` 84.14, **rank 1 of 30** |
| **movers gate** | **pass** — see §4 |
| non-F&O block | n/a — SWIGGY is F&O (id 27066) |
| movers/list unavailable | not triggered — the list was live at 09:50 |

### Sector board timing, exact

The sector gate needs `board.close == now.floor('5min')`. At candle-close the
board for that same candle is not published yet, so the decision is `unknown`
for up to ~30 s and `pass` once the worker publishes:

```
now 09:55  → unknown (board 09:50, score 76.53, rank 1)
now 09:56  → pass    (board 09:55, score 84.14, rank 1)
now 10:00  → unknown (board 09:55)
now 10:01  → pass    (board 10:00, score 85.95, rank 1)
```

`wait_sector` deliberately holds a timely close candidate until the board
arrives, which is the designed ~1-minute delay. **Net effect: alert arrives
around 09:56 for a 09:50 signal.**

## 4. Movers gate — `pass`, so delivery-mode never matters

I could not read SWIGGY's live rank at 09:50 directly: the movers telemetry tape
only records 14:25–15:10. Two independent checks settle it:

**a) Reconstructed F&O gainers board** from the recorded bars and the true
12-10 close (193.58), across all 216 F&O names:

| time | SWIGGY day % | reconstructed rank |
|---|---|---|
| 09:50 | +2.84% | **#2 of 216** (behind FORCEMOT +3.02%) |
| 09:55 | +3.26% | **#1 of 216** |

The recorded feed agrees with this reconstruction in size (board = 20 rows, same
as every recorded board that day) and in magnitude — SWIGGY was #1 of 20 on
`F&O.gainers` at 14:25 with +12.06%. A name that tops the board at +12% was
already near the top at +2.8% in a session whose best F&O gainer at 09:50 was
+3.02%.

**b) Direct comparison against what the feed actually accepted** in the same
window: at 09:45 the NSE board passed GODREJCP at **rank 16 of 20** with
**+1.09%**. SWIGGY's +2.84% is more than double that, on the same board.

So under `M16_MOVERS_GATE=gate` (production) the action is **`pass`, not
`block_unchecked`** — the list was available (`status=OK`, source NSE) at that
moment, so the unavailable-list policy never comes into play.

If the list *had* been unavailable, production's
`M16_MOVERS_GATE_UNAVAILABLE=block` would have suppressed the entry. That is the
still-unanswered config question from earlier: any movers-feed hiccup becomes a
silent hard block.

## 5. End-to-end result

With the sector board present and the movers gate off (to isolate the rest):

```
events: 1
  kind=DIRECT_BOS_CONFIRMED  LIVE=True  bar=09:50  price=199.08
outbox (alerts queued): 1
```

With the movers gate at production `gate` and the list available, `pass` keeps
`LIVE=True`. **An alert would have been queued and sent, ~09:56.**

## 6. What the rename actually changed for this trade

The message text. Before the fix, code 101 maps to `BUY-EX` in both cases, so
SWIGGY's alert headline is **unchanged — still `BUY-EX`**. The four renamed
labels (103/104/106/108 → BUY-REVERSAL1/2/3/9) would only appear as the leading
label if one of *those* were the highest-priority code on the bar.

Verified: M16 still reads `res.iloc[-1]["scan_code"]` only
(`m16_runner.py:619-623`); the new `scan_labels` column is **not** consumed by
M16 yet. So simultaneous labels are currently an audit/analysis asset, not an
alert-path change. If you want the alert body to list all five labels the chart
painted (`BUY-EX, BUY-EX17, BUY-REVERSAL2, BUY-REVERSAL3, BUY-EX11`), that is a
small follow-up in `analyze()` — say the word.

## Reproduce

```python
import pandas as pd, m16_runner as M
bars  = <SWIGGY 12-11 bars, normalize()ed>
cache = dict(ok=True, eng_hist=<12-10 bars on tz-aware dt>,
             yd=<12-10 bars>, prev_close=193.58, last_day='2026-12-10')
M.analyze(('SWIGGY', bars, cache, None,
           pd.Timestamp('2026-12-11 09:55:10', tz='Asia/Kolkata')))
# → [('09:30', 90, 'ENTRY BUY'), ('09:50', 101, 'BUY-EX')]
```

Caveat carried from the earlier investigation: this all depends on a **fresh**
prior-day history. With a stale history (last bar 12-09, prev_close 183.00)
`cond19` fails and the label disappears entirely:

| prior history | prev_close | labels |
|---|---|---|
| ends 12-10 | 193.58 | 09:30 `90`, 09:50 `101` |
| 2 days, ends 12-10 | 193.58 | 09:30 `90`, 09:50 `101` |
| ends 12-09 (stale) | 183.00 | **none** |

Since production recorded no SWIGGY label at all on 12-11, a stale/mis-set
history file is still the leading explanation for the original miss — and the
audit still does not record `last_day` / `prev_close` per symbol, which is why
that could not be proven. That gap is unfixed.
