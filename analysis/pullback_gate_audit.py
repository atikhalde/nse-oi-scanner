#!/usr/bin/env python3
"""Audit every PULLBACK_EMA_RECLAIM trade candidate, gate by gate, and backtest it.

Why this exists
---------------
The live pullback rule (`m16_model.pullback_reclaim`) has two ways to lose a
trade that never reach a chart:

  * **market gates** in `m16_model.emit` / `m16_runner.flush` — the movers
    gate, the non-F&O block, the sector gate (gate mode only), duplicate
    suppression, freshness/late discovery;
  * **detection filters** inside the rule itself — the single-dip rule, the
    5-minute adjacency rule, the 11:35 close cutoff and (from 2026-12-18) the
    dip-extreme + session-VWAP conditions ruled on 2026-12-16.

An event a market gate refused is still written to `st["events"]` with
`live=False` and a `movers_gate` verdict, so those blocks are recoverable from
the state snapshot. A candidate the detection filters dropped leaves **no event
at all**, so it can only be found by replaying the rule over the same bars the
runner saw. This module does both, on one definition of the rule.

Data
----
`analysis/data/m16_states.jsonl.gz` — one line per session, produced by
`analysis/pullback_extract_states.py` from the post-close `state16.json`
committed by the M16 cycle. Each line carries `audit_bars` (5-minute OHLC +
volume + ema9/ema10/ema15 per symbol), the day's `setups`, `events` and
`outbox` statuses. The replay reproduces the 412 recorded pullback events of
2026-12-15..2026-12-24 exactly (`selfcheck` must be empty).

Trade model (the user's rules, not the engine's)
------------------------------------------------
    entry   the reclaim candle's close (the engine's own entry price)
    stop    BUY  swing LOW  * (1 - 0.0002)   -- lowest LOW from the seed bar to
            SELL swing HIGH * (1 + 0.0002)     the dip bar (the whole pullback leg,
                                               not just the dip candle)
    target  BUY  highest HIGH from the seed to the dip candle ("where the dip
                 started")
            SELL lowest LOW over the same window
    exit    stop / target touched on a later bar, else the session close
    same bar ambiguity  both levels inside one candle resolves stop-first
                        (pessimistic); `*_tf` fields are the target-first twin

Outputs
-------
`analysis/m16-pullback-gated-trades.csv`   one row per candidate
`analysis/m16-pullback-gate-summary.json`  aggregates, cohorts and the sweep
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "analysis" / "data" / "m16_states.jsonl.gz"
CSV_OUT = ROOT / "analysis" / "m16-pullback-gated-trades.csv"
JSON_OUT = ROOT / "analysis" / "m16-pullback-gate-summary.json"
VOID_CSV = ROOT / "analysis" / "m16-pullback-voided-dips.csv"

CUTOFF = "11:35:00"          # m16_model.pullback_reclaim (12:30 before 2026-12-16)
SL_BUFFER = 0.0002           # user's stop buffer: 0.02%
RISK_NOTIONAL = 100_000.0    # position size used for the cost model only

# The 11:35 cutoff was 12:30 until 2026-12-16: the 2026-12-15 session still
# fired reclaims at 11:40-12:20, so a replay must use that day's own cutoff.
CUTOFF_BY_DAY = {"2026-12-15": "12:30:00"}
ENTRY_CUTOFF = "15:00:00"   # the confirmation may come later than the signal cutoff
# The 2026-12-16 dip-extreme + VWAP conditions entered m16_model in 7480c948
# (committed after the 2026-12-17 session), so 2026-12-18 is their first session.
VWAP_FILTER_FROM = "2026-12-18"
# First session in which the pullback rule was running and auditable end to end.
FIRST_SESSION = "2026-12-15"

TIER_A_SIGNALS = {"BUY-EX17", "SELL-EX1", "NORMAL SELL"}

# ---------------------------------------------------------------------------
# cost model (mirrors costs.py, equity intraday, July-2026 schedule)
# ---------------------------------------------------------------------------
EQ = dict(brk_pct=0.0003, brk_cap=20.0, stt_sell=0.00025, txn=0.0000307,
          stamp_buy=0.00003, sebi=0.000001, gst=0.18)
SLIP_ENTRY, SLIP_NORMAL, SLIP_STOP = 0.0002, 0.0002, 0.0005


def net_pnl(side, entry, exit_px, why, qty):
    """Rupee P&L net of slippage + statutory costs for one round trip."""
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
    stamp = EQ["stamp_buy"] * buy_val
    sebi = EQ["sebi"] * (buy_val + sell_val)
    gst = EQ["gst"] * (brk + txn + sebi)
    return gross - (brk + stt + txn + stamp + sebi + gst)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def stamp(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def hhmm(s):
    return str(s)[11:16]


def num(x):
    try:
        if x is None:
            return None
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def load_days(path=DATA):
    with gzip.open(path, "rt") as fh:
        days = [json.loads(line) for line in fh]
    days.sort(key=lambda d: d["date"])
    return [d for d in days if d["date"] >= FIRST_SESSION]


def ordered_bars(day, symbol):
    return sorted(((stamp(dt), dt, b) for dt, b in (day["bars"].get(symbol) or {}).items()),
                  key=lambda x: x[0])


def session_vwap(day, symbol, upto):
    """m16_model.session_vwap, verbatim semantics: typical price x volume."""
    num_v = den = 0.0
    for t, dt, b in ordered_bars(day, symbol):
        if t.date() != upto.date() or t > upto:
            continue
        h, l, c, v = num(b[1]), num(b[2]), num(b[3]), num(b[4])
        if None in (h, l, c) or not v or v <= 0:
            continue
        num_v += ((h + l + c) / 3.0) * v
        den += v
    return num_v / den if den > 0 else None


def tier_of(signal):
    return "A" if str(signal or "").strip() in TIER_A_SIGNALS else "B"


def hour_bucket(hhmm_s):
    if not hhmm_s:
        return "?"
    h = int(hhmm_s[:2])
    m = int(hhmm_s[3:5])
    t = h * 60 + m
    if t < 570:      # before 09:30
        return "<09:30"
    if t < 600:
        return "09:30-10:00"
    if t < 630:
        return "10:00-10:30"
    if t < 660:
        return "10:30-11:00"
    if t < 695:
        return "11:00-11:35"
    return ">=11:35"


# ---------------------------------------------------------------------------
# the rule, replayed
# ---------------------------------------------------------------------------
def replay_day(day):
    """Every pullback candidate of one session, with the reason it stopped.

    `outcome` is one of:

        reclaim_ok            the rule fired (an event must exist for this)
        filtered_dip_extreme  close back beyond EMA9 but neither close nor wick
                              cleared the dip candle's extreme (12-18 onward)
        filtered_vwap         cleared the dip extreme but closed on the wrong
                              side of the session VWAP (12-18 onward)
        filtered_no_inputs    no dip high/low or no computable VWAP
        gap_not_adjacent      the next bar was more than 5 minutes after the dip
        void_second_dip       a second close beyond the EMA voided the day
        cutoff                the dip was never reclaimed before the cutoff
    """
    uses_vwap = day["date"] >= VWAP_FILTER_FROM
    out, stats = [], Counter()
    seats_by_symbol = defaultdict(list)
    for sid, s in (day["setups"] or {}).items():
        seats_by_symbol[s["symbol"]].append((sid, s))

    for symbol, seats in seats_by_symbol.items():
        bars = ordered_bars(day, symbol)
        if not bars:
            continue
        cutoff_dt = datetime.fromisoformat(
            day["date"] + "T" + CUTOFF_BY_DAY.get(day["date"], CUTOFF)).replace(
            tzinfo=bars[0][0].tzinfo)
        seats.sort(key=lambda kv: (kv[1].get("signal_bar") or "", kv[0]))
        dip = {sid: None for sid, _ in seats}
        seat_done = {sid: False for sid, _ in seats}
        symbol_done = False
        stats["symbols_with_seed"] += 1
        had_dip = False
        for t, dt, b in bars:
            h, l, c, v = num(b[1]), num(b[2]), num(b[3]), num(b[4])
            e9, e15 = num(b[5]), num(b[7])
            if None in (c, e9, e15):
                continue
            end = t + timedelta(minutes=5)
            if end >= cutoff_dt:
                break
            for sid, s in seats:
                if seat_done[sid] or symbol_done:
                    continue
                seed_t = stamp(s["signal_bar"])
                if t <= seed_t:
                    continue
                sign = 1 if s["side"] == "BUY" else -1
                broke = []
                if (c < e9) if sign > 0 else (c > e9):
                    broke.append("EMA9")
                if (c < e15) if sign > 0 else (c > e15):
                    broke.append("EMA15")
                if broke:
                    had_dip = True
                    prev = dip[sid]
                    if prev and t > stamp(prev["bar"]):
                        dip[sid] = None
                        seat_done[sid] = True
                        symbol_done = True
                        out.append(dict(
                            date=day["date"], symbol=symbol, side=s["side"], seat=sid,
                            outcome="void_second_dip", seed_bar=s["signal_bar"],
                            signal=s.get("signal"), seed_price=num(s.get("signal_price")),
                            dip_bar=prev["bar"], dip_close=prev["close"],
                            reclaim_bar=None, reclaim_close=None,
                            detail=(f"second close beyond the EMA at {hhmm(t.isoformat())} "
                                    f"after the dip at {hhmm(prev['bar'])} voided the day")))
                        continue
                    dip[sid] = dict(bar=t.isoformat(), close=c, ema9=e9, ema15=e15,
                                    below="+".join(broke), high=h, low=l)
                    continue
                d = dip[sid]
                if not d:
                    continue
                if t == stamp(d["bar"]):
                    continue
                gap = (t - stamp(d["bar"])).total_seconds() / 60.0
                if gap > 5:
                    out.append(dict(
                        date=day["date"], symbol=symbol, side=s["side"], seat=sid,
                        outcome="gap_not_adjacent", seed_bar=s["signal_bar"],
                        signal=s.get("signal"), seed_price=num(s.get("signal_price")),
                        dip_bar=d["bar"], dip_close=d["close"], dip_high=d.get("high"),
                        dip_low=d.get("low"), dip_broke=d.get("below"),
                        dip_ema9=d.get("ema9"), dip_ema15=d.get("ema15"),
                        reclaim_bar=t.isoformat(), reclaim_close=c, reclaim_high=h,
                        reclaim_low=l, reclaim_ema9=e9, reclaim_ema15=e15,
                        detail=f"{gap:.0f}-minute gap after the dip; not the next candle"))
                    dip[sid] = None
                    continue
                base = dict(date=day["date"], symbol=symbol, side=s["side"], seat=sid,
                            seed_bar=s["signal_bar"], signal=s.get("signal"),
                            seed_price=num(s.get("signal_price")),
                            dip_bar=d["bar"], dip_close=d["close"], dip_high=d.get("high"),
                            dip_low=d.get("low"), dip_broke=d.get("below"),
                            dip_ema9=d.get("ema9"), dip_ema15=d.get("ema15"),
                            reclaim_bar=t.isoformat(), reclaim_close=c, reclaim_high=h,
                            reclaim_low=l, reclaim_ema9=e9, reclaim_ema15=e15)
                if uses_vwap:
                    dip_ext = d.get("high") if sign > 0 else d.get("low")
                    wick = h if sign > 0 else l
                    vwap = session_vwap(day, symbol, t)
                    base["vwap"] = vwap
                    if dip_ext is None or vwap is None:
                        base["outcome"] = "filtered_no_inputs"
                        base["detail"] = "no dip high/low or no computable session VWAP"
                        out.append(base)
                        dip[sid] = None
                        continue
                    clears = (c > dip_ext) if sign > 0 else (c < dip_ext)
                    if wick is not None:
                        clears = clears or ((wick > dip_ext) if sign > 0 else (wick < dip_ext))
                    if not clears:
                        base["outcome"] = "filtered_dip_extreme"
                        base["detail"] = (f"close {c:.2f} / wick {wick:.2f} did not clear the "
                                          f"dip {'high' if sign > 0 else 'low'} {dip_ext:.2f}")
                        out.append(base)
                        dip[sid] = None
                        continue
                    if not ((c > vwap) if sign > 0 else (c < vwap)):
                        base["outcome"] = "filtered_vwap"
                        base["detail"] = (f"close {c:.2f} was on the wrong side of the session "
                                          f"VWAP {vwap:.2f}")
                        out.append(base)
                        dip[sid] = None
                        continue
                base["outcome"] = "reclaim_ok"
                base["detail"] = (f"close {c:.2f} back beyond EMA9 {e9:.2f} after the dip "
                                  f"{hhmm(d['bar'])}")
                out.append(base)
                dip[sid] = None
                seat_done[sid] = True
                symbol_done = True
        if had_dip:
            stats["symbols_with_dip"] += 1
        if symbol_done:
            stats["symbols_done"] += 1
        for sid, s in seats:
            d = dip[sid]
            if d and not seat_done[sid] and not symbol_done:
                stats["dips_never_reclaimed"] += 1
                out.append(dict(
                    date=day["date"], symbol=symbol, side=s["side"], seat=sid,
                    outcome="cutoff", seed_bar=s["signal_bar"],
                    signal=s.get("signal"), seed_price=num(s.get("signal_price")),
                    dip_bar=d["bar"], dip_close=d["close"], dip_high=d.get("high"),
                    dip_low=d.get("low"), dip_broke=d.get("below"),
                    reclaim_bar=None, reclaim_close=None,
                    detail=f"dip at {hhmm(d['bar'])} never reclaimed before the cutoff"))
    return out, stats


# ---------------------------------------------------------------------------
# gate classification (recorded events are authoritative)
# ---------------------------------------------------------------------------
PB = "PULLBACK_EMA_RECLAIM"
ROOT = Path(__file__).resolve().parents[1]


def fno_symbols() -> set:
    """The F&O universe the runner trades (fno_universe.csv)."""
    with open(ROOT / "fno_universe.csv", newline="") as fh:
        return {row["symbol"].strip().upper() for row in csv.DictReader(fh)
                if (row.get("symbol") or "").strip()}


FNO = fno_symbols()


def gate_of(event, outbox):
    """The first gate in the real pipeline that stopped this event, plus its words.

    Pipeline order is the code's, not a guess:

      emit():   movers verdict -> non-F&O block -> duplicate twin -> outbox
      flush():  freshness (a candle older than the send window) -> sector gate
                (gate mode only) -> non-F&O recheck -> movers recheck -> send

    `live=True` only means "the signal was timely enough to be queueable"; it is
    NOT a delivery. The outbox status is what says whether a human ever saw it.
    """
    item = outbox.get(event.get("id")) or {}
    status = item.get("status")
    mg = event.get("movers_gate") or {}
    cat = (event.get("movers") or {}).get("category")
    sent = status == "sent" or "sent" in (item.get("deliveries") or {}).values()
    if event.get("movers_blocked_at_emit"):
        return "movers_gate", (mg.get("reason") or "not on its movers list")
    if cat == "NON-F&O":
        return "non_fno", "NON-F&O stock block (M16_BLOCK_NON_FNO)"
    if status == "duplicate_suppressed" or event.get("duplicate_of"):
        return "duplicate", f"same-candle duplicate of {event.get('duplicate_of')}"
    if status == "sector_rejected":
        return "sector_gate", ((event.get("sector_gate") or {}).get("reason")
                               or "sector board rejected at send")
    if status == "non_fno_blocked":
        return "non_fno", "non-F&O block at send"
    if status == "movers_rejected":
        return "movers_gate", ("movers gate blocked at send: "
                               + str((event.get("movers_gate_at_send") or {}).get("reason")
                                     or (mg.get("reason") or "no definitive list pass")))
    if not event.get("live"):
        return "late_not_live", ("discovered late / historical replay — recorded as an "
                                 "audit row, never an entry")
    if status == "expired_unsent":
        return "freshness", ("candle closed past the send window before the poll that "
                             "found it — queued, never sent")
    if status in {"pending", "failed", "partial"}:
        return "delivery_failed", f"outbox status {status}"
    if status is None:
        return "no_outbox", "no outbox record was written for this event"
    if sent:
        return "delivered", "passed every gate and was sent"
    return "unclassified", f"outbox status {status}"


def gate_flags(event, outbox):
    """Every gate that had an opinion, for the 'all gates' column."""
    mg = event.get("movers_gate") or {}
    item = outbox.get(event.get("id")) or {}
    bits = []
    cat = (event.get("movers") or {}).get("category")
    if event.get("movers_blocked_at_emit") or (mg.get("action") in {"block", "block_unchecked"}):
        bits.append("movers")
    if cat == "NON-F&O":
        bits.append("non-F&O")
    if (event.get("sector_gate") or {}).get("status") == "block":
        bits.append("sector" + (" (advisory, not enforced)" if event.get("sector_mode") != "gate" else ""))
    if (not event.get("live") and not event.get("movers_blocked_at_emit")
            and cat != "NON-F&O"):
        bits.append("late/not-live")
    if item.get("status") == "expired_unsent":
        bits.append("send-window")
    if item.get("status") == "duplicate_suppressed":
        bits.append("duplicate")
    return " + ".join(bits) if bits else "none"


# ---------------------------------------------------------------------------
# the entry: the reclaim close that also clears the dip extreme
# ---------------------------------------------------------------------------
def confirmed_entry(row, day):
    """The user's entry, exactly as read off his chart.

    The pullback leg starts at the engine's dip (the first candle closing beyond
    EMA9/EMA15 against the trade side). While the leg keeps making new extremes
    it is still extending, and the dip candle is whichever candle made the
    leg's extreme last (RADICO 12-24: 11:20 first close above EMA9, highs keep
    pressing to 4,245.00 on the 11:35 candle, so that candle is the dip).

    The entry is the first candle *after* the dip candle that closes back
    through EMA9 -- no requirement to clear the dip extreme. RADICO 12-24:
    the 11:40 close 4,228.60.

    Returns (entry_dt, entry_close, dip_dt, dip_high, dip_low) or None.
    """
    bars = ordered_bars(day, row["symbol"])
    if not bars or not row.get("dip_bar"):
        return None
    sign = 1 if row["side"] == "BUY" else -1
    dip0 = next(((t, dt, b) for t, dt, b in bars if dt == row["dip_bar"]), None)
    if dip0 is None:
        return None
    dip_t, _, dip_b = dip0
    ext = num(dip_b[1]) if sign < 0 else num(dip_b[2])
    if ext is None:
        return None
    cutoff_dt = datetime.fromisoformat(day["date"] + "T" + ENTRY_CUTOFF).replace(
        tzinfo=bars[0][0].tzinfo)
    for t, dt, b in bars:
        if t <= dip_t:
            continue
        if t + timedelta(minutes=5) >= cutoff_dt:
            break
        h, l, c, e9 = num(b[1]), num(b[2]), num(b[3]), num(b[5])
        if None in (h, l, c, e9):
            continue
        beyond = (h > ext) if sign < 0 else (l < ext)
        if beyond:                       # the leg is still pressing: new dip candle
            ext = h if sign < 0 else l
            dip_t, dip_b = t, b
            continue
        back = (c < e9) if sign < 0 else (c > e9)
        if back:
            return t, c, dip_t, num(dip_b[1]), num(dip_b[2])
    return None


# ---------------------------------------------------------------------------
# simulation
# ---------------------------------------------------------------------------
def build_windows(row, bars):
    """Precompute the target levels and the forward path of one candidate."""
    side = row["side"]
    sign = 1 if side == "BUY" else -1
    entry = row["entry"]
    dip_t = stamp(row["dip_bar"])
    seed_t = stamp(row["seed_bar"])
    swing = [(t, b) for t, dt, b in bars if seed_t <= t <= dip_t]
    if not swing:
        swing = [(t, b) for t, dt, b in bars if t <= dip_t][-5:]
    local = [(t, b) for t, dt, b in bars if dip_t - timedelta(minutes=25) <= t <= dip_t]
    if sign > 0:
        tgt = max(num(b[1]) for t, b in swing if num(b[1]) is not None)
        tgt_local = max(num(b[1]) for t, b in local if num(b[1]) is not None)
        stop_ext = min(num(b[2]) for t, b in swing if num(b[2]) is not None)
    else:
        tgt = min(num(b[2]) for t, b in swing if num(b[2]) is not None)
        tgt_local = min(num(b[2]) for t, b in local if num(b[2]) is not None)
        stop_ext = max(num(b[1]) for t, b in swing if num(b[1]) is not None)
    after = [(t, dt, b) for t, dt, b in bars if t > stamp(row["reclaim_bar"])]
    dip_bar = next((b for t, dt, b in bars if dt == row["dip_bar"]), None)
    return dict(target=tgt, target_local=tgt_local, after=after, dip_bar=dip_bar,
                entry=entry, sign=sign, stop_ext=stop_ext)


def sl_level(mode, row, w):
    """Stop level for a stop-sizing variant."""
    sign = w["sign"]
    entry = row["entry"]
    dip_lo, dip_hi = num(row.get("dip_low")), num(row.get("dip_high"))
    if w["dip_bar"]:
        dip_lo = num(w["dip_bar"][2]) if dip_lo is None else dip_lo
        dip_hi = num(w["dip_bar"][1]) if dip_hi is None else dip_hi
    ext = w.get("stop_ext")
    if ext is None:                     # bar missing: fall back to the dip candle
        ext = dip_lo if sign > 0 else dip_hi
    base = ext * (1 - SL_BUFFER) if sign > 0 else ext * (1 + SL_BUFFER)
    if mode == "base":
        return base
    if mode.startswith("buf_"):
        pct = float(mode.split("_")[1]) / 100.0
        return ext * (1 - pct) if sign > 0 else ext * (1 + pct)
    if mode.startswith("floor_"):
        pct = float(mode.split("_")[1]) / 100.0
        floor = entry * (1 - pct) if sign > 0 else entry * (1 + pct)
        # wider of the two = further from entry
        return min(base, floor) if sign > 0 else max(base, floor)
    if mode == "range":
        rng = abs((dip_hi or ext) - (dip_lo or ext))
        return (ext - rng) if sign > 0 else (ext + rng)
    return base


def target_level(mode, row, w):
    sign = w["sign"]
    entry = row["entry"]
    if mode == "swing":
        return w["target"]
    if mode == "local":
        return w["target_local"]
    risk = (entry - row["_sl"]) * sign
    if mode.endswith("R"):
        k = float(mode[:-1])
        return entry + sign * k * risk
    return w["target"]


def simulate(row, w, sl_mode="base", tgt_mode="swing"):
    """Walk the bars after the entry; stop-first when a bar holds both levels."""
    sign = w["sign"]
    entry = row["entry"]
    row["_sl"] = sl_level(sl_mode, row, w)
    sl = row["_sl"]
    risk = (entry - sl) * sign
    if risk <= 0:
        return dict(exit_why="invalid_stop")
    tgt = target_level(tgt_mode, row, w)
    out = dict(sl=sl, target=tgt, risk=risk, risk_pct=risk / entry * 100.0,
               rr=((tgt - entry) * sign) / risk if tgt is not None else None)
    if tgt is None or (tgt - entry) * sign <= 0:
        return out | dict(exit_why="target_behind_entry", exit_r=0.0, exit_px=entry)
    exit_px = exit_why = exit_t = None
    tf_px = tf_why = None
    mfe = mae = 0.0
    reach1 = None
    for t, dt, b in w["after"]:
        h, l, c = num(b[1]), num(b[2]), num(b[3])
        if None in (h, l, c):
            continue
        mfe = max(mfe, (h - entry) * sign / risk)
        mae = min(mae, (l - entry) * sign / risk)
        if reach1 is None and mfe >= 1.0:
            reach1 = (t - stamp(row["reclaim_bar"])).total_seconds() / 60.0
        hit_sl = (l <= sl) if sign > 0 else (h >= sl)
        hit_tg = (h >= tgt) if sign > 0 else (l <= tgt)
        if exit_px is None:
            if hit_sl and hit_tg:
                exit_px, exit_why, exit_t = sl, "SL_SAME_BAR", t
            elif hit_sl:
                exit_px, exit_why, exit_t = sl, "SL", t
            elif hit_tg:
                exit_px, exit_why, exit_t = tgt, "TARGET", t
        if tf_px is None:
            if hit_tg and hit_sl:
                tf_px, tf_why = tgt, "TARGET_SAME_BAR"
            elif hit_tg:
                tf_px, tf_why = tgt, "TARGET"
            elif hit_sl:
                tf_px, tf_why = sl, "SL"
    last_t = w["after"][-1][0] if w["after"] else None
    last_px = num(w["after"][-1][2][3]) if w["after"] else entry
    if exit_px is None:
        exit_px, exit_why, exit_t = last_px, "EOD", last_t
    if tf_px is None:
        tf_px, tf_why = last_px, "EOD"
    out.update(exit_why=exit_why, exit_px=exit_px,
               exit_time=exit_t.isoformat() if exit_t else None,
               exit_r=((exit_px - entry) * sign) / risk,
               exit_why_tf=tf_why,
               exit_r_tf=((tf_px - entry) * sign) / risk,
               mfe_r=mfe, mae_r=mae,
               reached_1r=bool(reach1 is not None), time_to_1r=reach1,
               hold_min=((exit_t - stamp(row["reclaim_bar"])).total_seconds() / 60.0
                         if exit_t else None))
    qty = max(1, int(round(RISK_NOTIONAL / entry)))
    pnl = net_pnl(row["side"], entry, exit_px, exit_why, qty)
    out.update(qty=qty, net_pnl=pnl, net_r=pnl / (risk * qty),
               cost_r=(out["exit_r"] - pnl / (risk * qty)))
    return out


# ---------------------------------------------------------------------------
# metrics
# ---------------------------------------------------------------------------
def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - r) / d, (c + r) / d)


def mean(xs, default=0.0):
    xs = list(xs)
    return statistics.fmean(xs) if xs else default


def void_summary(voided, population):
    """What the day-void block did to the trades it refused."""
    scored = [r for r in voided if r.get("exit_r") is not None
              and r.get("exit_why") not in {"target_behind_entry", "invalid_stop"}]
    by_n = {}
    for r in scored:
        by_n.setdefault(str(r["dip_candles"]), []).append(r)
    buckets = {k: metrics(v) for k, v in sorted(by_n.items(), key=lambda kv: int(kv[0]))}
    passed = [r for r in scored if r.get("passes_1218")]
    return dict(
        n_refused=len(voided),
        n_with_reclaim=len(scored),
        n_never_reclaimed=sum(1 for r in voided if r.get("entry") is None),
        by_candles=buckets,
        overall=metrics(scored),
        passed_1218=metrics(passed) if passed else dict(n=0),
        excluded_target_behind=sum(1 for r in voided
                                   if r.get("exit_why") == "target_behind_entry"),
        contrast=contrast([r for r in scored], [r for r in population
                                                if r.get("exit_r") is not None],
                          "day-void refused", "allowed candidates"),
    )


def metrics(rows):
    done = [r for r in rows if r.get("exit_r") is not None
            and r.get("exit_why") not in {"target_behind_entry", "invalid_stop", "no_bars_after"}]
    if not done:
        return dict(n=0)
    rs = [r["exit_r"] for r in done]
    wins = [r for r in done if str(r["exit_why"]).startswith("TARGET")]
    losses = [r for r in done if str(r["exit_why"]).startswith("SL")]
    eod = [r for r in done if r["exit_why"] == "EOD"]
    gw = sum(r["exit_r"] for r in wins)
    gl = -sum(r["exit_r"] for r in losses)
    lo, hi = wilson(len(wins), len(done))
    return dict(
        n=len(done), wins=len(wins), losses=len(losses), eod=len(eod),
        win_rate=len(wins) / len(done), win_ci=[lo, hi],
        sl_rate=len(losses) / len(done), eod_rate=len(eod) / len(done),
        expectancy_r=mean(rs), median_r=statistics.median(rs), total_r=sum(rs),
        clipped_expectancy_r=mean(max(-1.0, min(5.0, x)) for x in rs),
        avg_win_r=mean(r["exit_r"] for r in wins),
        avg_loss_r=mean(r["exit_r"] for r in losses),
        profit_factor=(gw / gl) if gl > 0 else (math.inf if gw > 0 else 0.0),
        best_r=max(rs), worst_r=min(rs),
        avg_mfe_r=mean(r.get("mfe_r") or 0 for r in done),
        avg_mae_r=mean(r.get("mae_r") or 0 for r in done),
        pct_reached_1r=mean(1.0 if r.get("reached_1r") else 0.0 for r in done),
        avg_time_to_1r=mean(r["time_to_1r"] for r in done if r.get("time_to_1r") is not None),
        avg_hold_min=mean(r["hold_min"] for r in done if r.get("hold_min") is not None),
        net_expectancy_r=mean(r["net_r"] for r in done if r.get("net_r") is not None),
        net_total_r=sum(r["net_r"] for r in done if r.get("net_r") is not None),
        avg_risk_pct=mean(r["risk_pct"] for r in done if r.get("risk_pct")),
        avg_rr=mean(r["rr"] for r in done if r.get("rr") is not None),
        tf_expectancy_r=mean(r["exit_r_tf"] for r in done if r.get("exit_r_tf") is not None),
        tf_win_rate=mean(1.0 if str(r.get("exit_why_tf", "")).startswith("TARGET") else 0.0
                         for r in done),
    )


def group_metrics(rows, key, min_n=0):
    buckets = defaultdict(list)
    for r in rows:
        buckets[str(key(r))].append(r)
    out = {}
    for k, v in sorted(buckets.items(), key=lambda kv: kv[0]):
        if len(v) < min_n:
            continue
        m = metrics(v)
        m["n_rows"] = len(v)
        out[k] = m
    return out




# ---------------------------------------------------------------------------
# the single-dip rule: what the day-void blocks
# ---------------------------------------------------------------------------
def void_candidates(day):
    """Every pullback the "one dip per day" rule refuses, with the counterfactual.

    The rule sees a candle close beyond EMA9/EMA15, calls it the dip, and voids
    the whole day as soon as a *second* candle closes beyond the EMA. This walks
    the same bars in the engine's own seat order, counts how many consecutive
    candles stay beyond the EMA (the "dip candles"), and then takes the trade the
    rule refused: the first candle that closes back beyond EMA9 after the
    sequence, with the sequence's own extreme as the stop and the seed-to-last
    dip swing as the target. One sequence per symbol-day, as the engine does.
    """
    uses_vwap = day["date"] >= VWAP_FILTER_FROM
    out = []
    seats_by_symbol = defaultdict(list)
    for sid, s in (day["setups"] or {}).items():
        seats_by_symbol[s["symbol"]].append((sid, s))
    for symbol, seats in seats_by_symbol.items():
        bars = ordered_bars(day, symbol)
        if not bars:
            continue
        cutoff_dt = datetime.fromisoformat(
            day["date"] + "T" + CUTOFF_BY_DAY.get(day["date"], CUTOFF)).replace(
            tzinfo=bars[0][0].tzinfo)
        seats.sort(key=lambda kv: (kv[1].get("signal_bar") or "", kv[0]))
        found = None
        for sid, s in seats:
            seed_t = stamp(s["signal_bar"])
            sign = 1 if s["side"] == "BUY" else -1
            seq, reclaim, started = [], None, False
            for t, dt, b in bars:
                if t <= seed_t:
                    continue
                if t + timedelta(minutes=5) >= cutoff_dt:
                    break
                c, e9, e15 = num(b[3]), num(b[5]), num(b[7])
                if None in (c, e9, e15):
                    continue
                beyond = (c < e9 or c < e15) if sign > 0 else (c > e9 or c > e15)
                if beyond:
                    seq.append((t, b))
                    started = True
                    continue
                if started:
                    reclaim = (t, b)
                    break
            if seq:
                found = (s, sid, sign, seq, reclaim)
                break
        if not found:
            continue
        s, sid, sign, seq, reclaim = found
        if len(seq) < 2:
            continue                # one dip candle is the normal path, not a block
        first_t, last_t = seq[0][0], seq[-1][0]
        highs = [num(b[1]) for _, b in seq if num(b[1]) is not None]
        lows = [num(b[2]) for _, b in seq if num(b[2]) is not None]
        row = dict(date=day["date"], symbol=symbol, side=s["side"], seat=sid,
                   seed_bar=s["signal_bar"], signal=s.get("signal"),
                   seed_price=num(s.get("signal_price")),
                   dip_bar=last_t.isoformat(), dip_start_bar=first_t.isoformat(),
                   dip_candles=len(seq),
                   dip_high=max(highs) if highs else None,
                   dip_low=min(lows) if lows else None,
                   dip_close=num(seq[-1][1][3]),
                   dip_ema9=num(seq[-1][1][5]), dip_ema15=num(seq[-1][1][7]),
                   dip_broke="EMA9/EMA15",
                   reclaim_bar=None, reclaim_close=None)
        if reclaim is None:
            row.update(entry=None, outcome="void_never_reclaimed",
                       detail=(f"{len(seq)} candles beyond the EMA from "
                               f"{hhmm(first_t.isoformat())}; the day was voided and it never "
                               f"closed back beyond EMA9 before the cutoff"))
            out.append(row)
            continue
        t, b = reclaim
        entry = num(b[3])
        row.update(reclaim_bar=t.isoformat(), reclaim_close=entry, entry=entry,
                   reclaim_high=num(b[1]), reclaim_low=num(b[2]),
                   reclaim_ema9=num(b[5]), reclaim_ema15=num(b[7]),
                   dip_to_reclaim_min=(t - last_t).total_seconds() / 60.0)
        if uses_vwap:
            dip_ext = row["dip_high"] if sign > 0 else row["dip_low"]
            wick = num(b[1]) if sign > 0 else num(b[2])
            vwap = session_vwap(day, symbol, t)
            row["vwap"] = vwap
            clears = None
            if dip_ext is not None:
                clears = (entry > dip_ext) if sign > 0 else (entry < dip_ext)
                if wick is not None:
                    clears = clears or ((wick > dip_ext) if sign > 0 else (wick < dip_ext))
            side_ok = None if vwap is None else ((entry > vwap) if sign > 0
                                                 else (entry < vwap))
            row["passes_1218"] = bool(clears) and bool(side_ok)
            row["filter_note"] = (f"{'clears' if clears else 'does not clear'} the dip "
                                  f"extreme {dip_ext}; VWAP "
                                  f"{vwap if vwap is None else round(vwap, 2)}")
        else:
            row["passes_1218"] = None
            row["filter_note"] = "no add-on filter on this session"
        row["outcome"] = "void_second_dip"
        row["detail"] = (f"{len(seq)} consecutive closes beyond the EMA from "
                         f"{hhmm(first_t.isoformat())} voided the day; the counterfactual "
                         f"enters on the reclaim at {hhmm(t.isoformat())}")
        out.append(row)
    return out


# ---------------------------------------------------------------------------
# main build
# ---------------------------------------------------------------------------
EXCLUDED: list = []
VOIDED: list = []
DROPPED: list = []      # entry candle already closed through the swing target
NOENTRY: list = []      # no candle ever closed past EMA9 *and* the dip extreme


def build():
    days = load_days()
    rows, selfcheck, day_stats = [], [], []
    for day in days:
        bars_by_sym = {sym: ordered_bars(day, sym) for sym in day["bars"]}
        candidates, dstats = replay_day(day)
        dstats = Counter(dstats)
        ev_by_key = {}
        for e in day["events"]:
            if e.get("kind") == PB:
                ev_by_key[(e["symbol"], e["bar"])] = e
        day_rows = []
        for (sym, bar), e in ev_by_key.items():
            pr = e.get("pullback_reclaim") or {}
            dip = pr.get("dip") or {}
            orig = pr.get("original") or {}
            gate, why = gate_of(e, day["outbox"])
            entry = num(e.get("price"))
            reclaim_bar_obj = next((b for t, dt, b in bars_by_sym.get(sym, []) if dt == bar), None)
            barrier_close = num(reclaim_bar_obj[3]) if reclaim_bar_obj else None
            row = dict(
                date=day["date"], symbol=sym, side=e["side"], kind="recorded",
                origin="engine_event",
                seed_bar=e.get("seed") or pr.get("seed_bar"),
                signal=e.get("signal"), tier=tier_of(e.get("signal")),
                seed_price=num(orig.get("seed_price")),
                dip_bar=dip.get("bar"), dip_close=num(dip.get("close")),
                dip_high=num(dip.get("high")), dip_low=num(dip.get("low")),
                dip_broke=dip.get("below"), dip_ema9=num(dip.get("ema9")),
                dip_ema15=num(dip.get("ema15")),
                reclaim_bar=bar, entry=entry, entry_bar_close=barrier_close,
                reclaim_high=num(reclaim_bar_obj[1]) if reclaim_bar_obj else None,
                reclaim_low=num(reclaim_bar_obj[2]) if reclaim_bar_obj else None,
                reclaim_ema9=num(pr.get("ema9")), reclaim_ema15=num(pr.get("ema15")),
                reclaim_volume=num(reclaim_bar_obj[4]) if reclaim_bar_obj else None,
                vwap=num(pr.get("vwap")),
                observed=e.get("observed"), live=bool(e.get("live")),
                gate=gate, gate_detail=why, outcome="reclaim_ok",
                gates_all=gate_flags(e, day["outbox"]),
                movers_action=(e.get("movers_gate") or {}).get("action"),
                movers_verdict=(e.get("movers_gate") or {}).get("action"),
                movers_rank=(e.get("movers_gate") or {}).get("rank"),
                movers_of=(e.get("movers_gate") or {}).get("of"),
                movers_list=(e.get("movers_gate") or {}).get("list"),
                movers_source=(e.get("movers_gate") or {}).get("source"),
                group=(e.get("movers") or {}).get("category"),
                sector=(e.get("sector_gate") or {}).get("sector"),
                sector_status=(e.get("sector_gate") or {}).get("status"),
                sector_score=num((e.get("sector_gate") or {}).get("score")),
                sector_mode=e.get("sector_mode"),
                original_kind=orig.get("kind"), original_bar=orig.get("bar"),
                original_price=num(orig.get("price")), original_observed=orig.get("observed"),
                original_bos=num(orig.get("bos")), original_pullback=orig.get("pullback"),
            )
            match = any(c["symbol"] == sym and c["outcome"] == "reclaim_ok"
                        and c["reclaim_bar"] == bar for c in candidates)
            row["replay_match"] = bool(match)
            if not match:
                selfcheck.append(dict(date=day["date"], symbol=sym, bar=bar,
                                      note="recorded event not reproduced"))
            row["is_fno"] = sym.upper() in FNO
            row["group"] = "F&O" if row["is_fno"] else "NON-F&O"
            if not _apply_entry(row, day):
                _no_entry(row)
                continue
            _finalise(row, day, bars_by_sym)
            row.update(simulate(row, row["_win"]))
            if row["exit_why"] == "target_behind_entry":
                _drop(row)               # entry candle already past the target
                continue
            rows.append(row)
            day_rows.append(row)
        for v in void_candidates(day):
            v["is_fno"] = v["symbol"].upper() in FNO
            if not v["is_fno"]:
                continue
            if v.get("entry") is not None:
                v["kind"] = "voided"
                v["origin"] = "replay_only"
                v["gate"] = "second_dip_void"
                v["gates_all"] = f"single-dip rule: {v['dip_candles']} candles beyond the EMA"
                if not _apply_entry(v, day):
                    _no_entry(v)
                    continue
                _finalise(v, day, bars_by_sym)
                v.update(simulate(v, v["_win"]))
                if v.get("exit_why") == "target_behind_entry":
                    _drop(v)
                    continue
            VOIDED.append(v)
        for c in candidates:
            if c["outcome"] == "reclaim_ok":
                if (c["symbol"], c["reclaim_bar"]) not in ev_by_key:
                    selfcheck.append(dict(date=day["date"], symbol=c["symbol"],
                                          bar=c["reclaim_bar"],
                                          note="replay fired where no event exists"))
                continue
            if c.get("reclaim_close") is None:
                continue    # no reclaim candle: no entry candidate
            row = dict(c, kind="filtered", origin="replay_only", entry=c["reclaim_close"],
                       live=False, gate="detection_filter", gate_detail=c.get("detail"),
                       gates_all=f"detection filter: {c['outcome']}",
                       tier=tier_of(c.get("signal")))
            row["is_fno"] = row["symbol"].upper() in FNO
            row["group"] = "F&O" if row["is_fno"] else "NON-F&O"
            if not _apply_entry(row, day):
                _no_entry(row)
                continue
            _finalise(row, day, bars_by_sym)
            row.update(simulate(row, row["_win"]))
            if row["exit_why"] == "target_behind_entry":
                _drop(row)               # entry candle already past the target
                continue
            rows.append(row)
            day_rows.append(row)
        # scope decision: this run is the F&O book only, so the non-F&O names
        # (which the engine blocks anyway) leave the population entirely
        non_fno_day = [r for r in day_rows if not r["is_fno"]]
        day_rows = [r for r in day_rows if r["is_fno"]]
        EXCLUDED.append(dict(date=day["date"], n=len(non_fno_day),
                             recorded=sum(1 for r in non_fno_day if r["kind"] == "recorded"),
                             filtered=sum(1 for r in non_fno_day if r["kind"] == "filtered")))
        rows = [r for r in rows if r["is_fno"]]
        day_stats.append(dict(
            date=day["date"], **dstats,
            recorded=len(ev_by_key),
            recorded_fno=sum(1 for r in day_rows if r["kind"] == "recorded"),
            by_gate=dict(Counter(r["gate"] for r in day_rows if r["kind"] == "recorded")),
            filtered=dict(Counter(r["outcome"] for r in day_rows if r["kind"] == "filtered")),
            trade_candidates=len(day_rows),
            bars=sum(len(v) for v in day["bars"].values()),
            symbols=len(day["bars"]),
            setups=len(day["setups"] or {}),
        ))
    return days, rows, selfcheck, day_stats


def _apply_entry(row, day):
    """Move the entry onto the confirmed candle (close past EMA9 *and* dip extreme).

    Returns False when no such candle exists before the cutoff — the setup never
    gave an entry, so the candidate leaves the population.
    """
    row["engine_entry"] = num(row.get("entry"))
    row["engine_reclaim_bar"] = row.get("reclaim_bar")
    row["engine_dip_bar"] = row.get("dip_bar")
    hit = confirmed_entry(row, day)
    if hit is None:
        row["entry"] = None
        return False
    t, close, dip_dt, dip_hi, dip_lo = hit
    row["entry"] = close
    row["reclaim_bar"] = t.isoformat()
    row["entry_bar_close"] = close
    # the dip candle is the candle that made the leg's extreme last
    row["dip_bar"] = dip_dt.isoformat()
    row["dip_high"], row["dip_low"] = dip_hi, dip_lo
    row["dip_to_reclaim_min"] = (t - dip_dt).total_seconds() / 60.0
    return True


def _drop(row):
    """Record a candidate the entry candle already closed past — never traded."""
    DROPPED.append(dict(date=row["date"], symbol=row["symbol"], side=row["side"],
                        kind=row.get("kind"), gate=row.get("gate"),
                        signal=row.get("signal"), entry_time=hhmm(row["reclaim_bar"]),
                        entry=num(row.get("entry")), sl=num(row.get("sl")),
                        target=num(row.get("target")),
                        is_fno=row.get("is_fno"),
                        detail=("the entry candle closed already through the swing "
                                "target, so the move the trade was for had happened")))


def _no_entry(row):
    NOENTRY.append(dict(date=row["date"], symbol=row["symbol"], side=row["side"],
                        kind=row.get("kind"), gate=row.get("gate"),
                        signal=row.get("signal"), dip_time=hhmm(row.get("dip_bar")),
                        is_fno=row.get("is_fno"),
                        detail=("the dip was never confirmed: no candle before the cutoff "
                                "closed back through EMA9 and through the dip extreme")))


def _finalise(row, day, bars_by_sym):
    """Derived per-trade context shared by recorded and replay-only rows."""
    bars = bars_by_sym.get(row["symbol"]) or []
    row["tier"] = tier_of(row.get("signal"))
    entry = num(row.get("entry"))
    e9 = num(row.get("reclaim_ema9"))
    vwap = num(row.get("vwap"))
    dip_close = num(row.get("dip_close"))
    dip_high, dip_low = num(row.get("dip_high")), num(row.get("dip_low"))
    row["entry_vs_ema9_pct"] = ((entry - e9) / e9 * 100.0) if entry and e9 else None
    if vwap is None and row.get("reclaim_bar"):
        vwap = session_vwap(day, row["symbol"], stamp(row["reclaim_bar"]))
        row["vwap"] = vwap
    row["entry_vs_vwap_pct"] = ((entry - vwap) / vwap * 100.0) if entry and vwap else None
    de9, de15 = num(row.get("dip_ema9")), num(row.get("dip_ema15"))
    if dip_close:
        sign = 1.0 if row.get("side") == "BUY" else -1.0
        depths = []
        for ema in (de9, de15):
            if ema:
                depths.append(sign * (ema - dip_close) / ema * 100.0)
        if depths:
            row["dip_depth_pct"] = max(0.0, max(depths))
    if dip_high and dip_low:
        row["dip_range_pct"] = (dip_high - dip_low) / dip_low * 100.0
    if row.get("seed_bar") and row.get("dip_bar"):
        row["seed_to_dip_min"] = ((stamp(row["dip_bar"]) - stamp(row["seed_bar"])).total_seconds() / 60.0)
    if row.get("dip_bar") and row.get("reclaim_bar"):
        row["dip_to_reclaim_min"] = ((stamp(row["reclaim_bar"]) - stamp(row["dip_bar"])).total_seconds() / 60.0)
    row["entry_time"] = hhmm(row.get("reclaim_bar")) if row.get("reclaim_bar") else None
    row["seed_time"] = hhmm(row.get("seed_bar")) if row.get("seed_bar") else None
    row["dip_time"] = hhmm(row.get("dip_bar")) if row.get("dip_bar") else None
    row["hour_bucket"] = hour_bucket(row["entry_time"])
    if row.get("original_price") and entry:
        sign = 1 if row["side"] == "BUY" else -1
        row["delta_to_original_pct"] = sign * (entry - row["original_price"]) / row["original_price"] * 100.0
    if row.get("reclaim_volume"):
        vols = [num(b[4]) for t, dt, b in bars if t.date() == stamp(row["reclaim_bar"]).date()
                and num(b[4])]
        if vols:
            row["reclaim_volume_ratio"] = row["reclaim_volume"] / statistics.fmean(vols)
    row["_win"] = build_windows(row, bars)


# ---------------------------------------------------------------------------
# sweep
# ---------------------------------------------------------------------------
SL_MODES = ["base", "buf_0.10", "buf_0.25", "buf_0.50", "floor_0.25", "floor_0.50",
            "floor_0.75", "range"]
TGT_MODES = ["swing", "local", "1R", "1.5R", "2R", "2.5R", "3R"]


def sweep(rows):
    out = []
    for sl_mode in SL_MODES:
        for tgt_mode in TGT_MODES:
            res = []
            for r in rows:
                sim = simulate(dict(r), r["_win"], sl_mode, tgt_mode)
                if sim.get("exit_r") is None:
                    continue
                res.append(sim)
            m = metrics([dict(x, exit_why=x.get("exit_why")) for x in res])
            if m.get("n"):
                out.append(dict(sl=sl_mode, tgt=tgt_mode, **{k: m[k] for k in
                            ("n", "win_rate", "expectancy_r", "net_expectancy_r", "profit_factor",
                             "avg_rr", "avg_risk_pct", "total_r", "net_total_r")}))
    return out


def combo_optimisation(rows):
    """Practical filter combinations on the user's own stop/target rules."""
    def m(sub):
        x = metrics(sub)
        return dict(n=x.get("n"), win_rate=x.get("win_rate"),
                    expectancy_r=x.get("expectancy_r"),
                    net_expectancy_r=x.get("net_expectancy_r"),
                    profit_factor=x.get("profit_factor"),
                    avg_rr=x.get("avg_rr"), avg_risk_pct=x.get("avg_risk_pct"),
                    total_r=x.get("total_r"), net_total_r=x.get("net_total_r"),
                    pct_reached_1r=x.get("pct_reached_1r"))
    tests = {
        "all candidates (baseline)": lambda r: True,
        "delivered only (what the engine sent)": lambda r: r["gate"] == "delivered",
        "movers gate off (take off-list too)": lambda r: r["gate"] != "detection_filter",
        "NON-F&O only (the block is off)": lambda r: r.get("group") == "NON-F&O",
        "F&O only": lambda r: r.get("group") == "F&O",
        "entries 10:30-11:35 only": lambda r: r["hour_bucket"] in ("10:30-11:00", "11:00-11:35"),
        "entries before 10:30 only": lambda r: r["hour_bucket"] in ("<09:30", "09:30-10:00", "10:00-10:30"),
        "seed -> dip lag > 60 min": lambda r: (r.get("seed_to_dip_min") or 0) > 60,
        "seed -> dip lag > 30 min": lambda r: (r.get("seed_to_dip_min") or 0) > 30,
        "dip depth >= 0.10%": lambda r: (r.get("dip_depth_pct") or 0) >= 0.10,
        "dip depth >= 0.25%": lambda r: (r.get("dip_depth_pct") or 0) >= 0.25,
        "entry >= 0.30% beyond VWAP": lambda r: abs(r.get("entry_vs_vwap_pct") or 0) >= 0.30,
        "risk per trade >= 0.30%": lambda r: (r.get("risk_pct") or 0) >= 0.30,
        "risk per trade >= 0.40%": lambda r: (r.get("risk_pct") or 0) >= 0.40,
        "RR to swing >= 2R": lambda r: (r.get("rr") or 0) >= 2,
        "SELL only": lambda r: r["side"] == "SELL",
        "BUY only": lambda r: r["side"] == "BUY",
        "10:30+ AND lag>60m": lambda r: (r["hour_bucket"] in ("10:30-11:00", "11:00-11:35")
                                          and (r.get("seed_to_dip_min") or 0) > 60),
        "10:30+ AND dip>=0.10%": lambda r: (r["hour_bucket"] in ("10:30-11:00", "11:00-11:35")
                                            and (r.get("dip_depth_pct") or 0) >= 0.10),
        "10:30+ AND VWAP>=0.30%": lambda r: (r["hour_bucket"] in ("10:30-11:00", "11:00-11:35")
                                             and abs(r.get("entry_vs_vwap_pct") or 0) >= 0.30),
        "lag>60m AND dip>=0.10%": lambda r: ((r.get("seed_to_dip_min") or 0) > 60
                                             and (r.get("dip_depth_pct") or 0) >= 0.10),
        "10:30+ AND lag>60m AND dip>=0.10%": lambda r: (
            r["hour_bucket"] in ("10:30-11:00", "11:00-11:35")
            and (r.get("seed_to_dip_min") or 0) > 60
            and (r.get("dip_depth_pct") or 0) >= 0.10),
        "10:30+ AND lag>60m AND risk>=0.25%": lambda r: (
            r["hour_bucket"] in ("10:30-11:00", "11:00-11:35")
            and (r.get("seed_to_dip_min") or 0) > 60
            and (r.get("risk_pct") or 0) >= 0.25),
    }
    out = {}
    for name, fn in tests.items():
        sub = [r for r in rows if fn(r)]
        stat = m(sub)
        rs = [r["exit_r"] for r in sub if r.get("exit_r") is not None
              and r.get("exit_why") not in {"target_behind_entry", "invalid_stop"}]
        stat["expectancy_ci"] = boot_ci(rs)
        stat["net_expectancy_ci"] = None
        out[name] = stat
    return out


