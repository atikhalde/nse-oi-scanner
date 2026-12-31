# APLLTD Deep Dive — Pin Bar 31 Dec 2026 (10:25 setup → 10:30 entry)

Forensic re-check of the single APLLTD signal in the 28–31 Dec backtest, flagged as inaccurate vs the user's chart. All values computed from `history_warmup/` + `history_4d/` with **continuous** EMA9/EMA15 and session VWAP (opening-bar volume repaired); 1m segment cross-checked against Yahoo 5m bars (assertions in `aplltd_deep_dive.py`).

## 1. The signal in one line

Setup 10:25 pin bar `O1124.50 H1125.00 L1120.40 C1123.80 V5,598` below EMA9 `1127.29` / EMA15 `1129.50` / VWAP `1129.23` → 10:30 close `1132.40` above all three → entry `1132.40`, stop `1120.40` (pin low), target 2R `1156.40`, exit 11:10 @ `1120.30` (SL), net **-1.245%** (-1.008R), MFE +0.203%, MAE -1.228%.

## 2. Pin-bar anatomy (10:25 bar) — passes every threshold by a wide margin

| Metric | Value | Threshold | Margin |
|---|---:|---:|---|
| Lower wick / body | 4.86× | ≥ 2.00× | +2.86× |
| Lower wick / upper wick | 6.80× | ≥ 2.00× | +4.80× |
| Body / range | 0.152 | ≤ 0.35 | −0.198 |
| Close position in range | 0.739 | ≥ 0.60 | +0.139 |
| Range / price | 0.409% | ≥ 0.10% | +0.309% |
| Body | ₹0.70 | — | lower wick ₹3.40, upper wick ₹0.50 |

## 3. Indicator margins — NOT knife-edge (unlike most other signals)

| Leg | Close | EMA9 | EMA15 | VWAP (typical) | Nearest-level margin |
|---|---:|---:|---:|---:|---:|
| Setup 10:25 | 1123.80 | 1127.29 (+3.49) | 1129.50 (+5.70) | 1129.23 (+5.43) | ₹3.49 (0.31%) |
| Entry 10:30 | 1132.40 | 1128.31 (+4.09) | 1129.87 (+2.53) | 1129.92 (+2.48) | ₹2.48 (0.22%) |

For the setup to fail on another chart, its EMA9 at 10:25 would need to be ≤ ₹1123.80 (ours: ₹1127.29 continuous / ₹1127.02 per-session) — a >₹3.2 gap that seeding or rounding differences cannot produce. For the entry to fail, VWAP at 10:30 would need to be ≥ ₹1132.40 (ours ₹1129.92) — a >₹2.4 gap.

## 4. Definition sensitivity — signal survives every variant

Setup/entry pass/fail under EMA continuous vs per-session reset, crossed with four VWAP definitions (typical price = ours; close-weighted; (H+L)/2; typical excluding the 09:15 bar):

| EMA mode | VWAP mode | Setup below all? | Entry above all? |
|---|---|---|---|
| Continuous | tp (VWAP 1129.23 / 1129.92) | YES | YES |
| Continuous | close (VWAP 1128.17 / 1129.54) | YES | YES |
| Continuous | hl2 (VWAP 1129.77 / 1130.12) | YES | YES |
| Continuous | tp_excl_open (VWAP 1128.33 / 1129.35) | YES | YES |
| Per-session reset | tp (VWAP 1129.23 / 1129.92) | YES | YES |
| Per-session reset | close (VWAP 1128.17 / 1129.54) | YES | YES |
| Per-session reset | hl2 (VWAP 1129.77 / 1130.12) | YES | YES |
| Per-session reset | tp_excl_open (VWAP 1128.33 / 1129.35) | YES | YES |

## 5. What actually happened inside the pin bar (1m bars, 10:20–10:34)

