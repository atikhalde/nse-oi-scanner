"""Run PULLBACK_OPT_RECLAIM on both sides over the one session whose bars survive.

The seeds are the engine's own signals. ``state16.json`` holds the 2026-12-24
state: every setup the live state machine recorded that day, with its symbol,
side, signal label (``BUY-EX11``, ``SELL-EX1``, …) and ``signal_bar``. That is
exactly what ``m16_opt_pullback.evaluate()`` seeds from — it walks
``st["setups"]`` and calls ``decide(history, s["signal_bar"], s["side"])`` — so
the sweep below calls the same function with the same seeds, once per setup.
Nothing invents a seed the engine did not record.

Live semantics kept intact:

* one OPT alert per symbol per day (``evaluate()`` returns as soon as any setup
  of that symbol has ``po_done``/``po_emitted``), so the earliest valid entry a
  symbol produces wins, whichever side it came from;
* the side of an alert is the side of the setup that produced it — a BUY alert
  can only come from a BUY setup;
* F&O only (user ruling 2026-12-26), the same scope as the live pullback entry.

The SELL pass is the control: it must rediscover the three 2026-12-24 alerts the
report details (DMART 10:35, LTM 10:55, MCX 11:15) from the seeds the engine
recorded for them. If it does not, the sweep is not faithful and nothing below
it should be read.

    /tmp/venv/bin/python analysis/opt_buy_sweep.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "analysis"))

import m16_movers as movers                          # noqa: E402
import m16_opt_pullback as opt                       # noqa: E402
import opt_alert_ledger_pdf as L                     # noqa: E402
import pullback_gate_audit as aud                    # noqa: E402

SESSION = "2026-12-24"
STATE = ROOT / "state16.json"
CHART_SEEDS = ROOT / "analysis" / "m16-chart-seeds-2026-12-24.json"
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
        hold = (datetime.fromisoformat(str(exit_dt))
                - datetime.fromisoformat(str(alert["entry_dt"]))).total_seconds() / 60.0
    except ValueError:
        pass
    return dict(exit=hhmm(exit_dt), exit_px=round(exit_px, 2), exit_why=exit_why,
                exit_r=exit_r, net_r=net_r, cost_r=exit_r - net_r, mfe_r=mfe, mae_r=mae,
                hold_min=hold, qty=qty, risk=risk, risk_pct=risk / entry * 100.0)


def load_chart_overrides(path=CHART_SEEDS):
    """Seeds read off the app's chart where the tape's own row disagrees.

    ``state16.json`` carries one code per bar - the scanner table cell the old
    runner seeded from - so a symbol whose chart paints a different label, or
    the same label on a different candle, cannot be corrected from the tape.
    The chart is the reference, so a reading of it replaces that symbol's tape
    seed outright (all sides: the tape's VMM row is a BUY the chart never
    paints, and keeping it would keep a phantom seat alive).

    Returns ``(overrides, meta)``; ``meta`` is empty when no file is present, so
    the sweep is unchanged for a session nobody has read the chart for.
    """
    if not path.exists():
        return {}, {}
    doc = json.loads(path.read_text())
    if str(doc.get("session")) != SESSION:
        raise SystemExit(f"{path.name} is for session {doc.get('session')}, not {SESSION}")
    overrides, used = {}, []
    for item in doc.get("seeds") or []:
        symbol = str(item["symbol"]).strip().upper()
        side = str(item["side"]).strip().upper()
        bar = str(item["bar"])
        if side not in ("BUY", "SELL") or not bar:
            raise SystemExit(f"{path.name}: {symbol} needs a side and a bar")
        overrides.setdefault(symbol, []).append(dict(
            symbol=symbol, side=side, signal=str(item.get("signal") or ""),
            seed_dt=bar, seed=hhmm(bar), seed_source="chart",
            chart=dict(note=item.get("note", ""), tape=item.get("tape") or {})))
        used.append(dict(symbol=symbol, side=side, signal=str(item.get("signal") or ""),
                         seed=hhmm(bar), tape=(item.get("tape") or {}),
                         note=item.get("note", "")))
    meta = dict(file=str(path.relative_to(ROOT)), session=doc.get("session"),
                observed=doc.get("observed"), source=doc.get("source"),
                why=doc.get("why"), used=used, replaced_symbols=sorted(overrides))
    return overrides, meta


def apply_chart_overrides(seeds, overrides):
    """Replace every tape seed of an overridden symbol with the chart's seeds.

    Pure: the returned list is new, and every seed carries ``seed_source``
    ("tape" or "chart") so the report can say where its seed came from.
    """
    kept = [dict(s, seed_source=s.get("seed_source", "tape"))
            for s in seeds if s["symbol"] not in overrides]
    added = [dict(s) for symbol in sorted(overrides) for s in overrides[symbol]]
    return kept + added


def setup_seeds():
    """Every setup the live state machine recorded on 2026-12-24, deduplicated.

    These are the engine's own signals — the same objects ``evaluate()`` seeds
    from — not candles chosen by this script.
    """
    state = json.loads(STATE.read_text())
    raw = []
    for s in (state.get("setups") or {}).values():
        sym = str(s.get("symbol") or "").strip().upper()
        side = str(s.get("side") or "").strip().upper()
        bar = s.get("signal_bar")
        if not (sym and side in ("BUY", "SELL") and bar):
            continue
        raw.append(dict(symbol=sym, side=side, signal=str(s.get("signal") or ""),
                        seed_dt=str(bar), seed=hhmm(bar),
                        pb_done=bool(s.get("pb_done"))))
    out, seen = [], set()
    for s in sorted(raw, key=lambda r: (r["seed_dt"], r["symbol"], r["side"])):
        key = (s["symbol"], s["seed_dt"], s["side"])
        if key in seen:            # the same setup stored twice
            continue
        seen.add(key)
        out.append(s)
    return out


def sweep_side(seeds, side, cfg):
    """Call the live decide() once per recorded setup of this side.

    Returns the alerts and, for every seed the engine recorded, what became of
    it — so a reader can check the sweep against the chart signal by signal.
    """
    alerts, reasons, audit = [], Counter(), []
    for s in seeds:
        if s["side"] != side:
            continue
        sym = s["symbol"]
        bars = L.bars_for(sym)
        if len(bars) < 10:
            reasons["no bars on the tape for this seed"] += 1
            continue
        history = [b for b in bars if str(b["dt"]) >= s["seed_dt"]]
        if len(history) < 2:
            reasons["the seed is at the end of its tape"] += 1
            audit.append(dict(symbol=sym, signal=s["signal"], seed=s["seed"],
                              seed_dt=s["seed_dt"], outcome="refused",
                              reason="the seed is at the end of its tape"))
            continue
        # decide() calls vwap(t) with a datetime; vwap_at compares ISO strings.
        vwap = (lambda t, b=bars: L.vwap_at(
            b, t.isoformat() if hasattr(t, "isoformat") else str(t)))
        seed_at = datetime.fromisoformat(s["seed_dt"])
        # The live engine calls decide() once per completed candle as the day
        # unfolds, so the sweep does the same: the first bar whose history
        # yields an alert is the entry, and the first refusal it meets on the
        # way is recorded (a seed can be refused more than once, for different
        # reasons, as the day goes on).
        hit, first_reject, tried = None, None, 0
        for cut in range(2, len(history) + 1):
            got = opt.decide(history[:cut], seed_at, side, vwap=vwap, cfg=cfg)
            if got is None:
                continue
            tried += 1
            if got.get("ok"):
                hit = got
                break
            if first_reject is None:
                first_reject = got.get("reason", "?")
        if hit is None:
            reason = first_reject or "no candidate reclaim after the seed"
            reasons[reason] += 1
            audit.append(dict(symbol=sym, signal=s["signal"], seed=s["seed"],
                              seed_dt=s["seed_dt"], outcome="refused", reason=reason,
                              candidates=tried, seed_source=s.get("seed_source", "tape")))
            continue
        row = dict(symbol=sym, side=side, seed=s["seed"], seed_signal=s["signal"],
                   seed_dt=s["seed_dt"], seed_source=s.get("seed_source", "tape"),
                   dip=hhmm(hit["dip_bar"]), entry=hhmm(hit["entry_bar"]),
                   entry_dt=hit["entry_bar"], dip_dt=hit["dip_bar"],
                   px=hit["entry"], sl=hit["sl"], target=hit["target"],
                   risk_pct=hit["risk_pct"], rr=hit["rr"], leg_min=hit["leg_min"],
                   natural_risk_pct=hit["natural_risk_pct"], flow=hit["floored"])
        sim = simulate(row, bars)
        if not sim:
            reasons["the stop was on the wrong side of the entry"] += 1
            continue
        row.update(sim)
        alerts.append(row)
        audit.append(dict(symbol=sym, signal=s["signal"], seed=s["seed"],
                          seed_dt=s["seed_dt"], outcome="alert", candidates=tried,
                          seed_source=s.get("seed_source", "tape"),
                          entry=row["entry"],
                          dip=row["dip"], exit=row["exit"], exit_why=row["exit_why"],
                          exit_r=row["exit_r"], net_r=row["net_r"]))
    return alerts, reasons, audit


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
    state = json.loads(STATE.read_text())
    tape = sorted((state.get("audit_bars") or {}).keys())
    # F&O only (user ruling 2026-12-26): the alert is bounded to the exchange's
    # F&O universe, the same scope as the live pullback entry, so a non-F&O name
    # must not appear in these tables at all.
    seeds_all = setup_seeds()
    overrides, chart_meta = load_chart_overrides()
    if overrides:
        replaced = [s for s in seeds_all if s["symbol"] in overrides]
        seeds_all = apply_chart_overrides(seeds_all, overrides)
        chart_meta["tape_seeds_replaced"] = [
            dict(symbol=s["symbol"], side=s["side"], signal=s["signal"], seed=s["seed"])
            for s in sorted(replaced, key=lambda r: r["symbol"])]
        print(f"chart seeds: {len(chart_meta['used'])} reading(s) in {chart_meta['file']} "
              f"replace the tape's seed for {', '.join(chart_meta['replaced_symbols'])} "
              f"({len(replaced)} tape seed(s) dropped)")
    seeds = [s for s in seeds_all if opt.is_fno(s["symbol"]) and opt.is_fno(s["symbol"]) in (True,)]
    seeds = [s for s in seeds if opt.is_fno(s["symbol"])]
    non_fno_seeds = [s for s in seeds_all if not opt.is_fno(s["symbol"])]
    symbols = sorted({s["symbol"] for s in seeds})
    dropped = sorted(s for s in tape if not opt.is_fno(s))
    print(f"tape: {SESSION} · {len(tape)} symbols, {len(symbols)} with an F&O seed "
          f"({len(dropped)} non-F&O names on the tape, "
          f"{len(non_fno_seeds)} non-F&O seeds ignored) · "
          f"seeds BUY {sum(1 for s in seeds if s['side'] == 'BUY')} / "
          f"SELL {sum(1 for s in seeds if s['side'] == 'SELL')}")

    raw, rej, audits = {}, {}, {}
    for side in ("SELL", "BUY"):
        raw[side], rej[side], audits[side] = sweep_side(seeds, side, cfg)

    # The live guard is per symbol, not per side: evaluate() returns for a symbol
    # once any of its setups has po_done/po_emitted, so the earliest valid entry
    # the symbol produces wins and the other side never fires for it.
    every = sorted(raw["SELL"] + raw["BUY"], key=lambda r: (r["entry_dt"], r["symbol"]))
    taken, kept = set(), []
    for r in every:
        if r["symbol"] in taken:
            continue
        taken.add(r["symbol"])
        kept.append(r)

    res = {}
    for side in ("SELL", "BUY"):
        rows = [r for r in kept if r["side"] == side]
        rows.sort(key=lambda r: (r["entry"], r["symbol"]))
        res[side] = dict(rows=rows, rejects=dict(rej[side]), summary=summarise(rows),
                         seeds=audits[side])
        s = res[side]["summary"]
        print(f"\n{side}: {s['n']} alerts · {s['wins']} positive "
              f"({s.get('win_pct', 0):.1f}%) · gross {s.get('gross', 0):+.3f}R · "
              f"net {s.get('net', 0):+.3f}R · total {s.get('total_net', 0):+.2f}R · "
              f"exits {s.get('exits')}")
        for r in rows:
            print(f"  {r['symbol']:12s} seed {r['seed']} {r['seed_signal']:12s} dip {r['dip']} "
                  f"entry {r['entry']} {r['px']:>10,.2f} SL {r['sl']:>10,.2f} "
                  f"TP {r['target']:>10,.2f} risk {r['risk_pct']:.2f}% -> {r['exit']} "
                  f"{r['exit_why']:12s} {r['exit_r']:+.2f}R net {r['net_r']:+.2f}R")

    got = {(r["symbol"], r["entry"]) for r in res["SELL"]["rows"]}
    hit = len(got & KNOWN_SELL)
    print(f"\ncontrol — the SELL pass rediscovered {hit}/3 of the report's 2026-12-24 rows "
          f"from their recorded seeds: {sorted(got & KNOWN_SELL)}")
    if hit != 3:
        raise SystemExit("the control failed: the seeds are not the engine's seeds")

    for label in ("SELL", "BUY"):
        r = rej[label]
        tot = sum(r.values())
        print(f"\nwhere the {label} seeds ended ({tot} seeds evaluated):")
        for reason, n in sorted(r.items(), key=lambda kv: -kv[1]):
            print(f"  {n:6d}  {n / tot * 100:5.1f}%  {reason}")

    # Mark the seeds whose symbol was taken by the other side: the live guard is
    # per symbol, so those seeds never got the chance to fire.
    won = {r["symbol"] for r in kept}
    for side in ("SELL", "BUY"):
        other = "BUY" if side == "SELL" else "SELL"
        other_won = {r["symbol"] for r in kept if r["side"] == other}
        for a in res[side]["seeds"]:
            if a["outcome"] != "alert" and a["symbol"] in other_won:
                a["outcome"] = "blocked"
                a["reason"] = "the symbol's alert went to the " + other + " side"
        if side == "BUY":
            pass
    res["meta"] = dict(session=SESSION, symbols=len(symbols),
                       chart_seeds=chart_meta or None,
                       seeds="state16.json setups (the engine's own signals)",
                       seed_source="state16.json -> setups[].signal_bar",
                       seed_count={s: sum(1 for x in seeds if x["side"] == s) for s in ("SELL", "BUY")},
                       seed_signals=dict(Counter(s["signal"] for s in seeds)),
                       control_hit=hit, known=sorted(KNOWN_SELL), fno_only=True,
                       tape_symbols=len(tape), dropped_non_fno=len(dropped),
                       dropped=dropped, universe=len(movers.fno_universe()),
                       non_fno_seeds_ignored=len(non_fno_seeds))
    OUT.write_text(json.dumps(res, indent=1, default=float))
    print(f"\nwrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