def main():
    days, rows, selfcheck, day_stats = build()
    print(f"sessions {len(days)} ({days[0]['date']}..{days[-1]['date']}), "
          f"bars {sum(d['bars'] for d in day_stats)}")
    print(f"rows {len(rows)}  recorded {sum(1 for r in rows if r['kind']=='recorded')} "
          f"filtered {sum(1 for r in rows if r['kind']=='filtered')}  selfcheck {len(selfcheck)}")
    for x in selfcheck[:10]:
        print("  ", x)
    # keep the precomputed window for the sweep, then drop it before serialising
    for r in rows:
        r["_bars"] = None
    smry = dict(
        sessions=[d["date"] for d in days],
        single_dip=void_summary(VOIDED, rows),
        scope="F&O only — the non-F&O names the engine blocks are excluded",
        non_fno_excluded=dict(
            n=sum(x["n"] for x in EXCLUDED),
            recorded=sum(x["recorded"] for x in EXCLUDED),
            filtered=sum(x["filtered"] for x in EXCLUDED),
            by_day=EXCLUDED),
        no_confirmed_entry=dict(
            n=sum(1 for d in NOENTRY if d["is_fno"]),
            n_all=len(NOENTRY),
            by_kind=dict(Counter(d["kind"] for d in NOENTRY if d["is_fno"])),
            rows=sorted([d for d in NOENTRY if d["is_fno"]], key=lambda d: (d["date"], d["symbol"]))),
        dropped_target_ahead=dict(
            n=sum(1 for d in DROPPED if d["is_fno"]),
            n_all=len(DROPPED),
            rows=sorted([d for d in DROPPED if d["is_fno"]], key=lambda d: (d["date"], d["symbol"])),
            note=("the entry candle closed already through the swing target, so the move the "
                  "trade was for had already happened — dropped, not scored")),
        cost_sensitivity=cost_sensitivity(rows),
        friction=friction_math(rows),
        subgroups=subgroup_table(rows),
        periods=period_table(rows),
        gate_value=gate_value(rows),
        day_stats=day_stats,
        n_rows=len(rows),
        selfcheck=selfcheck,
        overall=metrics(rows),
        by_gate=group_metrics(rows, lambda r: r["gate"]),
        by_kind=group_metrics(rows, lambda r: r["kind"]),
        by_outcome=group_metrics(rows, lambda r: r["outcome"]),
        by_side=group_metrics(rows, lambda r: r["side"]),
        by_tier=group_metrics(rows, lambda r: r["tier"]),
        by_signal=group_metrics(rows, lambda r: r["signal"]),
        by_hour=group_metrics(rows, lambda r: r["hour_bucket"]),
        by_group=group_metrics(rows, lambda r: r.get("group") or "unknown"),
        by_movers=group_metrics(rows, lambda r: r.get("movers_verdict") or "not evaluated"),
        by_day=group_metrics(rows, lambda r: r["date"]),
        by_sector=group_metrics(rows, lambda r: r.get("sector") or "unknown"),
        sweep=sweep(rows),
        combos=combo_optimisation(rows),
        contrasts=[c for c in (
            contrast([r for r in rows if r.get("movers_verdict") == "pass"],
                     [r for r in rows if r.get("movers_verdict") == "block"],
                     "movers PASS", "movers BLOCK"),
            contrast([r for r in rows if r["gate"] == "detection_filter"
                      and r["date"] >= VWAP_FILTER_FROM],
                     [r for r in rows if r["gate"] != "detection_filter"
                      and r["date"] >= VWAP_FILTER_FROM],
                     "detection-filter dropped (12-18+)", "kept by the rule (12-18+)"),
            contrast([r for r in rows if r["gate"] == "non_fno"],
                     [r for r in rows if r["gate"] in ("freshness", "delivered")
                      and r.get("group") == "F&O"],
                     "NON-F&O blocked", "F&O that passed every gate"),
            contrast([r for r in rows if r["gate"] == "freshness"],
                     [r for r in rows if r["gate"] == "delivered"],
                     "send-window deaths", "actually delivered"),
            contrast([r for r in rows if (r.get("dip_depth_pct") or 0) >= 0.10],
                     [r for r in rows if (r.get("dip_depth_pct") or 0) < 0.10],
                     "dip depth >= 0.10%", "dip depth < 0.10%"),
            contrast([r for r in rows if r["hour_bucket"] in ("10:30-11:00", "11:00-11:35")],
                     [r for r in rows if r["hour_bucket"] in ("<09:30", "09:30-10:00", "10:00-10:30")],
                     "entries 10:30-11:35", "entries before 10:30"),
        ) if c],
        management=management_table(rows),
        loo=dict(
            late_and_deep=loo_days(rows, lambda r: r["hour_bucket"] in ("10:30-11:00", "11:00-11:35")
                                   and (r.get("seed_to_dip_min") or 0) > 60
                                   and (r.get("dip_depth_pct") or 0) >= 0.10),
            late_and_deep_short=loo_days(rows, lambda r: r["hour_bucket"] in ("10:30-11:00", "11:00-11:35")
                                         and (r.get("dip_depth_pct") or 0) >= 0.10),
            dip_depth_010=loo_days(rows, lambda r: (r.get("dip_depth_pct") or 0) >= 0.10),
            late_only=loo_days(rows, lambda r: r["hour_bucket"] in ("10:30-11:00", "11:00-11:35")),
        ),
    )
    for r in rows:
        r.pop("_win", None)
        r.pop("_bars", None)
    with open(CSV_OUT, "w", newline="") as fh:
        cols = sorted({k for r in rows for k in r})
        order = ["date", "entry_time", "symbol", "side", "tier", "signal", "seed_time",
                 "seed_price", "dip_time", "entry", "sl", "target", "gate", "gate_detail",
                 "exit_why", "exit_r", "net_r"]
        cols = [c for c in order if c in cols] + [c for c in cols if c not in order]
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r["date"], r.get("entry_time") or "",
                                             r["symbol"])):
            w.writerow({k: (round(v, 6) if isinstance(v, float) else v) for k, v in r.items()})
    for r in VOIDED:
        r.pop("_win", None)
    with open(VOID_CSV, "w", newline="") as fh:
        cols = ["date", "symbol", "side", "signal", "seed_time", "seed_price", "dip_start_time",
                "dip_time", "dip_candles", "dip_low", "dip_high", "entry_time", "entry", "sl",
                "target", "rr", "risk_pct", "passes_1218", "filter_note", "outcome", "exit_why",
                "exit_r", "net_r", "detail"]
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in sorted(VOIDED, key=lambda r: (r["date"], r.get("entry_time") or "", r["symbol"])):
            r = dict(r)
            r["dip_start_time"] = hhmm(r.get("dip_start_bar"))
            r["dip_time"] = hhmm(r.get("dip_bar"))
            w.writerow({k: (round(v, 6) if isinstance(v, float) else v) for k, v in r.items()})
    JSON_OUT.write_text(json.dumps(smry, indent=1, default=str))
    print(json.dumps({k: {kk: round(vv, 3) if isinstance(vv, float) else vv
                          for kk, vv in v.items() if kk != "win_ci"}
                      for k, v in smry["by_gate"].items()}, indent=1))
    print("wrote", CSV_OUT, JSON_OUT, VOID_CSV)


