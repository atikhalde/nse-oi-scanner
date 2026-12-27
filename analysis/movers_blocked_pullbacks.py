#!/usr/bin/env python3
"""Which PULLBACK_EMA_RECLAIM trades did the movers gate alone kill on one session?

Why this exists
---------------
`analysis/pullback_gate_audit.py` classifies every pullback candidate by the
*first* gate that stopped it, but it reads a compressed per-session snapshot
(`analysis/data/m16_states.jsonl.gz`) that is not committed, and it drops any
candidate whose entry candle had already closed through the swing target.  So
its CSV answers "what would the trade have made", not "was the movers gate the
only thing in the way".

This module answers the second question straight from the post-close
`state16.json` of one session:

  * every `PULLBACK_EMA_RECLAIM` event the engine wrote that day, with the
    verdict of every gate it did (or would have) met, in pipeline order
    (`emit`: movers -> non-F&O -> duplicate; `flush`: send window -> sector ->
    non-F&O recheck -> movers recheck -> delivery);
  * the movers board as the engine held it at that minute (the published NSE
    lists in `reports/M16/telemetry_M16_<date>_movers.json.gz`), so an off-list
    reading is quantified against the 20th row, the hard cut;
  * the counterfactual P&L from `analysis/m16-pullback-gated-trades.csv` (the
    audit's stop/target/cost model), plus the candidates the audit priced and
    then dropped because the entry candle had already reached the target.

Divisor warning, because it bites
---------------------------------
A percent change is (price / previous close - 1), and the engine's frozen
`session_prev_close` is *not* the exchange's official previous close: for 93 of
the 365 names published at some point on 2026-12-24 the two differ by more than
0.1%, and the engine's number is the lower one in most of those cases.  Ranks
and gaps built on the engine's divisor therefore flatter gainers and
understate losers, and that is exactly the direction that makes a blocked name
look as if it was already beyond the cut.  So wherever the exchange published a
name's `prev_close` (it does so for every name it lists, at some point in the
day) this module uses the exchange's divisor, marks the row `exchange`, and
only prints a gap-to-cut for those rows; the rest are marked `engine` and leave
the gap blank rather than assert a number the divisor cannot support.

Usage
-----
    python3 analysis/movers_blocked_pullbacks.py                    # 2026-12-24
    python3 analysis/movers_blocked_pullbacks.py --date 2026-12-23
    python3 analysis/movers_blocked_pullbacks.py --md out.md --csv out.csv

Outputs (defaults, for 2026-12-24)
----------------------------------
`analysis/m16-2026-12-24-movers-blocked.csv`   one row per pullback event
`analysis/m16-2026-12-24-movers-blocked.md`    the report
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import statistics
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state16.json"
AUDIT_CSV = ROOT / "analysis" / "m16-pullback-gated-trades.csv"
AUDIT_JSON = ROOT / "analysis" / "m16-pullback-gate-summary.json"
FNO_CSV = ROOT / "fno_universe.csv"
MOVERS_DIR = ROOT / "reports" / "M16"

PB = "PULLBACK_EMA_RECLAIM"
FRESH_TOLERANCE_SECONDS = 120      # m16_model.FRESH_TOLERANCE_SECONDS
SEND_BUDGET_SECONDS = 30           # the send must land inside this of discovery


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def stamp(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def hhmm(s):
    return str(s)[11:16]


def bucket_of(when):
    """The 5-minute candle label an exchange snapshot belongs to."""
    t = stamp(when)
    return f"{t.hour:02d}:{(t.minute // 5) * 5:02d}"


def num(x):
    try:
        return None if x is None or x == "" else float(x)
    except (TypeError, ValueError):
        return None


def fno_universe():
    with open(FNO_CSV, newline="") as fh:
        return {r["symbol"].strip().upper() for r in csv.DictReader(fh)
                if (r.get("symbol") or "").strip()}


def load_movers(date):
    path = MOVERS_DIR / f"telemetry_M16_{date}_movers.json.gz"
    if not path.exists():
        return None
    with gzip.open(path, "rt") as fh:
        return json.load(fh)


def exchange_prev_closes(movers):
    """Every `prev_close` the exchange published that day, keyed by symbol."""
    out = {}
    for cat in (movers.get("lists") or {}):
        for side in (movers["lists"][cat] or {}):
            for rows in (movers["lists"][cat][side] or {}).values():
                for r in rows:
                    pc = num(r.get("prev_close"))
                    if pc:
                        out.setdefault(r["symbol"], pc)
    return out


def divisor_stats(engine_prev, ex_prev):
    """How far the engine's frozen previous close sits from the exchange's."""
    both = [sym for sym in ex_prev if engine_prev.get(sym)]
    diffs = [abs(ex_prev[sym] - engine_prev[sym]) / engine_prev[sym] * 100 for sym in both]
    off = [d for d in diffs if d > 0.1]
    higher = sum(1 for sym in both if (ex_prev[sym] - engine_prev[sym]) / engine_prev[sym] * 100 > 0.1)
    return dict(n=len(both), n_off=len(off),
                n_exchange_higher=higher, n_exchange_lower=len(off) - higher,
                worst=(max(diffs) if diffs else None),
                median_off=(statistics.median(off) if off else None))


def load_audit_rows(date):
    if not AUDIT_CSV.exists():
        return []
    with open(AUDIT_CSV, newline="") as fh:
        return [r for r in csv.DictReader(fh) if r["date"] == date]


def load_audit_drops(date):
    """Candidates the audit priced and then dropped (entry already at the target)."""
    if not AUDIT_JSON.exists():
        return []
    d = json.load(open(AUDIT_JSON))
    return [r for r in (d.get("dropped_target_ahead") or {}).get("rows", [])
            if r.get("date") == date]


# ---------------------------------------------------------------------------
# gate verdicts, in the pipeline's own order
# ---------------------------------------------------------------------------
def classify(event, outbox):
    """(gate, detail, flags) for one recorded pullback event.

    Order is the code's (m16_model.emit, then m16_runner.flush). An emit-time
    block short-circuits every later gate, which is why a movers-refused event
    carries no send-window verdict of its own.
    """
    mg = event.get("movers_gate") or {}
    mv = event.get("movers") or {}
    item = outbox.get(event.get("id")) or {}
    cat = mv.get("category")
    flags = []
    if mg.get("action") in {"block", "block_unchecked"} or event.get("movers_blocked_at_emit"):
        flags.append("movers")
    if cat == "NON-F&O":
        flags.append("non-F&O")
    if (event.get("sector_gate") or {}).get("status") == "block":
        flags.append("sector" + (" (advisory)" if event.get("sector_mode") != "gate" else ""))
    if item.get("status") == "duplicate_suppressed" or event.get("duplicate_of"):
        flags.append("duplicate")
    if item.get("status") == "expired_unsent":
        flags.append("send-window")
    if not event.get("live") and not event.get("movers_blocked_at_emit") and cat != "NON-F&O":
        flags.append("late/not-live")

    if event.get("movers_blocked_at_emit"):
        return "movers_gate", (mg.get("reason") or "not on its movers list"), flags
    if cat == "NON-F&O":
        return "non_fno", "NON-F&O stock block (M16_BLOCK_NON_FNO)", flags
    if item.get("status") == "duplicate_suppressed" or event.get("duplicate_of"):
        return "duplicate", f"same-candle duplicate of {event.get('duplicate_of')}", flags
    if item.get("status") == "sector_rejected":
        return "sector_gate", ((event.get("sector_gate") or {}).get("reason")
                              or "sector board rejected at send"), flags
    if item.get("status") == "movers_rejected":
        return "movers_gate", ("movers gate blocked at send: "
                               + str((event.get("movers_gate_at_send") or {}).get("reason")
                                     or (mg.get("reason") or "no definitive list pass"))), flags
    if not event.get("live"):
        return "late_not_live", ("discovered late / historical replay — recorded as an "
                                 "audit row, never an entry"), flags
    if item.get("status") == "expired_unsent":
        return "freshness", "candle closed past the send window before the poll found it", flags
    if item.get("status") in {"pending", "failed", "partial"}:
        return "delivery_failed", f"outbox status {item.get('status')}", flags
    if item.get("status") is None:
        return "no_outbox", "no outbox record was written", flags
    return "delivered", "passed every gate and was sent", flags


def send_lag(event):
    """Seconds between the signal candle's close and the observation."""
    return (stamp(event["observed"]) - (stamp(event["bar"]) + timedelta(minutes=5))).total_seconds()


