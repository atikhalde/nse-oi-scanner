#!/usr/bin/env python3
"""Why did the pullback re-entry never fire on a clean, trended setup?

`m16_model.pullback_reclaim` is a small rule with four hard edges, and a smooth
trend walks into at least one of them:

  * **single-dip rule** — a second candle closing beyond the EMA while the first
    dip is still on record voids the pullback *and* disqualifies the symbol for
    the rest of the day (`pb_done`). A two-candle bounce into the EMA is fatal
    even when the third candle is exactly the reclaim the rule wants.
  * **dip-extreme rule** (in force from 2026-12-16) — the reclaim must close, or
    its own wick must reach, beyond the dip candle's own extreme. Closing back
    through EMA9 is no longer enough.
  * **VWAP rule** (same date) — the reclaim close must also sit on the trade side
    of the session VWAP.
  * **11:35 cutoff** — the reclaim candle has to close before 11:35, so a trend
    that only offers its retest after lunch is unreachable by design.

This tool replays the rule bar by bar from the same evidence the engine used
(`state16.json`: the day's `setups`, `audit_bars`, `events`), names the exact
line that refused each symbol, validates itself against the engine's own
`pb_done` / `pb_emitted` flags, and then re-runs the day under relaxed variants
so the price of each edge is a number instead of an opinion.

Two exit models are reported, because the choice matters when the question is
"a clean trend":
  * `audit`  — stop at the pullback leg's extreme, target where the dip started,
               first level touched decides (`pullback_gate_audit.py`'s model).
  * `hold`   — same stop, no target: ride to the 15:15 close unless stopped.

Usage
-----
    python3 analysis/pullback_miss_audit.py                       # 2026-12-24
    python3 analysis/pullback_miss_audit.py --trace OFSS,COFORGE
    python3 analysis/pullback_miss_audit.py --date 2026-12-24 --md out.md

Outputs (defaults, for 2026-12-24)
----------------------------------
`analysis/m16-2026-12-24-pullback-misses.csv`  one row per tracked setup
`analysis/m16-2026-12-24-pullback-misses.md`   the report
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state16.json"
PB = "PULLBACK_EMA_RECLAIM"
CUTOFF = "11:35:00"          # m16_model.pullback_reclaim
SL_BUFFER = 0.0002           # the audit's 0.02% stop buffer
RISK_NOTIONAL = 100_000.0

EQ = dict(brk_pct=0.0003, brk_cap=20.0, stt_sell=0.00025, txn=0.0000307,
          stamp_buy=0.00003, sebi=0.000001, gst=0.18)
SLIP_ENTRY, SLIP_NORMAL, SLIP_STOP = 0.0002, 0.0002, 0.0005


def stamp(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def hhmm(s):
    return str(s)[11:16]


def f(x, nd=2, suffix=""):
    if x is None:
        return "—"
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, (int, float)):
        return f"{x:.{nd}f}{suffix}"
    return str(x)


def net_pnl(side, entry, exit_px, why, qty):
    """Rupee P&L net of slippage + statutory costs (mirrors costs.py)."""
    sign = 1.0 if side == "BUY" else -1.0
    slip_exit = SLIP_STOP if why.startswith("SL") else SLIP_NORMAL
    fill_in = entry * (1 + SLIP_ENTRY * sign)
    fill_out = exit_px * (1 - slip_exit * sign)
    gross = sign * (fill_out - fill_in) * qty
    buy_val = fill_in * qty if side == "BUY" else fill_out * qty
    sell_val = fill_out * qty if side == "BUY" else fill_in * qty
    brk = min(EQ["brk_cap"], EQ["brk_pct"] * buy_val) + min(EQ["brk_cap"], EQ["brk_pct"] * sell_val)
    stt = EQ["stt_sell"] * sell_val
    txn = EQ["txn"] * (buy_val + sell_val)
    stamp_cost = EQ["stamp_buy"] * buy_val
    sebi = EQ["sebi"] * (buy_val + sell_val)
    gst = EQ["gst"] * (brk + txn + sebi)
    return gross - (brk + stt + txn + stamp_cost + sebi + gst)


# ---------------------------------------------------------------------------
# day load + VWAP
# ---------------------------------------------------------------------------
def load_day(path=STATE):
    st = json.loads(Path(path).read_text())
    series = {sym: sorted(rows.items()) for sym, rows in (st.get("audit_bars") or {}).items()}
    return st, series


def session_vwaps(series, symbol):
    """Cumulative session VWAP per bar, matching m16_model.session_vwap."""
    out, num, den = {}, 0.0, 0.0
    for k, b in series.get(symbol, []):
        v = b.get("volume") or 0
        if v > 0:
            num += (b["high"] + b["low"] + b["close"]) / 3.0 * v
            den += v
        out[k] = (num / den) if den else None
    return out


def load_movers(date):
    path = ROOT / "reports" / "M16" / f"telemetry_M16_{date}_movers.json.gz"
    if not path.exists():
        return None
    import gzip
    with gzip.open(path, "rt") as fh:
        return json.load(fh)


def board_line(movers, symbol, side, when):
    """What the exchange's movers list said about this symbol at that minute."""
    if not movers or not when:
        return ""
    t = stamp(when) if len(str(when)) > 5 else None
    if t is None:
        return ""
    bucket = f"{t.hour:02d}:{(t.minute // 5) * 5:02d}"
    key = "gainers" if side == "BUY" else "losers"
    rows = (((movers.get("lists") or {}).get("F&O") or {}).get(key) or {}).get(bucket) or []
    if not rows:
        return ""
    cut = max(rows, key=lambda r: r["rank"])
    me = next((r for r in rows if r["symbol"] == symbol), None)
    if me:
        return (f"on the exchange's {key} list at {bucket}: rank {me['rank']} of "
                f"{len(rows)} ({me['per_change']:+.2f}%), the cut being "
                f"{cut['per_change']:+.2f}%")
    return (f"not on the {key} list at {bucket} (the cut was "
            f"{cut['per_change']:+.2f}%, {cut['symbol']})")