def simulate_mgmt(row, w, mgmt="base", sl_mode="base", tgt_mode="swing"):
    """Exit management variants on top of the user's entry/stop/target.

    base         exactly the brief: stop, target, else the session close
    be_1r        once +1R is touched the stop moves to break-even
    partial_1r   half booked at +1R, the rest runs to the target with a
                 break-even stop (the bar that touches +1R is not allowed to
                 book the partial and stop out in the same breath)
    trail_1r     once +1R is touched the stop trails at +0.5R
    """
    sign = w["sign"]
    entry = row["entry"]
    row["_sl"] = sl_level(sl_mode, row, w)
    sl = row["_sl"]
    risk = (entry - sl) * sign
    if risk <= 0:
        return dict(exit_why="invalid_stop")
    tgt = target_level(tgt_mode, row, w)
    if tgt is None or (tgt - entry) * sign <= 0:
        return dict(exit_why="target_behind_entry", exit_r=0.0, sl=sl, target=tgt,
                    risk=risk, risk_pct=risk / entry * 100.0, rr=None)
    stop = sl
    partial_done = be_done = False
    realized = 0.0
    remaining = 1.0
    exit_why = None
    exit_px = None
    exit_t = None
    mfe = mae = 0.0
    reach1 = None
    for t, dt, b in w["after"]:
        h, l, c = num(b[1]), num(b[2]), num(b[3])
        if None in (h, l, c):
            continue
        mfe = max(mfe, (h - entry) * sign / risk)
        mae = min(mae, (l - entry) * sign / risk)
        one_r = entry + sign * risk
        touched_1r = (h >= one_r) if sign > 0 else (l <= one_r)
        if reach1 is None and touched_1r:
            reach1 = (t - stamp(row["reclaim_bar"])).total_seconds() / 60.0
        # stops first: what a resting order would have done on this bar
        hit_stop = (l <= stop) if sign > 0 else (h >= stop)
        hit_tgt = (h >= tgt) if sign > 0 else (l <= tgt)
        if hit_stop:
            realized += remaining * (stop - entry) * sign / risk
            remaining = 0.0
            exit_why, exit_px, exit_t = ("SL" if stop == sl else
                                         ("BE" if abs(stop - entry) < 1e-9 else "TRAIL")), stop, t
            break
        if hit_tgt:
            realized += remaining * ((tgt - entry) * sign / risk)
            remaining = 0.0
            exit_why, exit_px, exit_t = "TARGET", tgt, t
            break
        # then the management update for the NEXT bar
        if touched_1r:
            if mgmt == "partial_1r" and not partial_done:
                realized += 0.5 * 1.0
                remaining = 0.5
                stop = entry
                partial_done = True
            elif mgmt == "be_1r" and not be_done:
                stop = entry
                be_done = True
            elif mgmt == "trail_1r" and not be_done:
                stop = entry + sign * 0.5 * risk
                be_done = True
    if remaining > 0:
        last = w["after"][-1] if w["after"] else None
        px = num(last[2][3]) if last else entry
        realized += remaining * ((px - entry) * sign / risk)
        exit_why, exit_px = "EOD", px
        exit_t = last[0] if last else None
    return dict(exit_why=exit_why, exit_px=exit_px, exit_r=realized, sl=sl, target=tgt,
                risk=risk, risk_pct=risk / entry * 100.0,
                rr=((tgt - entry) * sign) / risk, mfe_r=mfe, mae_r=mae,
                reached_1r=reach1 is not None, time_to_1r=reach1,
                hold_min=((exit_t - stamp(row["reclaim_bar"])).total_seconds() / 60.0
                          if exit_t else None))


