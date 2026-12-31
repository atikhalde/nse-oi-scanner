# 5-min Bullish Pin Bar → EMA9/EMA15/VWAP Reclaim — Backtest Report

**Backtest first, entry logic later.** This document reports only historical results; no live entry/alert code has been written.

## 1. Rule as tested

1. **Setup bar** (5-min): bullish pin-bar / hammer shape — lower wick ≥ 2× real body and ≥ 2× upper wick, body ≤ 35% of the bar range, close in the upper 40% of the range, range ≥ 0.10% of price; **close below EMA9, EMA15 and anchored session VWAP**.
2. **Confirmation / reversal bar** (next 5-min bar): **close above EMA9, EMA15 and VWAP**.
3. **Entry**: at the **close** of that confirmation bar (no look-ahead). Initial stop = setup pin-bar low, target = 2R, square-off 15:15 IST, NSE intraday statutory charges + stock slippage from `costs.py` (~0.146% round trip, 0.176% when stopped out).

Indicator conventions: SMA-seeded EMA9/EMA15 with α = 2/(length+1) — identical to `nse_scanner/ta.py:ema()` and Pine `ta.ema`; VWAP = cumulative `(H+L+C)/3 × volume / volume` anchored at 09:15 IST; EMA/VWAP reset each session by default. Zero-volume and partial bars are dropped. Because the user's chart shows the Pine/TradingView style, this is the primary convention; first-close-seeded EMA and continuous-EMA variants are discussed below.

## 2. Data

- **Backtest sample**: `/home/user/nse-oi-scanner/data/history` — 70 NSE F&O stocks × 60 sessions (2026-09-09 → 2026-12-08), **4200 stock-sessions**, 5-min IST OHLCV. Source: the repo's bootstrap 5m history cache (commit `0730bd6145`).
- **Case study**: `/home/user/nse-oi-scanner/analysis/pinbar_reversal/data/data/APLLTD_2026-12-31.csv` — exact Yahoo `APLLTD.NS` 5-min bars for 2026-12-31 (09:15–11:05 IST) plus 1-min bars for the follow-through check.
- Engine: `analysis/pinbar_reversal/backtest.py`; repeat the study with `python analysis/pinbar_reversal/study.py`.

## 3. APLLTD, 31/12/2026 — deep candle analysis

The requested **10:25–10:30 (setup)** and **10:30–10:35 (confirmation/reversal)** candles, with SMA-seeded EMA9/EMA15 and session-anchored VWAP:

| Bar (IST) | O | H | L | C | Volume | EMA9 | EMA15 | VWAP | Low wick | Body | Upper wick | Close pos |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10:15 | 1129.70 | 1129.70 | 1124.00 | 1126.60 | 1,178 | 1128.83 | None | 1130.23 | 2.60 | 3.10 | 0.00 | 0.46 |
| 10:20 | 1125.60 | 1126.00 | 1123.60 | 1123.80 | 1,774 | 1127.82 | None | 1130.01 | 0.20 | 1.80 | 0.40 | 0.08 |
| 10:25 | 1124.50 | 1125.00 | 1120.40 | 1123.80 | 5,598 | 1127.02 | 1129.07 | 1129.23 | 3.40 | 0.70 | 0.50 | 0.74 |
| 10:30 | 1128.50 | 1133.20 | 1128.50 | 1132.40 | 24,094 | 1128.09 | 1129.49 | 1129.92 | 0.00 | 3.90 | 0.80 | 0.83 |
| 10:35 | 1131.60 | 1134.70 | 1129.70 | 1129.90 | 13,155 | 1128.46 | 1129.54 | 1130.15 | 0.20 | 1.70 | 3.10 | 0.04 |
| 10:40 | 1129.90 | 1130.20 | 1128.40 | 1129.00 | 1,540 | 1128.56 | 1129.47 | 1130.13 | 0.60 | 0.90 | 0.30 | 0.33 |

**10:25–10:30 setup candle** (`O 1124.50 H 1125.00 L 1120.40 C 1123.80`, 5,598 shares):
- Close `1123.80` is below all three: EMA9 `1127.02`, EMA15 `1129.07`, VWAP `1129.23` (the whole high `1125.00` is below all three too, so even the strict version passes).
- Lower wick `3.40` vs body `0.70` (4.86×) and upper wick `0.50` (6.80×); body only 15.2% of the `4.60` range; close at 73.9% of the range; range 0.409% of price — a textbook bullish pin bar at the 1120–1124 demand zone (the 10:15 low was `1124.00`, 10:20 low `1123.60`).

**10:30–10:35 confirmation candle** (`O 1128.50 H 1133.20 L 1128.50 C 1132.40`, 24,094 shares):
- Close `1132.40` reclaims all three: EMA9 `1128.09`, EMA15 `1129.49`, VWAP `1129.92`. Gap-up open `1128.50`, no lower wick, close at 83% of range, **4.3× the setup volume** — a clean reversal/momentum candle. Entry per rule = `1132.40` at 10:35.
- Stop below pin low `1120.40` ⇒ risk `12.00` (1.06%); 2R target `1156.40` (just under the 09:15 high `1155.30` and the `1150` level visible in the chart).