| 1m bar | O | H | L | C | Vol |
|---|---:|---:|---:|---:|---:|
| 10:20 | 1125.60 | 1126.00 | 1124.40 | 1124.40 | 889 |
| 10:21 | 1124.00 | 1124.90 | 1123.70 | 1123.70 | 325 |
| 10:22 | 1124.00 | 1124.00 | 1123.60 | 1123.60 | 327 |
| 10:23 | 1124.30 | 1124.30 | 1123.60 | 1124.30 | 180 |
| 10:24 | 1124.30 | 1124.60 | 1123.80 | 1123.80 | 53 |
| 10:25 | 1124.50 | 1124.50 | 1124.50 | 1124.50 | 30 |
| 10:26 | 1124.50 | 1125.00 | 1123.50 | 1123.50 | 206 |
| **10:27** | **1120.50** | **1120.70** | **1120.40** | **1120.40** | **3,107** |
| 10:28 | 1120.80 | 1122.40 | 1120.80 | 1122.40 | 1,622 |
| 10:29 | 1124.60 | 1124.60 | 1123.70 | 1123.80 | 633 |
| 10:30 | 1128.50 | 1132.40 | 1128.50 | 1128.70 | 7,483 |
| 10:31 | 1130.70 | 1130.70 | 1128.60 | 1130.00 | 1,058 |
| 10:32 | 1129.00 | 1131.70 | 1129.00 | 1129.50 | 3,648 |
| 10:33 | 1130.70 | 1132.90 | 1128.80 | 1132.00 | 6,521 |
| 10:34 | 1131.00 | 1133.20 | 1131.00 | 1132.40 | 5,384 |

The entire pin low is **one minute**: at 10:27 price opened down at ₹1120.50 (previous minute closed ₹1123.50), traded only ₹1120.40–1120.70 on 3,107 shares (≈ ₹35 lakh) and closed ₹1120.40. By 10:29 it was back to ₹1123.80. 1m bars aggregate **exactly** to the Yahoo 5m bars (10:25 bar: O1124.50 H1125.00 L1120.40 C1123.80 V5,598 = 30+206+3,107+1,622+633). In a stock this thin (setup bar = 5,598 shares ≈ ₹63 lakh), print-level differences between feeds are the only plausible source of chart disagreement — indicator math is not.

## 6. Exit path (entry ₹1132.40, stop ₹1120.40, target ₹1156.40)

| Bar | O | H | L | C | Vol | Note |
|---|---:|---:|---:|---:|---:|---|
| 10:30 | 1128.50 | 1133.20 | 1128.50 | 1132.40 | 24,094 |  |
| 10:35 | 1131.60 | 1134.70 | 1129.70 | 1129.90 | 13,155 | high ₹1134.70 = max favourable excursion (+0.20%); close back below VWAP |
| 10:40 | 1129.90 | 1130.20 | 1128.40 | 1129.00 | 1,540 |  |
| 10:45 | 1128.80 | 1131.70 | 1128.80 | 1129.20 | 1,523 |  |
| 10:50 | 1129.20 | 1131.10 | 1128.40 | 1128.50 | 2,613 |  |
| 10:55 | 1128.50 | 1129.70 | 1127.20 | 1127.50 | 2,386 |  |
| 11:00 | 1126.90 | 1128.10 | 1123.20 | 1124.80 | 2,041 |  |
| 11:05 | 1125.20 | 1125.20 | 1123.00 | 1124.70 | 2,345 |  |
| 11:10 | 1120.30 | 1122.10 | 1118.50 | 1118.50 | 7,954 | **stop level breached (L ₹1118.50) → exit ₹1120.30** |
| 11:15 | 1118.40 | 1121.30 | 1118.00 | 1118.00 | 1,911 |  |
| 11:20 | 1119.80 | 1120.40 | 1118.80 | 1119.80 | 1,166 |  |
| 11:25 | 1119.50 | 1120.50 | 1117.20 | 1118.20 | 1,848 |  |
| 11:30 | 1118.60 | 1118.60 | 1117.40 | 1118.00 | 5,594 |  |
| 11:35 | 1117.90 | 1118.00 | 1116.00 | 1116.00 | 11,435 |  |
| 11:40 | 1116.20 | 1116.80 | 1116.10 | 1116.80 | 129 |  |