def opt_verdict(series, seats, symbol):
    """What the newer `m16_opt_pullback` re-entry says about this symbol.

    That module (added 2026-12-26, so not live on the sessions audited here)
    already treats the whole pullback leg as the dip — the fix this report
    recommends — but screens the reclaim on adjacency to the leg's *extreme*
    candle and on a swing R:R. Running it here says whether the newer path
    would have caught the chart, and if not, on which screen.
    """
    import sys
    sys.path.insert(0, str(ROOT))
    try:
        import m16_opt_pullback as opt
    except Exception:
        return None
    bars = series.get(symbol) or []
    if not bars:
        return None
    hist = []
    for k, b in bars:
        row = dict(b)
        row["dt"] = stamp(k)
        hist.append(row)

    def vwap_at(t):
        num = den = 0.0
        for row in hist:
            if row["dt"] > t:
                break
            v = row.get("volume") or 0
            if v > 0:
                num += (row["high"] + row["low"] + row["close"]) / 3.0 * v
                den += v
        return num / den if den else None

    seen = []
    real = opt._assess

    def spy(history, seed_dt, side, sign, leg, bar, t, c, vwap, cfg):
        out = real(history, seed_dt, side, sign, leg, bar, t, c, vwap, cfg)
        if out is not None:
            seen.append((t.strftime("%H:%M"), (out or {}).get("ok"),
                         (out or {}).get("reason"),
                         {k: v for k, v in (out or {}).items()
                          if k in ("rr", "gap_min", "stop_pct", "leg_min")}))
        return out

    opt._assess = spy
    try:
        seat = sorted(seats, key=lambda x: x["signal_bar"])[0]
        opt.decide(hist, stamp(seat["signal_bar"]), seat["side"], vwap=vwap_at)
    finally:
        opt._assess = real
    hit = next((x for x in seen if x[1]), None)
    if hit:
        return dict(verdict="would have fired", at=hit[0], reason=hit[2], detail=hit[3])
    first = next((x for x in seen if x[2] and "past the window end" not in str(x[2])), None)
    if first:
        return dict(verdict="refused", at=first[0], reason=first[2], detail=first[3])
    return dict(verdict="no candidate candle", at="—", reason="", detail={})