**Follow-through (10:35 onward)** — the trade failed:
- 10:35–10:40 bar closed `1129.90` (below VWAP `1130.15`), and by 11:05 the price was `1123.80` (−0.76% from entry); MFE was only +0.20% (`1134.70`), MAE −0.83% within the saved 5-min window.
- Yahoo 1-min bars show a further slide to `1118.50` around 11:12 IST — **below the `1120.40` pin low**, so a stop placed under the pin bar would have been hit (~−1.06% gross, ~−1.22% net).
- In the supplied chart screenshot the last green candle at '10:35' shows `O 1123.90 H 1133.00 C 1130.40` with a long lower wick near `1118` and an 'ENTRY 1124' annotation. That price action (the `1118` sweep) matches Yahoo's ~11:12 IST 1-min low, **not** Yahoo's 10:35 5-min bar — so the screenshot's broker bar labelling/timestamp is offset from Yahoo's 5-min stamps by roughly half an hour (or uses a different bar-boundary convention). The EMA lines and VWAP in the screenshot are unlabelled, so EMA seeding cannot be verified from the image. Both interpretations are therefore reported:
  - **Yahoo 5-min stamps (used in this backtest)**: 10:25 hammer → 10:30 triple reclaim → entry `1132.40` → loss.
  - **If the screenshot's 10:35 hammer candle is the setup**: it forms *after* the 10:30 reclaim, so the 'next candle close above all three' rule is not met on the available data; the annotation 'ENTRY 1124' is a break-of-support/sweep entry, a different setup from the stated rule.

**EMA-seeding sensitivity on this exact pair of candles**: with first-close-seeded EMAs (instead of SMA-seeded Pine parity), 10:30 EMA15 ≈ `1137.48`, so the `1132.40` close is **below** EMA15 and the triple reclaim would not fire. SMA-seeded/Pine EMAs are used for the backtest because that matches `nse_scanner/ta.py` and TradingView.

## 4. Multi-day backtest — headline result

| Metric | Value |
|---|---|
| Stock-sessions | 4,200 |
| Pin bars below EMA9/15/VWAP | 6,573 (5,347 with the entire candle below all three) |
| Next-bar triple reclaims / trades | 235 (3.6% conversion) |
| Win rate (net) | 28.51% |
| Average net return / trade | -0.1967% (95% CI -0.2592% … -0.1343%, t = -6.18) |
| Average R-multiple (gross) | -0.093R |
| Profit factor (net) | 0.396 |
| Cumulative net return | -46.235% |
| Exit breakdown | SL: 126, SQUARE_OFF: 62, T2R: 47 |
| Average MFE / MAE | +0.3597% / -0.3270% |
| Symbols with ≥ 1 trade | 69 (15 net-positive; median symbol mean -0.2574%) |

The rule is **statistically significantly negative** (t = −6.18 on 235 trades). The 10:25/10:30 APLLTD example is representative, not an outlier.

## 5. Sensitivity: exit/model variants

| Variant | Trades | Win % | Avg net % | Avg R | Profit factor |
|---|---:|---:|---:|---:|---:|
| Baseline (close below all 3) | 235 | 28.5 | -0.1967 | -0.093 | 0.396 |
| Strict: whole setup candle below all 3 | 133 | 20.3 | -0.2853 | -0.317 | 0.253 |
| Costs / slippage OFF | 235 | 34.5 | -0.0344 | -0.093 | 0.836 |
| Continuous EMA across sessions | 299 | 28.8 | -0.1893 | -0.099 | 0.465 |
| Continuous EMA + strict below | 175 | 21.1 | -0.2916 | -0.290 | 0.278 |
| Bullish confirmation candle required | 230 | 29.1 | -0.1978 | -0.095 | 0.400 |
| Stop = confirmation candle low | 232 | 24.6 | -0.1993 | -0.186 | 0.327 |
| Stop = fixed 0.5% | 235 | 31.1 | -0.1594 | +0.000 | 0.548 |
| Target = 1R | 235 | 40.9 | -0.1700 | -0.039 | 0.365 |
| Target = 1.5R | 235 | 34.5 | -0.1806 | -0.054 | 0.405 |
| Target = 3R | 235 | 25.5 | -0.1979 | -0.069 | 0.413 |
| No target (square-off / SL only) | 235 | 23.0 | -0.2043 | -0.083 | 0.410 |
| Cooldown 6 bars between entries | 232 | 28.9 | -0.1936 | -0.082 | 0.403 |
| Looser pin: wick/body ≥ 1.5, wick/upper ≥ 1.5 | 278 | 28.4 | -0.2063 | -0.110 | 0.389 |
| Stronger pin: wick/body ≥ 3, close ≥ 70% of range | 132 | 28.0 | -0.1938 | -0.111 | 0.421 |
| Minimum pin range ≥ 0.20% | 70 | 37.1 | -0.0603 | +0.159 | 0.779 |

