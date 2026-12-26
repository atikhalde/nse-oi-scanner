"""Run PULLBACK_OPT_RECLAIM on both sides over the one session whose bars survive,
and simulate every alert it finds so the BUY half can be read trade by trade.

Why this exists: the 8 BUY alerts of the 8-session replay cannot be listed trade
by trade — the bar tape that produced them is gone, and only 2026-12-24 survives
(in ``state16.json``). This script answers the next best question with evidence
instead of assertion: on the session we *can* inspect, does the BUY half of the
shipped rule actually fire, and what do its trades do?

Method: for every symbol in the recorded tape and every candle from 09:15 to
11:00 as a candidate seed, call ``m16_opt_pullback.decide()`` — the same function
the live state machine calls — once per side. Then walk the real bars after each
entry with the module's own stop/target and the platform's cost model, exactly as
``pullback_gate_audit.simulate`` does.

The SELL pass is the control: it must rediscover the three 2026-12-24 alerts the
report details (DMART 10:35, LTM 10:55, MCX 11:15). If it does, the sweep is
faithful and its BUY rows can be trusted as evidence about the rule.

Scope note: the seeds here are every candle, not the engine's seed events, so
these are *more* setups than the live alert set of any one day. The comparison
between the two sides is like-for-like — same tape, same seeds, same rule.

    /tmp/venv/bin/python analysis/opt_buy_sweep.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "analysis"))

import m16_movers as movers                          # noqa: E402
import m16_opt_pullback as opt                       # noqa: E402
import opt_alert_ledger_pdf as L                     # noqa: E402
import pullback_gate_audit as aud                    # noqa: E402

SEED_FROM, SEED_TO = "09:15", "11:00"
KNOWN_SELL = {("DMART", "10:35"), ("LTM", "10:55"), ("MCX", "11:15")}
OUT = ROOT / "analysis" / "m16-opt-buy-sweep.json"


def hhmm(dt):
    return str(dt)[11:16]


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def simulate(alert, bars):
    """Walk the real bars after the entry: stop first, then target, else the close."""
    side = alert["side"]
    sign = 1 if side == "BUY" else -1
    entry, sl, tgt = alert["px"], alert["sl"], alert["target"]
    risk = (entry - sl) * sign
    if risk <= 0:
        return {}
    after = [b for b in bars if str(b["dt"]) > str(alert["entry_dt"])]
    exit_px = exit_why = exit_dt = None
    mfe = mae = 0.0
    for b in after:
        h, l = num(b["high"]), num(b["low"])
        if h is None or l is None:
            continue
        mfe = max(mfe, (h - entry) * sign / risk)
        mae = min(mae, (l - entry) * sign / risk)
        hit_sl = (l <= sl) if sign > 0 else (h >= sl)
        hit_tg = (h >= tgt) if sign > 0 else (l <= tgt)
        if exit_px is None:
            if hit_sl and hit_tg:
                exit_px, exit_why, exit_dt = sl, "SL_SAME_BAR", b["dt"]
            elif hit_sl:
                exit_px, exit_why, exit_dt = sl, "SL", b["dt"]
            elif hit_tg:
                exit_px, exit_why, exit_dt = tgt, "TARGET", b["dt"]
    if exit_px is None:
        if after:
            exit_px, exit_why, exit_dt = num(after[-1]["close"]), "EOD", after[-1]["dt"]
        else:
            exit_px, exit_why, exit_dt = entry, "EOD", alert["entry_dt"]
    exit_r = (exit_px - entry) * sign / risk
    qty = max(1, int(round(aud.RISK_NOTIONAL / entry)))
    pnl = aud.net_pnl(side, entry, exit_px, exit_why, qty)
    net_r = pnl / (risk * qty)
    hold = 0.0
    try:
        from datetime import datetime
        hold = (datetime.fromisoformat(str(exit_dt))
                - datetime.fromisoformat(str(alert["entry_dt"]))).total_seconds() / 60.0
    except ValueError:
        pass
    return dict(exit=hhmm(exit_dt), exit_px=round(exit_px, 2), exit_why=exit_why,
                exit_r=exit_r, net_r=net_r, cost_r=exit_r - net_r, mfe_r=mfe, mae_r=mae,
                hold_min=hold, qty=qty, risk=risk, risk_pct=risk / entry * 100.0)


def sweep(symbols, side, cfg):
    """Every seed for one side; returns accepted alerts and the reject tally."""
    alerts, reasons = [], Counter()
    for sym in symbols:
        bars = L.bars_for(sym)
        if len(bars) < 10:
            continue
        # decide() calls vwap(t) with a datetime; vwap_at compares ISO strings, so
        # the stamp has to be rendered the way the bars are.
        vwap = (lambda t, b=bars: L.vwap_at(
            b, t.isoformat() if hasattr(t, "isoformat") else str(t)))
        seen = set()
        for bar in bars:
            t = hhmm(bar["dt"])
            if not (SEED_FROM <= t <= SEED_TO):
                continue
            hit = opt.decide(bars, bar["dt"], side, vwap=vwap, cfg=cfg)
            if hit is None:
                reasons["no candidate reclaim after the seed"] += 1
                continue
            if not hit.get("ok"):
                reasons[hit.get("reason", "?")] += 1
                continue
            if hit["entry_bar"] in seen:          # same alert found from another seed
                continue
            seen.add(hit["entry_bar"])
            row = dict(symbol=sym, side=side, seed=bar["dt"][11:16],
                       dip=hhmm(hit["dip_bar"]), entry=hhmm(hit["entry_bar"]),
                       entry_dt=hit["entry_bar"], dip_dt=hit["dip_bar"],
                       px=hit["entry"], sl=hit["sl"], target=hit["target"],
                       risk_pct=hit["risk_pct"], rr=hit["rr"], leg_min=hit["leg_min"],
                       natural_risk_pct=hit["natural_risk_pct"], flow=hit["floored"])
            sim = simulate(row, bars)
            if not sim:
                continue
            row.update(sim)
            alerts.append(row)
    # one alert per symbol per day, earliest reclaim first (the live po_done guard)
    alerts.sort(key=lambda r: (r["symbol"], r["entry"]))
    out, taken = [], set()
    for r in alerts:
        if r["symbol"] in taken:
            continue
        taken.add(r["symbol"])
        out.append(r)
    return out, reasons


def summarise(rows):
    n = len(rows)
    if not n:
        return dict(n=0)
    wins = sum(1 for r in rows if r["exit_r"] > 0)
    return dict(n=n, wins=wins, win_pct=wins / n * 100,
                gross=sum(r["exit_r"] for r in rows) / n,
                net=sum(r["net_r"] for r in rows) / n,
                total_net=sum(r["net_r"] for r in rows),
                mfe=sum(r["mfe_r"] for r in rows) / n,
                mae=sum(r["mae_r"] for r in rows) / n,
                exits=dict(Counter(r["exit_why"] for r in rows)))


def main():
    cfg = opt.config()
    state = json.loads((ROOT / "state16.json").read_text())
    tape = sorted((state.get("audit_bars") or {}).keys())
    # F&O only (user ruling 2026-12-26): the alert is bounded to the exchange's
    # F&O universe, the same scope as the live pullback entry, so a non-F&O name
    # must not appear in these tables at all.
    symbols = [s for s in tape if opt.is_fno(s)]
    dropped = [s for s in tape if not opt.is_fno(s)]
    print(f"tape: 2026-12-24 · {len(tape)} symbols, {len(symbols)} in the F&O universe "
          f"({len(dropped)} non-F&O excluded) · seeds 09:15–11:00 · sides={sorted(cfg['sides'])}")

    res = {}
    for side in ("SELL", "BUY"):
        rows, rej = sweep(symbols, side, cfg)
        res[side] = dict(rows=rows, rejects=dict(rej), summary=summarise(rows))
        s = res[side]["summary"]
        print(f"\n{side}: {s['n']} alerts · {s['wins']} positive "
              f"({s['win_pct']:.1f}%) · gross {s['gross']:+.3f}R · "
              f"net {s['net']:+.3f}R · total {s['total_net']:+.2f}R · "
              f"exits {s['exits']}")
        for r in rows:
            print(f"  {r['symbol']:12s} seed {r['seed']} dip {r['dip']} entry {r['entry']} "
                  f"{r['px']:>10,.2f} SL {r['sl']:>10,.2f} TP {r['target']:>10,.2f} "
                  f"risk {r['risk_pct']:.2f}% -> {r['exit']} {r['exit_why']:12s} "
                  f"{r['exit_r']:+.2f}R net {r['net_r']:+.2f}R")

    got = {(r["symbol"], r["entry"]) for r in res["SELL"]["rows"]}
    hit = len(got & KNOWN_SELL)
    print(f"\ncontrol — the SELL sweep rediscovered {hit}/3 of the report's "
          f"2026-12-24 rows: {sorted(got & KNOWN_SELL)}")
    for label in ("SELL", "BUY"):
        rej = res[label]["rejects"]
        tot = sum(rej.values())
        print(f"\nwhere the {label} candidates died ({tot} seed evaluations):")
        for reason, n in sorted(rej.items(), key=lambda kv: -kv[1]):
            print(f"  {n:6d}  {n / tot * 100:5.1f}%  {reason}")

    res["meta"] = dict(session="2026-12-24", symbols=len(symbols),
                       seeds=f"{SEED_FROM}-{SEED_TO}", control_hit=hit,
                       known=sorted(KNOWN_SELL), fno_only=True,
                       tape_symbols=len(tape), dropped_non_fno=len(dropped),
                       dropped=sorted(dropped), universe=len(movers.fno_universe()))
    OUT.write_text(json.dumps(res, indent=1, default=float))
    print(f"\nwrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