def management_table(rows):
    """The user's stop/target, exited four different ways; plus a wider stop."""
    out = {}
    for sl_mode in ("base", "buf_0.25"):
        for mgmt in ("base", "be_1r", "partial_1r", "trail_1r"):
            res = []
            for r in rows:
                sim = simulate_mgmt(dict(r), r["_win"], mgmt, sl_mode, "swing")
                if sim.get("exit_r") is None:
                    continue
                sim["risk_pct"] = sim.get("risk_pct")
                res.append(sim)
            m = metrics([dict(x, exit_r=x.get("exit_r"), exit_why=x.get("exit_why"))
                         for x in res if x.get("exit_why") not in
                         {"target_behind_entry", "invalid_stop"}])
            if m.get("n"):
                out[f"{sl_mode} · {mgmt}"] = dict(n=m["n"], win_rate=m["win_rate"],
                                                  expectancy_r=m["expectancy_r"],
                                                  profit_factor=m["profit_factor"],
                                                  avg_rr=m["avg_rr"],
                                                  avg_risk_pct=m["avg_risk_pct"],
                                                  total_r=m["total_r"])
    return out


def loo_days(rows, predicate, min_n=3):
    """Leave-one-session-out expectancy for a filter, to expose one-day wonders."""
    sub = [r for r in rows if predicate(r)]
    out = {}
    for d in sorted({r["date"] for r in rows}):
        part = [r for r in sub if r["date"] != d]
        m = metrics(part)
        out[d] = dict(n=m.get("n"), expectancy_r=m.get("expectancy_r"))
    m = metrics(sub)
    return dict(total_n=m.get("n"), total_expectancy_r=m.get("expectancy_r"),
                by_dropped_day=out)


