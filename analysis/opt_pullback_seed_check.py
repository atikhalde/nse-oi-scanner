"""Audit the PULLBACK entry (the seed of the OPT re-entry) side by side.

The OPT sweep (`analysis/opt_buy_sweep.py`) proved the OPT re-entry is seeded
from the engine's own setups. This does the same job one level down: it re-runs
the base pullback rule — `m16_model.pullback_reclaim`, the rule that produced
that seed in the first place — from the same `state16.json` setups, on both
sides, against the bars the engine recorded, and checks four things:

1. every recorded setup is run on its own side only, and its side agrees with
   the label the engine wrote on it (`BUY-*` -> BUY, `SELL-*`/`NORMAL SELL` ->
   SELL);
2. the rule re-run from those seeds reproduces the engine's own
   PULLBACK_EMA_RECLAIM events for 2026-12-24 — per side, by symbol and bar,
   with nothing added and nothing dropped;
3. every fire satisfies the five conditions of the rule *on the raw bars*,
   recomputed here rather than trusted from the replay: a single dip candle
   beyond EMA9/EMA15, an adjacent reclaim candle, that reclaim closing back
   through EMA9 on its own side, clearing the dip candle's extreme by close or
   by wick, and closing beyond the session VWAP;
4. the rule is side-symmetric: reflecting every bar about a per-symbol pivot
   and flipping every setup's side reproduces the same alerts, mirrored, to
   the paisa. That is the arithmetic proof that neither side is treated
   differently by the pullback code.

Writes analysis/m16-pullback-seed-check.json.

    /tmp/venv/bin/python analysis/opt_pullback_seed_check.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
sys.path.insert(0, str(ROOT))

import pullback_gate_audit as A  # noqa: E402  (replay_day, the audited rule)

STATE = ROOT / "state16.json"
CSV = ROOT / "analysis" / "m16-pullback-gated-trades.csv"
OUT = ROOT / "analysis" / "m16-pullback-seed-check.json"
SESSION = "2026-12-24"
PB = "PULLBACK_EMA_RECLAIM"


def bars_in_audit_layout(state):
    """state16 audit_bars -> the [open, high, low, close, volume, ema9, ema10, ema15] rows."""
    out = {}
    for sym, raw in (state.get("audit_bars") or {}).items():
        rows = {}
        for dt, b in raw.items():
            rows[dt] = [b.get("open"), b.get("high"), b.get("low"), b.get("close"), b.get("volume"),
                        b.get("ema9"), b.get("ema10"), b.get("ema15")]
        out[sym] = rows
    return out


def build_day(state):
    return dict(date=SESSION, setups=dict(state.get("setups") or {}),
                bars=bars_in_audit_layout(state), events=list(state.get("events") or []))


def fires(rows):
    return [r for r in rows if r.get("outcome") == "reclaim_ok"]


def key(r, flip=False):
    side = r["side"]
    if flip:
        side = "BUY" if side == "SELL" else "SELL"
    return (r["symbol"], side, r["reclaim_bar"])


def flip_str(s):
    if isinstance(s, str):
        if s.startswith("BUY"):
            return "SELL" + s[3:]
        if s == "NORMAL SELL":
            return "NORMAL BUY"
        if s.startswith("SELL"):
            return "BUY" + s[4:]
    return s


def reflected(day):
    """The same day upside down: prices mirrored about a per-symbol pivot, sides flipped."""
    bars, pivots = {}, {}
    for sym, rows in day["bars"].items():
        prices = []
        for b in rows.values():
            for v in (b[0], b[1], b[2], b[3], b[5], b[7]):
                try:
                    prices.append(float(v))
                except (TypeError, ValueError):
                    pass
        pivots[sym] = (max(prices) + min(prices)) / 2.0 if prices else None
        out = {}
        for dt, b in rows.items():
            p = pivots[sym]

            def m(v):
                try:
                    return 2.0 * p - float(v)
                except (TypeError, ValueError):
                    return v

            out[dt] = [m(b[0]), m(b[2]), m(b[1]), m(b[3]), b[4], m(b[5]), m(b[6]), m(b[7])]
        bars[sym] = out
    setups = {}
    for sid, s in day["setups"].items():
        t = dict(s)
        t["side"] = "BUY" if s["side"] == "SELL" else "SELL"
        t["signal"] = flip_str(s.get("signal"))
        setups[sid] = t
    return dict(date=day["date"], setups=setups, bars=bars, events=[]), pivots


def geometry(day, r):
    """The five conditions of the rule, recomputed from the bars for one fire."""
    bars = day["bars"].get(r["symbol"]) or {}
    dip, rec = bars.get(r["dip_bar"]), bars.get(r["reclaim_bar"])
    if dip is None or rec is None:
        return dict(ok=False, why="a bar is missing")
    sign = 1 if r["side"] == "BUY" else -1
    d_o, d_h, d_l, d_c, d_v, d_e9, d_e10, d_e15 = dip
    r_o, r_h, r_l, r_c, r_v, r_e9, r_e10, r_e15 = rec
    out = {}
    out["dip_broke_ema"] = (d_c < d_e9 or d_c < d_e15) if sign > 0 else (d_c > d_e9 or d_c > d_e15)
    gap = (datetime.fromisoformat(r["reclaim_bar"]) - datetime.fromisoformat(r["dip_bar"])).total_seconds()
    out["adjacent"] = abs(gap - 300.0) < 1e-6
    out["reclaim_beyond_ema9"] = (r_c > r_e9) if sign > 0 else (r_c < r_e9)
    ext = d_h if sign > 0 else d_l
    wick = r_h if sign > 0 else r_l
    out["clears_dip_extreme"] = (r_c > ext) if sign > 0 else (r_c < ext)
    out["clears_dip_extreme"] = out["clears_dip_extreme"] or ((wick > ext) if sign > 0 else (wick < ext))
    vwap = A.session_vwap(day, r["symbol"], datetime.fromisoformat(r["reclaim_bar"]))
    out["vwap_ok"] = vwap is not None and ((r_c > vwap) if sign > 0 else (r_c < vwap))
    out["vwap"] = vwap
    out["ok"] = all(out[k] for k in ("dip_broke_ema", "adjacent", "reclaim_beyond_ema9",
                                     "clears_dip_extreme", "vwap_ok"))
    return out


def main():
    state = json.loads(STATE.read_text())
    day = build_day(state)
    report = {"session": SESSION, "setups": len(day["setups"]), "fails": []}

    def fail(msg):
        report["fails"].append(msg)

    # --- 1. the seed set, side by side --------------------------------------
    sides = {"BUY": 0, "SELL": 0}
    labels, conflicts, seats, bars_of = {}, [], {}, {}
    for sid, s in day["setups"].items():
        sides[s["side"]] += 1
        labels[(s["side"], s.get("signal"))] = labels.get((s["side"], s.get("signal")), 0) + 1
        sig = str(s.get("signal") or "")
        if (s["side"] == "BUY" and not (sig.startswith("BUY") or sig == "NORMAL BUY")) or \
           (s["side"] == "SELL" and not (sig.startswith("SELL") or sig == "NORMAL SELL")):
            conflicts.append([sid, s["side"], sig])
        seats.setdefault(s["symbol"], set()).add(s["side"])
        bars_of.setdefault((s["symbol"], s["side"], s["signal_bar"]), []).append(s.get("signal"))
    report["seed_sides"] = sides
    report["seed_labels"] = {f"{k[0]} {k[1]}": v for k, v in sorted(labels.items())}
    report["label_side_conflicts"] = conflicts
    report["symbols_with_both_sides"] = sorted(s for s, v in seats.items() if len(v) > 1)
    if conflicts:
        fail(f"{len(conflicts)} setups carry a label that contradicts their side")

    # --- 2. the engine's own events, and the rule re-run from those seeds ---
    events = [e for e in day["events"] if e.get("kind") == PB]
    recorded = {(e["symbol"], e["side"], str(e.get("bar"))) for e in events}
    report["events"] = {"total": len(events),
                        "BUY": sum(1 for e in events if e["side"] == "BUY"),
                        "SELL": sum(1 for e in events if e["side"] == "SELL")}

    # the event has to point at a seat of its own side, with the same label
    seats_by_seed = {(s_["symbol"], str(s_["signal_bar"])): s_
                     for s_ in day["setups"].values()}
    event_side_bad = []
    for e in events:
        seat = seats_by_seed.get((e["symbol"], str(e.get("seed"))))
        if seat is None:
            event_side_bad.append([e["symbol"], "no seat for the seed", e.get("seed")])
        elif seat["side"] != e["side"] or seat.get("signal") != e.get("signal"):
            event_side_bad.append([e["symbol"], seat["side"], seat.get("signal"), e["side"], e.get("signal")])
    report["event_seed_integrity"] = {"events": len(events), "mismatches": event_side_bad}
    if event_side_bad:
        fail(f"{len(event_side_bad)} events point at a seed of the other side or another label")

    rows, _ = A.replay_day(day)
    fired = fires(rows)
    got = {(r["symbol"], r["side"], str(r["reclaim_bar"])) for r in fired}
    per_side = {s: dict(fires=sum(1 for r in fired if r["side"] == s),
                        refused=sum(1 for r in rows if r["side"] == s and r.get("outcome") != "reclaim_ok"),
                        reasons={}) for s in ("BUY", "SELL")}
    for r in rows:
        if r.get("outcome") == "reclaim_ok":
            continue
        d = per_side[r["side"]]["reasons"]
        d[r["outcome"]] = d.get(r["outcome"], 0) + 1
    report["replay"] = {"candidates": len(rows), "fires": len(fired),
                        "fires_BUY": per_side["BUY"]["fires"],
                        "fires_SELL": per_side["SELL"]["fires"],
                        "per_side": per_side}
    report["match"] = {"recorded": len(recorded), "rediscovered": len(recorded & got),
                       "missing": sorted(recorded - got), "extra": sorted(got - recorded)}
    if recorded - got:
        fail(f"{len(recorded - got)} recorded pullback events were not reproduced")
    if got - recorded:
        fail(f"{len(got - recorded)} alerts the engine never recorded")
    both = {}
    for r in fired:
        both.setdefault(r["symbol"], set()).add(r["side"])
    report["symbols_firing_both_sides"] = sorted(s for s, v in both.items() if len(v) > 1)
    if report["symbols_firing_both_sides"]:
        fail("a symbol fired on both sides")

    # --- 3. every fire, re-checked on the raw bars --------------------------
    checks = {}
    for r in fired:
        g = geometry(day, r)
        checks.setdefault(r["side"], []).append(g)
        if not g["ok"]:
            fail(f"{r['symbol']} {r['side']} {r['reclaim_bar'][11:16]} fails the rule on its own bars: "
                 f"{ {k: v for k, v in g.items() if v is False} }")
    report["geometry"] = {
        s: dict(fires=len(v),
                dip_broke_ema=sum(1 for g in v if g.get("dip_broke_ema")),
                adjacent=sum(1 for g in v if g.get("adjacent")),
                reclaim_beyond_ema9=sum(1 for g in v if g.get("reclaim_beyond_ema9")),
                clears_dip_extreme=sum(1 for g in v if g.get("clears_dip_extreme")),
                vwap_ok=sum(1 for g in v if g.get("vwap_ok")))
        for s, v in checks.items()}

    # --- 4. the mirror test ------------------------------------------------
    mirror_day, pivots = reflected(day)
    m_rows, _ = A.replay_day(mirror_day)
    m_fired = fires(m_rows)
    m_got = {key(r) for r in m_fired}
    orig_flipped = {key(r, flip=True) for r in fired}
    report["mirror"] = {"reflected_fires": len(m_fired),
                        "same": len(m_got & orig_flipped),
                        "only_in_reflection": sorted(m_got - orig_flipped),
                        "only_in_original": sorted(orig_flipped - m_got)}
    if m_got != orig_flipped:
        fail("the pullback rule does not mirror between the sides")
    worst = 0.0
    for r in fired:
        m = next((x for x in m_fired if key(x) == key(r, flip=True)), None)
        if not m:
            continue
        p = pivots[r["symbol"]]
        for field in ("dip_close", "reclaim_close", "vwap"):
            a, b = r.get(field), m.get(field)
            if a is None or b is None:
                continue
            worst = max(worst, abs((2.0 * p - float(a)) - float(b)))
    report["mirror"]["worst_level_gap_rs"] = round(worst, 6)
    if worst > 1e-3:
        fail(f"mirrored levels differ by {worst:.6f}")

    # --- 5. the F&O cut, which is what the reports show ---------------------
    import m16_opt_pullback as opt
    fno_fired = [r for r in fired if opt.is_fno(r["symbol"])]
    fno_seeds = {"BUY": 0, "SELL": 0}
    for s_ in day["setups"].values():
        if opt.is_fno(s_["symbol"]):
            fno_seeds[s_["side"]] += 1
    fno_side = {}
    for side in ("BUY", "SELL"):
        mine = [r for r in fno_fired if r["side"] == side]
        ref = [r for r in rows if r["side"] == side and r.get("outcome") != "reclaim_ok"
               and opt.is_fno(r["symbol"])]
        reasons = {}
        for r in ref:
            reasons[r["outcome"]] = reasons.get(r["outcome"], 0) + 1
        # per seat, not per row: a filtered reclaim drops the dip and leaves the
        # seat alive, so one seed can offer more than one candidate
        seats_fired = {r.get("seat") for r in mine}
        seats_seen = {r.get("seat") for r in mine} | {r.get("seat") for r in ref}
        fno_side[side] = dict(seeds=fno_seeds[side], candidates=len(mine) + len(ref),
                              fires=len(mine), refused=len(ref), reasons=reasons,
                              seats_fired=len(seats_fired),
                              seeds_with_a_candidate=len(seats_seen))
    report["fno"] = {"fires": len(fno_fired),
                     "BUY": sum(1 for r in fno_fired if r["side"] == "BUY"),
                     "SELL": sum(1 for r in fno_fired if r["side"] == "SELL"),
                     "non_fno_dropped": len(fired) - len(fno_fired),
                     "per_side": fno_side}
    for side, d in fno_side.items():
        if d["fires"] + d["refused"] != d["candidates"]:
            fail(f"{side}: fires and refusals do not add up to its candidates")
        if d["seeds_with_a_candidate"] > d["seeds"]:
            fail(f"{side}: more seats produced a candidate than exist")

    # --- 6. cross-check against the pullback audit's own row set ------------
    if CSV.exists():
        import csv as _csv
        rows_csv = [r for r in _csv.DictReader(CSV.open()) if r["date"] == SESSION]
        index = {(r["symbol"], r["side"], r["engine_reclaim_bar"][11:16]): r for r in rows_csv}
        mine = [(r["symbol"], r["side"], str(r["reclaim_bar"])[11:16]) for r in fno_fired]
        found = [k for k in mine if k in index]
        report["csv"] = {"rows": len(rows_csv),
                         "fno_fires": len(mine), "itemised": len(found),
                         "missing": sorted(k for k in mine if k not in index),
                         "their_kind": {k[0]: index[k]["kind"] for k in found}}

    OUT.write_text(json.dumps(report, indent=1))
    print(f"seeds: {report['seed_sides']['BUY']} BUY / {report['seed_sides']['SELL']} SELL · "
          f"label/side conflicts {len(conflicts)}")
    print(f"recorded {PB} events: {report['events']['total']} "
          f"({report['events']['BUY']} BUY / {report['events']['SELL']} SELL)")
    print(f"re-run from those seeds: {report['replay']['fires']} fires "
          f"({report['replay']['fires_BUY']} BUY / {report['replay']['fires_SELL']} SELL) · "
          f"rediscovered {report['match']['rediscovered']}/{report['match']['recorded']} · "
          f"extra {len(report['match']['extra'])}")
    for s in ("BUY", "SELL"):
        p = report["replay"]["per_side"][s]
        print(f"  {s}: {p['fires']} fired, {p['refused']} refused {p['reasons']}")
    print(f"geometry re-check: {report['geometry']}")
    print(f"F&O only: {report['fno']['fires']} fires "
          f"({report['fno']['BUY']} BUY / {report['fno']['SELL']} SELL), "
          f"{report['fno']['non_fno_dropped']} non-F&O names dropped")
    print(f"mirror: {report['mirror']['reflected_fires']} reflected fires, same {report['mirror']['same']}, "
          f"worst level gap {report['mirror']['worst_level_gap_rs']:.6f} Rs")
    if report.get("csv"):
        c = report["csv"]
        print(f"pullback audit csv: {c['rows']} rows for the day, "
              f"{c['itemised']}/{c['fno_fires']} of the F&O fires itemised"
              + (f", missing {c['missing']}" if c["missing"] else ""))
    if report["fails"]:
        print("FAIL")
        for f in report["fails"]:
            print("  -", f)
        return 1
    print("all checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
