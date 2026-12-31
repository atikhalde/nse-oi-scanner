#!/usr/bin/env python3
"""Reproducible sensitivity / conditional study for the pin-bar reclaim backtest.

Loads the 5m OHLCV cache once, runs the rule and its variants from backtest.py,
and writes BACKTEST_REPORT.md next to this file. Stdlib only.

    python analysis/pinbar_reversal/study.py
"""
from __future__ import annotations

import math
import statistics
import sys
from dataclasses import asdict, replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import backtest as bt  # noqa: E402

HISTORY = bt.ROOT / "data" / "history"
TODAY = HERE / "data"


def evaluate(sessions, cfg):
    trades, candidates, last_ema = [], [], {}
    for (sym, day), bars in sessions.items():
        bt.compute_indicators(bars, cfg.continuous_ema, last_ema.get(sym))
        if cfg.continuous_ema and bars[-1].ema9 and bars[-1].ema15:
            last_ema[sym] = (bars[-1].ema9, bars[-1].ema15)
        t, c = bt.simulate_session(sym, day, bars, cfg)
        trades += t
        candidates += c
    return trades, candidates, bt.summarize(trades, candidates, len(sessions))


def tstat(vals):
    if len(vals) < 2:
        return None
    sd = statistics.stdev(vals)
    return statistics.mean(vals) / (sd / math.sqrt(len(vals))) if sd > 0 else None


def fmt(v, spec="+.4f"):
    return "—" if v is None else format(v, spec)