def boot_ci(vals, n=2000, seed=12345):
    """Percentile bootstrap CI of the mean, for honest small-sample claims."""
    import random
    vals = list(vals)
    if len(vals) < 5:
        return [None, None]
    rnd = random.Random(seed)
    means = []
    for _ in range(n):
        means.append(sum(rnd.choice(vals) for _ in range(len(vals))) / len(vals))
    means.sort()
    return [means[int(0.025 * n)], means[int(0.975 * n)]]


def contrast(rows_a, rows_b, label_a, label_b, n=2000, seed=99):
    """Bootstrap the difference in expectancy and win rate between two cohorts."""
    import random

    def stats(sub):
        vals = [r["exit_r"] for r in sub if r.get("exit_r") is not None
                and r.get("exit_why") not in {"target_behind_entry", "invalid_stop"}]
        wins = [1.0 if str(r.get("exit_why", "")).startswith("TARGET") else 0.0
                for r in sub if r.get("exit_why") not in {"target_behind_entry", "invalid_stop"}]
        return vals, wins

    va, wa = stats(rows_a)
    vb, wb = stats(rows_b)
    if len(va) < 3 or len(vb) < 3:
        return None
    rnd = random.Random(seed)
    de, dw = [], []
    for _ in range(n):
        ma = sum(rnd.choice(va) for _ in va) / len(va)
        mb = sum(rnd.choice(vb) for _ in vb) / len(vb)
        de.append(ma - mb)
        dw.append(sum(rnd.choice(wa) for _ in wa) / len(wa)
                  - sum(rnd.choice(wb) for _ in wb) / len(wb))
    de.sort(); dw.sort()
    q = lambda xs, p: xs[int(p * len(xs))]
    return dict(a=label_a, b=label_b, n_a=len(va), n_b=len(vb),
                expectancy_a=sum(va) / len(va), expectancy_b=sum(vb) / len(vb),
                diff_expectancy=sum(va) / len(va) - sum(vb) / len(vb),
                diff_expectancy_ci=[q(de, .025), q(de, .975)],
                win_a=sum(wa) / len(wa), win_b=sum(wb) / len(wb),
                diff_win=sum(wa) / len(wa) - sum(wb) / len(wb),
                diff_win_ci=[q(dw, .025), q(dw, .975)])