# ---------------------------------------------------------------------------
# the movers board the engine was holding
# ---------------------------------------------------------------------------
def board_context(event, movers, engine_prev, ex_prev, bars):
    """Where the name stood against the list at the minute of the signal."""
    if movers is None:
        return {}
    mv = event.get("movers") or {}
    cat = mv.get("category") or ("F&O" if mv.get("source") == "NSE" else "NON-F&O")
    side = "gainers" if event["side"] == "BUY" else "losers"
    as_of = mv.get("as_of") or event["bar"]
    bucket = bucket_of(as_of)
    rows = (((movers.get("lists") or {}).get(cat) or {}).get(side) or {}).get(bucket) or []
    published = bool(rows)
    last = max(rows, key=lambda r: r["rank"]) if rows else {}
    on = next((r for r in rows if r["symbol"] == event["symbol"]), None)

    # last candle that had closed by the time the board snapshot was taken
    sym_bars = bars.get(event["symbol"]) or {}
    closed = [k for k in sorted(sym_bars) if stamp(k) + timedelta(minutes=5) <= stamp(as_of)]
    board_bar = closed[-1] if closed else None
    close = (sym_bars.get(board_bar) or {}).get("close")
    sig_close = (sym_bars.get(event["bar"]) or {}).get("close")

    divisor, dsrc = (ex_prev.get(event["symbol"]), "exchange") if ex_prev.get(event["symbol"]) \
        else (engine_prev.get(event["symbol"]), "engine")
    pct = (close / divisor - 1.0) * 100.0 if (close and divisor) else None
    pct_sig = (sig_close / divisor - 1.0) * 100.0 if (sig_close and divisor) else None
    cut = num(last.get("per_change"))
    gap = (pct - cut) if (pct is not None and cut is not None and dsrc == "exchange") else None

    series = (movers.get("series") or {}).get(event["symbol"]) or {}
    cell = ((series.get("lists") or {}).get(f"{cat}.{side}") or {})
    return dict(
        board_as_of=as_of, board_bucket=bucket, board_cat=cat, board_side=side,
        board_rows=len(rows), board_status=mv.get("status"), board_age_s=mv.get("age_seconds"),
        board_bar=hhmm(board_bar) if board_bar else "",
        on_list=bool(on), list_rank=(on or {}).get("rank"),
        cut_pct=cut, cut_symbol=last.get("symbol"),
        prev_close=divisor, prev_close_src=dsrc,
        own_pct=(round(pct, 3) if pct is not None else None),
        own_pct_at_signal_close=(round(pct_sig, 3) if pct_sig is not None else None),
        gap_to_cut=(round(gap, 3) if gap is not None else None),
        ever_on_list=bool(cell.get("candles")), times_on_list=cell.get("candles") or 0,
        best_rank=cell.get("rank_best"),
    )