Nothing in the core specification flips the sign: strict below-all is worse (−0.285%), continuous EMA is still −0.189%, every stop/target combination loses, and even with **costs switched off** the average is −0.0344% (PF 0.836) — i.e. there is essentially **no gross edge** for costs to destroy. Costs/slippage (~0.146% round trip, 0.176% when stopped out) account for most, but not all, of the −0.197% net loss.

### Entry/exit timing sanity check

| Exit rule (entry = confirmation close) | n | Avg net % | Win % | t-stat |
|---|---:|---:|---:|---:|
| Next bar close | 224 | -0.1468 | 16.1 | -11.35 |
| Hold 2 bars | 218 | -0.1543 | 21.1 | -9.23 |
| Hold 3 bars | 212 | -0.1430 | 23.6 | -6.54 |
| Hold 5 bars | 210 | -0.1589 | 27.1 | -6.84 |
| Hold 10 bars | 202 | -0.1737 | 27.7 | -5.64 |
| Square-off 15:15 | 235 | -0.0845 | 39.1 | -1.26 |

Holding to square-off is roughly break-even before noise (t = −1.26), but every short hold and the 2R/SL framework loses. Buying at the **open** of the confirmation candle would show +0.105% (63.8% wins), but that is pure look-ahead: the signal is only known at that candle's close.

## 6. Conditional breakdown (post-hoc, exploratory)

| Dimension | Bucket | n | Avg net % | Win % | t-stat |
|---|---|---:|---:|---:|---:|
| Entry hour | 11:xx | 60 | -0.1865 | 35.0 | -2.52 |
| Entry hour | 12:xx | 42 | -0.0841 | 38.1 | -0.90 |
| Entry hour | 10:xx | 37 | -0.2126 | 29.7 | -2.72 |
| Entry hour | 13:xx | 36 | -0.3228 | 16.7 | -5.93 |
| Entry hour | 14:xx | 36 | -0.1744 | 30.6 | -2.33 |
| Entry hour | 15:xx | 24 | -0.2393 | 8.3 | -4.87 |
| Setup candle entirely below 3 | yes | 133 | -0.2853 | 20.3 | -6.97 |
| Setup candle entirely below 3 | no | 102 | -0.0813 | 39.2 | -1.68 |
| Pin wick / body | ≥5 | 102 | -0.2468 | 23.5 | -5.68 |
| Pin wick / body | 3–5 | 68 | -0.1394 | 35.3 | -1.98 |
| Pin wick / body | <3 | 65 | -0.1782 | 29.2 | -3.17 |
| Pin range % | <0.20 | 165 | -0.2546 | 24.8 | -7.70 |
| Pin range % | 0.20–0.40 | 62 | -0.0858 | 33.9 | -1.24 |
| Pin range % | ≥0.40 | 8 | +0.1374 | 62.5 | +0.43 |
| Confirmation vol / avg20 | <1 | 125 | -0.1993 | 31.2 | -4.70 |
| Confirmation vol / avg20 | 1–2 | 57 | -0.1765 | 28.1 | -2.95 |
| Confirmation vol / avg20 | ≥2 | 53 | -0.2126 | 22.6 | -2.75 |
| Entry above VWAP % | <0.10 | 127 | -0.2231 | 27.6 | -6.26 |
| Entry above VWAP % | 0.10–0.30 | 86 | -0.1756 | 27.9 | -3.14 |
| Entry above VWAP % | ≥0.30 | 22 | -0.1274 | 36.4 | -0.78 |
| Stop distance % | <0.50 | 180 | -0.2204 | 26.1 | -7.77 |
| Stop distance % | 0.50–1.00 | 44 | -0.1128 | 34.1 | -1.00 |
| Stop distance % | ≥1.00 | 11 | -0.1451 | 45.5 | -0.67 |
| Month | 2026-10 | 81 | -0.2592 | 23.5 | -5.02 |
| Month | 2026-11 | 78 | -0.0506 | 42.3 | -0.86 |
| Month | 2026-09 | 50 | -0.2793 | 22.0 | -4.16 |
| Month | 2026-12 | 26 | -0.2817 | 15.4 | -3.55 |

No bucket shows a credible positive expectancy; the single positive bucket (pin range ≥ 0.40%) has only 8 trades. Stronger 'strictly below' pins perform *worse*, and high confirmation volume does not help. These cuts are exploratory and should not be used as filters without out-of-sample validation.

## 7. Conclusion & next step

- The stated rule — bullish pin bar below EMA9/EMA15/VWAP, next 5-min close above all three, entry at that close — **does not have a tradeable long edge** on 4,200 NSE F&O stock-sessions with realistic NSE intraday costs: −0.197%/trade (t = −6.18), 28.5% win rate, PF 0.396.
- APLLTD on 31/12/2026 is a clean textbook example of both the setup and the failure mode: the reclaim candle closes above all three, but the move is immediately sold and the pin-bar low is swept.
- **No entry/alert logic has been created yet**, per your instruction to backtest first. Before building it, we should decide whether to (a) stop here, (b) test an additional confluence/edge on top of this setup (e.g. higher-timeframe trend, volume/OI, stronger location at session VWAP, different stop/target/exit), or (c) define the entry on the broker's exact bar convention shown in your screenshot so signals align with your chart.