def cost_sensitivity(rows):
    """Net expectancy (in R) at flat round-trip cost levels, no other changes."""
    done = [r for r in rows if r.get("exit_r") is not None and r.get("risk_pct")]
    out = []
    for cost_pct in (0.0, 0.05, 0.10, 0.15, 0.20, 0.30):
        vals = []
        for r in done:
            vals.append(r["exit_r"] - (cost_pct / r["risk_pct"]))
        out.append(dict(cost_pct=cost_pct, n=len(vals),
                        expectancy_r=mean(vals),
                        total_r=sum(vals),
                        pct_positive=mean(1.0 if v > 0 else 0.0 for v in vals)))
    return out


def friction_math(rows):
    """How much gross edge a trade needs just to pay the round trip."""
    done = [r for r in rows if r.get("exit_r") is not None and r.get("risk_pct")]
    if not done:
        return {}
    risks = sorted(r["risk_pct"] for r in done)
    med = statistics.median(risks)
    cost_pct = 0.15          # entry 0.02 + exit 0.02..0.05 + statutory 0.08
    return dict(median_risk_pct=med,
                mean_risk_pct=mean(risks),
                p10_risk_pct=risks[int(len(risks) * .10)],
                p90_risk_pct=risks[int(len(risks) * .90)],
                assumed_round_trip_cost_pct=cost_pct,
                break_even_expectancy_r_at_median=(cost_pct / med) if med else None,
                trades_whose_risk_is_below_cost=sum(1 for x in risks if x <= cost_pct),
                n=len(risks))