- The trade never worked: MFE only **+0.20%** (10:35 high), then a slow bleed to the stop. Net **−1.245%** including NSE costs + stop slippage (−1.008R).
- Caveat (path dependency, not an engine error): Yahoo's full-day meta for 31 Dec shows a later day high of ₹1157.10 — above the ₹1156.40 target — but only *after* the 11:10 stop-out. Under the stop-first rule the trade was already out.
- Data caveat: the backtest dataset ends mid-session 31 Dec (~11:40, 30 bars). The separately saved exact 31 Dec file agrees with `history_4d/` on 22 of 23 overlapping bars; the last saved bar (11:05) was a stale intraday snapshot (C ₹1123.80 / V 2,031 saved vs C ₹1124.70 / V 2,345 in `history_4d/`) and does not affect entry or the 11:10 stop bar.

## 7. APLLTD context — all pin candidates, 24–31 Dec (continuous EMA)

| Date | Setup | Close | EMA9 | EMA15 | VWAP | Below all? | Next bar above all? |
|---|---|---:|---:|---:|---:|---|---|
| 2026-12-24 | 10:40 | 1185.90 | 1186.69 | 1188.08 | 1187.29 | YES | **YES → trade** |
| 2026-12-24 | 11:35 | 1188.60 | 1188.08 | 1188.17 | 1187.45 | no | yes |
| 2026-12-24 | 14:20 | 1175.00 | 1173.74 | 1174.17 | 1183.45 | no | no |
| 2026-12-24 | 14:30 | 1176.30 | 1174.52 | 1174.57 | 1183.24 | no | no |
| 2026-12-24 | 14:55 | 1178.00 | 1177.41 | 1176.73 | 1181.79 | no | no |
| 2026-12-24 | 15:25 | 1176.00 | 1176.61 | 1176.50 | 1180.70 | YES | no |
| 2026-12-28 | 10:05 | 1172.80 | 1169.57 | 1169.98 | 1168.08 | no | yes |
| 2026-12-28 | 11:15 | 1183.00 | 1181.90 | 1179.79 | 1173.97 | no | yes |
| 2026-12-28 | 11:25 | 1184.00 | 1182.70 | 1180.81 | 1174.44 | no | yes |
| 2026-12-28 | 12:05 | 1175.30 | 1178.22 | 1178.84 | 1175.46 | YES | no |
| 2026-12-28 | 12:25 | 1176.10 | 1176.91 | 1177.65 | 1175.46 | no | no |
| 2026-12-28 | 12:30 | 1176.10 | 1176.75 | 1177.46 | 1175.46 | no | no |
| 2026-12-29 | 09:15 | 1180.30 | 1177.27 | 1177.14 | 1178.70 | no | no |
| 2026-12-29 | 10:15 | 1177.00 | 1176.67 | 1176.67 | 1176.64 | no | no |
| 2026-12-29 | 10:40 | 1179.80 | 1178.16 | 1177.68 | 1177.12 | no | yes |
| 2026-12-29 | 11:15 | 1176.90 | 1179.15 | 1178.96 | 1178.04 | YES | no |
| 2026-12-29 | 11:50 | 1170.00 | 1172.50 | 1174.10 | 1176.36 | YES | no |
| 2026-12-29 | 12:15 | 1169.60 | 1170.38 | 1171.77 | 1176.04 | YES | no |
| 2026-12-29 | 13:30 | 1171.70 | 1170.24 | 1170.14 | 1174.45 | no | no |
| 2026-12-29 | 14:00 | 1170.90 | 1170.04 | 1170.04 | 1174.29 | no | no |
| 2026-12-30 | 09:15 | 1174.60 | 1171.40 | 1171.18 | 1172.13 | no | yes |
| 2026-12-30 | 09:40 | 1166.70 | 1169.42 | 1169.98 | 1170.79 | YES | no |
| 2026-12-30 | 09:50 | 1163.00 | 1167.25 | 1168.44 | 1169.04 | YES | no |
| 2026-12-30 | 10:30 | 1155.10 | 1157.12 | 1159.81 | 1163.62 | YES | no |
| 2026-12-30 | 10:55 | 1145.90 | 1151.24 | 1154.39 | 1158.41 | YES | no |
| 2026-12-30 | 11:15 | 1143.20 | 1147.35 | 1150.40 | 1155.62 | YES | no |
| 2026-12-30 | 11:25 | 1143.90 | 1146.04 | 1148.84 | 1152.62 | YES | no |
| 2026-12-30 | 12:35 | 1143.50 | 1143.07 | 1143.67 | 1148.39 | no | no |
| 2026-12-30 | 12:45 | 1141.60 | 1142.78 | 1143.35 | 1148.28 | YES | no |
| 2026-12-30 | 12:50 | 1141.90 | 1142.60 | 1143.17 | 1148.24 | YES | no |
| 2026-12-30 | 13:00 | 1141.40 | 1142.07 | 1142.69 | 1148.17 | YES | no |
| 2026-12-30 | 13:05 | 1141.90 | 1142.04 | 1142.59 | 1148.13 | YES | no |
| 2026-12-30 | 13:40 | 1140.00 | 1140.23 | 1140.88 | 1147.63 | YES | no |
| 2026-12-30 | 13:45 | 1139.50 | 1140.08 | 1140.70 | 1147.46 | YES | no |
| 2026-12-30 | 14:25 | 1145.00 | 1142.29 | 1141.82 | 1146.39 | no | no |
| 2026-12-30 | 14:55 | 1142.10 | 1142.23 | 1142.08 | 1146.18 | no | no |
| 2026-12-31 | 10:25 | 1123.80 | 1127.29 | 1129.50 | 1129.23 | YES | **YES → trade** |
| 2026-12-31 | 11:05 | 1124.70 | 1127.14 | 1128.22 | 1129.83 | YES | no |

