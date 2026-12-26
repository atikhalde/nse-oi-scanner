"""Audit PULLBACK_OPT_RECLAIM itself, side by side, against the engine's seeds.

The base pullback audit (`analysis/opt_pullback_seed_check.py`) proves the seed
is a real entry and that the pullback rule treats both sides identically. This
does the same job for the OPT re-entry on top of it:

1. **the seed set is the engine's, per side.** The sweep's seeds are compared
   back to `state16.json -> setups[]`: every F&O setup appears once, on its own
   side, with the label the engine wrote on it, and no setup is run twice or
   dropped. 58 BUY + 109 SELL = the 167 F&O setups; the two lists are disjoint.
2. **every alert belongs to a seed of its own side.** Symbol, side, signal and
   seed bar of each of the eight alerts are checked against the setup they name,
   and the rule is re-run from that seed to confirm it produces that row.
3. **every alert satisfies the rule on the raw bars**, recomputed here rather
   than trusted: a leg of at least 30 minutes, a reclaim that is the candle
   right after the dip, a close back through EMA9 on the alert's side, a close
   beyond the session VWAP, a stop inside the 0.75% cap, at least 1.00 R:R, and
   an entry inside the 10:30-11:35 window.
4. **the rule is side-symmetric.** The tape is geometrically reflected
   (p -> pivot^2 / p, so percentage distances survive) and every setup's side is
   flipped; the sweep is re-run on the reflection and must produce the same
   alerts, mirrored, on both sides. A rule that treated one side differently
   would fail here.

    /tmp/venv/bin/python analysis/opt_seed_check.py

Writes analysis/m16-opt-seed-check.json.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
sys.path.insert(0, str(ROOT))

import m16_opt_pullback as opt          # noqa: E402
import opt_alert_ledger_pdf as L        # noqa: E402
from opt_mirror_check import reflect    # noqa: E402  (the geometric reflection)

STATE = ROOT / "state16.json"
SWEEP = ROOT / "analysis" / "m16-opt-buy-sweep.json"
OUT = ROOT / "analysis" / "m16-opt-seed-check.json"
SESSION = "2026-12-24"
TOL_BPS = 2.0          # the residual of a geometric mirror on a percentage rule
KNOWN = {("DMART", "10:35"), ("LTM", "10:55"), ("MCX", "11:15")}


def bps(a, b):
    return abs(float(a) - float(b)) / float(a) * 1e4


def vwap_fn(bars):
    return lambda t, b=bars: L.vwap_at(b, t.isoformat() if hasattr(t, "isoformat") else str(t))


def main():
    state = json.loads(STATE.read_text())
    sweep = json.loads(SWEEP.read_text())
    cfg = opt.config()
    report = {"session": SESSION, "fails": []}

    def fail(msg):
        report["fails"].append(msg)

    setups = list((state.get("setups") or {}).values())
    fno = [s for s in setups if opt.is_fno(s["symbol"])]
    by_seed = {(s["symbol"], s["signal_bar"], s["side"]): s for s in fno}

    # --- 1. the seed set, per side -----------------------------------------
    sweep_seeds = {"BUY": sweep["BUY"]["seeds"], "SELL": sweep["SELL"]["seeds"]}
    bu = {(a["symbol"], a["seed_dt"], "BUY") for a in sweep_seeds["BUY"]}
    se = {(a["symbol"], a["seed_dt"], "SELL") for a in sweep_seeds["SELL"]}
    engine = {(s["symbol"], s["signal_bar"], s["side"]) for s in fno}
    report["seeds"] = {
        "state_setups": len(setups), "state_fno_setups": len(fno),
        "sweep_BUY": len(bu), "sweep_SELL": len(se),
        "union_is_engine": len(bu | se) == len(engine) and (bu | se) == engine,
        "disjoint": not (bu & se),
        "missing": sorted(engine - (bu | se)), "invented": sorted((bu | se) - engine),
        "labels": {},
    }
    for side, keys in (("BUY", bu), ("SELL", se)):
        bad = []
        for k in keys:
            s = by_seed.get(k)
            if s is None:
                bad.append([k[0], "no setup"])
            elif (s["side"] == "BUY") != str(s.get("signal", "")).startswith("BUY"):
                bad.append([k[0], s["side"], s.get("signal")])
        report["seeds"]["labels"][side] = {"seeds": len(keys), "label_side_conflicts": bad}
        if bad:
            fail(f"{side}: {len(bad)} seeds carry a label of the other side")
    if report["seeds"]["missing"] or report["seeds"]["invented"]:
        fail("the sweep's seed list is not the engine's setup list")
    if not report["seeds"]["disjoint"]:
        fail("a setup was run on both sides")
    if not report["seeds"]["union_is_engine"]:
        fail("the two sides' seeds do not cover the engine's F&O setups exactly")

    # --- 2. every alert, from its own seed ---------------------------------
    rows = sweep["BUY"]["rows"] + sweep["SELL"]["rows"]
    report["rows"] = {"BUY": len(sweep["BUY"]["rows"]), "SELL": len(sweep["SELL"]["rows"])}
    linked = []
    for r in rows:
        s = by_seed.get((r["symbol"], r["seed_dt"], r["side"]))
        ok = s is not None and s.get("signal") == r["seed_signal"]
        linked.append(dict(symbol=r["symbol"], side=r["side"], seed=r["seed"],
                           signal=r["seed_signal"], seed_found=s is not None, label_matches=ok))
        if s is None:
            fail(f"{r['symbol']} {r['side']}: the alert's seed is not a setup of that side")
        elif not ok:
            fail(f"{r['symbol']} {r['side']}: the alert's label {r['seed_signal']} is not the setup's "
                 f"{s.get('signal')}")
        # re-run the rule from that seed, up to the alert's own candle
        bars = L.bars_for(r["symbol"])
        hist = [b for b in bars if str(b["dt"]) <= r["entry_dt"]]
        got = opt.decide(hist, datetime.fromisoformat(r["seed_dt"]), r["side"],
                         vwap=vwap_fn(bars), cfg=cfg)
        if not (isinstance(got, dict) and got.get("ok")):
            fail(f"{r['symbol']} {r['side']}: the rule re-run from its seed does not produce the alert")
        elif str(got.get("entry_bar", ""))[11:16] != r["entry"]:
            fail(f"{r['symbol']} {r['side']}: the rule re-run enters at "
                 f"{str(got.get('entry_bar'))[11:16]}, not {r['entry']}")
        elif abs(float(got.get("sl", 0)) - r["sl"]) > 1e-6 * r["px"]:
            fail(f"{r['symbol']} {r['side']}: the re-run's stop {got.get('sl')} is not the row's {r['sl']}")
    report["links"] = linked

    # --- 3. the rule's own conditions, on the raw bars ---------------------
    checks = []
    for r in rows:
        bars = L.bars_for(r["symbol"])
        idx = {b["dt"][11:16]: b for b in bars}
        dip, ent = idx[r["dip"]], idx[r["entry"]]
        seed = idx[r["seed"]]
        sign = 1 if r["side"] == "BUY" else -1
        vw = L.vwap_at(bars, ent["dt"])
        leg = (datetime.fromisoformat(ent["dt"]) - datetime.fromisoformat(seed["dt"]))
        gap = (datetime.fromisoformat(ent["dt"]) - datetime.fromisoformat(dip["dt"]))
        # the module's natural stop sits on the LEG's extreme, not the dip candle's:
        # m16_opt_pullback._assess takes min(lows)/max(highs) from seed to dip
        leg_bars = [b for b in bars if r["seed_dt"][11:16] <= b["dt"][11:16] <= r["dip"]]
        leg_ext = (min(b["low"] for b in leg_bars) if sign > 0 else max(b["high"] for b in leg_bars))
        floor_sl = r["px"] - sign * 0.0075 * r["px"]
        natural_sl = leg_ext * (1 - sign * opt.SL_BUFFER)
        c = dict(
            symbol=r["symbol"], side=r["side"], entry=r["entry"],
            leg_30=leg.total_seconds() >= 1800,
            adjacent=abs(gap.total_seconds() - 300) < 1e-6,
            close_beyond_ema9=(ent["close"] > ent["ema9"]) if sign > 0 else (ent["close"] < ent["ema9"]),
            close_beyond_vwap=(ent["close"] > vw) if sign > 0 else (ent["close"] < vw),
            stop_is_floor=abs(r["sl"] - floor_sl) < 1e-6 * r["px"],
            natural_inside_floor=r["natural_risk_pct"] <= 0.75 + 1e-9,
            natural_stop_from_extreme=abs(r["natural_risk_pct"]
                                          - abs(r["px"] - natural_sl) / r["px"] * 100.0) < 1e-6,
            cap_ok=r["risk_pct"] <= 0.75 + 1e-9,
            rr_ok=r["rr"] >= 1.0 - 1e-9,
            window_ok="10:30" <= r["entry"] <= "11:35",
            target_1r=abs(r["target"] - (r["px"] + sign * abs(r["px"] - r["sl"]))) < 5e-3,
        )
        checks.append(c)
        bad = [k for k, v in c.items() if v is False]
        if bad:
            fail(f"{r['symbol']} {r['side']} fails on its own bars: {bad}")
    report["conditions"] = {
        "alerts": len(checks),
        "by_side": {s: sum(1 for c in checks if c["side"] == s) for s in ("BUY", "SELL")},
        "all_hold": sum(1 for c in checks if all(v is not False for k, v in c.items()
                                                if k not in ("symbol", "side", "entry"))),
        "failures": [c for c in checks if any(v is False for k, v in c.items()
                                              if k not in ("symbol", "side", "entry"))],
    }
    if report["conditions"]["all_hold"] != len(checks):
        fail("not every alert satisfies the rule on the raw bars")

    # --- 4. the mirror, run from the same seeds ----------------------------
    mirror = {}
    for side in ("BUY", "SELL"):
        flip = "SELL" if side == "BUY" else "BUY"
        original = {(r["symbol"], r["entry"]): r for r in rows if r["side"] == side}
        got, worst = {}, 0.0
        for a in sweep_seeds[side]:
            bars = L.bars_for(a["symbol"])
            pivot = float(bars[0]["close"])
            rb = [reflect(b, pivot) for b in bars]
            hist = [b for b in rb if str(b["dt"]) >= a["seed_dt"]]
            out = opt.decide(hist, datetime.fromisoformat(a["seed_dt"]), flip,
                             vwap=vwap_fn(rb), cfg=cfg)
            if isinstance(out, dict) and out.get("ok"):
                got[(a["symbol"], str(out.get("entry_bar"))[11:16])] = (out, pivot)
        same = sorted(k for k in got if k in original)
        report_key = f"{side}_seen_as_{flip}"
        mirror[report_key] = {
            "alerts_when_seen_as_the_other_side": len(got),
            "of_this_side": len(original),
            "matched": len(same),
            "only_in_reflection": sorted(k for k in got if k not in original),
            "only_in_original": sorted(k for k in original if k not in got),
        }
        for k in same:
            o, (m, pivot) = original[k], got[k]
            scaled = {f: pivot * pivot / float(o[f]) for f in ("px", "sl", "target")}
            refl = {"px": m["entry"], "sl": m["sl"], "target": m["target"]}
            for f in ("px", "sl", "target"):
                worst = max(worst, bps(scaled[f], refl[f]))
        mirror[report_key]["worst_level_gap_bps"] = round(worst, 4)
        if len(same) != len(original) or len(got) != len(original):
            fail(f"{side} does not mirror onto {flip}")
        if worst > TOL_BPS:
            fail(f"{side} mirrored levels differ by {worst:.2f} bps")
    report["mirror"] = mirror

    # --- 5. the control ----------------------------------------------------
    got_known = {(r["symbol"], r["entry"]) for r in sweep["SELL"]["rows"]}
    report["control"] = {"known": sorted(KNOWN), "hit": len(KNOWN & got_known),
                         "meta_says": sweep["meta"]["control_hit"]}
    if len(KNOWN & got_known) != 3 or sweep["meta"]["control_hit"] != 3:
        fail("the SELL control no longer reproduces the documented rows")

    # --- 6. refusals, per side --------------------------------------------
    report["refusals"] = {
        side: dict(seeds=len(sweep_seeds[side]),
                   alerts=sum(1 for a in sweep_seeds[side] if a["outcome"] == "alert"),
                   reasons={k: sum(1 for a in sweep_seeds[side] if a.get("reason") == k)
                            for k in sorted({a.get("reason") for a in sweep_seeds[side]
                                             if a.get("reason")})})
        for side in ("BUY", "SELL")}
    clash = {r["symbol"] for r in sweep["BUY"]["rows"]} & {r["symbol"] for r in sweep["SELL"]["rows"]}
    report["symbols_alerting_both_sides"] = sorted(clash)
    if clash:
        fail(f"a symbol alerted on both sides: {sorted(clash)}")

    OUT.write_text(json.dumps(report, indent=1))
    s = report["seeds"]
    print(f"seeds: state {s['state_fno_setups']} F&amp;O setups · sweep {s['sweep_BUY']} BUY + "
          f"{s['sweep_SELL']} SELL · covers the engine exactly {s['union_is_engine']} · "
          f"disjoint {s['disjoint']}")
    for side in ("BUY", "SELL"):
        l = s["labels"][side]
        print(f"  {side} labels: {l['seeds']} seeds, {len(l['label_side_conflicts'])} of the other side")
    print(f"alerts: {report['rows']['BUY']} BUY / {report['rows']['SELL']} SELL · "
          f"each re-run from its own seed, each on the raw bars: "
          f"{report['conditions']['all_hold']}/{report['conditions']['alerts']} hold")
    for k, v in report["mirror"].items():
        print(f"mirror {k}: {v['alerts_when_seen_as_the_other_side']} alerts, "
              f"matched {v['matched']}/{v['of_this_side']}, "
              f"worst level gap {v['worst_level_gap_bps']:.2f} bps")
    print(f"control: {report['control']['hit']}/3 (DMART 10:35, LTM 10:55, MCX 11:15)")
    for side in ("BUY", "SELL"):
        d = report["refusals"][side]
        print(f"  {side}: {d['alerts']} alerts from {d['seeds']} seeds; refusals {d['reasons']}")
    if report["fails"]:
        print("FAIL")
        for f in report["fails"]:
            print("  -", f)
        return 1
    print("all checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