def subgroup_table(rows, min_n=15):
    """Every factor worth cutting, with gross and net expectancy."""
    cuts = dict(
        gate=lambda r: r["gate"],
        side=lambda r: r["side"],
        tier=lambda r: r["tier"],
        signal=lambda r: r.get("signal") or "?",
        hour=lambda r: r["hour_bucket"],
        group=lambda r: r.get("group") or "filtered",
        day=lambda r: r["date"],
        dip_depth=lambda r: _bucket(r.get("dip_depth_pct") or 0,
                                    [0, 0.05, 0.10, 0.25, 0.50, 99],
                                    ["<0.05%", "0.05-0.10%", "0.10-0.25%", "0.25-0.50%", ">0.50%"]),
        risk=lambda r: _bucket(r.get("risk_pct") or 0,
                               [0, 0.15, 0.25, 0.40, 0.75, 99],
                               ["<0.15%", "0.15-0.25%", "0.25-0.40%", "0.40-0.75%", ">0.75%"]),
        rr=lambda r: _bucket(r.get("rr") or 0,
                             [-99, 1.0, 1.5, 2.0, 3.0, 99],
                             ["<1R", "1-1.5R", "1.5-2R", "2-3R", ">3R"]),
        lag=lambda r: _bucket(r.get("seed_to_dip_min") or 0,
                              [0, 15, 30, 60, 999],
                              ["<15m", "15-30m", "30-60m", ">60m"]),
        ema_ext=lambda r: _bucket(abs(r.get("entry_vs_ema9_pct") or 0),
                                  [0, 0.15, 0.35, 0.75, 99],
                                  ["<0.15%", "0.15-0.35%", "0.35-0.75%", ">0.75%"]),
        vwap_ext=lambda r: _bucket(abs(r.get("entry_vs_vwap_pct") or 0),
                                   [0, 0.1, 0.3, 0.6, 99],
                                   ["<0.10%", "0.10-0.30%", "0.30-0.60%", ">0.60%"]),
        period=lambda r: "12-15..12-17 (no add-on filters)" if r["date"] < VWAP_FILTER_FROM
        else "12-18..12-24 (dip-extreme+VWAP filters live)",
        movers=lambda r: ("on list" if r["gate"] == "delivered" else
                          "blocked (off list)" if r["gate"] == "movers_gate" else
                          "NON-F&O" if r["gate"] == "non_fno" else
                          "late" if r["gate"] == "late_not_live" else "not evaluated"),
    )
    out = {}
    for name, fn in cuts.items():
        buckets = defaultdict(list)
        for r in rows:
            buckets[str(fn(r))].append(r)
        table = {}
        for k, v in sorted(buckets.items()):
            m = metrics(v)
            if m.get("n", 0) >= min_n:
                table[k] = dict(n=m["n"], win_rate=m["win_rate"],
                                win_ci=m["win_ci"], expectancy_r=m["expectancy_r"],
                                net_expectancy_r=m["net_expectancy_r"],
                                profit_factor=m["profit_factor"],
                                avg_rr=m["avg_rr"], avg_risk_pct=m["avg_risk_pct"],
                                pct_reached_1r=m["pct_reached_1r"],
                                total_r=m["total_r"], net_total_r=m["net_total_r"],
                                avg_mfe_r=m["avg_mfe_r"], avg_mae_r=m["avg_mae_r"])
        out[name] = table
    return out