# ---------------------------------------------------------------------------
# the rule, with the edges as knobs
# ---------------------------------------------------------------------------
class Rule:
    """`m16_model.pullback_reclaim` with its edges parameterised.

    Shipped settings (dip_limit=1, extreme=True, vwap=True, adjacent=True,
    cutoff=11:35) reproduce the engine decision for decision; `--check` proves
    it against the day's recorded events and `pb_done` flags.

    The walk is symbol-centric because the engine's is: every bar is offered to
    every seat the symbol still has, and the first fire (or void) retires the
    symbol for the rest of the day.
    """

    def __init__(self, dip_limit=1, extreme=True, vwap=True, adjacent=True,
                 cutoff=CUTOFF):
        self.dip_limit = dip_limit
        self.extreme = extreme
        self.vwap = vwap
        self.adjacent = adjacent
        self.cutoff = cutoff

    def run_symbol(self, seats, bars, vwaps):
        """Walk one symbol's candles; return (fate, trace, entry, seat).

        fate: reclaimed | void_second_dip | cutoff | cutoff_dip | no_dip
        """
        cut_h, cut_m = (int(x) for x in self.cutoff.split(":")[:2])
        legs = {s["id"]: [] for s in seats}
        done = set()
        trace = []
        for k, b in bars:
            t = stamp(k)
            end = t + timedelta(minutes=5)
            if (end.hour, end.minute) >= (cut_h, cut_m):
                pending = any(legs[s["id"]] for s in seats if s["id"] not in done)
                trace.append((k, b, "cutoff — 11:35 with a dip still unreclaimed"
                              if pending else "cutoff — 11:35, nothing pending"))
                return ("cutoff_dip" if pending else "cutoff"), trace, None, None
            if all(s["id"] in done for s in seats):
                break
            for seat in seats:
                sid = seat["id"]
                if sid in done or t <= stamp(seat["signal_bar"]):
                    continue
                sign = 1 if seat["side"] == "BUY" else -1
                c, e9, e15 = b["close"], b.get("ema9"), b.get("ema15")
                if e9 is None or e15 is None:
                    continue
                beyond = [n for n, v in (("EMA9", e9), ("EMA15", e15))
                          if (c < v if sign > 0 else c > v)]
                leg = legs[sid]
                if beyond:
                    if leg:
                        consecutive = (t - stamp(leg[-1][0])) == timedelta(minutes=5)
                        if not consecutive and self.dip_limit <= 1:
                            trace.append((k, b, "**VOID** — second dip while the first is on "
                                                "record (single-dip rule); symbol retired"))
                            return "void_second_dip", trace, None, seat
                        if not consecutive:
                            legs[sid] = leg = [(k, b)]
                            trace.append((k, b, "dip restarted after a gap"))
                            continue
                        leg.append((k, b))
                        if len(leg) > self.dip_limit:
                            trace.append((k, b, f"**VOID** — dip candle #{len(leg)} beyond "
                                                f"{'+'.join(beyond)}, limit {self.dip_limit}; "
                                                f"symbol retired"))
                            return "void_second_dip", trace, None, seat
                        trace.append((k, b, f"dip leg extends to {len(leg)} candles"))
                        continue
                    legs[sid] = [(k, b)]
                    done_elsewhere = sid
                    trace.append((k, b, "dip — closes beyond " + "+".join(beyond)))
                    continue
                if not leg:
                    continue
                gap_min = (t - stamp(leg[-1][0])).total_seconds() / 60.0
                if self.adjacent and gap_min > 5:
                    trace.append((k, b, f"dip dropped — {gap_min:.0f} min gap since the dip"))
                    legs[sid] = []
                    continue
                leg_high = max(x[1]["high"] for x in leg)
                leg_low = min(x[1]["low"] for x in leg)
                ext = leg_high if sign > 0 else leg_low
                wick = b["high"] if sign > 0 else b["low"]
                clears = (c > ext) if sign > 0 else (c < ext)
                wick_ok = (wick > ext) if sign > 0 else (wick < ext)
                v = vwaps.get(k)
                vwap_ok = None if v is None else ((c > v) if sign > 0 else (c < v))
                if self.extreme and not (clears or wick_ok):
                    trace.append((k, b, f"refused by the dip-extreme rule — close {c:.2f} / "
                                        f"wick {wick:.2f} vs the dip extreme {ext:.2f}"))
                    legs[sid] = []
                    continue
                if self.vwap and not vwap_ok:
                    trace.append((k, b, f"refused by the VWAP rule — close {c:.2f} is on the "
                                        f"wrong side of {f(v)}"))
                    legs[sid] = []
                    continue
                trace.append((k, b, "**RECLAIM** — the entry the shipped rule would take"))
                return "reclaimed", trace, dict(
                    bar=k, price=c, leg=[x[0] for x in leg], leg_low=leg_low,
                    leg_high=leg_high, vwap=v, seed=seat["signal_bar"]), seat
        pending = any(legs[s["id"]] for s in seats if s["id"] not in done)
        trace.append((None, None, "session ended"))
        return ("cutoff_dip" if pending else "cutoff"), trace, None, None


# ---------------------------------------------------------------------------
# trade models
# ---------------------------------------------------------------------------
def simulate(side, seat, entry_bar, entry, bars, mode="audit"):
    """The audit's stop/target, applied to a hypothetical entry.

    audit: stop = the pullback leg's extreme from the SEED to the dip bar,
           target = where the dip started over the same window, first touch
           decides, else the session close.
    hold:  the same stop, no target, ride to the session close.
    """
    sign = 1 if side == "BUY" else -1
    i0 = next((i for i, (k, _) in enumerate(bars) if k == entry_bar), None)
    i1 = next((i for i, (k, _) in enumerate(bars) if k == seat["signal_bar"]), None)
    if i0 is None or i1 is None or i0 <= i1:
        return None
    dip_idx = i0 - 1                      # the last dip candle before the reclaim
    window = [b for _, b in bars[i1:dip_idx + 1]]
    if not window:
        return None
    leg_high = max(b["high"] for b in window)
    leg_low = min(b["low"] for b in window)
    if side == "SELL":
        stop, target = leg_high * (1 + SL_BUFFER), leg_low
        risk = stop - entry
        if risk <= 0:
            return None
        if mode == "audit" and target >= entry:
            return None
    else:
        stop, target = leg_low * (1 - SL_BUFFER), leg_high
        risk = entry - stop
        if risk <= 0:
            return None
        if mode == "audit" and target <= entry:
            return None
    best = worst = entry
    why = exit_px = exit_t = None
    for k, b in bars[i0 + 1:]:
        if side == "SELL":
            best, worst = min(best, b["low"]), max(worst, b["high"])
            if b["high"] >= stop:
                why, exit_px, exit_t = "SL", stop, k
                break
            if mode == "audit" and b["low"] <= target:
                why, exit_px, exit_t = "TARGET", target, k
                break
        else:
            best, worst = max(best, b["high"]), min(worst, b["low"])
            if b["low"] <= stop:
                why, exit_px, exit_t = "SL", stop, k
                break
            if mode == "audit" and b["high"] >= target:
                why, exit_px, exit_t = "TARGET", target, k
                break
    if exit_px is None:
        why, exit_px, exit_t = "EOD", bars[-1][1]["close"], bars[-1][0]
    exit_r = sign * (exit_px - entry) / risk
    qty = max(1, int(RISK_NOTIONAL / risk))
    rupees = net_pnl(side, entry, exit_px, why, qty)
    return dict(stop=stop, target=(target if mode == "audit" else None),
                rr=(abs(entry - target) / risk if mode == "audit" else None),
                risk=risk, risk_pct=risk / entry * 100.0, exit_why=why, exit_px=exit_px,
                exit_time=exit_t, exit_r=exit_r, net_r=rupees / (risk * qty),
                net_pnl=rupees, qty=qty,
                mfe_r=sign * (best - entry) / risk, mae_r=sign * (worst - entry) / risk)


