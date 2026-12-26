# PULLBACK_OPT_RECLAIM — all revised trades

**Session 2026-12-24 (IST) · 7 alerts · 1 BUY / 6 SELL · one rule, both sides.**  
Every row is read from `analysis/m16-opt-buy-sweep.json` (the sweep the live `m16_opt_pullback.evaluate()` now reproduces row for row) and the raw tape in `state16.json`. This is the revised set: each reclaim is measured against its own candle's VWAP, so the three seats that used to be confirmed against a later candle's VWAP are gone. Two seeds are the chart's, not the tape's: `analysis/m16-chart-seeds-2026-12-24.json` replaces the tape's row for VMM and SONACOMS (see the chart-seed section below).

| # | side | symbol | seed | dip | entry | entry px | stop | target | risk % | R:R | leg | exit | exit px | gross R | net R | MFE | MAE | held |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | BUY | **SONACOMS** | 10:15 `BUY-EX` | 10:55 | 11:00 | 977.20 | 969.87 | 984.53 | 0.75 | 1.21 | 40 m | 15:25 **EOD** | 971.75 | -0.74 | -0.91 | +0.58 (11:25) | -0.93 (15:10) | 265 m |
| 2 | SELL | **DMART** | 10:00 `SELL-EX1` | 10:30 | 10:35 | 3,443.10 | 3,468.92 | 3,417.28 | 0.75 | 1.05 | 30 m | 11:45 **TARGET** | 3,417.28 | +1.00 | +0.84 | +1.01 (11:45) | -0.27 (10:40) | 70 m |
| 3 | SELL | **LTM** | 09:30 `SELL-EX3` | 10:50 | 10:55 | 4,123.10 | 4,154.02 | 4,092.18 | 0.75 | 1.42 | 80 m | 11:50 **TARGET** | 4,092.18 | +1.00 | +0.84 | +1.05 (11:50) | -0.55 (11:15) | 55 m |
| 4 | SELL | **MARUTI** | 10:15 `SELL-EX1` | 11:10 | 11:15 | 13,334.00 | 13,434.01 | 13,233.99 | 0.75 | 1.23 | 55 m | 13:30 **TARGET** | 13,233.99 | +1.00 | +0.83 | +1.09 (13:30) | -0.35 (11:20) | 135 m |
| 5 | SELL | **MCX** | 10:40 `NORMAL SELL` | 11:10 | 11:15 | 3,978.90 | 4,008.74 | 3,949.06 | 0.75 | 1.02 | 30 m | 13:00 **TARGET** | 3,949.06 | +1.00 | +0.84 | +1.13 (13:00) | -0.13 (11:25) | 105 m |
| 6 | SELL | **AMBER** | 10:15 `NORMAL SELL` | 11:20 | 11:25 | 6,353.50 | 6,401.15 | 6,305.85 | 0.75 | 1.31 | 65 m | 15:25 **EOD** | 6,343.00 | +0.22 | +0.06 | +0.35 (14:00) | -0.38 (11:35) | 240 m |
| 7 | SELL | **MARICO** | 10:45 `SELL-EX1` | 11:20 | 11:25 | 953.60 | 960.75 | 946.45 | 0.75 | 1.34 | 35 m | 15:25 **EOD** | 953.40 | +0.03 | -0.14 | +0.87 (14:00) | -0.18 (11:25) | 240 m |

## Sides

- **BUY** — 1 trades. Positive on the trade: **0 of 1** before friction, **0 of 1** net. Gross -0.74R, friction 0.16R, net -0.91R (total -0.91R). Exits {'EOD': 1}; mean MFE +0.58R / MAE -0.93R.
- **SELL** — 6 trades. Positive on the trade: **6 of 6** before friction, **5 of 6** net. Gross +0.71R, friction 0.16R, net +0.54R (total +3.26R). Exits {'TARGET': 4, 'EOD': 2}; mean MFE +0.95R / MAE -0.08R.

Both sides added together: **+2.36R net** over the 7 alerts. That is arithmetic on one session, not an expectancy measurement — the long side is the side under review and it lost money here.

## The detail behind each row

### 1. SONACOMS — BUY, long

- **Seed** `BUY-EX` at 10:15 — the label your chart paints on that candle (analysis/m16-chart-seeds-2026-12-24.json), which replaces the tape's reading for SONACOMS; candle close 980.70, side BUY. The alert starts here and nowhere else.
- **Dip** 10:55, extreme 973.10 — 40 minutes from the seed, and the reclaim is the very next candle (11:00), so the gap dip → entry is 5 minutes.
- **Entry** 977.20 at 11:00; the leg's own swing gave 1.21:1, so the whole 0.75% stop was used (natural 0.44%). Session VWAP on that candle 976.55.
- **Stop** 969.87 (0.75%, 7.33 Rs per share), **target** 984.53; size 102 shares for that risk.
- **Exit** 15:25 EOD at 971.75 → -0.74R gross, 0.16R friction, **-0.91R net** after 265 minutes. Best +0.58R at 11:25, worst -0.93R at 15:10.

