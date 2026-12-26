"""Two research questions on the M16 pullback book (REV 5 entry):

A. What do the winners have in common? Univariate screen (AUC + bucket tables),
   then a greedy condition search with leave-one-session-out stability.

B. What if the entry candle has to break EMA9 *and* EMA15 *and* VWAP in a
   single candle (close beyond all three) instead of just reclaiming EMA9?

Reads the REV-5 trades CSV plus the committed tape; writes
analysis/m16-edge-probe.json and prints a report. Nothing here touches the
engine.
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from datetime import datetime, timedelta
from itertools import combinations
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))

import importlib.util

spec = importlib.util.spec_from_file_location("aud", ROOT / "analysis" / "pullback_gate_audit.py")
aud = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aud)

CSV = ROOT / "analysis" / "m16-pullback-gated-trades.csv"
OUT = ROOT / "analysis" / "m16-edge-probe.json"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    s = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - s) / d, (c + s) / d)


def auc(values, labels):
    """Mann-Whitney AUC of `values` separating winners (1) from losers (0)."""
    pairs = [(v, l) for v, l in zip(values, labels) if v is not None and not pd.isna(v)]
    pos = [v for v, l in pairs if l]
    neg = [v for v, l in pairs if not l]
    if not pos or not neg:
        return None
    wins = ties = 0
    for p in pos:
        for q in neg:
            if p > q:
                wins += 1
            elif p == q:
                ties += 1
    return (wins + 0.5 * ties) / (len(pos) * len(neg))


def boot_ci(xs, n=2000, seed=7):
    import random
    rnd = random.Random(seed)
    xs = list(xs)
    if len(xs) < 5:
        return (None, None)
    means = []
    for _ in range(n):
        means.append(sum(rnd.choice(xs) for _ in xs) / len(xs))
    means.sort()
    return (means[int(0.025 * n)], means[int(0.975 * n)])


def summarise(df):
    if not len(df):
        return dict(n=0)
    wins = df[df.win]
    return dict(n=len(df), win=len(wins), win_rate=len(wins) / len(df),
                win_ci=list(wilson(len(wins), len(df))),
                exp=df.exit_r.mean(), exp_ci=list(boot_ci(df.exit_r.tolist())),
                net=df.net_r.mean(), median_r=df.exit_r.median())


# ---------------------------------------------------------------------------
# A. edge screen on the REV-5 book
# ---------------------------------------------------------------------------
def load_book():
    df = pd.read_csv(CSV)
    df["win"] = df.exit_why.astype(str).str.startswith("TARGET")
    df["risk_pct"] = (df.sl - df.entry).abs() / df.entry * 100
    df["rr"] = (df.target - df.entry).abs() / (df.sl - df.entry).abs()
    df["sign"] = df.side.map({"BUY": 1, "SELL": -1})
    df["tod_min"] = df.entry_time.str.slice(0, 2).astype(int) * 60 + df.entry_time.str.slice(3, 5).astype(int)
    df["seed_min"] = df.seed_time.str.slice(0, 2).astype(int) * 60 + df.seed_time.str.slice(3, 5).astype(int)
    df["dip_min"] = df.dip_time.str.slice(0, 2).astype(int) * 60 + df.dip_time.str.slice(3, 5).astype(int)
    df["seed_to_dip"] = df.dip_min - df.seed_min
    df["dip_to_entry"] = df.dip_to_reclaim_min
    df["move_since_seed_pct"] = (df.entry - df.seed_price) * df.sign / df.seed_price * 100
    df["gap_engine_pct"] = (df.entry - df.engine_entry) * df.sign / df.engine_entry * 100
    # signed so that positive = entry is beyond the level in the trade direction
    for src, dst in (("entry_vs_ema9_pct", "ema9_ext_pct"), ("entry_vs_vwap_pct", "vwap_ext_pct")):
        raw = pd.to_numeric(df[src], errors="coerce")
        df[dst] = raw.abs()
    df["hour_bucket"] = pd.cut(df.tod_min, [0, 585, 615, 645, 680, 695, 900],
                               labels=["<09:45", "09:45-10:15", "10:15-10:45",
                                       "10:45-11:20", "11:20-11:35", ">=11:35"])
    return df


NUMERIC = ["rr", "risk_pct", "dip_depth_pct", "dip_range_pct", "seed_to_dip", "dip_to_entry",
           "ema9_ext_pct", "vwap_ext_pct", "move_since_seed_pct", "gap_engine_pct",
           "tod_min", "dip_min"]


def part_a(df):
    labels = df.win.tolist()
    out = {"n": len(df), "wins": int(df.win.sum()), "auc": {}, "buckets": {},
           "categorical": {}, "combos": []}

    for f in NUMERIC:
        vals = df[f].tolist()
        a = auc(vals, labels)
        med_w = df.loc[df.win, f].median()
        med_l = df.loc[~df.win, f].median()
        out["auc"][f] = dict(auc=a, median_win=med_w, median_loss=med_l)
        # quartile buckets
        try:
            q = pd.qcut(df[f], 4, duplicates="drop")
        except ValueError:
            continue
        rows = []
        for name, part in df.groupby(q, observed=True):
            s = summarise(part)
            s["range"] = f"{part[f].min():.3f} … {part[f].max():.3f}"
            s["label"] = str(name)
            rows.append(s)
        out["buckets"][f] = rows

    for f in ["side", "tier", "gate", "signal", "hour_bucket"]:
        rows = []
        for name, part in df.groupby(f, observed=True):
            if len(part) < 15:
                continue
            s = summarise(part)
            s["label"] = str(name)
            rows.append(s)
        rows.sort(key=lambda r: -(r["exp"] or 0))
        out["categorical"][f] = rows

    # ---- greedy condition search -------------------------------------------
    conds = {
        "entry 10:30-11:35": lambda d: d.tod_min.between(630, 695),
        "entry >= 11:35": lambda d: d.tod_min >= 695,
        "SELL": lambda d: d.side == "SELL",
        "BUY": lambda d: d.side == "BUY",
        "risk >= 0.40%": lambda d: d.risk_pct >= 0.40,
        "risk >= 0.60%": lambda d: d.risk_pct >= 0.60,
        "risk >= 0.80%": lambda d: d.risk_pct >= 0.80,
        "R:R >= 0.80": lambda d: d.rr >= 0.80,
        "R:R >= 1.00": lambda d: d.rr >= 1.00,
        "R:R >= 1.30": lambda d: d.rr >= 1.30,
        "dip depth >= 0.05%": lambda d: d.dip_depth_pct >= 0.05,
        "dip depth >= 0.10%": lambda d: d.dip_depth_pct >= 0.10,
        "seed->dip >= 30m": lambda d: d.seed_to_dip >= 30,
        "seed->dip >= 60m": lambda d: d.seed_to_dip >= 60,
        "entry within 5m of dip": lambda d: d.dip_to_entry <= 5,
        "entry >5m after dip": lambda d: d.dip_to_entry > 5,
        "entry >= 0.30% beyond VWAP": lambda d: d.entry_vs_vwap_pct.abs() >= 0.30,
        "entry >= 1.00% beyond VWAP": lambda d: d.entry_vs_vwap_pct.abs() >= 1.00,
        "entry >= 0.30% beyond EMA9": lambda d: d.entry_vs_ema9_pct.abs() >= 0.30,
        "move since seed >= 0.50%": lambda d: d.move_since_seed_pct >= 0.50,
        "movers gate did not pass": lambda d: d.gate != "movers_gate",
        "tier B": lambda d: d.tier == "B",
    }
    days = sorted(df.date.unique())
    found = {}
    for r in (1, 2, 3):
        for combo in combinations(conds, r):
            mask = pd.Series(True, index=df.index)
            for c in combo:
                mask &= conds[c](df)
            sub = df[mask]
            if len(sub) < 50:
                continue
            if any(set(combo) < set(k) for k in found):
                continue                      # keep maximal sets only
            s = summarise(sub)
            # leave-one-session-out
            loo = []
            for d in days:
                part = sub[sub.date != d]
                loo.append(part.exit_r.mean())
            s["loo_min"] = min(loo)
            s["loo_folds_positive"] = sum(1 for x in loo if x > 0)
            s["label"] = " AND ".join(combo)
            found[frozenset(combo)] = s
    combos = sorted(found.values(), key=lambda r: -r["exp"])[:14]
    out["combos"] = combos
    # net-ranked view: same search, objective = net expectancy, LOO on net
    netfound = {}
    for combo, srow in found.items():
        mask = pd.Series(True, index=df.index)
        for c in combo:
            mask &= conds[c](df)
        sub = df[mask]
        loo = [sub[sub.date != d].net_r.mean() for d in days]
        srow = dict(srow)
        srow["net_loo_min"] = min(loo)
        srow["net_loo_positive"] = sum(1 for x in loo if x > 0)
        netfound[combo] = srow
    out["combos_by_net"] = sorted(netfound.values(), key=lambda r: -(r["net"] or -9))[:14]

    # what fraction of winners vs losers satisfy each condition
    lift = []
    for name, fn in conds.items():
        m = fn(df)
        sub, comp = df[m], df[~m]
        if len(sub) < 20:
            continue
        lift.append(dict(cond=name, n=len(sub),
                         share_winners=float(df.loc[df.win, m.reindex(df.index, fill_value=False)].mean()) if False else float(sub.win.mean()),
                         win_rate=float(sub.win.mean()), exp=float(sub.exit_r.mean()),
                         net=float(sub.net_r.mean()),
                         base_win=float(df.win.mean()), base_exp=float(df.exit_r.mean())))
    lift.sort(key=lambda r: -(r["win_rate"] - r["base_win"]))
    out["lift"] = lift
    out["baseline_loo"] = [df[df.date != d].exit_r.mean() for d in days]
    return out


# ---------------------------------------------------------------------------
# B. single-candle triple break (EMA9 + EMA15 + VWAP)
# ---------------------------------------------------------------------------
def vwap_series(bars):
    """Same-day typical-price VWAP prefix, m16_model semantics."""
    out, pv, vol = [], 0.0, 0.0
    for t, dt, b in bars:
        h, l, c, v = aud.num(b[1]), aud.num(b[2]), aud.num(b[3]), aud.num(b[4])
        if None not in (h, l, c) and v and v > 0:
            pv += ((h + l + c) / 3.0) * v
            vol += v
        out.append(pv / vol if vol > 0 else None)
    return out


def triple_entry(row, bars, vwaps, need_ema15=True, need_vwap=True):
    """First candle after the structural dip closing beyond EMA9 (and EMA15/VWAP)."""
    sign = 1 if row["side"] == "BUY" else -1
    idx0 = next((i for i, (t, dt, b) in enumerate(bars) if dt == row["dip_bar"]), None)
    if idx0 is None:
        return None
    ext = aud.num(bars[idx0][2][1]) if sign < 0 else aud.num(bars[idx0][2][2])
    dip_i = idx0
    for i in range(idx0 + 1, len(bars)):
        t, dt, b = bars[i]
        if t.hour * 60 + t.minute >= 15 * 60:
            break
        h, l, c = aud.num(b[1]), aud.num(b[2]), aud.num(b[3])
        e9, e15 = aud.num(b[5]), aud.num(b[7])
        vw = vwaps[i]
        if None in (h, l, c, e9):
            continue
        if (h > ext) if sign < 0 else (l < ext):
            ext = h if sign < 0 else l
            dip_i = i
            continue
        ok = (c < e9) if sign < 0 else (c > e9)
        if need_ema15:
            ok = ok and e15 is not None and ((c < e15) if sign < 0 else (c > e15))
        if need_vwap:
            ok = ok and vw is not None and ((c < vw) if sign < 0 else (c > vw))
        if ok:
            return dict(entry_i=i, entry_t=t, entry=c, dip_i=dip_i,
                        dip_high=aud.num(bars[dip_i][2][1]), dip_low=aud.num(bars[dip_i][2][2]))
    return None


def book_setups(days):
    """The 463 setups of the REV-5 book (433 scored + 30 dropped) with their engine dip."""
    df = pd.read_csv(CSV)
    summ = json.loads((ROOT / "analysis" / "m16-pullback-gate-summary.json").read_text())
    dropped = pd.DataFrame((summ.get("dropped_target_ahead") or {}).get("rows") or [])
    keys = [(r.date, r.symbol, r.side, r.seed_bar) for r in df.itertuples()]
    keys += [(r.date, r.symbol, r.side, None) for r in dropped.itertuples()] if len(dropped) else []
    by_day = {}
    for day in days:
        cands = aud.replay_day(day)
        if isinstance(cands, tuple):
            cands = cands[0]
        by_day[day["date"]] = cands
    fno = aud.fno_symbols()
    out = []
    for date, sym, side, seed in keys:
        if sym.upper() not in fno:
            continue
        cands = by_day.get(date) or []
        pick = None
        for c in cands:
            if c["symbol"] == sym and c["side"] == side:
                if seed is None or c.get("seed_bar") == seed:
                    pick = c
                    break
        if pick is None:
            for c in cands:
                if c["symbol"] == sym and c["side"] == side:
                    pick = c
                    break
        if pick is None:
            continue
        out.append(dict(date=date, symbol=sym, side=side, seed_bar=pick.get("seed_bar"),
                        engine_dip=pick.get("dip_bar"), engine_reclaim=pick.get("reclaim_bar"),
                        gate=pick.get("gate", pick.get("outcome")), signal=pick.get("signal")))
    return out


def run_variant(days, setups, need_ema15, need_vwap):
    rows, dropped, noentry = [], 0, 0
    bars_cache = {(d["date"], s): aud.ordered_bars(d, s)
                  for d in days for s in [None] if False}          # placeholder, filled lazily
    for day in days:
        for st in [x for x in setups if x["date"] == day["date"]]:
            bars = aud.ordered_bars(day, st["symbol"])
            if not bars or not st["engine_dip"]:
                noentry += 1
                continue
            vw = vwap_series(bars)
            hit = triple_entry(dict(side=st["side"], dip_bar=st["engine_dip"]),
                               bars, vw, need_ema15, need_vwap)
            if hit is None:
                noentry += 1
                continue
            row = dict(date=day["date"], symbol=st["symbol"], side=st["side"],
                       entry=hit["entry"], dip_bar=bars[hit["dip_i"]][1],
                       reclaim_bar=hit["entry_t"].isoformat(),
                       seed_bar=st["seed_bar"], gate=st["gate"], signal=st["signal"],
                       dip_high=hit["dip_high"], dip_low=hit["dip_low"])
            w = aud.build_windows(row, bars)
            sim = aud.simulate(row, w)
            if sim.get("exit_why") == "target_behind_entry":
                dropped += 1
                continue
            row.update(sim)
            row["risk_pct"] = sim.get("risk_pct")
            row["hour"] = hit["entry_t"].hour * 60 + hit["entry_t"].minute
            row["dip_min"] = hit["dip_i"]
            rows.append(row)
    return rows, dropped, noentry


def rerun_subset(df, days, sl_mode, tgt_mode):
    """Re-simulate the selected book rows under another stop/target variant."""
    by_date = {d["date"]: d for d in days}
    rows = []
    for r in df.itertuples():
        day = by_date.get(r.date)
        if day is None:
            continue
        bars = aud.ordered_bars(day, r.symbol)
        if not bars:
            continue
        row = dict(side=r.side, entry=r.entry, dip_bar=r.dip_bar, seed_bar=r.seed_bar,
                   reclaim_bar=r.reclaim_bar, dip_high=getattr(r, "dip_high", None),
                   dip_low=getattr(r, "dip_low", None), symbol=r.symbol, date=r.date)
        w = aud.build_windows(row, bars)
        sim = aud.simulate(row, w, sl_mode=sl_mode, tgt_mode=tgt_mode)
        if sim.get("exit_why") in ("target_behind_entry", "invalid_stop"):
            continue
        row.update(sim)
        rows.append(row)
    return aud.metrics(rows)


def main():
    days = aud.load_days()
    df = load_book()
    res = {"book": {"n": len(df), "win_rate": df.win.mean(), "exp": df.exit_r.mean(),
                    "net": df.net_r.mean(), "avg_rr": df.rr.mean(),
                    "median_risk_pct": df.risk_pct.median()}}
    res["A"] = part_a(df)

    setups = book_setups(days)
    res["setups"] = len(setups)
    variants = {}
    for key, use15, usevw in [("ema9 (baseline rule)", False, False),
                              ("ema9+vwap", False, True),
                              ("ema9+ema15+vwap (single candle)", True, True),
                              ("ema9+ema15", True, False)]:
        rows, dropped, noentry = run_variant(days, setups, use15, usevw)
        m = aud.metrics(rows)
        variants[key] = dict(n=m.get("n"), dropped=dropped, noentry=noentry,
                             win_rate=m.get("win_rate"), win_ci=m.get("win_ci"),
                             exp=m.get("expectancy_r"), net=m.get("net_expectancy_r"),
                             avg_rr=m.get("avg_rr"), median_risk_pct=statistics.median(
                                 [r["risk_pct"] for r in rows]) if rows else None,
                             profit_factor=m.get("profit_factor"),
                             pct_reached_1r=m.get("pct_reached_1r"))
        if use15 and usevw:
            # bucket the surviving book by entry hour for the combo question
            vdf = pd.DataFrame([dict(hour=r["hour"], exit_r=r["exit_r"], net_r=r["net_r"],
                                     win=str(r["exit_why"]).startswith("TARGET"),
                                     side=r["side"]) for r in rows])
            buck = []
            for lo, hi in [(0, 630), (630, 665), (665, 695), (695, 900)]:
                part = vdf[(vdf.hour >= lo) & (vdf.hour < hi)]
                if len(part) >= 10:
                    buck.append(dict(window=f"{lo//60:02d}:{lo%60:02d}-{hi//60:02d}:{hi%60:02d}",
                                     n=len(part), win_rate=part.win.mean(),
                                     exp=part.exit_r.mean(), net=part.net_r.mean()))
            variants[key]["by_entry_hour"] = buck
            variants[key]["rows_csv"] = "analysis/m16-variant-triple-break-trades.csv"
            pd.DataFrame([{k: v for k, v in r.items() if not isinstance(v, (dict, list))}
                          for r in rows]).to_csv(ROOT / "analysis" / "m16-variant-triple-break-trades.csv",
                                                 index=False)
    res["B"] = variants

    # ---- C: the edge book, and whether a stop floor makes it pay -------------
    masks = {
        "R:R>=1 & seed->dip>=30m & entry<=5m": lambda d: (d.rr >= 1.0) & (d.seed_to_dip >= 30) & (d.dip_to_entry <= 5),
        "same + entry 10:30-11:35": lambda d: (d.rr >= 1.0) & (d.seed_to_dip >= 30) & (d.dip_to_entry <= 5)
                                             & d.tod_min.between(630, 695),
        "SELL & R:R>=1 & seed->dip>=30m": lambda d: (d.side == "SELL") & (d.rr >= 1.0) & (d.seed_to_dip >= 30),
        "entry 10:30-11:35 & SELL": lambda d: d.tod_min.between(630, 695) & (d.side == "SELL"),
    }
    cbook = {}
    for name, fn in masks.items():
        sub = df[fn(df)]
        entry = {"n": len(sub), "win_rate": float(sub.win.mean()),
                 "exp": float(sub.exit_r.mean()), "net": float(sub.net_r.mean()),
                 "median_risk_pct": float(sub.risk_pct.median()),
                 "avg_rr": float(sub.rr.mean()), "variants": {}}
        for lab, slm, tgt in (("base swing", "base", "swing"),
                              ("floor 0.75% + 1R", "floor_0.75", "1R"),
                              ("floor 0.75% + swing", "floor_0.75", "swing"),
                              ("floor 1.00% + 1R", "floor_1.00", "1R")):
            m = rerun_subset(sub, days, slm, tgt)
            entry["variants"][lab] = dict(n=m.get("n"), win_rate=m.get("win_rate"),
                                          exp=m.get("expectancy_r"), net=m.get("net_expectancy_r"),
                                          avg_rr=m.get("avg_rr"),
                                          median_risk_pct=statistics.median(
                                              [r["risk_pct"] for r in [] ]) if False else None)
        cbook[name] = entry
    res["C"] = cbook

    OUT.write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps({"book": res["book"], "variants": {k: {kk: vv for kk, vv in v.items()
                                                            if kk not in ("by_entry_hour",)}
                                                        for k, v in variants.items()}},
                     indent=1, default=str))
    print("\nAUC (winners high):")
    for f, v in sorted(res["A"]["auc"].items(), key=lambda kv: -abs((kv[1]["auc"] or .5) - .5)):
        print(f"  {f:24s} AUC {v['auc']:.3f}  median win {v['median_win']:.3f} / loss {v['median_loss']:.3f}")
    print("\ntop combos:")
    for c in res["A"]["combos"][:10]:
        print(f"  n={c['n']:3d} win={c['win_rate']*100:5.1f}% exp={c['exp']:+.3f} net={c['net']:+.3f} "
              f"LOO+={c['loo_folds_positive']}/8 loo_min={c['loo_min']:+.3f}  {c['label']}")
    print(f"\nbaseline {res['book']['n']} win={res['book']['win_rate']*100:.1f}% "
          f"exp={res['book']['exp']:+.3f} net={res['book']['net']:+.3f}")
    print(f"baseline LOO exp: {['%+.3f' % x for x in res['A']['baseline_loo']]}")


if __name__ == "__main__":
    main()
