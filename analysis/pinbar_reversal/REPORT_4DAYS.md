# 4-Day Verification Report — Pin Bar / EMA9 / EMA15 / VWAP (28–31 Dec 2026)

This is a **historical backtest verification**, not entry/alert logic. No live signals or orders were generated.

## 1. Scope & data

- **Universe**: 225 NSE symbols — the 224 names in `fno_universe.csv` plus **APLLTD** (Alembic Pharmaceuticals Ltd).
- **Sessions**: 2026-12-28 to 2026-12-31 — **900 stock-sessions** (3 full 75-bar sessions on 28/29/30 Dec + a partial 31 Dec session through ~11:40 IST, since 31 Dec is still in progress).
- **Bars**: 5-min IST OHLCV from Yahoo via `feeds.fetch_bars_yahoo()` (`analysis/pinbar_reversal/history_4d/`), plus exact saved Yahoo bars for APLLTD 31 Dec. Zero-volume and partial trailing bars are excluded. 24 Dec bars (`history_warmup/`) are loaded only to warm up continuous EMA; they are not reported.
- **Corrections (31 Dec)**: (1) Yahoo returns Volume=0 for the 09:15 bar of every completed session, which drops the opening 5 minutes from anchored VWAP (e.g. MAHABANK 28/12 12:10 pin close 87.90 appeared below VWAP 87.95 unpatched, but is above the repaired VWAP 87.83). Opening-bar volumes for 28–30 Dec were repaired from 1m bars (`fetch_1m_repair.py`, repo's `patch_zero_volume` method); 31 Dec was fetched intraday and already carried opening volume. (2) EMA9/EMA15 now run **continuously across sessions** (TradingView parity), warmed with the 24 Dec session (`history_warmup/`, `fetch_warmup.py`), instead of resetting at 09:15 each day. The earlier per-session-EMA run (33 trades) is superseded by this continuous-EMA run.
- **Engine**: `analysis/pinbar_reversal/backtest.py`; reproduce with `python analysis/pinbar_reversal/report_4days.py`.

## 2. Rule

1. **Setup bar**: bullish pin bar — lower wick ≥ 2× body and ≥ 2× upper wick, body ≤ 35% of range, close in upper 40% of range, range ≥ 0.10% of price — with close **below EMA9, EMA15 and anchored session VWAP**.
2. **Reversal / confirmation bar** (the very next 5-min bar): close **above EMA9, EMA15 and VWAP**.
3. **Entry**: at the **close of that confirmation bar** (bar's labelled time + 5 min in Yahoo 5m notation). Stop = setup pin-bar low, target = 2R, square-off 15:15 IST, NSE intraday costs + slippage from `costs.py` (~0.146% round trip, 0.176% if stopped out). No entries at/after 15:15. EMA9/15 = SMA-seeded Pine parity (`nse_scanner/ta.py`), continuous across sessions (24 Dec warmup), VWAP anchored at 09:15, reset each session.

## 3. Headline

| Metric | Value |
|---|---|
| Stock-sessions | 900 |
| Pin bars below EMA9/15/VWAP | 1675 (1380 with whole candle below all three) |
| Next-bar triple reclaims | 59 (3.52% conversion; 3 at/after 15:15 ignored) |
| **Trades taken** | **56** |
| Win rate (net of costs) | 48.21% |
| Average net / trade | -0.0156% |
| Average R / profit factor | +0.403R / 0.935 |
| Total net return | -0.871% |
| Exits | SL: 18, SQUARE_OFF: 22, T2R: 16 |
| t-stat (vs 0) | -0.21 (not significant on 4 days) |

### By day

| Date | Sessions | Pin bars | Reclaims | Trades | Wins | Avg net % | Total net % | Exits |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 2026-12-28 | 225 | 302 | 23 | 21 | 15 | +0.1836 | +3.855 | SL:3, SQUARE_OFF:10, T2R:8 |
| 2026-12-29 | 225 | 466 | 12 | 12 | 6 | +0.0685 | +0.822 | SL:5, SQUARE_OFF:2, T2R:5 |
| 2026-12-30 | 225 | 728 | 14 | 13 | 4 | -0.2403 | -3.125 | SL:6, SQUARE_OFF:5, T2R:2 |
| 2026-12-31 | 225 | 179 | 10 | 10 | 2 | -0.2424 | -2.424 | SL:4, SQUARE_OFF:5, T2R:1 |

## 4. Every signal: stock, entry date and entry time (IST)

`Setup bar` is the 5-min bar containing the pin bar; `Entry time` is the close of the next 5-min reversal bar, i.e. the exact bar whose close triggers the entry.

| Stock | Entry Date | Entry Time | Setup Bar | Entry ₹ | Stop ₹ | Target ₹ | Exit Time | Exit ₹ | Exit | Net % | R |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **WAAREEENER** | 2026-12-28 | **10:05** | 10:00 | 1936.50 | 1925.60 | 1958.3 | 15:15 | 1958.30 | T2R | +0.980 | +2.00 |
| **HINDUNILVR** | 2026-12-28 | **10:10** | 10:05 | 2123.00 | 2115.40 | 2138.2 | 11:00 | 2138.20 | T2R | +0.570 | +2.00 |
| **INDIGO** | 2026-12-28 | **10:10** | 10:05 | 5318.50 | 5302.50 | 5350.5 | 10:40 | 5302.50 | SL | -0.477 | -1.00 |
| **JINDALSTEL** | 2026-12-28 | **10:10** | 10:05 | 1082.20 | 1080.30 | 1086.0 | 10:15 | 1086.00 | T2R | +0.205 | +2.00 |
| **JSWSTEEL** | 2026-12-28 | **10:10** | 10:05 | 1300.80 | 1297.50 | 1307.4 | 10:20 | 1307.40 | T2R | +0.361 | +2.00 |
| **CIPLA** | 2026-12-28 | **10:15** | 10:10 | 1531.30 | 1522.90 | 1548.1 | 15:15 | 1538.50 | SQUARE_OFF | +0.324 | +0.86 |
| **COCHINSHIP** | 2026-12-28 | **10:15** | 10:10 | 1059.90 | 1054.70 | 1070.3 | 15:15 | 1065.60 | SQUARE_OFF | +0.392 | +1.10 |
| **POWERINDIA** | 2026-12-28 | **10:15** | 10:10 | 30575.00 | 30450.00 | 30825.0 | 14:40 | 30825.00 | T2R | +0.671 | +2.00 |
| **SUNPHARMA** | 2026-12-28 | **10:15** | 10:10 | 2142.70 | 2130.40 | 2167.3 | 15:15 | 2147.00 | SQUARE_OFF | +0.054 | +0.35 |
| **TECHM** | 2026-12-28 | **10:15** | 10:10 | 892.95 | 887.30 | 904.25 | 15:15 | 901.65 | SQUARE_OFF | +0.828 | +1.54 |
| **ZYDUSLIFE** | 2026-12-28 | **10:15** | 10:10 | 1303.00 | 1294.20 | 1320.6 | 15:15 | 1297.90 | SQUARE_OFF | -0.538 | -0.58 |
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
| **BRITANNIA** | 2026-12-29 | **09:30** | 09:25 | 4638.00 | 4612.70 | 4688.6 | 11:40 | 4688.60 | T2R | +0.945 | +2.00 |
| **HBLENGINE** | 2026-12-29 | **09:30** | 09:25 | 718.80 | 713.00 | 730.4 | 11:55 | 730.40 | T2R | +1.468 | +2.00 |
| **KOTAKBANK** | 2026-12-29 | **09:30** | 09:25 | 516.65 | 513.90 | 522.15 | 12:25 | 513.90 | SL | -0.709 | -1.00 |
| **ZYDUSLIFE** | 2026-12-29 | **09:30** | 09:25 | 1299.50 | 1292.80 | 1312.9 | 15:15 | 1299.60 | SQUARE_OFF | -0.139 | +0.01 |
| **NATIONALUM** | 2026-12-29 | **10:05** | 10:00 | 292.10 | 290.50 | 295.3 | 11:10 | 290.50 | SL | -0.724 | -1.00 |
| **TIINDIA** | 2026-12-29 | **10:35** | 10:30 | 2011.00 | 2006.10 | 2020.8 | 10:50 | 2006.10 | SL | -0.420 | -1.00 |
| **TIINDIA** | 2026-12-29 | **11:00** | 10:55 | 2010.60 | 2006.60 | 2018.6 | 12:10 | 2018.60 | T2R | +0.252 | +2.00 |
| **TECHM** | 2026-12-29 | **11:50** | 11:45 | 899.15 | 897.15 | 903.15 | 12:05 | 897.15 | SL | -0.399 | -1.00 |
| **TIINDIA** | 2026-12-29 | **12:00** | 11:55 | 2012.70 | 2009.10 | 2019.9 | 12:10 | 2009.10 | SL | -0.355 | -1.00 |
| **VMM** | 2026-12-29 | **12:05** | 12:00 | 84.60 | 84.31 | 85.18 | 12:30 | 85.18 | T2R | +0.539 | +2.00 |
| **PAYTM** | 2026-12-29 | **12:25** | 12:20 | 1621.90 | 1618.10 | 1629.5 | 12:50 | 1629.50 | T2R | +0.322 | +2.00 |
| **KFINTECH** | 2026-12-29 | **13:45** | 13:40 | 983.90 | 980.15 | 991.4 | 15:15 | 985.75 | SQUARE_OFF | +0.042 | +0.49 |
| **MANKIND** | 2026-12-30 | **09:30** | 09:25 | 2831.00 | 2803.90 | 2885.2 | 15:15 | 2852.90 | SQUARE_OFF | +0.627 | +0.81 |
| **GLENMARK** | 2026-12-30 | **10:00** | 09:55 | 3317.20 | 3309.10 | 3333.4 | 10:05 | 3309.10 | SL | -0.420 | -1.00 |
| **AUROPHARMA** | 2026-12-30 | **10:15** | 10:10 | 1942.70 | 1932.10 | 1963.9 | 11:35 | 1932.10 | SL | -0.722 | -1.00 |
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
| **DELHIVERY** | 2026-12-31 | **09:45** | 09:40 | 459.85 | 456.90 | 465.75 | 11:40 | 461.35 | SQUARE_OFF | +0.180 | +0.51 |
| **POWERINDIA** | 2026-12-31 | **09:45** | 09:40 | 29420.00 | 29245.00 | 29770.0 | 10:35 | 29245.00 | SL | -0.771 | -1.00 |
| **ALKEM** | 2026-12-31 | **10:05** | 10:00 | 5253.00 | 5229.50 | 5300.0 | 10:20 | 5300.00 | T2R | +0.748 | +2.00 |
| **DMART** | 2026-12-31 | **10:05** | 10:00 | 3497.00 | 3484.50 | 3522.0 | 11:40 | 3496.30 | SQUARE_OFF | -0.166 | -0.06 |
| **DMART** | 2026-12-31 | **10:25** | 10:20 | 3496.70 | 3491.00 | 3508.1 | 10:40 | 3491.00 | SL | -0.339 | -1.00 |
| **APLLTD** | 2026-12-31 | **10:30** | 10:25 | 1132.40 | 1120.40 | 1156.4 | 11:10 | 1120.30 | SL | -1.245 | -1.01 |
| **MPHASIS** | 2026-12-31 | **10:45** | 10:40 | 2244.20 | 2237.90 | 2256.8 | 11:15 | 2237.90 | SL | -0.457 | -1.00 |
| **MCX** | 2026-12-31 | **11:35** | 11:30 | 3880.40 | 3861.00 | 3919.2 | 11:40 | 3878.00 | SQUARE_OFF | -0.208 | -0.12 |
| **PIDILITIND** | 2026-12-31 | **11:35** | 11:30 | 1574.60 | 1569.40 | 1585.0 | 11:40 | 1576.60 | SQUARE_OFF | -0.019 | +0.39 |
| **HDFCAMC** | 2026-12-31 | **11:40** | 11:35 | 2654.40 | 2641.00 | 2681.2 | 11:40 | 2654.40 | SQUARE_OFF | -0.146 | +0.00 |

Full machine-readable log: `analysis/pinbar_reversal/trades_4d.csv` (columns `symbol, entry_date, entry_time_ist, ...`).

## 5. APLLTD (Alembic Pharmaceuticals Ltd) verification

- **2026-12-31**: pin bar at **10:25** (`C 1123.80`, low `1120.40`), triple reclaim & entry at **10:30** (`1132.40`), exit 11:10 @ `1120.30` (SL, **-1.245% net**).
- Pin-bar candidates examined for APLLTD over 4 days: 18 (confirmed reclaims: 1).

**31/12/2026 10:25–10:30 and 10:30–10:35 (SMA-seeded EMA + session VWAP):**

| Bar | O | H | L | C | Vol | EMA9 | EMA15 | VWAP |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10:25 | 1124.50 | 1125.00 | 1120.40 | 1123.80 | 5,598 | 1127.29 | 1129.50 | 1129.23 |
| 10:30 | 1128.50 | 1133.20 | 1128.50 | 1132.40 | 24,094 | 1128.31 | 1129.87 | 1129.92 |
| 10:35 | 1131.60 | 1134.70 | 1129.70 | 1129.90 | 13,155 | 1128.63 | 1129.87 | 1130.15 |

10:25 close `1123.80` is below all three (lower wick `3.40` = 4.86× body `0.70`); 10:30 close `1132.40` reclaims all three on 4.3× volume → entry `1132.40` at 10:30. It was sold immediately (10:35 close `1129.90`, below VWAP) and the pin low `1120.40` was swept on the **11:05–11:10** bar (`L 1118.00`), stopping out at `1120.30` for a **−1.245% net** loss (including realistic NSE costs and stop slippage).

## 6. Spot-checks flagged on TradingView screenshots (31 Dec)

Three circled setups from the first (unrepaired) run were re-checked bar-by-bar on the repaired data. Each fails on a different leg, which is why none appears in the corrected log in §4:

| Stock / Date | Bar | Role | Close | EMA9 | EMA15 | VWAP | Pass? |
|---|---|---|---:|---:|---:|---:|---|
| PHOENIXLTD 2026-12-30 | 10:35 | Setup | 2371.60 | 2370.73 | 2369.58 | 2377.56 | **NO — close not below all three** |
| PHOENIXLTD 2026-12-30 | 10:40 | Entry | 2376.90 | 2371.96 | 2370.49 | 2377.49 | **NO — close not above all three** |
| IDEA 2026-12-28 | 11:00 | Setup | 10.84 | 10.84 | 10.84 | 10.84 | **NO — close not below all three** |
| IDEA 2026-12-28 | 11:05 | Entry | 10.85 | 10.84 | 10.84 | 10.84 | YES |
| OFSS 2026-12-30 | 10:30 | Setup | 9155.50 | 9151.20 | 9140.07 | 9160.48 | **NO — close not below all three** |
| OFSS 2026-12-30 | 10:35 | Entry | 9175.00 | 9155.96 | 9144.44 | 9160.60 | YES |

- **PHOENIXLTD 30/12**: setup 10:35 close 2371.60 is **above continuous EMA9 2370.73 / EMA15 2369.58** (below VWAP 2377.56), and the 10:40 confirmation close 2376.90 is still **below VWAP 2377.49** — fails both legs, no entry.
- **IDEA 28/12**: setup 11:00 close 10.84 vs continuous EMA9 10.839 / EMA15 10.836 / VWAP 10.844 — the close is above EMA9/EMA15 (within one tick, ₹0.01). Not a valid setup.
- **OFSS 30/12**: setup 10:30 close 9155.50 is **above continuous EMA9 9151.20 / EMA15 9140.07** (below VWAP 9160.48) — fails "close below all three".

**Clearance audit of the remaining trades.** Several corrected trades pass by a very small margin on one leg (<0.05% between close and the nearest of EMA9/EMA15/VWAP); tick-size/feed differences vs TradingView can flip those. 33 of 56 trades are flagged; thinnest legs: JINDALSTEL 2026-12-28 10:10 (setup leg, 0.0005%); ICICIGI 2026-12-28 12:55 (setup leg, 0.0006%); TIINDIA 2026-12-29 10:35 (entry leg, 0.0007%); JSWSTEEL 2026-12-28 10:10 (entry leg, 0.0011%); DMART 2026-12-31 10:25 (setup leg, 0.0014%); WAAREEENER 2026-12-28 10:40 (setup leg, 0.0020%); TECHM 2026-12-28 10:15 (setup leg, 0.0038%); TVSMOTOR 2026-12-30 10:45 (setup leg, 0.0040%).

## 7. Interpretation

- The 4-day sample produces the same behaviour as the 60-day / 4,200-session backtest: a modest win rate with 1:2 payoff, small negative expectancy after NSE costs (`BACKTEST_REPORT.md`: −0.199%/trade over 226 trades, t = −6.00 — note that run used per-session EMA and unrepaired 09:15 volumes, so it should be rerun with continuous EMA and repaired VWAP before relying on it). Four days is far too short to conclude anything on its own; it simply confirms the verification matches the historical result.
- Signals are thin (56 trades across 900 stock-sessions ≈ 14 per day across 225 stocks), clustered around the 10:30–12:15 and 15:00 windows, and APLLTD's 31 Dec example is a clean illustration of the failure mode: a textbook pin + triple reclaim that is immediately sold.
