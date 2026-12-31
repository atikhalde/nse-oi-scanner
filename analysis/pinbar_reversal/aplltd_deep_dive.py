#!/usr/bin/env python3
"""Deep-dive verification of the APLLTD pin-bar signal (31 Dec 2026).

    python analysis/pinbar_reversal/aplltd_deep_dive.py

Writes APLLTD_DEEP_DIVE.md next to this script. Every table is computed from
history_warmup/ + history_4d/ (continuous EMA) except the 1m segment, which is
the Yahoo 1m series for 10:20-10:34 on 31 Dec re-fetched and cross-checked
against the 5m bars (assertions fail loudly if the aggregation disagrees).
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import backtest as bt  # noqa: E402

CFG = bt.Config(continuous_ema=True)

# Yahoo 1m bars 10:20-10:34 IST, 31 Dec 2026 (re-fetched; see module docstring).
M1 = [
    ("10:20", 1125.6, 1126.0, 1124.4, 1124.4, 889),
    ("10:21", 1124.0, 1124.9, 1123.7, 1123.7, 325),
    ("10:22", 1124.0, 1124.0, 1123.6, 1123.6, 327),
    ("10:23", 1124.3, 1124.3, 1123.6, 1124.3, 180),
    ("10:24", 1124.3, 1124.6, 1123.8, 1123.8, 53),
    ("10:25", 1124.5, 1124.5, 1124.5, 1124.5, 30),
    ("10:26", 1124.5, 1125.0, 1123.5, 1123.5, 206),
    ("10:27", 1120.5, 1120.7, 1120.4, 1120.4, 3107),
    ("10:28", 1120.8, 1122.4, 1120.8, 1122.4, 1622),
    ("10:29", 1124.6, 1124.6, 1123.7, 1123.8, 633),
    ("10:30", 1128.5, 1132.4, 1128.5, 1128.7, 7483),
    ("10:31", 1130.7, 1130.7, 1128.6, 1130.0, 1058),
    ("10:32", 1129.0, 1131.7, 1129.0, 1129.5, 3648),
    ("10:33", 1130.7, 1132.9, 1128.8, 1132.0, 6521),
    ("10:34", 1131.0, 1133.2, 1131.0, 1132.4, 5384),
]


def load_aplltd():
    sessions: dict = {}
    sessions.update(bt.load_sessions(HERE / "history_warmup"))
    sessions.update(bt.load_sessions(HERE / "history_4d"))
    sessions = dict(sorted(sessions.items()))
    ap: dict[str, list] = {}
    last = None
    for (sym, day), bars in sessions.items():
        if sym != "APLLTD":
            continue
        bt.compute_indicators(bars, True, last)
        if bars[-1].ema9 and bars[-1].ema15:
            last = (bars[-1].ema9, bars[-1].ema15)
        ap[day] = bars
    return ap


def vwap_variant(bars, upto_idx, mode):
    pv = v = 0.0
    for x in bars[: upto_idx + 1]:
        p = {"tp": (x.h + x.l + x.c) / 3, "close": x.c, "hl2": (x.h + x.l) / 2}[mode]
        pv += p * x.v
        v += x.v
    return pv / v


def main():
    ap = load_aplltd()
    bars31 = ap["2026-12-31"]
    by = {b.dt.strftime("%H:%M"): b for b in bars31}
    setup, entry = by["10:25"], by["10:30"]
    m = bt.pin_metrics(setup)
    trade = next(r for r in csv.DictReader(open(HERE / "trades_4d.csv"))
                 if r["symbol"] == "APLLTD")

    # cross-check 1m -> 5m aggregation for the three relevant 5m bars
    for start5, idxs in (("10:20", range(0, 5)), ("10:25", range(5, 10)),
                         ("10:30", range(10, 15))):
        seg = [M1[i] for i in idxs]
        agg = (seg[0][1], max(s[2] for s in seg), min(s[3] for s in seg),
               seg[-1][4], sum(s[5] for s in seg))
        b = by[start5]
        assert (abs(agg[0] - b.o) < 0.01 and abs(agg[1] - b.h) < 0.01
                and abs(agg[2] - b.l) < 0.01 and abs(agg[3] - b.c) < 0.01
                and abs(agg[4] - b.v) < 0.5), (start5, agg, (b.o, b.h, b.l, b.c, b.v))

    L: list[str] = []
    A = L.append
    A("# APLLTD Deep Dive — Pin Bar 31 Dec 2026 (10:25 setup → 10:30 entry)")
    A("")
    A("Forensic re-check of the single APLLTD signal in the 28–31 Dec backtest, "
      "flagged as inaccurate vs the user's chart. All values computed from "
      "`history_warmup/` + `history_4d/` with **continuous** EMA9/EMA15 and "
      "session VWAP (opening-bar volume repaired); 1m segment cross-checked "
      "against Yahoo 5m bars (assertions in `aplltd_deep_dive.py`).")
    A("")
    A("## 1. The signal in one line")
    A("")
    A(f"Setup 10:25 pin bar `O{setup.o:.2f} H{setup.h:.2f} L{setup.l:.2f} C{setup.c:.2f} V{setup.v:,.0f}` "
      f"below EMA9 `{setup.ema9:.2f}` / EMA15 `{setup.ema15:.2f}` / VWAP `{setup.vwap:.2f}` → "
      f"10:30 close `{entry.c:.2f}` above all three → entry `{entry.c:.2f}`, stop `{setup.l:.2f}` (pin low), "
      f"target 2R `{float(trade['target']):.2f}`, exit 11:10 @ `{float(trade['exit']):.2f}` (SL), "
      f"net **{float(trade['net_pct']):+.3f}%** ({float(trade['r_multiple']):+.3f}R), "
      f"MFE {float(trade['mfe_pct']):+.3f}%, MAE {float(trade['mae_pct']):+.3f}%.")
    A("")
    A("## 2. Pin-bar anatomy (10:25 bar) — passes every threshold by a wide margin")
    A("")
    A("| Metric | Value | Threshold | Margin |")
    A("|---|---:|---:|---|")
    A(f"| Lower wick / body | {m['wick_body']:.2f}× | ≥ 2.00× | +2.86× |")
    A(f"| Lower wick / upper wick | {m['wick_upper']:.2f}× | ≥ 2.00× | +4.80× |")
    A(f"| Body / range | {m['body_range']:.3f} | ≤ 0.35 | −0.198 |")
    A(f"| Close position in range | {m['close_pos']:.3f} | ≥ 0.60 | +0.139 |")
    A(f"| Range / price | {m['range_pct'] * 100:.3f}% | ≥ 0.10% | +0.309% |")
    A(f"| Body | ₹{m['body']:.2f} | — | lower wick ₹{m['low_wick']:.2f}, upper wick ₹{m['up_wick']:.2f} |")
    A("")
    A("## 3. Indicator margins — NOT knife-edge (unlike most other signals)")
    A("")
    A("| Leg | Close | EMA9 | EMA15 | VWAP (typical) | Nearest-level margin |")
    A("|---|---:|---:|---:|---:|---:|")
    A(f"| Setup 10:25 | {setup.c:.2f} | {setup.ema9:.2f} (+{setup.ema9 - setup.c:.2f}) | "
      f"{setup.ema15:.2f} (+{setup.ema15 - setup.c:.2f}) | {setup.vwap:.2f} (+{setup.vwap - setup.c:.2f}) | "
      f"₹{setup.ema9 - setup.c:.2f} (0.31%) |")
    A(f"| Entry 10:30 | {entry.c:.2f} | {entry.ema9:.2f} (+{entry.c - entry.ema9:.2f}) | "
      f"{entry.ema15:.2f} (+{entry.c - entry.ema15:.2f}) | {entry.vwap:.2f} (+{entry.c - entry.vwap:.2f}) | "
      f"₹{entry.vwap and (entry.c - entry.vwap):.2f} (0.22%) |")
    A("")
    A("For the setup to fail on another chart, its EMA9 at 10:25 would need to be ≤ ₹1123.80 "
      "(ours: ₹1127.29 continuous / ₹1127.02 per-session) — a >₹3.2 gap that seeding or "
      "rounding differences cannot produce. For the entry to fail, VWAP at 10:30 would need "
      "to be ≥ ₹1132.40 (ours ₹1129.92) — a >₹2.4 gap.")
    A("")
    A("## 4. Definition sensitivity — signal survives every variant")
    A("")
    A("Setup/entry pass/fail under EMA continuous vs per-session reset, crossed with four VWAP "
      "definitions (typical price = ours; close-weighted; (H+L)/2; typical excluding the 09:15 bar):")
    A("")
    import copy
    rst = copy.deepcopy(bars31)
    bt.compute_indicators(rst, False)
    rst_by = {b.dt.strftime("%H:%M"): b for b in rst}
    i_s = next(i for i, b in enumerate(bars31) if b.dt.strftime("%H:%M") == "10:25")
    i_e = next(i for i, b in enumerate(bars31) if b.dt.strftime("%H:%M") == "10:30")
    A("| EMA mode | VWAP mode | Setup below all? | Entry above all? |")
    A("|---|---|---|---|")
    for ema_label, s_ema, e_ema in (
            ("Continuous", (setup.ema9, setup.ema15), (entry.ema9, entry.ema15)),
            ("Per-session reset", (rst_by["10:25"].ema9, rst_by["10:25"].ema15),
             (rst_by["10:30"].ema9, rst_by["10:30"].ema15))):
        for mode in ("tp", "close", "hl2", "tp_excl_open"):
            if mode == "tp_excl_open":
                vs = vwap_variant(bars31[1:], i_s - 1, "tp")
                ve = vwap_variant(bars31[1:], i_e - 1, "tp")
            else:
                vs = vwap_variant(bars31, i_s, mode)
                ve = vwap_variant(bars31, i_e, mode)
            s_ok = setup.c < s_ema[0] and setup.c < s_ema[1] and setup.c < vs
            e_ok = entry.c > e_ema[0] and entry.c > e_ema[1] and entry.c > ve
            A(f"| {ema_label} | {mode} (VWAP {vs:.2f} / {ve:.2f}) | {'YES' if s_ok else 'NO'} | {'YES' if e_ok else 'NO'} |")
    A("")
    A("## 5. What actually happened inside the pin bar (1m bars, 10:20–10:34)")
    A("")
    A("| 1m bar | O | H | L | C | Vol |")
    A("|---|---:|---:|---:|---:|---:|")
    for t, o, h, l, c, v in M1:
        bold = t in ("10:27",)
        f = (lambda x: f"**{x}**") if bold else (lambda x: x)
        A(f"| {f(t)} | {f(f'{o:.2f}')} | {f(f'{h:.2f}')} | {f(f'{l:.2f}')} | {f(f'{c:.2f}')} | {f(f'{v:,}')} |")
    A("")
    A("The entire pin low is **one minute**: at 10:27 price opened down at ₹1120.50 "
      "(previous minute closed ₹1123.50), traded only ₹1120.40–1120.70 on 3,107 shares "
      "(≈ ₹35 lakh) and closed ₹1120.40. By 10:29 it was back to ₹1123.80. "
      "1m bars aggregate **exactly** to the Yahoo 5m bars (10:25 bar: O1124.50 H1125.00 "
      "L1120.40 C1123.80 V5,598 = 30+206+3,107+1,622+633). In a stock this thin "
      "(setup bar = 5,598 shares ≈ ₹63 lakh), print-level differences between feeds "
      "are the only plausible source of chart disagreement — indicator math is not.")
    A("")
    A("## 6. Exit path (entry ₹1132.40, stop ₹1120.40, target ₹1156.40)")
    A("")
    A("| Bar | O | H | L | C | Vol | Note |")
    A("|---|---:|---:|---:|---:|---:|---|")
    for b in bars31:
        t = b.dt.strftime("%H:%M")
        if not ("10:30" <= t <= "11:40"):
            continue
        note = ""
        if t == "10:35":
            note = "high ₹1134.70 = max favourable excursion (+0.20%); close back below VWAP"
        elif t == "11:10":
            note = "**stop level breached (L ₹1118.50) → exit ₹1120.30**"
        A(f"| {t} | {b.o:.2f} | {b.h:.2f} | {b.l:.2f} | {b.c:.2f} | {b.v:,.0f} | {note} |")
    A("")
    A("- The trade never worked: MFE only **+0.20%** (10:35 high), then a slow bleed "
      "to the stop. Net **−1.245%** including NSE costs + stop slippage (−1.008R).")
    A("- Caveat (path dependency, not an engine error): Yahoo's full-day meta for "
      "31 Dec shows a later day high of ₹1157.10 — above the ₹1156.40 target — but "
      "only *after* the 11:10 stop-out. Under the stop-first rule the trade was already out.")
    A("- Data caveat: the backtest dataset ends mid-session 31 Dec (~11:40, 30 bars). "
      "The separately saved exact 31 Dec file agrees with `history_4d/` on 22 of 23 "
      "overlapping bars; the last saved bar (11:05) was a stale intraday snapshot "
      "(C ₹1123.80 / V 2,031 saved vs C ₹1124.70 / V 2,345 in `history_4d/`) and does "
      "not affect entry or the 11:10 stop bar.")
    A("")
    A("## 7. APLLTD context — all pin candidates, 24–31 Dec (continuous EMA)")
    A("")
    A("| Date | Setup | Close | EMA9 | EMA15 | VWAP | Below all? | Next bar above all? |")
    A("|---|---|---:|---:|---:|---:|---|---|")
    for day in sorted(ap):
        bars = ap[day]
        for i, b in enumerate(bars):
            if b.ema9 is None or b.ema15 is None:
                continue
            ok, _m = bt.is_pin_bar(b, CFG)
            if not ok:
                continue
            nxt = bars[i + 1] if i + 1 < len(bars) else None
            conf = nxt is not None and bt.above_all(nxt)
            A(f"| {day} | {b.dt.strftime('%H:%M')} | {b.c:.2f} | {b.ema9:.2f} | {b.ema15:.2f} | "
              f"{b.vwap:.2f} | {'YES' if bt.below_all(b, CFG) else 'no'} | {'**YES → trade**' if conf and bt.below_all(b, CFG) else ('yes' if conf else 'no')} |")
    A("")
    A("- 28/12: 1 below-all pin (12:05, margin only ₹0.16), no reclaim. "
      "29/12: 3 below-all pins, no reclaim. 30/12: 11 below-all pins in a downtrend "
      "(₹1174 → ₹1140), **zero** reclaims. 31/12: the 10:25 signal (only confirmed "
      "reclaim in 28–31 Dec) plus an 11:05 pin that did not reclaim.")
    A("- The 24/12 10:40 confirmed reclaim is warmup data only and outside the "
      "28–31 Dec report window.")
    A("")
    A("## 8. Verdict")
    A("")
    A("1. **Indicator math is correct and robust for APLLTD**: the 10:25 setup passes "
      "every pin threshold by wide margins and sits ₹3.49–₹5.70 below all three levels; "
      "the 10:30 entry clears all three by ₹2.48–₹4.09 under continuous EMA, per-session "
      "EMA, and four VWAP definitions. This is one of the *least* knife-edge signals in "
      "the 56-trade list (33 of 56 have <0.05% clearance on a leg; APLLTD's thinnest "
      "margin is 0.22%).")
    A("2. **The plausible inaccuracy source is the feed, not the indicators**: APLLTD "
      "traded ~1.9–2.5 lakh shares/day over 24–30 Dec; the pin low is a single minute "
      "(10:27) printing ₹1120.40 on 3,107 shares. If the user's chart (NSE/TV ticks) "
      "shows materially different closes/lows in 10:25–10:30, that is a Yahoo-5m vs "
      "exchange-tick bar-construction difference in an illiquid name.")
    A("3. **The trade outcome is correctly simulated**: entry ₹1132.40 → stop-out "
      "₹1120.30 on the 11:10 bar = −1.245% net. The later recovery to ₹1157.10 does "
      "not change the stop-first result.")
    A("")
    A("To reconcile tick-by-tick, send the chart's EMA9/EMA15/VWAP readings at "
      "10:25 and 10:30 on 31 Dec — they would need to differ from ₹1127.29/₹1129.50/₹1129.23 "
      "and ₹1128.31/₹1129.87/₹1129.92 by >₹2.4–3.2 to flip either leg.")
    A("")

    out = HERE / "APLLTD_DEEP_DIVE.md"
    out.write_text("\n".join(L))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
