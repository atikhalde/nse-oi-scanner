# M16 EOD factor comparison — 2026-12-10

2 alerts delivered · 2 entries · 2 distinct entry positions · 0 follow-up/risk updates.

OI: 2 of 2 alerts carried a reading · 2 rising / 0 falling · widest ADANIPOWER +3.90%

Every factor the scheme records for each delivered alert, one row each, in delivery order. A row marked `RISK-UPDATE` is a follow-up on a position already alerted, not a new entry.

| Time | Symbol | Side | MsgType | Rank | Entry | Coverage | Conv | Breakout | Combo | Gates | Sec | Srank | Slope15 | >70 | SectorPersist | SecGate | OI% | OIscore | Vol | Flow | Struct | Mover | Mv% | Own | MvSnap | MvSnapAll | MvChg% | R% | Ext% | Flags | Ema9Trail | Exit | W/L |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 10:50 | ADANIPOWER | BUY | ENTRY | 1/10 | 192.74 | 75 | 0.518 | CLOSE_ONLY | 0.384 | sector:unknown movers:pass | ENE | 14 |  | 0 | 21.10 | unknown | 3.90 | 26.0 | 0.0 | 17.4 | 53.9 | 1/20 | 3.40 | NSE | 49/10 | 74/75 | -0.78 | 1.970 | 0.23 | EXTENDED,UNDERCUT | 11:00 | 11:00 | LOSS |
| 10:55 | HYUNDAI | BUY | ENTRY | 2/16 | 1969.00 | 75 | 0.370 | DIRECT_BOS_CONFIRMED | 0.302 | sector:unknown movers:pass | AUTO | 1 |  | 0 | 62.14 | unknown | 0.14 | 0.9 | 0.0 | 72.2 | 88.1 | 16/20 | 1.38 | NSE | 20/10 | 2/75 | -0.40 | 0.500 | 0.13 |  | 11:15 | 11:15 | LOSS |

## How to read the columns

- **Rank** — the stock's rank inside its own sector for this side, as the scanner scored it at the alert. **Srank** — the sector board's own rank among all boards. They answer different questions and are not supposed to agree.
- **A blank Rank is a fact, not a gap.** The scanner removes a stock from its own sector ranking when it gapped or moved more than `BIG_MOVE_PCT` (2%) without two follow-through closes, so a stock that entered on a 4% move genuinely had no rank that candle. GVT&D on 2026-12-11 is the example: 8 SELL peers, it is not one of them.
- **Conv / Combo** — Conv and Combo are the 0-1 scores: conviction averages sector persistence, mover rank, OI and breakout freshness; combo averages directional day change, persist_bull and OI. The stored *rank* is always '1 of N' because only the pending outbox is ever ranked, so the score is reported instead of a rank that carries no information. Only alerts that were pending at scoring time carry them; a blank means not scored, never zero.
- **MvSnap / MvSnapAll / MvChg%** — MvSnap counts only the recorded exchange tape (the last ten candles of the session), so a morning entry scores against that window. MvSnapAll rebuilds the top-20 membership for the whole session from our own bars; against the real tape on 2026-12-11 it agreed on 50% of top-20 membership and 2% of exact rank, so treat it as context. MvChg% is the signed move from the first snap to the last, positive when price kept moving in the trade's direction.
- **Vol** — Vol is the log-normalised sub-score (0-100) in force from the 2026-12-12 session. Values recorded before that fix are on a different scale and must not be compared with these.
- **Ext%** — the entry price beyond the BOS, signed for the trade direction. Above +0.20% the alert text itself warns EXTENDED, which is the `EXTENDED` flag here.
- **Ema9Trail / Exit / W/L** — the first close through EMA9 after the entry bar. WIN or LOSS is the sign of that exit against the entry price; HOLD means no close broke the EMA before the recorded bars ended. The exit is a close, not a fill, so treat it as the rule's verdict and not as a tradable P&L.
- **OI% / OIscore** — `OI%` is the signed change in open interest since the previous close, the number NSE publishes, so it can be checked against the exchange's own table. It is a **point-in-time** reading at the alert's candle, not the close: PIIND read 2.06% at its 10:40 alert and finished the session at +62.62%. Both are correct and they are not comparable. `OIscore` is the internal 0-100 sub-score (min(|OI%|,15)/15*100, cut to 30% when opposed) kept because it is an input to conviction — it is not a quantity to read. Days before 2026-12-12 carry no raw figure, so `OI%` is rebuilt from the score under the rule that produced it; a rebuilt ±15.00 means '15% or more'.
- **SectorPersist** — the board's persistence score for this direction (persist_bull for BUY, persist_bear for SELL) as recorded at alert time.
- **Coverage** — recorded 5-minute bars for that symbol that day, so you can see whether the trail verdict rests on a full session or a stub.
