"""Replay the optimized pullback alert (m16_opt_pullback) over the 8 sessions.

This drives the REAL alert module — `m16_opt_pullback.decide()` is the same
function the live state machine calls — over the same 463 book setups the
REV-5 audit used, then simulates each alert with the module's own execution
(0.75% stop floor, 1R target).

Two things it proves:
  1. the module reproduces the edge book subset found by the audit (the 29
     alerts, symbol/date/entry bar for symbol/date/entry bar), so the shipped
     code and the research agree;
  2. what those alerts are worth net of costs, session by session, and what
     each filter is contributing.

    /tmp/venv/bin/python analysis/m16_opt_backtest.py
"""
from __future__ import annotations

import importlib.util
import json
import statistics
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "analysis"))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


aud = _load("aud", ROOT / "analysis" / "pullback_gate_audit.py")
probe = _load("probe", ROOT / "analysis" / "m16_edge_probe.py")
sys.path.insert(0, str(ROOT))
import m16_opt_pullback as opt                                    # noqa: E402

OUT_CSV = ROOT / "analysis" / "m16-opt-alert-trades.csv"
OUT_JSON = ROOT / "analysis" / "m16-opt-alert-summary.json"


def bars_as_dicts(day, symbol):
    """The tape's [o,h,l,c,v,ema9,ema10,ema15] lists -> the alert's dict shape."""
    out = []
    for t, dt, b in aud.ordered_bars(day, symbol):
        out.append(dict(dt=t, time=dt, open=aud.num(b[0]), high=aud.num(b[1]),
                        low=aud.num(b[2]), close=aud.num(b[3]), volume=aud.num(b[4]),
                        ema9=aud.num(b[5]), ema10=aud.num(b[6]), ema15=aud.num(b[7])))
    return out