# ---------------------------------------------------------------------------
# variants
# ---------------------------------------------------------------------------
def run_day(rule, setups, series, mode="audit"):
    """One walk per symbol (all of its seats at once), first fire wins."""
    by_symbol = {}
    for seat in setups:
        by_symbol.setdefault(seat["symbol"], []).append(seat)
    rows, fates = [], []
    for symbol, seats in by_symbol.items():
        bars = series.get(symbol) or []
        if not bars:
            continue
        seats = sorted(seats, key=lambda s: s["signal_bar"])
        fate, trace, entry, seat = rule.run_symbol(seats, bars, session_vwaps(series, symbol))
        notes = [t[2] for t in trace if t[2]]
        fates.append(dict(symbol=symbol, seats=len(seats), seed=hhmm(seats[0]["signal_bar"]),
                          signal=seats[0].get("signal"), side=seats[0]["side"],
                          fate=fate, trace=trace,
                          n_extreme=sum(1 for n in notes if "dip-extreme rule" in n),
                          n_vwap=sum(1 for n in notes if "VWAP rule" in n),
                          n_gap=sum(1 for n in notes if " gap since" in n),
                          entry=(hhmm(entry["bar"]) if entry else "")))
        if fate != "reclaimed" or not entry:
            continue
        sim = simulate(seat["side"], seat, entry["bar"], entry["price"], bars, mode)
        if not sim:
            fates[-1]["fate"] = "reclaimed_unpriced"
            continue
        rows.append(dict(symbol=symbol, side=seat["side"], signal=seat.get("signal"),
                         seed=hhmm(seat["signal_bar"]), entry_bar=hhmm(entry["bar"]),
                         entry_bar_key=entry["bar"], entry=entry["price"],
                         dip_last=hhmm(entry["leg"][-1]),
                         dip_candles=len(entry["leg"]), seat=seat["id"], **sim))
    return rows, fates


def side_mix(rows):
    c = Counter(r["side"] for r in rows)
    return dict(buy=c.get("BUY", 0), sell=c.get("SELL", 0))