def period_table(rows):
    """Pre/post the 2026-12-16 add-on filters, cohort by cohort."""
    out = {}
    for period, sub in (("pre_1218", [r for r in rows if r["date"] < VWAP_FILTER_FROM]),
                        ("post_1218", [r for r in rows if r["date"] >= VWAP_FILTER_FROM])):
        table = {}
        for gate in ("delivered", "movers_gate", "non_fno", "late_not_live", "detection_filter"):
            m = metrics([r for r in sub if r["gate"] == gate])
            if m.get("n"):
                table[gate] = dict(n=m["n"], win_rate=m["win_rate"],
                                   expectancy_r=m["expectancy_r"],
                                   net_expectancy_r=m["net_expectancy_r"],
                                   profit_factor=m["profit_factor"],
                                   avg_rr=m["avg_rr"], avg_risk_pct=m["avg_risk_pct"])
        m = metrics(sub)
        if m.get("n"):
            table["ALL"] = dict(n=m["n"], win_rate=m["win_rate"], expectancy_r=m["expectancy_r"],
                                net_expectancy_r=m["net_expectancy_r"],
                                profit_factor=m["profit_factor"], avg_rr=m["avg_rr"],
                                avg_risk_pct=m["avg_risk_pct"])
        else:
            table["ALL"] = dict(n=0, win_rate=None, expectancy_r=None,
                                net_expectancy_r=None, profit_factor=None, avg_rr=None,
                                avg_risk_pct=None)
        out[period] = table
    return out


def gate_value(rows):
    """What each gate bought: the cohort it removed vs the cohort it passed."""
    out = {}
    for gate in ("delivered", "movers_gate", "non_fno", "late_not_live", "detection_filter"):
        sub = [r for r in rows if r["gate"] == gate]
        m = metrics(sub)
        if m.get("n"):
            rs = [r["exit_r"] for r in sub if r.get("exit_r") is not None
                  and r.get("exit_why") not in {"target_behind_entry", "invalid_stop"}]
            out[gate] = dict(n=m["n"], win_rate=m["win_rate"], win_ci=m["win_ci"],
                             expectancy_ci=boot_ci(rs),
                             expectancy_r=m["expectancy_r"],
                             net_expectancy_r=m["net_expectancy_r"],
                             total_r=m["total_r"], net_total_r=m["net_total_r"],
                             profit_factor=m["profit_factor"])
    fno = [r for r in rows if r.get("group") == "F&O"]
    out["fno_on_list"] = {k: v for k, v in
                          (("n", metrics([r for r in fno if r["gate"] == "delivered"]).get("n")),
                           ("expectancy_r", metrics([r for r in fno if r["gate"] == "delivered"]).get("expectancy_r")),
                           ("win_rate", metrics([r for r in fno if r["gate"] == "delivered"]).get("win_rate")))}
    blocked_fno = [r for r in fno if r["gate"] == "movers_gate"]
    mf = metrics(blocked_fno)
    out["fno_off_list"] = dict(n=mf.get("n"), expectancy_r=mf.get("expectancy_r"),
                               win_rate=mf.get("win_rate"),
                               net_expectancy_r=mf.get("net_expectancy_r"))
    return out


def _bucket(value, edges, labels):
    if value is None:
        return "n/a"
    for i in range(len(edges) - 1):
        if edges[i] <= value < edges[i + 1]:
            return labels[i]
    return labels[-1] if value >= edges[-1] else labels[0]

    if value is None:
        return "n/a"
    v = value
    for i in range(len(edges) - 1):
        if edges[i] <= v < edges[i + 1]:
            return f"{edges[i]}..{edges[i+1]}{'%' if name in ('deep', 'wide') else ''}"
    return f"{name}"


if __name__ == "__main__":
    main()