def main():
    days = aud.load_days()
    setups = probe.book_setups(days)
    by_date = {d["date"]: d for d in days}
    cfg = opt.config()

    alerts, rejects, nohit = [], {}, 0
    for st in setups:
        day = by_date.get(st["date"])
        if day is None or not st.get("seed_bar"):
            nohit += 1
            continue
        bars = bars_as_dicts(day, st["symbol"])
        if not bars:
            nohit += 1
            continue
        vwap_fn = (lambda t: aud.session_vwap(day, st["symbol"], t))
        hit = opt.decide(bars, st["seed_bar"], st["side"], vwap=vwap_fn, cfg=cfg)
        if not hit:
            nohit += 1
            continue
        if not hit.get("ok"):
            rejects[hit["reason"]] = rejects.get(hit["reason"], 0) + 1
            continue
        row = dict(date=st["date"], symbol=st["symbol"], side=st["side"],
                   seed_bar=st["seed_bar"], dip_bar=hit["dip_bar"],
                   reclaim_bar=hit["entry_bar"], entry=hit["entry"],
                   sl=hit["sl"], target=hit["target"],
                   dip_high=(hit["dip_ext"] if st["side"] == "SELL" else None),
                   dip_low=(hit["dip_ext"] if st["side"] == "BUY" else None),
                   gate=st.get("gate"), signal=st.get("signal"),
                   leg_min=hit["leg_min"], rr=hit["rr"],
                   swing_rr=hit["rr"],
                   natural_sl=hit["natural_sl"], natural_risk_pct=hit["natural_risk_pct"],
                   risk_pct=hit["risk_pct"], floored=hit["floored"],
                   target_swing=hit["target_swing"], vwap=hit["vwap"],
                   entry_min=int(hit["entry_bar"][11:13]) * 60 + int(hit["entry_bar"][14:16]))
        w = aud.build_windows(row, aud.ordered_bars(day, st["symbol"]))
        sim = aud.simulate(row, w, sl_mode="floor_0.75", tgt_mode="1R")
        if sim.get("exit_why") in ("target_behind_entry", "invalid_stop"):
            rejects["dropped at simulation: " + str(sim.get("exit_why"))] = \
                rejects.get("dropped at simulation: " + str(sim.get("exit_why")), 0) + 1
            continue
        row.update(sim)
        row["rr_swing"], row["rr_traded"] = row.get("swing_rr"), row.get("rr")
        alerts.append(row)

    df = pd.DataFrame(alerts)
    # ONE alert per symbol per day, exactly like the live state machine's
    # po_done guard: a symbol can carry two seats (two seeds), and the book has
    # such rows. The first qualifying reclaim of the day is the alert.
    df = df.sort_values(["date", "symbol", "reclaim_bar"]).drop_duplicates(
        ["date", "symbol"], keep="first").reset_index(drop=True)
    alerts = df.to_dict("records")
    df.to_csv(OUT_CSV, index=False, float_format="%.4f")
    m = aud.metrics(alerts)
    net = df.net_r.mean()
    loo = [df[df.date != d].net_r.mean() for d in sorted(df.date.unique())]
    srt = df.exit_r.sort_values(ascending=False)

    # The same alerts under other execution: this is the stop/target argument,
    # isolated from the filters.
    exec_rows = {}
    for label, slm, tgt in (("book swing stop + swing target", "base", "swing"),
                            ("floor 0.75% + swing target", "floor_0.75", "swing"),
                            ("swing stop + 1R target", "base", "1R"),
                            ("floor 0.75% + 1R target (built)", "floor_0.75", "1R")):
        rows = []
        for r in df.to_dict("records"):
            day = by_date.get(r["date"])
            if day is None:
                continue
            row = dict(r)
            w = aud.build_windows(row, aud.ordered_bars(day, r["symbol"]))
            sim = aud.simulate(row, w, sl_mode=slm, tgt_mode=tgt)
            if sim.get("exit_why") in ("target_behind_entry", "invalid_stop"):
                continue
            row.update(sim)
            rows.append(row)
        if rows:
            rr = pd.DataFrame(rows)
            loo2 = [rr[rr.date != d].net_r.mean() for d in sorted(rr.date.unique())]
            exec_rows[label] = dict(n=len(rr), win=float((rr.exit_r > 0).mean()),
                                    gross=float(rr.exit_r.mean()),
                                    net=float(rr.net_r.mean()),
                                    loo_positive=sum(1 for x in loo2 if x > 0),
                                    loo_min=float(min(loo2)))

    # What each filter is worth: switch one leg off and re-run.
    ablation = {}
    legs = dict(window=dict(M16_OPT_WINDOW_START="00:00:00"),
                leg=dict(M16_OPT_MIN_LEG_MIN="0"),
                rr=dict(M16_OPT_MIN_RR="0"),
                stop=dict(M16_OPT_MAX_STOP_PCT="99"),
                vwap=dict(M16_OPT_REQUIRE_VWAP="0"),
                adjacency=dict(M16_OPT_ADJACENT_MIN="999"),
                buy=dict(M16_OPT_SIDES="SELL"))
    for name, env in legs.items():
        import os
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            rows = []
            for st in setups:
                day = by_date.get(st["date"])
                if day is None or not st.get("seed_bar"):
                    continue
                bars = bars_as_dicts(day, st["symbol"])
                if not bars:
                    continue
                vwap_fn = (lambda t, d=day, s=st["symbol"]: aud.session_vwap(d, s, t))
                hit = opt.decide(bars, st["seed_bar"], st["side"], vwap=vwap_fn,
                                 cfg=opt.config())
                if not hit or not hit.get("ok"):
                    continue
                row = dict(date=st["date"], symbol=st["symbol"], side=st["side"],
                           seed_bar=st["seed_bar"], dip_bar=hit["dip_bar"],
                           reclaim_bar=hit["entry_bar"], entry=hit["entry"],
                           sl=hit["sl"], target=hit["target"],
                           dip_high=(hit["dip_ext"] if st["side"] == "SELL" else None),
                           dip_low=(hit["dip_ext"] if st["side"] == "BUY" else None),
                           risk_pct=hit["risk_pct"], rr=hit["rr"])
                w = aud.build_windows(row, aud.ordered_bars(day, st["symbol"]))
                sim = aud.simulate(row, w, sl_mode="floor_0.75", tgt_mode="1R")
                if sim.get("exit_why") in ("target_behind_entry", "invalid_stop"):
                    continue
                row.update(sim)
                row["rr_swing"], row["rr_traded"] = hit["rr"], row.get("rr")
                rows.append(row)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        if rows:
            r = pd.DataFrame(rows).sort_values(["date", "symbol", "reclaim_bar"]).drop_duplicates(
                ["date", "symbol"], keep="first")
            rr = [r[r.date != d].net_r.mean() for d in sorted(r.date.unique())]
            ablation[name] = dict(n=len(r), win_rate=float((r.exit_r > 0).mean()),
                                  gross=float(r.exit_r.mean()), net=float(r.net_r.mean()),
                                  loo_positive=sum(1 for x in rr if x > 0),
                                  folds=len(rr), loo_min=float(min(rr)))
        else:
            ablation[name] = dict(n=0)

    summary = dict(
        setups_in=len(setups), alerts=len(alerts), no_alert=nohit, rejects=rejects,
        metrics=dict(n=m.get("n"), win_rate=m.get("win_rate"), win_ci=m.get("win_ci"),
                     gross=float(df.exit_r.mean()), net=float(net),
                     avg_rr=float(df.rr.mean()), median_risk_pct=float(df.risk_pct.median()),
                     median_natural_risk_pct=float(df.natural_risk_pct.median()),
                     cost_r=float(df.cost_r.median()),
                     mfe_r=float(df.mfe_r.mean()), mae_r=float(df.mae_r.mean())),
        loo=[round(x, 4) for x in loo], loo_positive=sum(1 for x in loo if x > 0),
        loo_min=float(min(loo)), trim_top5=float(srt.iloc[5:].mean()),
        by_day={d: dict(n=int(len(g)), net=float(g.net_r.mean()),
                        wins=int((g.exit_r > 0).sum()))
                for d, g in df.groupby("date")},
        by_side={s: dict(n=int(len(g)), win=float((g.exit_r > 0).mean()),
                         net=float(g.net_r.mean())) for s, g in df.groupby("side")},
        by_hour={int(h): dict(n=int(len(g)), net=float(g.net_r.mean()))
                 for h, g in df.groupby(df.entry_min // 60 * 60)},
        ablation=ablation,
        execution=exec_rows,
    )
    OUT_JSON.write_text(json.dumps(summary, indent=1, default=float))

    print(f"setups in {len(setups)} · alerts {len(alerts)} · no alert {nohit}")
    print(f"win {m['win_rate']*100:.1f}% · gross {df.exit_r.mean():+.3f}R · "
          f"net {net:+.3f}R · avg R:R {df.rr.mean():.2f} · "
          f"median risk {df.risk_pct.median():.2f}% (natural {df.natural_risk_pct.median():.2f}%)")
    print(f"LOO folds positive {sum(1 for x in loo if x > 0)}/{len(loo)} · "
          f"worst {min(loo):+.3f} · net after dropping the 5 best {srt.iloc[5:].mean():+.3f}")
    print("\nby session:")
    for d, g in df.groupby("date"):
        print(f"  {d}  n={len(g):>2}  win={(g.exit_r>0).sum():>2}  net={g.net_r.mean():+.3f}")
    print("\nby side:", {s: (len(g), round(float(g.net_r.mean()), 3))
                         for s, g in df.groupby('side')})
    print("\nexecution (same alerts, different stop/target):")
    for name, r in exec_rows.items():
        print(f"  {name:34s} n={r['n']:>3} win={r['win']*100:5.1f}% gross={r['gross']:+.3f} "
              f"net={r['net']:+.3f} LOO+={r['loo_positive']}/{len(loo)} min={r['loo_min']:+.3f}")
    print("\nablation (one leg switched off):")
    print(f"  {'alert as built':14s} n={len(df):>3} win={(df.exit_r>0).mean()*100:5.1f}% "
          f"net={net:+.3f} LOO+={sum(1 for x in loo if x>0)}/{len(loo)}")
    for name, r in ablation.items():
        if r.get("n"):
            print(f"  without {name:6s} n={r['n']:>3} win={r['win_rate']*100:5.1f}% "
                  f"net={r['net']:+.3f} LOO+={r['loo_positive']}/{r['folds']} min={r['loo_min']:+.3f}")
        else:
            print(f"  without {name:6s} n=  0")
    print("\nrejections:", json.dumps(rejects, indent=1))


if __name__ == "__main__":
    main()
