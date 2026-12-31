# 4-Day Verification Report — Pin Bar / EMA9 / EMA15 / VWAP (28–31 Dec 2026)

This is a **historical backtest verification**, not entry/alert logic. No live signals or orders were generated.

## 1. Scope & data

- **Universe**: 225 NSE symbols — the 224 names in `fno_universe.csv` plus **APLLTD** (Alembic Pharmaceuticals Ltd).
- **Sessions**: 2026-12-28 to 2026-12-31 — **900 stock-sessions** (3 full 75-bar sessions on 28/29/30 Dec + a partial 31 Dec session through ~11:40 IST, since 31 Dec is still in progress).
- **Bars**: 5-min IST OHLCV from Yahoo via `feeds.fetch_bars_yahoo()` (`analysis/pinbar_reversal/history_4d/`), plus exact saved Yahoo bars for APLLTD 31 Dec. Zero-volume and partial trailing bars are excluded.
- **Correction (31 Dec)**: Yahoo returns Volume=0 for the 09:15 bar of every completed session, which drops the opening 5 minutes from anchored VWAP (e.g. MAHABANK 28/12 12:10 pin close 87.90 appeared below VWAP 87.95 unpatched, but is above the repaired VWAP 87.83). Opening-bar volumes for 28–30 Dec were repaired from 1m bars (`fetch_1m_repair.py`, repo's `patch_zero_volume` method) and this report regenerated; 9 earlier trades were removed and 5 added. 31 Dec was fetched intraday and already carried opening volume.
- **Engine**: `analysis/pinbar_reversal/backtest.py`; reproduce with `python analysis/pinbar_reversal/report_4days.py`.

## 2. Rule (unchanged from the full backtest)

1. **Setup bar**: bullish pin bar — lower wick ≥ 2× body and ≥ 2× upper wick, body ≤ 35% of range, close in upper 40% of range, range ≥ 0.10% of price — with close **below EMA9, EMA15 and anchored session VWAP**.
2. **Reversal / confirmation bar** (the very next 5-min bar): close **above EMA9, EMA15 and VWAP**.
3. **Entry**: at the **close of that confirmation bar** (bar's labelled time + 5 min in Yahoo 5m notation). Stop = setup pin-bar low, target = 2R, square-off 15:15 IST, NSE intraday costs + slippage from `costs.py` (~0.146% round trip, 0.176% if stopped out). No entries at/after 15:15. EMA9/15 = SMA-seeded Pine parity (`nse_scanner/ta.py`), VWAP anchored at 09:15, reset each session.

## 3. Headline

| Metric | Value |
|---|---|
| Stock-sessions | 900 |
| Pin bars below EMA9/15/VWAP | 1408 (1179 with whole candle below all three) |
| Next-bar triple reclaims | 36 (2.56% conversion; 3 at/after 15:15 ignored) |
| **Trades taken** | **33** |
| Win rate (net of costs) | 39.39% |
| Average net / trade | -0.1323% |
| Average R / profit factor | +0.273R / 0.486 |
| Total net return | -4.367% |
| Exits | SL: 11, SQUARE_OFF: 14, T2R: 8 |
| t-stat (vs 0) | -1.60 (not significant on 4 days) |

### By day

| Date | Sessions | Pin bars | Reclaims | Trades | Wins | Avg net % | Total net % | Exits |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 2026-12-28 | 225 | 212 | 12 | 10 | 6 | +0.0486 | +0.486 | SL:2, SQUARE_OFF:5, T2R:3 |
| 2026-12-29 | 225 | 415 | 7 | 7 | 4 | -0.0027 | -0.019 | SL:3, SQUARE_OFF:1, T2R:3 |
| 2026-12-30 | 225 | 689 | 11 | 10 | 3 | -0.2609 | -2.609 | SL:4, SQUARE_OFF:4, T2R:2 |
| 2026-12-31 | 225 | 92 | 6 | 6 | 0 | -0.3708 | -2.225 | SL:2, SQUARE_OFF:4 |

## 4. Every signal: stock, entry date and entry time (IST)

`Setup bar` is the 5-min bar containing the pin bar; `Entry time` is the close of the next 5-min reversal bar, i.e. the exact bar whose close triggers the entry.

| Stock | Entry Date | Entry Time | Setup Bar | Entry ₹ | Stop ₹ | Target ₹ | Exit Time | Exit ₹ | Exit | Net % | R |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **WAAREEENER** | 2026-12-28 | **10:40** | 10:35 | 1941.00 | 1934.00 | 1955.0 | 11:55 | 1934.00 | SL | -0.537 | -1.00 |
| **LICI** | 2026-12-28 | **12:15** | 12:10 | 399.85 | 398.70 | 402.15 | 15:15 | 401.05 | SQUARE_OFF | +0.154 | +1.04 |
| **MUTHOOTFIN** | 2026-12-28 | **12:15** | 12:10 | 2451.00 | 2442.50 | 2468.0 | 13:35 | 2442.50 | SL | -0.523 | -1.00 |
| **UNIONBANK** | 2026-12-28 | **12:15** | 12:10 | 194.78 | 193.21 | 197.92 | 15:15 | 196.18 | SQUARE_OFF | +0.573 | +0.89 |
| **TATAELXSI** | 2026-12-28 | **12:30** | 12:25 | 3693.10 | 3678.00 | 3723.3 | 13:05 | 3723.30 | T2R | +0.671 | +2.00 |
| **ICICIGI** | 2026-12-28 | **12:55** | 12:50 | 1661.80 | 1654.10 | 1677.2 | 15:15 | 1661.40 | SQUARE_OFF | -0.170 | -0.05 |
| **ICICILIFE** | 2026-12-28 | **13:00** | 12:55 | 450.20 | 449.50 | 451.6 | 13:15 | 451.60 | T2R | +0.165 | +2.00 |
| **ICICILIFE** | 2026-12-28 | **13:55** | 13:50 | 450.45 | 449.50 | 452.35 | 14:25 | 452.35 | T2R | +0.276 | +2.00 |
| **NMDC** | 2026-12-28 | **14:05** | 14:00 | 64.95 | 64.85 | 65.15 | 15:15 | 64.96 | SQUARE_OFF | -0.131 | +0.10 |
| **PREMIERENE** | 2026-12-28 | **14:30** | 14:25 | 708.85 | 707.45 | 711.65 | 15:15 | 709.95 | SQUARE_OFF | +0.009 | +0.79 |
| **TIINDIA** | 2026-12-29 | **10:35** | 10:30 | 2011.00 | 2006.10 | 2020.8 | 10:50 | 2006.10 | SL | -0.420 | -1.00 |
| **TIINDIA** | 2026-12-29 | **11:00** | 10:55 | 2010.60 | 2006.60 | 2018.6 | 12:10 | 2018.60 | T2R | +0.252 | +2.00 |
| **TECHM** | 2026-12-29 | **11:50** | 11:45 | 899.15 | 897.15 | 903.15 | 12:05 | 897.15 | SL | -0.399 | -1.00 |
| **TIINDIA** | 2026-12-29 | **12:00** | 11:55 | 2012.70 | 2009.10 | 2019.9 | 12:10 | 2009.10 | SL | -0.355 | -1.00 |
| **VMM** | 2026-12-29 | **12:05** | 12:00 | 84.60 | 84.31 | 85.18 | 12:30 | 85.18 | T2R | +0.539 | +2.00 |
| **PAYTM** | 2026-12-29 | **12:25** | 12:20 | 1621.90 | 1618.10 | 1629.5 | 12:50 | 1629.50 | T2R | +0.322 | +2.00 |
| **KFINTECH** | 2026-12-29 | **13:45** | 13:40 | 983.90 | 980.15 | 991.4 | 15:15 | 985.75 | SQUARE_OFF | +0.042 | +0.49 |
| **NAVINFLUOR** | 2026-12-30 | **10:35** | 10:30 | 11607.00 | 11545.00 | 11731.0 | 11:25 | 11545.00 | SL | -0.710 | -1.00 |
| **OIL** | 2026-12-30 | **10:35** | 10:30 | 425.05 | 422.30 | 430.55 | 10:50 | 422.30 | SL | -0.823 | -1.00 |
| **TVSMOTOR** | 2026-12-30 | **10:45** | 10:40 | 4313.30 | 4304.10 | 4331.7 | 10:55 | 4331.70 | T2R | +0.280 | +2.00 |
| **HDFCLIFE** | 2026-12-30 | **11:20** | 11:15 | 594.00 | 589.00 | 604.0 | 12:20 | 589.00 | SL | -1.018 | -1.00 |
| **BAJAJ-AUTO** | 2026-12-30 | **11:40** | 11:35 | 10504.00 | 10448.00 | 10616.0 | 12:10 | 10448.00 | SL | -0.709 | -1.00 |
| **OBEROIRLTY** | 2026-12-30 | **11:40** | 11:35 | 1718.00 | 1709.90 | 1734.2 | 12:05 | 1734.20 | T2R | +0.797 | +2.00 |
| **SOLARINDS** | 2026-12-30 | **15:00** | 14:55 | 19800.00 | 19685.00 | 20030.0 | 15:15 | 19840.00 | SQUARE_OFF | +0.056 | +0.35 |
| **DLF** | 2026-12-30 | **15:05** | 15:00 | 777.35 | 775.25 | 781.55 | 15:15 | 778.00 | SQUARE_OFF | -0.063 | +0.31 |
| **ETERNAL** | 2026-12-30 | **15:05** | 15:00 | 413.00 | 412.00 | 415.0 | 15:15 | 412.90 | SQUARE_OFF | -0.171 | -0.10 |
| **GODREJPROP** | 2026-12-30 | **15:05** | 15:00 | 1773.80 | 1745.00 | 1831.4 | 15:15 | 1772.00 | SQUARE_OFF | -0.248 | -0.06 |
| **APLLTD** | 2026-12-31 | **10:30** | 10:25 | 1132.40 | 1120.40 | 1156.4 | 11:10 | 1120.30 | SL | -1.245 | -1.01 |
| **MPHASIS** | 2026-12-31 | **10:45** | 10:40 | 2244.20 | 2237.90 | 2256.8 | 11:15 | 2237.90 | SL | -0.457 | -1.00 |
| **M&M** | 2026-12-31 | **11:35** | 11:30 | 3394.80 | 3386.40 | 3411.6 | 11:40 | 3394.70 | SQUARE_OFF | -0.149 | -0.01 |
| **MCX** | 2026-12-31 | **11:35** | 11:30 | 3880.40 | 3861.00 | 3919.2 | 11:40 | 3878.00 | SQUARE_OFF | -0.208 | -0.12 |
| **PIDILITIND** | 2026-12-31 | **11:35** | 11:30 | 1574.60 | 1569.40 | 1585.0 | 11:40 | 1576.60 | SQUARE_OFF | -0.019 | +0.39 |
| **HDFCAMC** | 2026-12-31 | **11:40** | 11:35 | 2654.40 | 2641.00 | 2681.2 | 11:40 | 2654.40 | SQUARE_OFF | -0.146 | +0.00 |

Full machine-readable log: `analysis/pinbar_reversal/trades_4d.csv` (columns `symbol, entry_date, entry_time_ist, ...`).

## 5. APLLTD (Alembic Pharmaceuticals Ltd) verification

- **2026-12-31**: pin bar at **10:25** (`C 1123.80`, low `1120.40`), triple reclaim & entry at **10:30** (`1132.40`), exit 11:10 @ `1120.30` (SL, **-1.245% net**).
- Pin-bar candidates examined for APLLTD over 4 days: 16 (confirmed reclaims: 1).

**31/12/2026 10:25–10:30 and 10:30–10:35 (SMA-seeded EMA + session VWAP):**

| Bar | O | H | L | C | Vol | EMA9 | EMA15 | VWAP |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10:25 | 1124.50 | 1125.00 | 1120.40 | 1123.80 | 5,598 | 1127.02 | 1129.07 | 1129.23 |
| 10:30 | 1128.50 | 1133.20 | 1128.50 | 1132.40 | 24,094 | 1128.09 | 1129.49 | 1129.92 |
| 10:35 | 1131.60 | 1134.70 | 1129.70 | 1129.90 | 13,155 | 1128.46 | 1129.54 | 1130.15 |

10:25 close `1123.80` is below all three (lower wick `3.40` = 4.86× body `0.70`); 10:30 close `1132.40` reclaims all three on 4.3× volume → entry `1132.40` at 10:30. It was sold immediately (10:35 close `1129.90`, below VWAP) and the pin low `1120.40` was swept on the **11:05–11:10** bar (`L 1118.00`), stopping out at `1120.30` for a **−1.245% net** loss (including realistic NSE costs and stop slippage).

## 6. Spot-checks flagged on TradingView screenshots (31 Dec)

Three circled setups from the first (unrepaired) run were re-checked bar-by-bar on the repaired data. Each fails on a different leg, which is why none appears in the corrected log in §4:

| Stock / Date | Bar | Role | Close | EMA9 | EMA15 | VWAP | Pass? |
|---|---|---|---:|---:|---:|---:|---|
| PHOENIXLTD 2026-12-30 | 10:35 | Setup | 2371.60 | 2371.86 | 2372.84 | 2377.56 | YES |
| PHOENIXLTD 2026-12-30 | 10:40 | Entry | 2376.90 | 2372.87 | 2373.34 | 2377.49 | **NO — close not above all three** |
| IDEA 2026-12-28 | 11:00 | Setup | 10.84 | 10.84 | 10.84 | 10.84 | **NO — close not below all three** |
| IDEA 2026-12-28 | 11:05 | Entry | 10.85 | 10.84 | 10.84 | 10.84 | YES |
| OFSS 2026-12-30 | 10:30 | Setup | 9155.50 | 9155.36 | 9161.65 | 9160.48 | **NO — close not below all three** |
| OFSS 2026-12-30 | 10:35 | Entry | 9175.00 | 9159.29 | 9163.32 | 9160.60 | YES |

- **PHOENIXLTD 30/12**: setup 10:35 is valid (C 2371.60 below EMA9 2371.86 / EMA15 2372.84 / VWAP 2377.56), but the 10:40 confirmation close 2376.90 is still **below VWAP 2377.49** — no triple reclaim, no entry. (Unrepaired VWAP at 10:40 was 2374.32, which falsely passed.)
- **IDEA 28/12**: setup 11:00 close 10.84 vs EMA9 10.839 / EMA15 10.840 / VWAP 10.844 — all three levels sit within one tick (₹0.01) of the close and the close is not below EMA9/EMA15. Not a valid setup. (Unrepaired EMA15/VWAP were 10.843/10.850, which falsely passed.)
- **OFSS 30/12**: setup 10:30 close 9155.50 is **above EMA9 9155.36** (though below EMA15/VWAP) — fails "close below all three" by ₹0.14. (Unrepaired EMA9 was 9156.42, which falsely passed.)

**Clearance audit of the remaining trades.** Several corrected trades pass by a very small margin on one leg (<0.05% between close and the nearest of EMA9/EMA15/VWAP); tick-size/feed differences vs TradingView can flip those. 22 of 33 trades are flagged; thinnest legs: ICICIGI 2026-12-28 12:55 (setup leg, 0.0006%); WAAREEENER 2026-12-28 10:40 (setup leg, 0.0020%); TVSMOTOR 2026-12-30 10:45 (setup leg, 0.0040%); MCX 2026-12-31 11:35 (setup leg, 0.0064%); PIDILITIND 2026-12-31 11:35 (setup leg, 0.0066%); TECHM 2026-12-29 11:50 (setup leg, 0.0071%); PREMIERENE 2026-12-28 14:30 (setup leg, 0.0113%); ETERNAL 2026-12-30 15:05 (setup leg, 0.0141%).

## 7. Interpretation

- The 4-day sample produces the same behaviour as the 60-day / 4,200-session backtest: a modest win rate with 1:2 payoff, small negative expectancy after NSE costs (`BACKTEST_REPORT.md`: −0.199%/trade over 226 trades, t = −6.00). Four days is far too short to conclude anything on its own; it simply confirms the verification matches the historical result.
- Signals are thin (33 trades across 900 stock-sessions ≈ 8 per day across 225 stocks), clustered around the 10:30–12:15 and 15:00 windows, and APLLTD's 31 Dec example is a clean illustration of the failure mode: a textbook pin + triple reclaim that is immediately sold.
