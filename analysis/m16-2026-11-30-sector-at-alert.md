# 30-Nov-2026 — sector score and rank at every alert

Every entry in both 30-Nov lists, joined to the **real M6 sector boards** that were live
that morning (`state16.json`, 39 boards 09:20 → 12:30). Two full tables:

* `analysis/m16-2026-11-30-day-trades-349-by-best-first-bos-sector.md` — the 123 entries the
  fixed first-BOS engine would have alerted (F&O / non-F&O separated, best → worst).
* `analysis/m16-2026-11-30-day-trades-349-by-best-live-sector.md` — the 48 entries that
  actually alerted live that day, same columns.

Both add `sector | score | rank | 15m | >70` to every row.

## What the numbers are

The alert carries the board's **persistence score for its own side** — `persist_bull` on a
BUY, `persist_bear` on a SELL — plus its **rank** against every sector printed on that
board (30 sectors: 17 official index sectors + 13 basket sectors), the **15-minute change**
in that score (three boards back) and the **breadth** (how many sectors were above 70).
That is exactly the line the alert prints: `Sector BANK 41.00 · 15m -2.6 ↓ · rank 9 · 5
sectors above 70`.

The board used is the **most recent one already published when the alert left**
(`m16_sector.decision` filters on the snapshot's `observed` clock, not its candle). Live
alerts that waited up to 60 s for the candle's own board can therefore show the newer
board; both lists here use the same rule, so they compare.

**Validation:** replaying that rule against the 30-Nov live state reproduces the sector
score and rank stored on the alerts themselves for **94 of 94** mappable events (exact to
1e-6). The 7 that cannot be reproduced are PRUDENT and SJVN, which were pruned from the
universe after the session and no longer have a sector, and they are not in either list.

## Coverage

Board known for **120 / 123** entries (first-BOS list) and **47 / 48** (live list). Three
universe sector labels have no board by design — **TEXTILE** (ARVIND), **SHIPPING** (SCI)
and **SUGAR** (BALRAMCHIN) are not among the 30 sectors M6 scores, so those alerts carry
`sector_gate.status = unknown`, exactly as they did live.

## The 15 charts you annotated (first-BOS list)

| symbol | alert | sector | score | rank | 15m | >70 | close |
|---|---|---|---|---|---|---|---|
| MOTHERSON | 10:45:02 | AUTO | 21 | 24/30 | +3.8 | 4 | +5.70 % |
| MUTHOOTFIN | 09:55:02 | FIN | 6 | 26/30 | +1.2 | 0 | +2.67 % |
| MAZDOCK | 10:25:02 | DEF | 83 | 3/30 | +17.7 | 4 | +0.96 % |
| BDL | 09:55:02 | DEF | 57 | 8/30 | +1.2 | 3 | +1.62 % |
| BAJAJ-AUTO | 09:50:02 | AUTO | 14 | 18/30 | −7.6 | 0 | −0.57 % |
| HAL | 10:25:02 | DEF | 83 | 3/30 | +17.7 | 4 | +1.58 % |
| INFY | 11:30:02 | IT | 48 | 14/30 | +7.7 | 7 | +0.44 % |
| COFORGE | 09:55:02 | IT | 44 | 5/30 | +15.5 | 0 | −4.75 % |
| PARAS | 09:50:02 | DEF | 54 | 11/30 | −13.9 | 4 | +3.61 % |
| FIRSTCRY | 09:55:02 | NEWAGE | 58 | 7/30 | +8.4 | 3 | +3.08 % |
| KPIGREEN | 10:05:02 | GREEN | 30 | 12/30 | −6.6 | 0 | +3.31 % |
| THOMASCOOK | 10:10:02 | TRAVEL | 48 | 5/30 | +4.2 | 0 | +1.53 % |
| INTELLECT | 11:55:02 | IT | 6 | 26/30 | −4.3 | 3 | +1.77 % |
| ARVIND | 10:20:02 | TEXTILE | n/a | n/a | n/a | n/a | −1.31 % |
| GLAND | 11:00:02 | PHA | 51 | 12/30 | +4.7 | 5 | +0.64 % |

The three strongest board readings in that set — MAZDOCK and HAL on DEF (83, rank 3,
score +17.7 in 15 min) — were the *smallest* movers of your five; PARAS on the same DEF
board at 54 / rank 11 with the score falling −13.9 made +3.61 %.

## Does the board separate winners on 30-Nov? No.

First-BOS list (120 with a board):

| score at alert | trades | median close | green |
|---|---|---|---|
| <40 | 68 | +0.34 % | 38/68 |
| 40–60 | 31 | +0.37 % | 18/31 |
| 60–70 | 7 | −0.79 % | 1/7 |
| >70 | 14 | −0.20 % | 6/14 |

| rank at alert | trades | median close | green |
|---|---|---|---|
| top-3 | 19 | −0.26 % | 7/19 |
| 4–10 | 31 | −0.01 % | 15/31 |
| 11+ | 70 | +0.43 % | 41/70 |

Live list (47 with a board): score >70 → 11 trades, median −0.13 %, 4 green; rank top-3 →
12 trades, median −0.13 %, 4 green; rank 11+ → 24 trades, median −0.07 %, 12 green.

The old gate's rule (score > 70 **and** top-3 rank) would have kept 14 of 123 trades —
GODREJPROP, PRESTIGE, PNB, UNIONBANK, HAL, MAZDOCK, COCHINSHIP, APOLLOHOSP, BANKBARODA,
SOBHA, TATACHEM, MTARTECH, and two more — for a median −0.20 % and 6/14 green, while
deleting the bulk of the day's best trades (MOTHERSON +5.70 %, URBANCO +5.09 %, KARURVYSYA
+5.01 %, MANAPPURAM +4.14 % were all rank 17–26). That is why `M16_SECTOR_MODE` stays
`advisory`: the board is printed on every alert as context and never blocks one.

## Reproduce

```
python analysis/m16_trade_table.py 2026-11-30 --sort best --state state16.json --tag live-sector
python analysis/m16_trade_table.py 2026-11-30 --sort best \
       --csv /tmp/final/m16-2026-11-30-trades.csv --state state16.json --tag first-bos-sector
```

(`/tmp/final/m16-2026-11-30-trades.csv` comes from the timed replay in
`analysis/m16-2026-11-30-first-bos-fix.md`.)
