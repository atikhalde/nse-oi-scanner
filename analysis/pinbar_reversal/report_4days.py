#!/usr/bin/env python3
"""Generate the 28–31 Dec 2026 verification report with stock / entry date / entry time.

    python analysis/pinbar_reversal/report_4days.py
"""
from __future__ import annotations

import csv
import math
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import backtest as bt  # noqa: E402

DATA = HERE / "history_4d"
DAYS = ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"]


def main():
    cfg = bt.Config(continuous_ema=True)
    sessions: dict = {}
    sessions.update(bt.load_sessions(HERE / "history_warmup"))  # 24 Dec EMA warmup only
    sessions.update(bt.load_sessions(DATA))                     # 28-31 Dec target window
    sessions = dict(sorted(sessions.items()))
    trades: list = []
    candidates: list = []
    last_ema: dict = {}
    for (sym, day), bars in sessions.items():
        bt.compute_indicators(bars, True, last_ema.get(sym))
        if bars[-1].ema9 and bars[-1].ema15:
            last_ema[sym] = (bars[-1].ema9, bars[-1].ema15)
        tr, ca = bt.simulate_session(sym, day, bars, cfg)
        trades.extend(tr)
        candidates.extend(ca)
    trades = [t for t in trades if t.date in DAYS]
    candidates = [c for c in candidates if c["date"] in DAYS]
    summary = bt.summarize(trades, candidates,
                           sum(1 for _, d in sessions if d in DAYS))
    trades.sort(key=lambda t: (t.date, t.entry_time, t.symbol))
    syms = sorted({s for s, d in sessions if d in DAYS})
    days = DAYS
    by_day = defaultdict(list)
    for t in trades:
        by_day[t.date].append(t)

    # machine-readable trade log with explicit entry date / time columns
    trade_rows = []
    for t in sorted(trades, key=lambda x: (x.date, x.entry_time, x.symbol)):
        d = asdict(t)
        trade_rows.append({"symbol": t.symbol, "entry_date": t.date, "entry_time_ist": t.entry_time,
                           "setup_time_ist": t.setup_time, **d})
    bt.write_csv(HERE / "trades_4d.csv", trade_rows)

    L = []
    A = L.append
    A("# 4-Day Verification Report — Pin Bar / EMA9 / EMA15 / VWAP (28–31 Dec 2026)")
    A("")
    A("This is a **historical backtest verification**, not entry/alert logic. "
      "No live signals or orders were generated.")
    A("")
    A("## 1. Scope & data")
    A("")
    A(f"- **Universe**: {len(syms)} NSE symbols — the 224 names in `fno_universe.csv` plus **APLLTD** "
      "(Alembic Pharmaceuticals Ltd).")
    A(f"- **Sessions**: {days[0]} to {days[-1]} — **{summary['sessions']} stock-sessions** "
      "(3 full 75-bar sessions on 28/29/30 Dec + a partial 31 Dec session through ~11:40 IST, "
      "since 31 Dec is still in progress).")
    A("- **Bars**: 5-min IST OHLCV from Yahoo via `feeds.fetch_bars_yahoo()` (`analysis/pinbar_reversal/history_4d/`), "
      "plus exact saved Yahoo bars for APLLTD 31 Dec. Zero-volume and partial trailing bars are excluded. "
      "24 Dec bars (`history_warmup/`) are loaded only to warm up continuous EMA; they are not reported.")
    A("- **Corrections (31 Dec)**: (1) Yahoo returns Volume=0 for the 09:15 bar of every completed session, which "
      "drops the opening 5 minutes from anchored VWAP (e.g. MAHABANK 28/12 12:10 pin close 87.90 appeared "
      "below VWAP 87.95 unpatched, but is above the repaired VWAP 87.83). Opening-bar volumes for "
      "28–30 Dec were repaired from 1m bars (`fetch_1m_repair.py`, repo's `patch_zero_volume` method); "
      "31 Dec was fetched intraday and already carried opening volume. "
      "(2) EMA9/EMA15 now run **continuously across sessions** (TradingView parity), warmed with the "
      "24 Dec session (`history_warmup/`, `fetch_warmup.py`), instead of resetting at 09:15 each day. "
      "The earlier per-session-EMA run (33 trades) is superseded by this continuous-EMA run.")
    A("- **Engine**: `analysis/pinbar_reversal/backtest.py`; reproduce with "
      "`python analysis/pinbar_reversal/report_4days.py`.")
    A("")
    A("## 2. Rule")
    A("")
    A("1. **Setup bar**: bullish pin bar — lower wick ≥ 2× body and ≥ 2× upper wick, body ≤ 35% of range, "
      "close in upper 40% of range, range ≥ 0.10% of price — with close **below EMA9, EMA15 and anchored session VWAP**.")
    A("2. **Reversal / confirmation bar** (the very next 5-min bar): close **above EMA9, EMA15 and VWAP**.")
    A("3. **Entry**: at the **close of that confirmation bar** (bar's labelled time + 5 min in Yahoo 5m notation). "
      "Stop = setup pin-bar low, target = 2R, square-off 15:15 IST, NSE intraday costs + slippage from `costs.py` "
      "(~0.146% round trip, 0.176% if stopped out). No entries at/after 15:15. "
      "EMA9/15 = SMA-seeded Pine parity (`nse_scanner/ta.py`), continuous across sessions (24 Dec warmup), VWAP anchored at 09:15, reset each session.")
    A("")
    A("## 3. Headline")
    A("")
    nets = [t.net_pct for t in trades]
    A("| Metric | Value |")
    A("|---|---|")
    A(f"| Stock-sessions | {summary['sessions']} |")
    A(f"| Pin bars below EMA9/15/VWAP | {summary['pin_bars_below_all']} "
      f"({summary['strict_pin_bars']} with whole candle below all three) |")
    A(f"| Next-bar triple reclaims | {summary['confirmations']} "
      f"({100 * summary['confirmations'] / summary['pin_bars_below_all']:.2f}% conversion; "
      f"{summary['confirmations'] - summary['trades']} at/after 15:15 ignored) |")
    A(f"| **Trades taken** | **{summary['trades']}** |")
    A(f"| Win rate (net of costs) | {summary['win_rate_pct']:.2f}% |")
    A(f"| Average net / trade | {summary['avg_net_pct']:+.4f}% |")
    A(f"| Average R / profit factor | {summary['avg_r']:+.3f}R / {summary['profit_factor']:.3f} |")
    A(f"| Total net return | {summary['total_net_pct']:+.3f}% |")
    A(f"| Exits | " + ", ".join(f"{k}: {v}" for k, v in sorted(summary['exits'].items())) + " |")
    if len(nets) > 1:
        m, sd = statistics.mean(nets), statistics.stdev(nets)
        tstat = m / (sd / math.sqrt(len(nets)))
        A(f"| t-stat (vs 0) | {tstat:+.2f} (not significant on 4 days) |")
    A("")
    A("### By day")
    A("")
    A("| Date | Sessions | Pin bars | Reclaims | Trades | Wins | Avg net % | Total net % | Exits |")
    A("|---|---:|---:|---:|---:|---:|---:|---:|---|")
    for day in DAYS:
        day_c = [c for c in candidates if c["date"] == day]
        day_t = by_day.get(day, [])
        day_s = sum(1 for k in sessions if k[1] == day)
        dn = [t.net_pct for t in day_t]
        exits = ", ".join(f"{k}:{v}" for k, v in sorted(Counter(t.exit_reason for t in day_t).items())) or "—"
        A(f"| {day} | {day_s} | {len(day_c)} | {sum(1 for c in day_c if c['confirm'])} | {len(day_t)} | "
          f"{sum(1 for x in dn if x > 0)} | {statistics.mean(dn):+.4f} | {sum(dn):+.3f} | {exits} |")
    A("")
    A("## 4. Every signal: stock, entry date and entry time (IST)")
    A("")
    A("`Setup bar` is the 5-min bar containing the pin bar; `Entry time` is the close of the next 5-min "
      "reversal bar, i.e. the exact bar whose close triggers the entry.")
    A("")
    cols = ["Stock", "Entry Date", "Entry Time", "Setup Bar", "Entry ₹", "Stop ₹", "Target ₹",
            "Exit Time", "Exit ₹", "Exit", "Net %", "R"]
    A("| " + " | ".join(cols) + " |")
    A("|" + "|".join(["---"] * len(cols)) + "|")
    for t in sorted(trades, key=lambda x: (x.date, x.entry_time, x.symbol)):
        A(f"| **{t.symbol}** | {t.date} | **{t.entry_time}** | {t.setup_time} | "
          f"{t.entry:.2f} | {t.stop:.2f} | {t.target if t.target is not None else '—'} | "
          f"{t.exit_time} | {t.exit:.2f} | {t.exit_reason} | {t.net_pct:+.3f} | {t.r_multiple:+.2f} |")
    A("")
    A("Full machine-readable log: `analysis/pinbar_reversal/trades_4d.csv` "
      "(columns `symbol, entry_date, entry_time_ist, ...`).")
    A("")
    A("## 5. APLLTD (Alembic Pharmaceuticals Ltd) verification")
    A("")
    ap_trades = [t for t in trades if t.symbol == "APLLTD"]
    ap_cands = [c for c in candidates if c["symbol"] == "APLLTD"]
    if ap_trades:
        for t in ap_trades:
            setup_c = next((c["setup_c"] for c in ap_cands
                            if c["date"] == t.date and c["setup_time"] == t.setup_time), None)
            A(f"- **{t.date}**: pin bar at **{t.setup_time}** "
              + (f"(`C {setup_c:.2f}`, " if setup_c is not None else "(")
              + f"low `{t.stop:.2f}`), triple reclaim & entry at **{t.entry_time}** (`{t.entry:.2f}`), "
              f"exit {t.exit_time} @ `{t.exit:.2f}` ({t.exit_reason}, **{t.net_pct:+.3f}% net**).")
    else:
        A("- No APLLTD signal in this window.")
    A(f"- Pin-bar candidates examined for APLLTD over 4 days: {len(ap_cands)} "
      f"(confirmed reclaims: {sum(1 for c in ap_cands if c['confirm'])}).")
    A("")
    A("**31/12/2026 10:25–10:30 and 10:30–10:35 (SMA-seeded EMA + session VWAP):**")
    A("")
    A("| Bar | O | H | L | C | Vol | EMA9 | EMA15 | VWAP |")
    A("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    if ("APLLTD", "2026-12-31") in sessions:
        for b in sessions[("APLLTD", "2026-12-31")]:
            if "10:25" <= b.dt.strftime("%H:%M") <= "10:35":
                A(f"| {b.dt.strftime('%H:%M')} | {b.o:.2f} | {b.h:.2f} | {b.l:.2f} | {b.c:.2f} | "
                  f"{b.v:,.0f} | {b.ema9:.2f} | {b.ema15:.2f} | {b.vwap:.2f} |")
    A("")
    A("10:25 close `1123.80` is below all three (lower wick `3.40` = 4.86× body `0.70`); "
      "10:30 close `1132.40` reclaims all three on 4.3× volume → entry `1132.40` at 10:30. "
      "It was sold immediately (10:35 close `1129.90`, below VWAP) and the pin low `1120.40` was swept "
      "on the **11:05–11:10** bar (`L 1118.00`), stopping out at `1120.30` for a **−1.245% net** loss "
      "(including realistic NSE costs and stop slippage).")
    A("")
    A("## 6. Spot-checks flagged on TradingView screenshots (31 Dec)")
    A("")
    A("Three circled setups from the first (unrepaired) run were re-checked bar-by-bar on the repaired data. "
      "Each fails on a different leg, which is why none appears in the corrected log in §4:")
    A("")
    A("| Stock / Date | Bar | Role | Close | EMA9 | EMA15 | VWAP | Pass? |")
    A("|---|---|---|---:|---:|---:|---:|---|")
    spot = [("PHOENIXLTD", "2026-12-30", "10:35", "10:40"),
            ("IDEA", "2026-12-28", "11:00", "11:05"),
            ("OFSS", "2026-12-30", "10:30", "10:35")]
    for sym, day, st, et in spot:
        bars = {b.dt.strftime("%H:%M"): b for b in sessions.get((sym, day), [])}
        s, e = bars.get(st), bars.get(et)
        if s is None or e is None:
            continue
        A(f"| {sym} {day} | {st} | Setup | {s.c:.2f} | {s.ema9:.2f} | {s.ema15:.2f} | {s.vwap:.2f} | "
          f"{'YES' if bt.below_all(s, cfg) else '**NO — close not below all three**'} |")
        A(f"| {sym} {day} | {et} | Entry | {e.c:.2f} | {e.ema9:.2f} | {e.ema15:.2f} | {e.vwap:.2f} | "
          f"{'YES' if bt.above_all(e) else '**NO — close not above all three**'} |")
    A("")
    A("- **PHOENIXLTD 30/12**: setup 10:35 close 2371.60 is **above continuous EMA9 2370.73 / EMA15 2369.58** "
      "(below VWAP 2377.56), and the 10:40 confirmation close 2376.90 is still **below VWAP 2377.49** — "
      "fails both legs, no entry.")
    A("- **IDEA 28/12**: setup 11:00 close 10.84 vs continuous EMA9 10.839 / EMA15 10.836 / VWAP 10.844 — "
      "the close is above EMA9/EMA15 (within one tick, ₹0.01). Not a valid setup.")
    A("- **OFSS 30/12**: setup 10:30 close 9155.50 is **above continuous EMA9 9151.20 / EMA15 9140.07** "
      "(below VWAP 9160.48) — fails \"close below all three\".")
    A("")
    thin = []
    for t in trades:
        by = {b.dt.strftime("%H:%M"): b for b in sessions.get((t.symbol, t.date), [])}
        s, e = by.get(t.setup_time), by.get(t.entry_time)
        if s is None or e is None or s.ema9 is None or s.ema15 is None or e.ema9 is None or e.ema15 is None:
            continue
        sm = (min(s.ema9, s.ema15, s.vwap) - s.c) / s.c * 100
        em = (e.c - max(e.ema9, e.ema15, e.vwap)) / e.c * 100
        if min(sm, em) < 0.05:
            thin.append((min(sm, em), t.symbol, t.date, t.entry_time,
                         "setup" if sm <= em else "entry"))
    thin.sort()
    A("**Clearance audit of the remaining trades.** Several corrected trades pass by a very small margin on one "
      f"leg (<0.05% between close and the nearest of EMA9/EMA15/VWAP); tick-size/feed differences vs TradingView "
      f"can flip those. {len(thin)} of {summary['trades']} trades are flagged; thinnest legs: "
      + "; ".join(f"{sym} {day} {et} ({leg} leg, {m:.4f}%)" for m, sym, day, et, leg in thin[:8]) + ".")
    A("")
    A("## 7. Interpretation")
    A("")
    A("- The 4-day sample produces the same behaviour as the 60-day / 4,200-session backtest: "
      "a modest win rate with 1:2 payoff, small negative expectancy after NSE costs "
      "(`BACKTEST_REPORT.md`: −0.199%/trade over 226 trades, t = −6.00 — note that run used per-session EMA "
      "and unrepaired 09:15 volumes, so it should be rerun with continuous EMA and repaired VWAP before "
      "relying on it). "
      "Four days is far too short to conclude anything on its own; it simply confirms the verification "
      "matches the historical result.")
    A(f"- Signals are thin ({summary['trades']} trades across {summary['sessions']} stock-sessions ≈ {summary['trades'] / 4:.0f} per day across 225 stocks), "
      "clustered around the 10:30–12:15 and 15:00 windows, and APLLTD's 31 Dec example is a clean "
      "illustration of the failure mode: a textbook pin + triple reclaim that is immediately sold.")
    A("")
    out = HERE / "REPORT_4DAYS.md"
    out.write_text("\n".join(L))
    print(f"wrote {out}; {summary['sessions']} sessions, {summary['trades']} trades, "
          f"avg={summary['avg_net_pct']:+.4f}%")


if __name__ == "__main__":
    main()