- 28/12: 1 below-all pin (12:05, margin only ₹0.16), no reclaim. 29/12: 3 below-all pins, no reclaim. 30/12: 11 below-all pins in a downtrend (₹1174 → ₹1140), **zero** reclaims. 31/12: the 10:25 signal (only confirmed reclaim in 28–31 Dec) plus an 11:05 pin that did not reclaim.
- The 24/12 10:40 confirmed reclaim is warmup data only and outside the 28–31 Dec report window.

## 8. Verdict

1. **Indicator math is correct and robust for APLLTD**: the 10:25 setup passes every pin threshold by wide margins and sits ₹3.49–₹5.70 below all three levels; the 10:30 entry clears all three by ₹2.48–₹4.09 under continuous EMA, per-session EMA, and four VWAP definitions. This is one of the *least* knife-edge signals in the 56-trade list (33 of 56 have <0.05% clearance on a leg; APLLTD's thinnest margin is 0.22%).
2. **The plausible inaccuracy source is the feed, not the indicators**: APLLTD traded ~1.9–2.5 lakh shares/day over 24–30 Dec; the pin low is a single minute (10:27) printing ₹1120.40 on 3,107 shares. If the user's chart (NSE/TV ticks) shows materially different closes/lows in 10:25–10:30, that is a Yahoo-5m vs exchange-tick bar-construction difference in an illiquid name.
3. **The trade outcome is correctly simulated**: entry ₹1132.40 → stop-out ₹1120.30 on the 11:10 bar = −1.245% net. The later recovery to ₹1157.10 does not change the stop-first result.

To reconcile tick-by-tick, send the chart's EMA9/EMA15/VWAP readings at 10:25 and 10:30 on 31 Dec — they would need to differ from ₹1127.29/₹1129.50/₹1129.23 and ₹1128.31/₹1129.87/₹1129.92 by >₹2.4–3.2 to flip either leg.