### 2. DMART — SELL, short

- **Seed** `SELL-EX1` at 10:00 — the engine's own recorded setup `DMART:2026-12-24T10:00:00+05:30:201`, signal close 3,439.00, side SELL. The alert starts here and nowhere else.
- **Dip** 10:30, extreme 3,448.00 — 30 minutes from the seed, and the reclaim is the very next candle (10:35), so the gap dip → entry is 5 minutes.
- **Entry** 3,443.10 at 10:35; the leg's own swing gave 1.05:1, so the whole 0.75% stop was used (natural 0.22%). Session VWAP on that candle 3,448.87.
- **Stop** 3,468.92 (0.75%, 25.82 Rs per share), **target** 3,417.28; size 29 shares for that risk.
- **Exit** 11:45 TARGET at 3,417.28 → +1.00R gross, 0.16R friction, **+0.84R net** after 70 minutes. Best +1.01R at 11:45, worst -0.27R at 10:40.

### 3. LTM — SELL, short

- **Seed** `SELL-EX3` at 09:30 — the engine's own recorded setup `LTM:2026-12-24T09:30:00+05:30:203`, signal close 4,112.00, side SELL. The alert starts here and nowhere else.
- **Dip** 10:50, extreme 4,133.50 — 80 minutes from the seed, and the reclaim is the very next candle (10:55), so the gap dip → entry is 5 minutes.
- **Entry** 4,123.10 at 10:55; the leg's own swing gave 1.42:1, so the whole 0.75% stop was used (natural 0.31%). Session VWAP on that candle 4,127.97.
- **Stop** 4,154.02 (0.75%, 30.92 Rs per share), **target** 4,092.18; size 24 shares for that risk.
- **Exit** 11:50 TARGET at 4,092.18 → +1.00R gross, 0.16R friction, **+0.84R net** after 55 minutes. Best +1.05R at 11:50, worst -0.55R at 11:15.

### 4. MARUTI — SELL, short

- **Seed** `SELL-EX1` at 10:15 — the engine's own recorded setup `MARUTI:2026-12-24T10:15:00+05:30:201`, signal close 13,327.00, side SELL. The alert starts here and nowhere else.
- **Dip** 11:10, extreme 13,350.00 — 55 minutes from the seed, and the reclaim is the very next candle (11:15), so the gap dip → entry is 5 minutes.
- **Entry** 13,334.00 at 11:15; the leg's own swing gave 1.23:1, so the whole 0.75% stop was used (natural 0.21%). Session VWAP on that candle 13,369.08.
- **Stop** 13,434.01 (0.75%, 100.01 Rs per share), **target** 13,233.99; size 7 shares for that risk.
- **Exit** 13:30 TARGET at 13,233.99 → +1.00R gross, 0.17R friction, **+0.83R net** after 135 minutes. Best +1.09R at 13:30, worst -0.35R at 11:20.

### 5. MCX — SELL, short

- **Seed** `NORMAL SELL` at 10:40 — the engine's own recorded setup `MCX:2026-12-24T10:40:00+05:30:280`, signal close 3,979.30, side SELL. The alert starts here and nowhere else.
- **Dip** 11:10, extreme 3,983.00 — 30 minutes from the seed, and the reclaim is the very next candle (11:15), so the gap dip → entry is 5 minutes.
- **Entry** 3,978.90 at 11:15; the leg's own swing gave 1.02:1, so the whole 0.75% stop was used (natural 0.33%). Session VWAP on that candle 3,994.09.
- **Stop** 4,008.74 (0.75%, 29.84 Rs per share), **target** 3,949.06; size 25 shares for that risk.
- **Exit** 13:00 TARGET at 3,949.06 → +1.00R gross, 0.16R friction, **+0.84R net** after 105 minutes. Best +1.13R at 13:00, worst -0.13R at 11:25.

### 6. AMBER — SELL, short

- **Seed** `NORMAL SELL` at 10:15 — the engine's own recorded setup `AMBER:2026-12-24T10:15:00+05:30:280`, signal close 6,368.50, side SELL. The alert starts here and nowhere else.
- **Dip** 11:20, extreme 6,363.00 — 65 minutes from the seed, and the reclaim is the very next candle (11:25), so the gap dip → entry is 5 minutes.
- **Entry** 6,353.50 at 11:25; the leg's own swing gave 1.31:1, so the whole 0.75% stop was used (natural 0.39%). Session VWAP on that candle 6,418.13.
- **Stop** 6,401.15 (0.75%, 47.65 Rs per share), **target** 6,305.85; size 16 shares for that risk.
- **Exit** 15:25 EOD at 6,343.00 → +0.22R gross, 0.16R friction, **+0.06R net** after 240 minutes. Best +0.35R at 14:00, worst -0.38R at 11:35.

