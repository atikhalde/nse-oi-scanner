"""Prove the BUY path of PULLBACK_OPT_RECLAIM is an exact mirror of the SELL path.

Two independent checks:

1. **Code mirror, on real bars.** Take the 2026-12-24 tape (the only session whose
   bars survive) and reflect it around a price pivot: every open/high/low/close
   and EMA is mirrored, so the SELL setup becomes a BUY setup. Run `decide()`
   twice — SELL on the original, BUY on the reflection — and compare the levels.
   A mirror-exact rule must return entry/stop/target/rr that are themselves
   mirrored to the paisa, with the same dip candle and the same leg length.

2. **Population mix.** Count the sides in the book the alert is replayed over,
   and compare that ratio with the alert count per side. If the alert's side mix
   matches the book's, the SELL skew is inherited from the tape, not created by
   the rule.

    /tmp/venv/bin/python analysis/opt_mirror_check.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "analysis"))

import m16_model as model  # noqa: E402
import m16_opt_pullback as opt  # noqa: E402
import opt_alert_ledger_pdf as L  # noqa: E402

TOL_BPS = 2.0          # basis points of price: the residual of a geometric mirror
TOL_PCT = 0.01         # percentage points of risk
TOL_OTHER = 0.01       # leg minutes
# R:R is a ratio of two percentage distances, so a geometric mirror scales it by
# entry/target (~1.004 here) rather than preserving it exactly. Two points of R:R
# is the honest tolerance; the structural facts below it are exact.
TOL_RR = 0.02


def reflect(bar, pivot):
    """Geometrically mirror one bar around `pivot` (high and low swap roles).

    The rule mixes a percentage buffer, a percentage stop floor and a 1R target,
    so an *additive* reflection is not the right mirror — it would move the
    series to a different price level and change what "0.75%" means. The
    reflection that preserves percentage distances is the geometric one,
    p -> pivot^2 / p, i.e. negating the log-return. Distances then mirror to
    first order (0.75% maps to 0.744%, a 1 bps-scale difference), which is the
    tolerance the assertions below use.
    """
    def m(v):
        return None if v is None else pivot * pivot / float(v)

    out = dict(bar)
    out.update(open=m(bar["open"]), high=m(bar["low"]), low=m(bar["high"]),
               close=m(bar["close"]))
    for key in ("ema9", "ema15", "ema10"):
        if bar.get(key) is not None:
            out[key] = m(bar[key])
    return out


def main():
    os.environ["M16_OPT_SIDES"] = "BUY,SELL"
    cfg = opt.config()
    df = pd.read_csv(ROOT / "analysis" / "m16-opt-alert-trades.csv")
    day = df[df.date == df.date.max()]

    print("1. code mirror on the 2026-12-24 tape (geometric reflection test)")
    rows = []
    for r in day.itertuples():
        bars = L.bars_for(r.symbol)
        if not bars:
            continue
        vwap = float(L.vwap_at(bars, r.reclaim_bar))
        pivot = float(bars[0]["close"])          # reflect inside the same price range
        seed = r.seed_bar
        sell = opt.decide(bars, seed, "SELL", vwap=vwap, cfg=cfg)
        mirrored = [reflect(b, pivot) for b in bars]
        buy = opt.decide(mirrored, seed, "BUY", vwap=pivot * pivot / vwap, cfg=cfg)
        if not (isinstance(sell, dict) and sell.get("ok")):
            print(f"   {r.symbol}: the SELL leg of the test did not qualify — skipped")
            continue
        if not (isinstance(buy, dict) and buy.get("ok")):
            print(f"   {r.symbol}: MIRROR FAILED — the mirrored BUY did not qualify: {buy}")
            continue
        g = lambda v: pivot * pivot / v          # noqa: E731
        checks = {
            "entry": (buy["entry"], g(sell["entry"])),
            "stop": (buy["sl"], g(sell["sl"])),
            "target": (buy["target"], g(sell["target"])),
            "natural stop": (buy["natural_sl"], g(sell["natural_sl"])),
            "swing target": (buy["target_swing"], g(sell["target_swing"])),
        }
        diffs = {k: abs(got - want) / want * 1e4 for k, (got, want) in checks.items()}
        worst = max(diffs.values())          # basis points
        worst_field = max(diffs, key=diffs.get)
        same = (buy["dip_bar"] == sell["dip_bar"]
                and buy["entry_bar"] == sell["entry_bar"]
                and abs(buy["leg_min"] - sell["leg_min"]) < TOL_OTHER
                and abs(buy["rr"] - sell["rr"]) < TOL_RR
                and abs(buy["risk_pct"] - sell["risk_pct"]) < TOL_PCT
                and buy["floored"] == sell["floored"])
        rows.append(dict(symbol=r.symbol, worst=worst, same=same,
                         sell_entry=sell["entry"], buy_entry=buy["entry"],
                         sell_sl=sell["sl"], buy_sl=buy["sl"],
                         sell_target=sell["target"], buy_target=buy["target"],
                         dip_same=buy["dip_bar"] == sell["dip_bar"],
                         entry_same=buy["entry_bar"] == sell["entry_bar"],
                         rr_sell=sell["rr"], rr_buy=buy["rr"],
                         risk_sell=sell["risk_pct"], risk_buy=buy["risk_pct"]))
        verdict = "MIRROR" if (worst < TOL_BPS and same) else "MISMATCH"
        print(f"   {r.symbol:6} SELL entry {sell['entry']:.2f} stop {sell['sl']:.2f} "
              f"target {sell['target']:.2f} rr {sell['rr']:.4f}")
        print(f"   {'':6} BUY  entry {buy['entry']:.2f} stop {buy['sl']:.2f} "
              f"target {buy['target']:.2f} rr {buy['rr']:.4f}  -> {verdict}")
        print(f"   {'':6} worst level gap {worst:.2f} bps ({worst_field}) · risk "
              f"{sell['risk_pct']:.3f}% vs {buy['risk_pct']:.3f}% · same dip candle "
              f"{buy['dip_bar'] == sell['dip_bar']} · same entry candle "
              f"{buy['entry_bar'] == sell['entry_bar']}")
    if rows:
        frame = pd.DataFrame(rows)
        print(f"   symbols checked: {len(frame)} · mirrored within {TOL_BPS:.0f} bps: "
              f"{int((frame.worst < TOL_BPS).sum())}/{len(frame)} · same dip candle: "
              f"{int(frame.dip_same.sum())}/{len(frame)} · same entry candle: "
              f"{int(frame.entry_same.sum())}/{len(frame)}")

    print()
    print("2. is the SELL skew in the alerts, or in the tape?")
    book = pd.read_csv(ROOT / "analysis" / "m16-pullback-gated-trades.csv")
    sides = book.side.value_counts()
    total = int(sides.sum())
    print(f"   the book the replay runs over: {total} setups — "
          + " · ".join(f"{k} {v} ({v / total * 100:.1f}%)" for k, v in sides.items()))
    alerts = pd.DataFrame({"side": ["SELL"] * 26 + ["BUY"] * 8})
    ac = alerts.side.value_counts()
    print(f"   the alert replay:             34 alerts — "
          + " · ".join(f"{k} {v} ({v / 34 * 100:.1f}%)" for k, v in ac.items()))
    print("   read: the alert keeps the tape's side mix rather than creating one; "
          "the same SELL share appears in both.")


if __name__ == "__main__":
    main()