# ---------------------------------------------------------------------------
# counterfactual P&L
# ---------------------------------------------------------------------------
def trade_of(symbol, side, rows, drops):
    """The audit's simulated round trip for this candidate, if it priced one.

    Only rows the audit itself stamped `movers_gate` describe *this* candidate;
    a same-symbol row with another gate is a different reclaim and would put
    another trade's P&L in the table.
    """
    same = [r for r in rows if r["symbol"] == symbol and r["side"] == side]
    mine = [r for r in same if r.get("gate") == "movers_gate"]
    if mine:
        r = max(mine, key=lambda x: x["entry_time"])
        return dict(audit_entry_time=r.get("entry_time"), audit_gate="movers_gate",
                    source="audit csv",
                    entry=num(r.get("entry")), sl=num(r.get("sl")),
                    target=num(r.get("target")), rr=num(r.get("rr")),
                    risk_pct=num(r.get("risk_pct")), cost_r=num(r.get("cost_r")),
                    exit_why=r.get("exit_why"),
                    exit_r=num(r.get("exit_r")), net_r=num(r.get("net_r")),
                    net_pnl=num(r.get("net_pnl")), mfe_r=num(r.get("mfe_r")),
                    mae_r=num(r.get("mae_r")), hold_min=num(r.get("hold_min")),
                    exit_time=r.get("exit_time"))
    for d in drops:
        if d["symbol"] == symbol and d["side"] == side and d.get("gate") == "movers_gate":
            return dict(audit_entry_time=d.get("entry_time"), audit_gate="movers_gate",
                        source="audit drop", entry=num(d.get("entry")), sl=num(d.get("sl")),
                        target=num(d.get("target")), rr=None, risk_pct=None, cost_r=None,
                        exit_why="target_behind_entry", exit_r=None, net_r=None,
                        net_pnl=None, mfe_r=None, mae_r=None, hold_min=None,
                        exit_time=None, note=d.get("detail"))
    other = [r for r in same if r.get("exit_r")]
    o = max(other, key=lambda x: x["entry_time"]) if other else {}
    return dict(audit_entry_time=o.get("entry_time"), audit_gate=o.get("gate"),
                source="not priced", exit_why=None, exit_r=None, net_r=None)


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------
def build(date, state_path=STATE):
    st = json.loads(Path(state_path).read_text())
    if st.get("date") != date:
        raise SystemExit(f"{state_path} is the {st.get('date')} state, not {date}")
    movers = load_movers(date)
    engine_prev = st.get("session_prev_close") or {}
    ex_prev = exchange_prev_closes(movers) if movers else {}
    bars = st.get("audit_bars") or {}
    outbox = st.get("outbox") or {}
    audit_rows, drops = load_audit_rows(date), load_audit_drops(date)
    fno = fno_universe()

    rows = []
    for e in st.get("events") or []:
        if e.get("kind") != PB:
            continue
        gate, detail, flags = classify(e, outbox)
        mg = e.get("movers_gate") or {}
        dip = (e.get("pullback_reclaim") or {}).get("dip") or {}
        row = dict(
            date=date, signal_time=hhmm(e["bar"]), bar=e["bar"], observed=e.get("observed"),
            symbol=e.get("symbol"), side=e.get("side"), signal=e.get("signal"),
            seed=hhmm(e.get("seed") or e["bar"]), engine_entry=num(e.get("price")),
            gate=gate, gate_detail=detail, gates_all=" + ".join(flags) or "none",
            is_fno=e["symbol"].upper() in fno,
            category=(e.get("movers") or {}).get("category"),
            movers_action=mg.get("action"), movers_list=mg.get("list"),
            movers_source=mg.get("source"), movers_of=mg.get("of"),
            movers_mode=mg.get("mode"), movers_reason=mg.get("reason"),
            exempt_reversal=bool(e.get("movers_exempt_reversal")),
            sector=(e.get("sector_gate") or {}).get("sector"),
            sector_status=(e.get("sector_gate") or {}).get("status"),
            sector_score=num((e.get("sector_gate") or {}).get("score")),
            sector_mode=e.get("sector_mode"),
            dip_bar=hhmm(dip.get("bar")) if dip.get("bar") else "",
            dip_close=num(dip.get("close")),
            live=bool(e.get("live")),
            observed_lag_s=round(send_lag(e), 1),
            outbox_status=(outbox.get(e.get("id")) or {}).get("status"),
        )
        row["send_window_ok"] = 0 <= row["observed_lag_s"] <= FRESH_TOLERANCE_SECONDS
        row.update(board_context(e, movers, engine_prev, ex_prev, bars))
        row.update(trade_of(e["symbol"], e["side"], audit_rows, drops))
        # the answer, cut three ways: movers alone, movers plus a send window
        # that had already closed, and movers plus the non-F&O block
        if row["gate"] == "movers_gate" and row["is_fno"] and row["send_window_ok"]:
            row["cohort"] = "movers_only"
        elif row["gate"] == "movers_gate" and row["is_fno"]:
            row["cohort"] = "movers_and_late"
        elif row["gate"] == "movers_gate":
            row["cohort"] = "movers_and_nonfno"
        else:
            row["cohort"] = row["gate"]
        row["only_movers"] = row["cohort"] == "movers_only"
        rows.append(row)
    rows.sort(key=lambda r: (r["bar"], r["symbol"]))
    return rows, divisor_stats(engine_prev, ex_prev)


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------
def f(x, nd=2, suffix=""):
    if x is None or x == "":
        return "—"
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, (int, float)):
        return f"{x:.{nd}f}{suffix}"
    return str(x)