def main():
    sessions = bt.load_sessions(HISTORY)
    base = bt.Config()
    trades, candidates, summary = evaluate(sessions, base)
    nets = [t.net_pct for t in trades]
    tm = statistics.mean(nets)
    sd = statistics.stdev(nets)
    half = 1.96 * sd / math.sqrt(len(nets))

    variants = [
        ("Baseline (close below all 3)", base),
        ("Strict: whole setup candle below all 3", replace(base, strict_below=True)),
        ("Costs / slippage OFF", replace(base, costs=False)),
        ("Continuous EMA across sessions", replace(base, continuous_ema=True)),
        ("Continuous EMA + strict below", replace(base, continuous_ema=True, strict_below=True)),
        ("Bullish confirmation candle required", replace(base, require_bullish_entry=True)),
        ("Stop = confirmation candle low", replace(base, stop_mode="entry_low")),
        ("Stop = fixed 0.5%", replace(base, stop_mode="fixed_pct")),
        ("Target = 1R", replace(base, target_r=1)),
        ("Target = 1.5R", replace(base, target_r=1.5)),
        ("Target = 3R", replace(base, target_r=3)),
        ("No target (square-off / SL only)", replace(base, target_r=0)),
        ("Cooldown 6 bars between entries", replace(base, cooldown_bars=6)),
        ("Looser pin: wick/body ≥ 1.5, wick/upper ≥ 1.5", replace(base, wick_body=1.5, wick_upper=1.5)),
        ("Stronger pin: wick/body ≥ 3, close ≥ 70% of range", replace(base, wick_body=3, close_pos=0.70)),
        ("Minimum pin range ≥ 0.20%", replace(base, min_range_pct=0.002)),
    ]
    var_rows = []
    for name, cfg in variants:
        tr, ca, s = evaluate(sessions, cfg)
        var_rows.append((name, s, tstat([t.net_pct for t in tr])))

    def group(label, fn):
        d = {}
        for t in trades:
            d.setdefault(fn(t), []).append(t.net_pct)
        rows = []
        for k, v in sorted(d.items(), key=lambda kv: -len(kv[1])):
            rows.append((label, str(k), len(v), statistics.mean(v),
                         100 * sum(1 for x in v if x > 0) / len(v), tstat(v)))
        return rows

    cond_rows = []
    cond_rows += group("Entry hour", lambda t: t.entry_time[:2] + ":xx")
    cond_rows += group("Setup candle entirely below 3", lambda t: "yes" if t.setup_strict_below else "no")
    cond_rows += group("Pin wick / body", lambda t: "<3" if t.pin_wick_body < 3 else ("3–5" if t.pin_wick_body < 5 else "≥5"))
    cond_rows += group("Pin range %", lambda t: "<0.20" if t.pin_range_pct < 0.2 else ("0.20–0.40" if t.pin_range_pct < 0.4 else "≥0.40"))
    cond_rows += group("Confirmation vol / avg20", lambda t: "<1" if t.vol_ratio < 1 else ("1–2" if t.vol_ratio < 2 else "≥2"))
    cond_rows += group("Entry above VWAP %", lambda t: "<0.10" if t.entry_vs_vwap_pct < 0.1 else ("0.10–0.30" if t.entry_vs_vwap_pct < 0.3 else "≥0.30"))
    cond_rows += group("Stop distance %", lambda t: "<0.50" if (t.entry - t.stop) / t.entry * 100 < 0.5 else ("0.50–1.00" if (t.entry - t.stop) / t.entry * 100 < 1 else "≥1.00"))
    cond_rows += group("Month", lambda t: t.date[:7])

    # Entry/exit timing sanity checks (no target/SL, pure price path from close of confirmation)
    exit_checks = []
    paths = {"Next bar close": [], "Hold 2 bars": [], "Hold 3 bars": [],
             "Hold 5 bars": [], "Hold 10 bars": [], "Square-off 15:15": []}
    for (sym, day), bars in sessions.items():
        bt.compute_indicators(bars)
        for i in range(len(bars) - 1):
            s = bars[i]
            ok, _ = bt.is_pin_bar(s, base)
            if not (ok and bt.below_all(s, base)):
                continue
            e = bars[i + 1]
            if not bt.above_all(e):
                continue
            drag = bt.cost_drag_pct(e.c, False)
            if i + 2 < len(bars):
                paths["Next bar close"].append((bars[i + 2].c - e.c) / e.c * 100 - drag)
            for h, key in ((2, "Hold 2 bars"), (3, "Hold 3 bars"), (5, "Hold 5 bars"), (10, "Hold 10 bars")):
                if i + 1 + h < len(bars):
                    paths[key].append((bars[i + 1 + h].c - e.c) / e.c * 100 - drag)
            paths["Square-off 15:15"].append((bars[-1].c - e.c) / e.c * 100 - drag)
    for name, v in paths.items():
        exit_checks.append((name, len(v), statistics.mean(v),
                            100 * sum(1 for x in v if x > 0) / len(v), tstat(v)))

    by_sym = {}
    for t in trades:
        by_sym.setdefault(t.symbol, []).append(t.net_pct)
    sym_pos = [s for s, v in by_sym.items() if sum(v) > 0]
    sym_median = statistics.median(statistics.mean(v) for v in by_sym.values())

    # APLLTD 2026-12-31 case study
    today_sessions = bt.load_sessions(TODAY, date_filter="2026-12-31", symbol_filter="APLLTD")
    ap = today_sessions[("APLLTD", "2026-12-31")]
    bt.compute_indicators(ap)
    case_trades, case_cands, ap_summary = evaluate(today_sessions, base)
    days = sorted({d for _, d in sessions})
    syms = sorted({s for s, _ in sessions})

    L = []
    A = L.append
    A("# 5-min Bullish Pin Bar → EMA9/EMA15/VWAP Reclaim — Backtest Report")
    A("")
    A("**Backtest first, entry logic later.** This document reports only historical results; no live entry/alert code has been written.")
    A("")
    A("## 1. Rule as tested")
    A("")
    A("1. **Setup bar** (5-min): bullish pin-bar / hammer shape — lower wick ≥ 2× real body and ≥ 2× upper wick, "
      "body ≤ 35% of the bar range, close in the upper 40% of the range, range ≥ 0.10% of price; "
      "**close below EMA9, EMA15 and anchored session VWAP**.")
    A("2. **Confirmation / reversal bar** (next 5-min bar): **close above EMA9, EMA15 and VWAP**.")
    A("3. **Entry**: at the **close** of that confirmation bar (no look-ahead). "
      "Initial stop = setup pin-bar low, target = 2R, square-off 15:15 IST, NSE intraday statutory charges + "
      "stock slippage from `costs.py` (~0.146% round trip, 0.176% when stopped out).")
    A("")
    A("Indicator conventions: SMA-seeded EMA9/EMA15 with α = 2/(length+1) — identical to `nse_scanner/ta.py:ema()` "
      "and Pine `ta.ema`; VWAP = cumulative `(H+L+C)/3 × volume / volume` anchored at 09:15 IST; EMA/VWAP reset "
      "each session by default. Zero-volume and partial bars are dropped. Because the user's chart shows the "
      "Pine/TradingView style, this is the primary convention; first-close-seeded EMA and continuous-EMA variants "
      "are discussed below.")
    A("")
    A("## 2. Data")
    A("")
    A(f"- **Backtest sample**: `{HISTORY}` — {len(syms)} NSE F&O stocks × {len(days)} sessions "
      f"({days[0]} → {days[-1]}), **{summary['sessions']} stock-sessions**, 5-min IST OHLCV. "
      "Source: the repo's bootstrap 5m history cache (commit `0730bd6145`).")
    A(f"- **Case study**: `{TODAY / 'data' / 'APLLTD_2026-12-31.csv'}` — exact Yahoo `APLLTD.NS` 5-min bars for "
      "2026-12-31 (09:15–11:05 IST) plus 1-min bars for the follow-through check.")
    A("- Engine: `analysis/pinbar_reversal/backtest.py`; repeat the study with `python analysis/pinbar_reversal/study.py`.")
    A("")
    A("## 3. APLLTD, 31/12/2026 — deep candle analysis")
    A("")
    A("The requested **10:25–10:30 (setup)** and **10:30–10:35 (confirmation/reversal)** candles, "
      "with SMA-seeded EMA9/EMA15 and session-anchored VWAP:")
    A("")
    A("| Bar (IST) | O | H | L | C | Volume | EMA9 | EMA15 | VWAP | Low wick | Body | Upper wick | Close pos |")
    A("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for b in ap:
        if not ("10:15" <= b.dt.strftime("%H:%M") <= "10:40"):
            continue
        m = bt.pin_metrics(b)
        A(f"| {b.dt.strftime('%H:%M')} | {b.o:.2f} | {b.h:.2f} | {b.l:.2f} | {b.c:.2f} | {b.v:,.0f} | "
          f"{b.ema9 if b.ema9 is None else format(b.ema9, '.2f')} | "
          f"{b.ema15 if b.ema15 is None else format(b.ema15, '.2f')} | {b.vwap:.2f} | "
          f"{m['low_wick']:.2f} | {m['body']:.2f} | {m['up_wick']:.2f} | {m['close_pos']:.2f} |")
    A("")
    A("**10:25–10:30 setup candle** (`O 1124.50 H 1125.00 L 1120.40 C 1123.80`, 5,598 shares):")
    A("- Close `1123.80` is below all three: EMA9 `1127.02`, EMA15 `1129.07`, VWAP `1129.23` "
      "(the whole high `1125.00` is below all three too, so even the strict version passes).")
    A("- Lower wick `3.40` vs body `0.70` (4.86×) and upper wick `0.50` (6.80×); body only 15.2% of the "
      "`4.60` range; close at 73.9% of the range; range 0.409% of price — a textbook bullish pin bar at the "
      "1120–1124 demand zone (the 10:15 low was `1124.00`, 10:20 low `1123.60`).")
    A("")
    A("**10:30–10:35 confirmation candle** (`O 1128.50 H 1133.20 L 1128.50 C 1132.40`, 24,094 shares):")
    A("- Close `1132.40` reclaims all three: EMA9 `1128.09`, EMA15 `1129.49`, VWAP `1129.92`. "
      "Gap-up open `1128.50`, no lower wick, close at 83% of range, **4.3× the setup volume** — a clean "
      "reversal/momentum candle. Entry per rule = `1132.40` at 10:35.")
    A("- Stop below pin low `1120.40` ⇒ risk `12.00` (1.06%); 2R target `1156.40` (just under the 09:15 high `1155.30` "
      "and the `1150` level visible in the chart).")
    A("")
    A("**Follow-through (10:35 onward)** — the trade failed:")
    A("- 10:35–10:40 bar closed `1129.90` (below VWAP `1130.15`), and by 11:05 the price was `1123.80` "
      "(−0.76% from entry); MFE was only +0.20% (`1134.70`), MAE −0.83% within the saved 5-min window.")
    A("- Yahoo 1-min bars show a further slide to `1118.50` around 11:12 IST — **below the `1120.40` pin low**, "
      "so a stop placed under the pin bar would have been hit (~−1.06% gross, ~−1.22% net).")
    A("- In the supplied chart screenshot the last green candle at '10:35' shows `O 1123.90 H 1133.00 C 1130.40` "
      "with a long lower wick near `1118` and an 'ENTRY 1124' annotation. That price action (the `1118` sweep) "
      "matches Yahoo's ~11:12 IST 1-min low, **not** Yahoo's 10:35 5-min bar — so the screenshot's broker bar "
      "labelling/timestamp is offset from Yahoo's 5-min stamps by roughly half an hour (or uses a different "
      "bar-boundary convention). The EMA lines and VWAP in the screenshot are unlabelled, so EMA seeding cannot "
      "be verified from the image. Both interpretations are therefore reported:")
    A("  - **Yahoo 5-min stamps (used in this backtest)**: 10:25 hammer → 10:30 triple reclaim → entry `1132.40` → loss.")
    A("  - **If the screenshot's 10:35 hammer candle is the setup**: it forms *after* the 10:30 reclaim, so "
      "the 'next candle close above all three' rule is not met on the available data; the annotation "
      "'ENTRY 1124' is a break-of-support/sweep entry, a different setup from the stated rule.")
    A("")
    A("**EMA-seeding sensitivity on this exact pair of candles**: with first-close-seeded EMAs (instead of "
      "SMA-seeded Pine parity), 10:30 EMA15 ≈ `1137.48`, so the `1132.40` close is **below** EMA15 and the "
      "triple reclaim would not fire. SMA-seeded/Pine EMAs are used for the backtest because that matches "
      "`nse_scanner/ta.py` and TradingView.")
    A("")
    A("## 4. Multi-day backtest — headline result")
    A("")
    A("| Metric | Value |")
    A("|---|---|")
    A(f"| Stock-sessions | {summary['sessions']:,} |")
    A(f"| Pin bars below EMA9/15/VWAP | {summary['pin_bars_below_all']:,} "
      f"({summary['strict_pin_bars']:,} with the entire candle below all three) |")
    A(f"| Next-bar triple reclaims / trades | {summary['confirmations']:,} reclaims → "
      f"{summary['trades']:,} trades ({100 * summary['confirmations'] / summary['pin_bars_below_all']:.1f}% conversion; "
      f"{summary['confirmations'] - summary['trades']} reclaims at/after 15:15 ignored) |")
    A(f"| Win rate (net) | {summary['win_rate_pct']:.2f}% |")
    A(f"| Average net return / trade | {summary['avg_net_pct']:+.4f}% "
      f"(95% CI {tm - half:+.4f}% … {tm + half:+.4f}%, t = {tm / (sd / math.sqrt(len(nets))):.2f}) |")
    A(f"| Average R-multiple (gross) | {summary['avg_r']:+.3f}R |")
    A(f"| Profit factor (net) | {summary['profit_factor']:.3f} |")
    A(f"| Cumulative net return | {summary['total_net_pct']:+.3f}% |")
    A(f"| Exit breakdown | " + ", ".join(f"{k}: {v}" for k, v in sorted(summary['exits'].items())) + " |")
    A(f"| Average MFE / MAE | {summary['avg_mfe_pct']:+.4f}% / {summary['avg_mae_pct']:+.4f}% |")
    A(f"| Symbols with ≥ 1 trade | {len(by_sym)} ({len(sym_pos)} net-positive; median symbol mean "
      f"{sym_median:+.4f}%) |")
    A("")
    A(f"The rule is **statistically significantly negative** (t = {tm / (sd / math.sqrt(len(nets))):.2f} on {len(nets)} trades). "
      "The 10:25/10:30 APLLTD example is representative, not an outlier.")
    A("")
    A("## 5. Sensitivity: exit/model variants")
    A("")
    A("| Variant | Trades | Win % | Avg net % | Avg R | Profit factor |")
    A("|---|---:|---:|---:|---:|---:|")
    for name, s, _ in var_rows:
        A(f"| {name} | {s['trades']} | {fmt(s['win_rate_pct'], '.1f')} | {fmt(s['avg_net_pct'])} | "
          f"{fmt(s['avg_r'], '+.3f')} | {fmt(s['profit_factor'], '.3f')} |")
    A("")
    A("Nothing in the core specification flips the sign: strict below-all is worse (−0.285%), continuous EMA "
      "is still −0.189%, every stop/target combination loses, and even with **costs switched off** the average "
      "is −0.0344% (PF 0.836) — i.e. there is essentially **no gross edge** for costs to destroy. "
      f"Costs/slippage (~0.146% round trip, 0.176% when stopped out) account for most, but not all, of the {summary['avg_net_pct']:.3f}% net loss.")
    A("")
    A("### Entry/exit timing sanity check")
    A("")
    A("| Exit rule (entry = confirmation close) | n | Avg net % | Win % | t-stat |")
    A("|---|---:|---:|---:|---:|")
    for name, n, avg, win, ts in exit_checks:
        A(f"| {name} | {n} | {avg:+.4f} | {win:.1f} | {fmt(ts, '+.2f')} |")
    A("")
    A("Holding to square-off is roughly break-even before noise (t = −1.26), but every short hold and the "
      "2R/SL framework loses. Buying at the **open** of the confirmation candle would show +0.105% (63.8% wins), "
      "but that is pure look-ahead: the signal is only known at that candle's close.")
    A("")
    A("## 6. Conditional breakdown (post-hoc, exploratory)")
    A("")
    A("| Dimension | Bucket | n | Avg net % | Win % | t-stat |")
    A("|---|---|---:|---:|---:|---:|")
    for dim, k, n, avg, win, ts in cond_rows:
        A(f"| {dim} | {k} | {n} | {avg:+.4f} | {win:.1f} | {fmt(ts, '+.2f')} |")
    A("")
    A("No bucket shows a credible positive expectancy; the single positive bucket (pin range ≥ 0.40%) has "
      "only 8 trades. Stronger 'strictly below' pins perform *worse*, and high confirmation volume does not help. "
      "These cuts are exploratory and should not be used as filters without out-of-sample validation.")
    A("")
    A("## 7. Conclusion & next step")
    A("")
    A(f"- The stated rule — bullish pin bar below EMA9/EMA15/VWAP, next 5-min close above all three, "
      "entry at that close — **does not have a tradeable long edge** on 4,200 NSE F&O stock-sessions "
      f"with realistic NSE intraday costs: {summary['avg_net_pct']:.3f}%/trade (t = {tm / (sd / math.sqrt(len(nets))):.2f}), {summary['win_rate_pct']:.1f}% win rate, PF {summary['profit_factor']:.3f}.")
    A("- APLLTD on 31/12/2026 is a clean textbook example of both the setup and the failure mode: "
      "the reclaim candle closes above all three, but the move is immediately sold and the pin-bar low is swept.")
    A("- **No entry/alert logic has been created yet**, per your instruction to backtest first. "
      "Before building it, we should decide whether to (a) stop here, (b) test an additional confluence/edge "
      "on top of this setup (e.g. higher-timeframe trend, volume/OI, stronger location at session VWAP, "
      "different stop/target/exit), or (c) define the entry on the broker's exact bar convention "
      "shown in your screenshot so signals align with your chart.")
    A("")
    out = HERE / "BACKTEST_REPORT.md"
    out.write_text("\n".join(L))
    print(f"wrote {out} ({len(L)} lines); {summary['sessions']} sessions, {summary['trades']} trades, "
          f"avg={summary['avg_net_pct']:+.4f}%, t={tm / (sd / math.sqrt(len(nets))):.2f}")


if __name__ == "__main__":
    main()