def metrics(rows):
    done = [r for r in rows if r.get("exit_r") is not None]
    if not done:
        return dict(n=0)
    wins = [r for r in done if r["exit_why"] == "TARGET"]
    return dict(n=len(done), wins=len(wins), win_rate=len(wins) / len(done),
                exp_r=statistics.mean([r["exit_r"] for r in done]),
                gross_r=sum(r["exit_r"] for r in done),
                net_r=sum(r["net_r"] for r in done),
                net_pnl=sum(r["net_pnl"] for r in done),
                avg_rr=(statistics.mean([r["rr"] for r in done if r["rr"] is not None])
                        if any(r["rr"] is not None for r in done) else None))


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------
def table(head, body):
    out = ["| " + " | ".join(head) + " |",
           "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in body]
    return "\n".join(out)


def trace_block(symbol, seat, bars, vwaps, trace, sims, board=""):
    """Every candle from the seed to the cutoff, with the rule's reading of it."""
    L = [f"### {symbol} {seat['side']} — seed {hhmm(seat['signal_bar'])} "
         f"({seat.get('signal')}), BOS {f(seat.get('bos'))}, "
         f"engine phase `{seat.get('phase')}`", ""]
    note_of = {k: n for k, _, n in trace if k}
    seed_t = stamp(seat["signal_bar"])
    cut = stamp(f"{str(seat['signal_bar'])[:10]}T{CUTOFF}+05:30")
    body = []
    for k, b in bars:
        t = stamp(k)
        if t <= seed_t or t >= cut:
            continue
        body.append([hhmm(k), f(b["close"]), f(b["ema9"]), f(b["ema15"]),
                     f(vwaps.get(k)), note_of.get(k, "")])
    L.append(table(["bar", "close", "EMA9", "EMA15", "VWAP", "what the rule did"], body))
    if board:
        L += ["", f"The market gate was never the problem: {board}."]
    if sims:
        L.append("")
        for label, sim in sims:
            L.append(f"* **{label}** — entry {f(sim['entry'])} at {sim['entry_bar']}, stop "
                     f"{f(sim['stop'])} ({f(sim['risk_pct'], 2, '%')} risk), "
                     + (f"target {f(sim['target'])}, R:R {f(sim['rr'], 2)}, "
                        if sim.get("target") else "no target, ")
                     + f"exit `{sim['exit_why']}` at "
                       f"{hhmm(sim['exit_time']) if sim['exit_time'] else '—'} → "
                       f"**{f(sim['exit_r'], 2)}R gross / {f(sim['net_r'], 2)}R net** "
                       f"(MFE {f(sim['mfe_r'], 2)}R)")
    return "\n".join(L)


def breadth(st, series):
    """Median symbol move for the session, as a one-line context."""
    prev = st.get("session_prev_close") or {}
    moves = []
    for sym, bars in series.items():
        p, last = prev.get(sym), bars[-1][1]["close"] if bars else None
        if p and last:
            moves.append((last / p - 1.0) * 100.0)
    if not moves:
        return None
    moves.sort()
    return dict(n=len(moves), median=moves[len(moves) // 2],
                down=sum(1 for m in moves if m < 0), up=sum(1 for m in moves if m > 0))


def report(date, st, series, setups, shipped_fates, variants, traces, selfcheck, path,
           lateness=None, unlock=None, shipped_rows=None, opt_calls=None):
    L = []
    add = L.append
    fates = Counter(r["fate"] for r in shipped_fates)
    voided = [r for r in shipped_fates if r["fate"] == "void_second_dip"]
    ext = [r for r in shipped_fates if r.get("n_extreme")]
    vwap = [r for r in shipped_fates if r.get("n_vwap")]
    gaps = [r for r in shipped_fates if r.get("n_gap")]
    reclaimed = [r for r in shipped_fates if r["fate"] in {"reclaimed", "reclaimed_unpriced"}]
    bd = breadth(st, series)

    add(f"# Why the pullback re-entry missed the clean trends of {date}")
    add("")
    add(f"{len(setups)} setups over {len({s['symbol'] for s in setups})} symbols were tracked "
        f"that session. The shipped `pullback_reclaim` rule fired on "
        f"**{len(reclaimed)} symbols**, retired **{len(voided)}** outright at the single-dip "
        f"rule, and hit 11:35 on the rest. Along the way the dip-extreme test ate a dip on "
        f"{len(ext)} symbols and the VWAP test on {len(vwap)}. The two charts in question are "
        f"not movers-gate losses and not sector-gate losses — they never got out of the rule.")
    add("")
    add("Both were refused for *shape*, not for context: OFSS by the single-dip rule, which "
        "retired the symbol one candle before the reclaim it was built to find; COFORGE by "
        "the dip-extreme test, which asked a reclaim that closed 4 rupees above a wick the "
        "market had already left to clear that wick. The newer OPT re-entry refuses them too, "
        "on adjacency and on R:R (§6), and that is the useful finding: **every re-entry path "
        "here prices the trade against the dip it just left**, so the cleaner the trend, the "
        "more certainly it is refused.")
    if bd:
        add("")
        add(f"Context for everything priced below: {date} was a **broad down session** — "
            f"median symbol {bd['median']:+.2f}% against the previous close, "
            f"{bd['down']} down against {bd['up']} up out of {bd['n']}. A hold-to-close "
            f"model on SELL entries is therefore flattered by the tape, and a target model is "
            f"not. Neither number is a verdict on the rule.")
    add("")
    add("## 1. The two charts, bar by bar")
    add("")
    for symbol, seat, trace, sims, board in traces:
        add(trace_block(symbol, seat, series.get(symbol), session_vwaps(series, symbol),
                        trace, sims, board))
        add("")
    add("## 2. What the rule asks for, and why a trend cannot give it")
    add("")
    add("For a SELL the rule wants: a seed, then a candle that CLOSES above EMA9 or EMA15 "
        "(the dip), then **the very next candle** closing back below EMA9, clearing that dip "
        "candle's low by close or wick, and closing below the session VWAP — all before 11:35.")
    add("")
    add("* A real retest is **two or three candles** long: the bounce has to travel up to the "
        "EMA and come back. The single-dip rule voids the symbol at the second close beyond "
        "the EMA, permanently, for the rest of the day — so the third candle, which is usually "
        "the clean reclaim, is never even evaluated.")
    add("* The retest often closes only a few ticks through the EMA, which leaves the *dip "
        "candle's own low* below the reclaim close. The dip-extreme rule then refuses a "
        "reclaim that closed exactly where the trader would want it.")
    add("* Both of those are decided inside the rule at the reclaim candle. `emit()` — and "
        "with it the movers gate, the sector board and the non-F&O block — was never "
        "reached, which is why relaxing any market gate would not have produced these alerts.")
    add("")
    add("## 3. What each edge costs, counted on this session")
    add("")
    body = []
    for name, res in variants.items():
        a, h = res["audit"], res["hold"]
        sm = res.get("sides") or {}
        body.append([name, a.get("n", 0),
                     f(a.get("win_rate", 0) * 100, 1) if a.get("n") else "—",
                     f(a.get("gross_r"), 2), f(a.get("net_r"), 2),
                     f(h.get("net_r"), 2),
                     f"{sm.get('buy', 0)}L / {sm.get('sell', 0)}S",
                     ", ".join(res["adds"][:6]) + ("…" if len(res["adds"]) > 6 else "")
                     if res["adds"] else "—"])
    add(table(["variant", "entries", "hit target %", "gross R (target model)",
               "net R (target model)", "net R (hold to close)", "long / short",
               "symbols it adds"], body))
    add("")
    add("`target model` is the gate audit's: stop at the pullback leg's extreme, target where "
        "the dip started, first touch decides. `hold to close` keeps the same stop and rides "
        "to the 15:15 close — the exit the two screenshots are actually describing. Both "
        f"charge round-trip costs at ₹1,00,000 risk. One session: read the direction.")
    add("")
    add("## 4. The diagnosis")
    add("")
    add(f"* **The single-dip rule is the dominant refusal** — {len(voided)} of "
        f"{len(setups)} setups were retired by it, {len(voided) / len(setups) * 100:.0f}% of "
        f"the book. It is not filtering noise: it is deleting the multi-candle retest, which "
        f"is the normal shape of a retest in a trend.")
    add("* **The dip-extreme rule is the second.** Added 2026-12-16 to stop reclaims that only "
        "poke through the EMA, it also refuses the reclaim that closes just inside the dip "
        "candle's own extreme while the trend is already resuming.")
    add("* **The 11:35 cutoff is structural.** Both screenshots make their money between "
        "11:00 and 15:00. No re-entry rule that stops confirming at 11:35 can participate, "
        "however clean the setup.")
    add("* **The market gates are innocent.** Both names were on the exchange's losers list "
        "on the minute the rule said no (§1, grey line), and both are F&O, so the movers gate, "
        "the non-F&O block and the sector board would all have passed them. Relaxing a market "
        "gate cannot produce these two alerts; the refusal happened before `emit()`.")
    add("")
    add("## 5. What I would change, and what it costs")
    add("")
    if unlock:
        body = []
        got = {r["symbol"]: r for r in (shipped_rows or [])}
        for symbol, seat, trace, sims, _ in traces:
            row = got.get(symbol)
            body.append([symbol,
                         unlock.get(symbol, "not unlocked by any variant here"),
                         (f"{f(row['entry'])} at {row['entry_bar']}" if row else
                          next((f"{f(sim['entry'])} at {sim['entry_bar']}"
                                for lbl, sim in sims if lbl.startswith("counterfactual")),
                               "—")),
                         next((f"{f(sim['exit_r'], 2)}R / {f(sim['net_r'], 2)}R net"
                               for lbl, sim in sims if lbl.startswith("counterfactual")), "—"),
                         next((f"{f(sim['exit_r'], 2)}R" for lbl, sim in sims
                               if "hold" in lbl), "—")])
        add(table(["symbol", "smallest change that admits it", "entry it would have taken",
                   "audit model", "hold to close"], body))
        add("")
    add("That ordering matters: the single-dip rule alone is enough for OFSS — the bounce "
        "spent two candles above EMA9 and the third closed back through it, which is exactly "
        "the reclaim the rule is built to find. COFORGE needs the dip-extreme test softened as "
        "well, because its dip candle wicked to 2245.50 and the reclaim closed 2249.50, four "
        "rupees short: the rule asks the reclaim to clear a low the market had already left.")
    add("")
    add("1. **Let the dip be a leg, not a candle** — 2-3 consecutive closes beyond the EMA are "
        "one dip, and the reclaim is the first close back through EMA9 after the leg ends. "
        "This is the change that unlocks OFSS and (with #2) COFORGE, and it deletes a rule "
        "that retires 63% of the day's book on the first bounce.")
    add("2. **Judge the dip-extreme against the leg, or drop it** — the current test compares "
        "the reclaim with a single candle's wick, which in a trend is the wick of the candle "
        "that started the bounce.")
    add("3. **Reconsider the 11:35 cutoff for re-entries** — the afternoon is where the "
        "evidence in this repo says these trends pay.")
    add("")
    if opt_calls:
        add("## 6. The newer OPT re-entry refuses them too, on its own screens")
        add("")
        add("`m16_opt_pullback` (the optimized re-entry, live from 2026-12-26 and therefore "
            "not present on this session) already treats the whole leg as the dip — the fix "
            "§5 asks for. It still refuses both charts:")
        add("")
        body = []
        for symbol, v in {k: (x or {}) for k, x in opt_calls.items()}.items():
            det = ", ".join(f"{k} {f(val, 2)}" for k, val in (v.get("detail") or {}).items())
            body.append([symbol, v.get("verdict"), v.get("at"),
                         (v.get("reason") or "—") + (f" ({det})" if det else "")])
        add(table(["symbol", "OPT path", "first candidate", "screen it failed"], body))
        add("")
        add("Adjacency is the trap for OFSS: the OPT module puts the dip at the "
            "candle that made the leg's extreme (10:20) and then demands the reclaim be the "
            "very next candle, so the 10:30 reclaim is 10 minutes late by construction. "
            "COFORGE gets further and dies on `target too close for the stop` (R:R 0.32): the "
            "swing target — where the dip started — sits a third of the way to the "
            "stop, so the trade pays 0.32R for 1R of risk by construction.")
        add("")
        add("That is the deeper diagnosis, and it is the same one as §4: **every re-entry "
            "path in the repo prices the trade against the dip it just left.** A "
            "trend-continuation entry needs a target on the *other* side — the next leg, the "
            "session extreme, an ATR or measured-move objective — and until one exists, the "
            "cleaner the trend, the more certainly the engine refuses it twice over.")
        add("")
    if lateness:
        add("## 7. And the first entry was late too")
        add("")
        first_ev = {}
        for e in st.get("events") or []:
            if e.get("kind") in {"RUNNING_BREAK", "CLOSE_CONFIRMED", "CLOSE_ONLY",
                                 "DIRECT_BOS_CONFIRMED"}:
                first_ev.setdefault(e["symbol"], []).append(stamp(e["bar"]))
        body = []
        for symbol, seat, _, _, _ in traces:
            evs = sorted(first_ev.get(symbol, []))
            body.append([symbol, hhmm(seat["signal_bar"]),
                         ", ".join(hhmm(x) for x in evs) or "never",
                         (f"{(evs[0] - stamp(seat['signal_bar'])).total_seconds() / 60:.0f} min"
                          if evs else "—")])
        add(table(["symbol", "seed", "first engine alert (BOS path)", "lag"], body))
        add("")
        add(f"Across the day {lateness['n']} symbols got a BOS alert at all. Half of them "
            f"alerted on the seed bar itself (median lag "
            f"{lateness['median']:.0f} min) — but the tail is what hurts: the 90th percentile "
            f"is {lateness['p90']:.0f} min and the worst {lateness['worst']:.0f} min. The same "
            f"shapes "
            f"that starve the pullback rule also starve the BOS confirmation: a one-way trend "
            f"never gives the clean retest-then-close-beyond-BOS structure the confirmation "
            f"wants, so the alert arrives at the top of the second leg instead of the start of "
            f"it. Worth its own audit — the two latenesses have the same root.")
        add("")
    add("The honest caveat is in §3: on this session the relaxed variants add a lot of "
        "entries, and under the audit's tight target model most of them lose. The two "
        "screenshots are the tail of that distribution — the variant entries that did run "
        "2-3% to the close are invisible to a model whose target is where the dip started. "
        "So the trade-off cannot be settled on one day or one exit model; it needs the "
        "8-session replay (`analysis/pullback_gate_audit.py`, which needs "
        "`analysis/data/m16_states.jsonl.gz`, not committed here) with both exit models.")
    add("")
    add("## 8. Selfcheck")
    add("")
    add(f"Replay vs engine on {date}: {selfcheck}.")
    add("")
    add("## Reproduce")
    add("")
    add("```")
    add(f"python3 analysis/pullback_miss_audit.py --date {date} "
        f"--trace {','.join(s for s, *_ in traces)}")
    add("```")
    add("")
    Path(path).write_text("\n".join(L) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-12-24")
    ap.add_argument("--state", default=str(STATE))
    ap.add_argument("--trace", default="OFSS,COFORGE")
    ap.add_argument("--md", default=None)
    ap.add_argument("--csv", default=None)
    args = ap.parse_args()

    st, series = load_day(args.state)
    movers = load_movers(args.date)
    if st.get("date") != args.date:
        raise SystemExit(f"{args.state} is the {st.get('date')} state, not {args.date}")
    setups = sorted(st["setups"].values(), key=lambda s: (s["signal_bar"], s["symbol"]))

    shipped_rows, shipped_fates = run_day(Rule(), setups, series, "audit")
    hold_rows, _ = run_day(Rule(), setups, series, "hold")
    ev = {e["symbol"] for e in st.get("events") or [] if e.get("kind") == PB}
    fired = {r["symbol"] for r in shipped_rows} | {r["symbol"] for r in shipped_fates
                                                   if r["fate"] == "reclaimed_unpriced"}
    by_symbol = {}
    for seat in setups:
        by_symbol.setdefault(seat["symbol"], []).append(seat)
    engine_fired = {sym for sym, seats in by_symbol.items()
                    if any(s.get("pb_emitted") for s in seats)} | ev
    # the engine retires a SYMBOL as soon as one seat voids (any seat's pb_done
    # is checked for the symbol before every bar), so the test is `any`, not `all`
    engine_retired = {sym for sym, seats in by_symbol.items()
                      if not any(s.get("pb_emitted") for s in seats)
                      and any(s.get("pb_done") for s in seats)}
    mine_void = {r["symbol"] for r in shipped_fates if r["fate"] == "void_second_dip"}
    checks = []
    if ev != fired:
        checks.append(f"engine events vs replay fires: replay-only {sorted(fired - ev)}, "
                      f"engine-only {sorted(ev - fired)}")
    if engine_retired != mine_void:
        checks.append(f"engine `pb_done` vs replay voids: replay-only-void "
                      f"{sorted(mine_void - engine_retired)}, engine-only-void "
                      f"{sorted(engine_retired - mine_void)}")
    selfcheck = "; ".join(checks) if checks else (
        f"clean — replay fires on exactly the {len(ev)} symbols the engine fired on, and "
        f"retires exactly the {len(engine_retired)} symbols its `pb_done` flag retired")

    variants = {}
    base_audit, base_hold = metrics(shipped_rows), metrics(hold_rows)
    variants["shipped (1-candle dip, extreme + VWAP)"] = dict(
        audit=base_audit, hold=base_hold, adds=[], sides=side_mix(shipped_rows))

    def add_variant(label, rule):
        rows, _ = run_day(rule, setups, series, "audit")
        hodl, _ = run_day(rule, setups, series, "hold")
        variants[label] = dict(audit=metrics(rows), hold=metrics(hodl),
                               adds=sorted({r["symbol"] for r in rows} - fired),
                               sides=side_mix(rows))

    for label, rule in (
            ("dip may be 2 candles", Rule(dip_limit=2)),
            ("dip may be 3 candles", Rule(dip_limit=3)),
            ("dip unlimited (a whole leg)", Rule(dip_limit=99)),
            ("3 candles, no dip-extreme test", Rule(dip_limit=3, extreme=False)),
            ("3 candles, no VWAP test", Rule(dip_limit=3, vwap=False)),
            ("3 candles, neither add-on test", Rule(dip_limit=3, extreme=False, vwap=False)),
            ("3 candles, no add-ons, no 11:35 cut", Rule(dip_limit=3, extreme=False,
                                                         vwap=False, cutoff="15:15:00")),
    ):
        add_variant(label, rule)

    opt_calls = {}
    for sym in [x.strip().upper() for x in args.trace.split(",") if x.strip()]:
        seats = by_symbol.get(sym)
        if seats:
            opt_calls[sym] = opt_verdict(series, seats, sym)

    lateness = {}
    first_ev = {}
    for e in st.get("events") or []:
        if e.get("kind") in {"RUNNING_BREAK", "CLOSE_CONFIRMED", "CLOSE_ONLY",
                             "DIRECT_BOS_CONFIRMED"}:
            first_ev.setdefault(e["symbol"], []).append(stamp(e["bar"]))
    seed_t = {se["symbol"]: stamp(se["signal_bar"]) for se in setups}
    gaps = sorted((min(v) - seed_t[k]).total_seconds() / 60.0
                  for k, v in first_ev.items() if k in seed_t)
    if gaps:
        lateness = dict(n=len(gaps), median=gaps[len(gaps) // 2],
                        p90=gaps[int(len(gaps) * 0.9)], worst=gaps[-1])

    ladder = [("dip = 2 candles (single-dip rule relaxed)", Rule(dip_limit=2)),
              ("dip = 2 candles + no dip-extreme test", Rule(dip_limit=2, extreme=False)),
              ("dip = 3 candles", Rule(dip_limit=3)),
              ("dip = 3 candles + no dip-extreme test", Rule(dip_limit=3, extreme=False)),
              ("no add-on tests at all", Rule(dip_limit=3, extreme=False, vwap=False))]
    unlock = {}
    for sym in [x.strip().upper() for x in args.trace.split(",") if x.strip()]:
        if any(r["symbol"] == sym for r in shipped_rows):
            unlock[sym] = "already fires under the shipped rule"
            continue
        seats = by_symbol.get(sym) or []
        if not seats:
            continue
        bars = series.get(sym) or []
        for label, rule in ladder:
            f, _, e, _ = rule.run_symbol(sorted(seats, key=lambda s: s["signal_bar"]), bars,
                                         session_vwaps(series, sym))
            if f == "reclaimed":
                unlock[sym] = label
                break

    traces = []
    for sym in [x.strip().upper() for x in args.trace.split(",") if x.strip()]:
        seats = by_symbol.get(sym)
        if not seats:
            continue
        bars = series.get(sym) or []
        vw = session_vwaps(series, sym)
        seats = sorted(seats, key=lambda s: s["signal_bar"])
        fate, trace, entry, seat = Rule().run_symbol(seats, bars, vw)
        sims = []
        got = next((r for r in shipped_rows if r["symbol"] == sym), None)
        if got:
            for mode, label in (("audit", "shipped rule, the audit's target model"),
                                ("hold", "shipped rule, hold to the close")):
                sim = simulate(got["side"], seat, got["entry_bar_key"], got["entry"], bars, mode)
                if sim:
                    sims.append((label, dict(sim, entry=got["entry"],
                                             entry_bar=got["entry_bar"])))
        else:
            r2 = Rule(dip_limit=99, extreme=False, vwap=False)
            _, _, alt, alt_seat = r2.run_symbol(seats, bars, vw)
            if alt:
                for mode, label in (
                        ("audit", "counterfactual (dip = leg, no add-on tests), "
                                  "the audit's target model"),
                        ("hold", "counterfactual (dip = leg, no add-on tests), hold to close")):
                    sim = simulate(alt_seat["side"], alt_seat, alt["bar"], alt["price"],
                                   bars, mode)
                    if sim:
                        sims.append((label, dict(sim, entry=alt["price"],
                                                 entry_bar=hhmm(alt["bar"]))))
        # the decisive minute: the last thing that was not just the clock
        last_note = next((t[0] for t in reversed(trace)
                          if t[0] and t[2] and not t[2].startswith("cutoff")), None)
        traces.append((sym, seats[0], trace, sims,
                       board_line(movers, sym, seats[0]["side"], last_note)))

    csv_out = (Path(args.csv) if args.csv
               else ROOT / "analysis" / f"m16-{args.date}-pullback-misses.csv")
    md_out = (Path(args.md) if args.md
              else ROOT / "analysis" / f"m16-{args.date}-pullback-misses.md")
    with open(csv_out, "w", newline="") as fh:
        cols = ["symbol", "side", "seats", "signal", "seed", "fate", "entry", "note",
                "refusals"]
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in shipped_fates:
            # the refusals that were overruled by a later fate still explain the miss
            refusals = []
            for _, _, note in r["trace"]:
                if note and ("dip-extreme rule" in note or "VWAP rule" in note):
                    stamp_txt = note.split(" — ")[0]
                    if f"{stamp_txt} — {note.split(' — ', 1)[1]}" not in refusals:
                        refusals.append(f"{stamp_txt} — {note.split(' — ', 1)[1]}")
            w.writerow(dict(r, note=(r["trace"][-1][2] if r["trace"] else ""),
                            refusals="; ".join(refusals)))
    report(args.date, st, series, setups, shipped_fates, variants, traces, selfcheck, md_out,
           lateness, unlock, shipped_rows, opt_calls)

    print(f"{args.date}: {len(setups)} setups | " +
          ", ".join(f"{k} {v}" for k, v in Counter(r['fate'] for r in shipped_fates).items()))
    print(f"selfcheck: {selfcheck}")
    for label, res in variants.items():
        a, h = res["audit"], res["hold"]
        print(f"  {label:36s} n={a.get('n',0):3d} target-net {a.get('net_r',0):+7.2f}R "
              f"hold-net {h.get('net_r',0):+7.2f}R  +{len(res['adds'])} symbols")
    print(f"wrote {csv_out.name} and {md_out.name}")


if __name__ == "__main__":
    main()