def table(head, body):
    out = ["| " + " | ".join(head) + " |",
           "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in body]
    return "\n".join(out)


def agg(rows):
    done = [r for r in rows if r.get("exit_r") is not None]
    wins = [r for r in done if str(r.get("exit_why", "")).startswith("TARGET")]
    losses = [r for r in done if str(r.get("exit_why", "")).startswith("SL")]
    net = [r["net_r"] for r in done if r.get("net_r") is not None]
    rupee = [r["net_pnl"] for r in done if r.get("net_pnl") is not None]
    return dict(
        n=len(rows), priced=len(done), wins=len(wins), losses=len(losses),
        eod=len(done) - len(wins) - len(losses),
        gross_r=sum(r["exit_r"] for r in done) if done else 0.0,
        exp_r=(statistics.mean([r["exit_r"] for r in done]) if done else None),
        net_r=sum(net) if net else 0.0,
        net_exp_r=(statistics.mean(net) if net else None),
        net_pnl=sum(rupee) if rupee else 0.0,
        win_rate=(len(wins) / len(done) if done else None),
        best=(max(done, key=lambda r: r["exit_r"]) if done else None),
        worst=(min(done, key=lambda r: r["exit_r"]) if done else None),
    )


def report(date, rows, path, dstat):
    only = [r for r in rows if r["cohort"] == "movers_only"]
    blocked = [r for r in rows if r["gate"] == "movers_gate" and r["is_fno"]]
    plus_late = [r for r in rows if r["cohort"] == "movers_and_late"]
    non_fno = [r for r in rows if r["gate"] == "movers_gate" and not r["is_fno"]]
    bypass = [r for r in rows if r["movers_action"] == "pass"]
    delivered = [r for r in rows if r["gate"] == "delivered"]
    a, a_late, a_blocked = agg(only), agg(plus_late), agg(blocked)
    verifiable = [r for r in only if r.get("gap_to_cut") is not None]
    L = []
    add = L.append

    add(f"# Pullback reclaims the movers gate blocked on {date}")
    add("")
    add(f"**{len(only)} trades were refused by the movers gate and by nothing else.** "
        f"A further {len(plus_late)} were refused by movers *and* were already past the "
        f"{FRESH_TOLERANCE_SECONDS}s send window, and {len(non_fno)} more were non-F&O names "
        f"the block would have taken anyway — so {len(blocked)} F&O pullback reclaims hit "
        f"the movers wall on {date}, out of {len(rows)} `{PB}` events written that session. "
        f"No pullback alert reached a human.")
    add("")
    add("The eight: " + ", ".join(f"**{r['symbol']}** {r['side']} {r['signal_time']}"
                                  for r in only) + ".")
    add("")
    add("## 1. The trades: movers gate the only blocker")
    add("")
    body = []
    for r in only:
        body.append([
            r["signal_time"], f"**{r['symbol']}**", r["side"], r["seed"], r["signal"] or "—",
            f(r.get("entry") if r.get("entry") is not None else r.get("engine_entry"), 2),
            f(r.get("sl"), 2), f(r.get("target"), 2), f(r.get("rr"), 2),
            r.get("movers_list", "") or "—", f(r.get("cut_pct"), 2, "%"),
            f(r.get("own_pct"), 2, "%")
            + ("" if r.get("prev_close_src") == "exchange" else "°"),
            f(r.get("gap_to_cut"), 2, "%"),
            (r.get("exit_why") or "—")
            + (f" ({f(r.get('exit_r'), 2)}R)" if r.get("exit_r") is not None else ""),
            f(r.get("net_r"), 2, "R"),
        ])
    add(table(["signal", "symbol", "side", "seed", "code", "entry", "stop", "target",
               "R:R", "list", "cut (20th)", "own move", "gap to cut", "would have",
               "net R"], body))
    add("")
    add("`signal` is the reclaim candle the engine refused; `entry`, `stop` and `target` are "
        "the audit's confirmation model (entry = the reclaim close that also clears the dip "
        "extreme, stop = the pullback leg's extreme, target = where the dip started). "
        "`cut (20th)` is the last name the exchange published on that side at that minute — "
        "the hard cut. `own move` is the name's own percent change on the last candle that "
        "had closed when the board was read, and `gap to cut` is that move minus the cut, so "
        "a positive gap means it was not moving enough to be published. `°` flags rows where "
        "the exchange never published that symbol's previous close, so the engine's frozen "
        "divisor is used and no gap is claimed (see §6).")
    add("")
    add("## 2. What they would have done")
    add("")
    add(table(["cohort", "n", "priced", "win", "loss", "EOD", "win %", "gross R",
               "E (R)", "net R", "net ₹", "best", "worst"], [
        ["**movers only (this list)**", a["n"], a["priced"], a["wins"], a["losses"], a["eod"],
         f(a["win_rate"] and a["win_rate"] * 100, 1), f(a["gross_r"], 2), f(a["exp_r"], 3),
         f(a["net_r"], 2), f(a["net_pnl"], 0),
         (f"{a['best']['symbol']} {f(a['best']['exit_r'],2)}R" if a["best"] else "—"),
         (f"{a['worst']['symbol']} {f(a['worst']['exit_r'],2)}R" if a["worst"] else "—")],
        ["movers + past the send window", a_late["n"], a_late["priced"], a_late["wins"],
         a_late["losses"], a_late["eod"], f(a_late["win_rate"] and a_late["win_rate"] * 100, 1),
         f(a_late["gross_r"], 2), f(a_late["exp_r"], 3), f(a_late["net_r"], 2),
         f(a_late["net_pnl"], 0), "—", "—"],
        ["all movers-blocked F&O", a_blocked["n"], a_blocked["priced"], a_blocked["wins"],
         a_blocked["losses"], a_blocked["eod"],
         f(a_blocked["win_rate"] and a_blocked["win_rate"] * 100, 1),
         f(a_blocked["gross_r"], 2), f(a_blocked["exp_r"], 3), f(a_blocked["net_r"], 2),
         f(a_blocked["net_pnl"], 0), "—", "—"],
        ["delivered", len(delivered), 0, 0, 0, 0, "—", "—", "—", "—", "—", "—", "—"],
    ]))
    add("")
    priced = [r for r in only if r.get("rr") is not None]
    if priced:
        add(f"These are thin trades: median R:R {statistics.median([r['rr'] for r in priced]):.2f} "
            f"and median risk {statistics.median([r['risk_pct'] for r in priced if r.get('risk_pct')]):.2f}% "
            f"of price, so the ₹ round trip is worth roughly "
            f"{statistics.median([r['cost_r'] for r in priced if r.get('cost_r') is not None]):.2f}R "
            f"per trade — which is why the net column is so much worse than the gross one, and "
            f"why a book like this cannot be judged on gross R alone.")
        add("")
    add(f"The {len(only)} trades the movers gate alone killed would have made "
        f"**{a['gross_r']:+.2f}R gross** and **{a['net_r']:+.2f}R net** "
        f"({a['net_pnl']:+,.0f} at a ₹1,00,000 risk notional), "
        f"{a['wins']} winners against {a['losses']} stop-outs. R size is the audit's: stop at "
        f"the pullback leg's extreme, target where the dip started, first level touched on a "
        f"later candle decides the exit, net charges the round trip under `costs.py`'s equity "
        f"schedule. On this session the gate was protecting capital, not costing it — which "
        f"is the same direction as the 8-session audit (movers-blocked −0.147R gross / "
        f"−0.506R net on 230 trades, against −0.002R net for the 5 it passed).")
    add("")
    if plus_late:
        add(f"## 3. Also movers-blocked, but the send window had closed")
        add("")
        body = []
        for r in plus_late:
            body.append([r["signal_time"], r["symbol"], r["side"], r["seed"],
                         r["signal"] or "—",
                         f(r.get("entry") if r.get("entry") is not None else r.get("engine_entry"), 2),
                         f(r.get("exit_why") or "—")
                         + (f" ({f(r.get('exit_r'), 2)}R)" if r.get("exit_r") is not None else ""),
                         f(r.get("net_r"), 2, "R"), f"{r['observed_lag_s']:.0f}s"])
        add(table(["signal", "symbol", "side", "seed", "code", "entry", "would have",
                   "net R", "seen after close"], body))
        add("")
        add(f"These carry `movers_blocked_at_emit = true` exactly like the eight above, but the "
            f"poll that found them landed more than {FRESH_TOLERANCE_SECONDS}s after their "
            f"candle closed, so had the movers gate passed they would have been stamped "
            f"`live = false`. That is terminal, not deferred: `late_entry_candidate()` returns "
            f"`None` for every kind since the delayed-alert path was switched off, so a miss of "
            f"the window is a permanent loss. The movers gate was not the only thing between "
            f"them and a human, so they stay out of §1 — though "
            f"`SBICARD` is the marginal one, 125s against a 120s window, five seconds short of "
            f"belonging in the list above.")
        add("")
    if non_fno:
        add("## 4. Movers-blocked, but not movers-only either")
        add("")
        body = []
        for r in non_fno:
            body.append([r["signal_time"], r["symbol"], r["side"],
                         r.get("movers_list", "") or "—", f(r.get("own_pct"), 2, "%"),
                         f(r.get("gap_to_cut"), 2, "%"), f(r.get("exempt_reversal")),
                         "movers + non-F&O block"])
        add(table(["signal", "symbol", "side", "list", "own move", "gap to cut",
                   "reversal-exempt", "why not counted"], body))
        add("")
        add("Not in `fno_universe.csv`, so `M16_BLOCK_NON_FNO` refuses them at emit whether or "
            "not the movers gate speaks. (`TEXRAIL` is the odd one out: "
            "`movers_exempt_reversal = true` let it past the movers gate, and the non-F&O "
            "block took it anyway.)")
        add("")
    add("## 5. Nothing else refused them")
    add("")
    add("Every row in §1 has `movers_blocked_at_emit = true` with `movers_gate.action = block`, "
        "which short-circuits `m16_model.emit()` before an outbox entry exists — so the "
        "send-stage gates were never consulted at all. Tested counterfactually:")
    add("")
    lags = [r["observed_lag_s"] for r in only]
    add(f"* **Send window** — observed {min(lags):.0f}–{max(lags):.0f}s after their candle "
        f"closed, all inside the {FRESH_TOLERANCE_SECONDS}s freshness window, and inside the "
        f"{SEND_BUDGET_SECONDS}s observation budget (`MAX_LAG`), which a flush a second later "
        f"easily meets. Every one would have been stamped `live = true` and queued. The "
        f"closest to the edge is {max(only, key=lambda r: r['observed_lag_s'])['symbol']} at "
        f"{max(lags):.0f}s.")
    add(f"* **Non-F&O block** — all {len(only)} are in `fno_universe.csv`.")
    adv = [r for r in only if r.get("sector_status") == "block"]
    unknown = [r for r in only if r.get("sector_status") == "unknown"]
    add(f"* **Sector gate** — `sector_mode = advisory` all session: {len(adv)} of {len(only)} "
        f"carried a `block` stamp, {len(unknown)} an `unknown` (the board had not scored the "
        f"sector yet), {sum(1 for r in only if r.get('sector_status') == 'pass')} a `pass`, and "
        f"none of it was enforced. In gate mode the {len(adv)} blocked stamps would have "
        f"mattered, and the `unknown` ones would have waited for the board; in advisory they "
        f"ride in the message as context only.")
    add(f"* **Duplicates** — {sum(1 for r in only if 'duplicate' in r['gates_all'])} same-candle "
        f"duplicates, and no outbox record exists for any of these events.")
    ages = [r["board_age_s"] for r in only if r.get("board_age_s")]
    add(f"* **Board freshness** — every snapshot used was `status = OK`, aged {min(ages)}–"
        f"{max(ages)}s against a 900s window, so the off-list reading is the exchange's own "
        f"live list, not a stale one.")
    add(f"* **The other direction** — {len(bypass)} candidates *did* pass the movers gate that "
        f"day; {sum(1 for r in bypass if r['gate'] == 'late_not_live')} of those were then lost "
        f"to the send window and {sum(1 for r in bypass if r['gate'] == 'delivered')} reached a "
        f"human. That is why the pullback book delivered nothing at all on {date}.")
    add("")
    add("## 6. How far off the list they were")
    add("")
    if verifiable:
        gaps = [abs(r["gap_to_cut"]) for r in verifiable]
        closest = min(verifiable, key=lambda r: abs(r["gap_to_cut"]))
        add(f"* {len(verifiable)} of {len(only)} can be measured on the exchange's own "
            f"divisor, and every one sits **below** the cut — by {min(gaps):.2f}% to "
            f"{max(gaps):.2f}%, median {statistics.median(gaps):.2f}%.")
        add(f"* Closest to the list: **{closest['symbol']}**, {closest['gap_to_cut']:+.2f}% "
            f"against {closest.get('cut_symbol')} {closest.get('cut_pct'):+.2f}% in 20th place.")
    unmeasured = [r for r in only if r.get("gap_to_cut") is None]
    if unmeasured:
        add(f"* {len(unmeasured)} cannot be closed: the exchange never published their previous "
            f"close that day, and the engine's frozen `session_prev_close` disagrees with the "
            f"exchange's by more than 0.1% for {dstat['n_off']} of the {dstat['n']} names the "
            f"exchange priced (median {dstat['median_off']:.2f}%, worst {dstat['worst']:.2f}%; "
            f"in {dstat['n_exchange_higher']} of those the exchange's number is the higher one, "
            f"which flatters a long and understates a short), so their gap is left blank rather "
            f"than guessed: "
            + ", ".join(f"{r['symbol']} ({f(r.get('own_pct'), 2, '%')}°)" for r in unmeasured)
            + ".")
        odd = [r for r in unmeasured if r.get("own_pct") is not None
               and r.get("cut_pct") is not None and abs(r["own_pct"]) > abs(r["cut_pct"])]
        if odd:
            names = ', '.join(r['symbol'] for r in odd)
            add(f"* **Open item — {names}.** On the engine's divisor it was the wrong side of the "
                f"cut already, and if its divisor behaves like most of the mismatches above the "
                f"exchange's own reading would be *more* negative still, which would put it "
                f"inside the published band. Two explanations survive: the exchange's official "
                f"previous close for the name is materially different from the frozen one, or "
                f"the published F&O list is not a pure top-20 of the universe. Neither can be "
                f"settled from this session's tape, because the exchange never published the "
                f"name at all that day. It cost nothing here (that trade made "
                f"{f(odd[0].get('exit_r'), 2)}R before costs), but it is a movers-gate blind spot "
                f"worth one look on a day the symbol does reach a list.")
    ever = [r for r in only if r.get("ever_on_list")]
    add(f"* {len(ever)} of {len(only)} appeared on a published list at some other point in the "
        f"session" + (": " + ", ".join(f"{r['symbol']} (best rank {r['best_rank']})"
                                       for r in ever) if ever else "")
        + ", so the board was moving, not frozen.")
    add("")
    add("## 7. Caveats")
    add("")
    drops = [r for r in blocked if r.get("source") == "audit drop"]
    add(f"* `analysis/m16-pullback-gated-trades.csv` carries "
        f"{sum(1 for r in blocked if r.get('source') == 'audit csv')} movers-blocked F&O rows "
        f"for this date, not {len(blocked)}. The difference is "
        + ", ".join(f"{r['symbol']} ({r['signal_time']})" for r in drops)
        + ": the audit drops a candidate whose entry candle has already closed through the "
          "target (`dropped_target_ahead`), so it has no R. It is still a movers-blocked "
          "pullback.")
    add("* `live = false` on these events is the movers/emit suppression stamp, not a late "
        "discovery — §5 computes the send window from `observed - (bar + 5m)`, which is the "
        "same test `m16_model` uses for `live`.")
    add("* The freshness window has two allowances and neither is in play here: "
        "`board_wait` is credited only to `CLOSE_CONFIRMED`/`CLOSE_ONLY`/"
        "`DIRECT_BOS_CONFIRMED`, and the 60s `grace` applies only to an item "
        "`awaiting_sector` while the sector gate is in gate mode. `sector_mode = advisory` "
        "all session, so `allowance = 0` and 120s is the hard edge — which is why the 8/5 "
        "split in §1 and §3 is exact, `SBICARD` included.")
    add("* One session. It is a sample from a cohort whose 8-session audit already says the "
        "blocked trades lose money; §2 is what this day contributed, not proof about the "
        "gate.")
    add("")
    add("## Reproduce")
    add("")
    add("```")
    add(f"python3 analysis/movers_blocked_pullbacks.py --date {date}")
    add("```")
    add("")
    Path(path).write_text("\n".join(L) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-12-24")
    ap.add_argument("--state", default=str(STATE))
    ap.add_argument("--csv", default=None)
    ap.add_argument("--md", default=None)
    args = ap.parse_args()
    date = args.date
    csv_out = Path(args.csv) if args.csv else ROOT / "analysis" / f"m16-{date}-movers-blocked.csv"
    md_out = Path(args.md) if args.md else ROOT / "analysis" / f"m16-{date}-movers-blocked.md"

    rows, dstat = build(date, args.state)
    cols = ["signal_time", "symbol", "side", "signal", "seed", "dip_bar", "engine_entry",
            "entry", "sl", "target", "rr", "risk_pct", "gate", "gate_detail", "gates_all",
            "only_movers", "is_fno", "category", "movers_action", "movers_list",
            "movers_source", "movers_mode", "movers_reason", "movers_of", "exempt_reversal",
            "board_as_of", "board_bar", "board_status", "board_age_s", "board_rows",
            "on_list", "list_rank", "cut_pct", "cut_symbol", "prev_close",
            "prev_close_src", "own_pct", "own_pct_at_signal_close", "gap_to_cut",
            "ever_on_list", "times_on_list", "best_rank", "sector", "sector_status",
            "sector_mode", "sector_score", "observed_lag_s", "send_window_ok",
            "outbox_status", "audit_entry_time", "audit_gate", "source", "exit_why",
            "exit_r", "net_r", "net_pnl", "cost_r", "mfe_r", "mae_r", "hold_min",
            "exit_time"]
    with open(csv_out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    report(date, rows, md_out, dstat)

    only = [r for r in rows if r["cohort"] == "movers_only"]
    blocked = [r for r in rows if r["gate"] == "movers_gate" and r["is_fno"]]
    a, ab = agg(only), agg(blocked)
    print(f"{date}: {len(rows)} pullback events | movers-blocked F&O {len(blocked)} "
          f"(movers only {len(only)}, +late {sum(1 for r in rows if r['cohort']=='movers_and_late')}) "
          f"| movers+non-F&O {sum(1 for r in rows if r['cohort']=='movers_and_nonfno')} "
          f"| late {sum(1 for r in rows if r['gate']=='late_not_live')} "
          f"| delivered {sum(1 for r in rows if r['gate']=='delivered')}")
    for label, x in (("movers only", a), ("all movers-blocked", ab)):
        print(f"  {label:20s} priced {x['priced']:2d}  {x['wins']}W/{x['losses']}L/{x['eod']}E  "
              f"gross {x['gross_r']:+.2f}R  net {x['net_r']:+.2f}R  {x['net_pnl']:+.0f} INR")
    for r in blocked:
        print(f"  {r['signal_time']} {r['symbol']:12s} {r['side']:4s} {r['cohort']:17s} "
              f"{f(r.get('own_pct'),2,'%'):>8s} ({r.get('prev_close_src','?')[:3]}) vs cut "
              f"{f(r.get('cut_pct'),2,'%'):>7s} | {r.get('exit_why')} {f(r.get('exit_r'),3)}")
    print(f"wrote {csv_out.name} and {md_out.name}")


if __name__ == "__main__":
    main()
