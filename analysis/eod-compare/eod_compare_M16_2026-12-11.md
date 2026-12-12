# M16 EOD factor comparison — 2026-12-11

9 alerts delivered · 8 entries · 8 distinct entry positions · 1 follow-up/risk updates.

Every factor the scheme records for each delivered alert, one row each, in delivery order. A row marked `RISK-UPDATE` is a follow-up on a position already alerted, not a new entry.

| Time | Symbol | Side | MsgType | Rank | Entry | Coverage | Conv | Breakout | Combo | Gates | Sec | Srank | Slope15 | >70 | SectorPersist | SecGate | OI% | OIscore | Vol | Flow | Struct | Mover | Mv% | Own | MvSnap | MvSnapAll | MvChg% | R% | Ext% | Flags | Ema9Trail | Exit | W/L |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 09:46 | KARURVYSYA | SELL | ENTRY | 2/8 | 328.90 | 75 | 0.432 | RUNNING_BREAK | 0.256 | sector:block movers:pass | BANK | 11 | 4.11 | 1 | 37.86 | block | 6.80 | 13.6 | 0.0 | 28.7 | 65.8 | 14/20 | -1.95 | NSE | 10/10 | 73/75 | -0.56 | 1.288 | 0.05 | EARLY | 11:55 | 11:55 | WIN |
| 09:56 | M&M | BUY | ENTRY | 3/14 | 3459.00 | 75 | 0.452 | RUNNING_BREAK | 0.330 | sector:pass movers:pass | AUTO | 2 | 14.73 | 3 | 75.65 | pass | 0.46 | 3.1 | 0.0 | 91.3 | 96.2 | 12/20 | 1.16 | NSE | 0/10 | 54/75 | 1.28 | 0.769 | 0.18 | EARLY | 10:10 | 10:10 | LOSS |
| 10:01 | MAHABANK | SELL | ENTRY | 4/8 | 102.70 | 75 | 0.367 | RUNNING_BREAK | 0.279 | sector:block movers:pass | BANK | 12 | 3.96 | 3 | 41.82 | block | 0.39 | 0.8 | 0.0 | 88.2 | 85.5 | 12/20 | -2.09 | NSE | 0/10 | 31/75 | -3.26 | 1.782 | 0.23 | EXTENDED,EARLY | 10:45 | 10:45 | LOSS |
| 10:07 | NTPC | BUY | ENTRY | 1/6 | 321.25 | 75 | 0.569 | RUNNING_BREAK | 0.246 | sector:block movers:pass | ENE | 11 | 6.28 | 2 | 32.50 | block | 0.74 | 4.9 | 0.0 | 42.7 | 96.9 | 2/20 | 2.07 | NSE | 9/10 | 74/75 | -0.29 | 2.262 | 0.03 | EARLY | 10:50 | 10:50 | LOSS |
| 10:10 | NTPC | BUY | RISK-UPDATE | 1/6 | 320.60 | 75 | 0.469 | CLOSE_FAILED | 0.271 | sector:unknown movers:pass | ENE | 11 | 6.28 | 2 | 32.50 | unknown | 0.74 | 4.9 | 0.0 | 42.7 | 96.9 | 2/20 | 2.44 | NSE | 9/10 | 74/75 | -0.29 | 2.262 | -0.17 | EARLY | 10:50 | 10:50 | LOSS |
| 10:20 | ADANIGREEN | SELL | ENTRY | 2/6 | 1154.60 | 75 | 0.556 | DIRECT_BOS_CONFIRMED | 0.433 | sector:unknown movers:pass | GREEN | 3 | -4.22 | 4 | 77.40 | unknown | 2.93 | 5.9 | 0.0 | 71.8 | 100.0 | 12/20 | -2.62 | NSE | 10/10 | 73/75 | 0.51 | 0.992 | 0.01 |  | 11:40 | 11:40 | WIN |
| 10:20 | GVT&D | SELL | ENTRY |  | 4141.50 | 75 | 0.504 | DIRECT_BOS_CONFIRMED | 0.472 | sector:unknown movers:pass | CAPGOODS | 7 | 10.70 | 4 | 56.41 | unknown | 7.20 | 14.4 | 0.0 | 68.4 | 96.1 | 4/20 | -4.26 | NSE | 10/10 | 75/75 | 0.07 | 0.921 | 0.28 | EXTENDED | 11:50 | 11:50 | WIN |
| 10:40 | PIIND | SELL | ENTRY | 4/9 | 1548.40 | 75 | 0.521 | DIRECT_BOS_CONFIRMED | 0.399 | sector:unknown movers:pass | CHEMICALS | 10 | 13.50 | 6 | 68.23 | unknown | 2.06 | 4.1 | 0.0 | 77.5 | 91.7 | 13/20 | -2.58 | NSE | 10/10 | 75/75 | 0.99 | 0.463 | 0.03 |  | 11:15 | 11:15 | LOSS |
| 10:40 | COROMANDEL | SELL | ENTRY | 1/9 | 1979.90 | 75 | 0.483 | DIRECT_BOS_CONFIRMED | 0.373 | sector:unknown movers:pass | CHEMICALS | 10 | 13.50 | 6 | 68.23 | unknown | 7.47 | 14.9 | 0.0 | 71.9 | 95.8 | 16/20 | -2.18 | NSE | 10/10 | 21/75 | 0.19 | 0.826 | 0.07 |  | 11:00 | 11:00 | LOSS |

## How to read the columns

- **Rank** — the stock's rank inside its own sector for this side, as the scanner scored it at the alert. **Srank** — the sector board's own rank among all boards. They answer different questions and are not supposed to agree.
- **A blank Rank is a fact, not a gap.** The scanner removes a stock from its own sector ranking when it gapped or moved more than `BIG_MOVE_PCT` (2%) without two follow-through closes, so a stock that entered on a 4% move genuinely had no rank that candle. GVT&D on 2026-12-11 is the example: 8 SELL peers, it is not one of them.
- **Conv / Combo** — Conv and Combo are the 0-1 scores: conviction averages sector persistence, mover rank, OI and breakout freshness; combo averages directional day change, persist_bull and OI. The stored *rank* is always '1 of N' because only the pending outbox is ever ranked, so the score is reported instead of a rank that carries no information. Only alerts that were pending at scoring time carry them; a blank means not scored, never zero.
- **MvSnap / MvSnapAll / MvChg%** — MvSnap counts only the recorded exchange tape (the last ten candles of the session), so a morning entry scores against that window. MvSnapAll rebuilds the top-20 membership for the whole session from our own bars; against the real tape on 2026-12-11 it agreed on 50% of top-20 membership and 2% of exact rank, so treat it as context. MvChg% is the signed move from the first snap to the last, positive when price kept moving in the trade's direction.
- **Vol** — Vol is the log-normalised sub-score (0-100) in force from the 2026-12-12 session. Values recorded before that fix are on a different scale and must not be compared with these.
- **Ext%** — the entry price beyond the BOS, signed for the trade direction. Above +0.20% the alert text itself warns EXTENDED, which is the `EXTENDED` flag here.
- **Ema9Trail / Exit / W/L** — the first close through EMA9 after the entry bar. WIN or LOSS is the sign of that exit against the entry price; HOLD means no close broke the EMA before the recorded bars ended. The exit is a close, not a fill, so treat it as the rule's verdict and not as a tradable P&L.
- **SectorPersist** — the board's persistence score for this direction (persist_bull for BUY, persist_bear for SELL) as recorded at alert time.
- **Coverage** — recorded 5-minute bars for that symbol that day, so you can see whether the trail verdict rests on a full session or a stub.