### 7. MARICO — SELL, short

- **Seed** `SELL-EX1` at 10:45 — the engine's own recorded setup `MARICO:2026-12-24T10:45:00+05:30:201`, signal close 952.00, side SELL. The alert starts here and nowhere else.
- **Dip** 11:20, extreme 954.90 — 35 minutes from the seed, and the reclaim is the very next candle (11:25), so the gap dip → entry is 5 minutes.
- **Entry** 953.60 at 11:25; the leg's own swing gave 1.34:1, so the whole 0.75% stop was used (natural 0.20%). Session VWAP on that candle 954.35.
- **Stop** 960.75 (0.75%, 7.15 Rs per share), **target** 946.45; size 105 shares for that risk.
- **Exit** 15:25 EOD at 953.40 → +0.03R gross, 0.16R friction, **-0.14R net** after 240 minutes. Best +0.87R at 14:00, worst -0.18R at 11:25.

## Rejections — the same rule, refusing the rest of the tape

| side | seeds | reason | count |
|---|---|---|---|
| BUY | 1 fired of 57 | the reclaim was not the candle right after the dip | 28 |
| BUY | 1 fired of 57 | entry before the 10:30 window | 14 |
| BUY | 1 fired of 57 | candle closes past the window end | 5 |
| BUY | 1 fired of 57 | the close is on the wrong side of VWAP | 4 |
| BUY | 1 fired of 57 | target too close for the stop | 4 |
| BUY | 1 fired of 57 | the pullback leg is too short | 1 |
| SELL | 6 fired of 110 | the reclaim was not the candle right after the dip | 40 |
| SELL | 6 fired of 110 | target too close for the stop | 29 |
| SELL | 6 fired of 110 | candle closes past the window end | 23 |
| SELL | 6 fired of 110 | entry before the 10:30 window | 7 |
| SELL | 6 fired of 110 | the pullback leg is too short | 3 |
| SELL | 6 fired of 110 | the close is on the wrong side of VWAP | 1 |
| SELL | 6 fired of 110 | no candidate reclaim after the seed | 1 |

## Removed by the 2026-12-26 fix

These three fired on the live path before `evaluate()` measured each reclaim against its own candle. They are not in the table above and do not fire now.

| symbol | side | seed | entry the live path stamped | why it is out |
|---|---|---|---|---|
| ABB | BUY | 10:10 | 11:05 | the sweep refuses this seed last on "the pullback leg is too short" after 60 candidates; on its own candle the 11:05 close is under the session VWAP 7,575.82, so the number the pre-fix path cleared was a later candle's |
| HYUNDAI | BUY | 09:35 | 10:35 | the sweep refuses this seed last on "the close is on the wrong side of VWAP" after 59 candidates; on its own candle the 10:35 close is under the session VWAP 1,839.52, so the number the pre-fix path cleared was a later candle's |
| POWERINDIA | BUY | 09:40 | 10:30 | the sweep refuses this seed last on "the close is on the wrong side of VWAP" after 60 candidates; on its own candle the 10:30 close is under the session VWAP 31,055.77, so the number the pre-fix path cleared was a later candle's |

## The seeds the chart corrected

The tape stores one code per bar and the old runner seeded from it. Where your chart paints a different label, or the same label on a different candle, the chart wins — recorded in `analysis/m16-chart-seeds-2026-12-24.json` and applied by the sweep.

| symbol | the tape held | your chart paints | what the rule did |
|---|---|---|---|
| VMM | BUY `BUY-EX12` 10:20 | SELL `SELL-EX15` 11:15 | no alert: no reclaim candidate inside the entry window |
| SONACOMS | BUY `BUY-EX` 10:10 | BUY `BUY-EX` 10:15 | **BUY** alert — dip 10:55, entry 11:00, -0.91R net |

## Where these numbers come from

| artifact | what it holds |
|---|---|
| `analysis/m16-opt-buy-sweep.json` | every alert with entry/stop/target/exit/R, and every refusal |
| `analysis/m16-chart-seeds-2026-12-24.json` | the two labels read off your chart and the tape rows they replace |
| `analysis/m16-seed-drift-2026-12-24.md` | every chart reading against the tape, and the shape of each disagreement |
| `analysis/m16-seed-provenance.json` | the seed of each alert traced to its setup, and the live replay |
| `state16.json` | the tape: 75 candles per symbol, the bars these numbers are read off |
| `reports/M16/opt_buy_side_report.pdf` | the long side in full, the short side as control |

Rebuild this file with `python analysis/opt_trade_ledger.py`.
