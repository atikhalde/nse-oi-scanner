"""Optimized pullback-reclaim entry alert — an ADDITIONAL alert, not a replacement.

The live re-entry (`m16_model.pullback_reclaim`, kind ``PULLBACK_EMA_RECLAIM``)
is untouched and keeps firing. This module defines a second, stricter re-entry
that fires only when the conditions the 2026-12-24 REV-5 audit showed to carry
positive expectancy are ALL true on the same candle.

Where the conditions come from (all numbers from
``analysis/m16-pullback-gated-trades.csv``, 433 trades, 8 sessions 12-15..12-24):

  entry window 10:30-11:35   the only contrast that cleared zero
                             (+0.237R [+0.047,+0.419]); 230 trades at 60.9% win
                             inside vs ~41% outside.
  leg >= 30 min (seed->dip)  winners' median leg 45 min vs 30 min for losers
                             (AUC 0.585).
  R:R >= 1.00                the swing target is at least as far as the swing
                             stop: the pullback has not eaten the move.
  natural stop <= 0.75%      the stop floor then BINDS, so every alert carries
                             the same 0.75% risk and friction falls from 0.349R
                             to ~0.16R. Setups whose own stop is already wider
                             than 0.75% lost money (3 of 3 in the edge book).
  reclaim = next candle      the entry candle is the one immediately after the
                             leg extreme (all 29 qualifying alerts were 5 min
                             apart); a lagged reclaim means the move already
                             started without you.
  close beyond EMA9 + VWAP   the user's single-candle triple break. EMA15 is
                             implied (the pullback has already dragged EMA9
                             across EMA15), so it is checked but never binds.
                             On this subset the VWAP leg costs 0.012R and buys
                             +3.7pp win rate — kept on by default because it is
                             the entry the user actually asked for.
  movers gate EXEMPT         blocked-by-movers trades outperformed the ones the
                             gate passed (+0.059R vs -0.147R): the gate is
                             recorded on the alert, never used to suppress it.
  F&O ONLY                   the same scope as the live pullback entry: the
                             stock must be on fno_universe.csv and off the
                             non-F&O list, under the same M16_BLOCK_NON_FNO
                             switch. A non-F&O name is never evaluated
                             (`is_fno`, `fno_only`), so it cannot alert.

Execution, not just a filter: the stop is the WIDER of the swing stop and 0.75%
from entry, and the target is 1R. That is what turns the sign. Replayed over the
REV-5 book's 8 sessions (analysis/m16_opt_backtest.py), these 26 alerts are:

    book swing stop + swing target   win 50.0%  net -0.386R
    floor 0.75% + swing target       win 65.4%  net -0.096R
    swing stop + 1R target           win 53.8%  net -0.438R
    floor 0.75% + 1R target (built)  win 65.4%  net +0.227R   7/7 sessions positive

Neither half works alone: it needs the wide stop AND the near target.

Everything is env-configurable. The alert is **ON by default** (user ruling
2026-12-26, so it sends from the next session with no setup); ``M16_OPT_PULLBACK=0``
silences it. The live re-entry is untouched by either setting.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta

import pandas as pd

import m16_model as model

KIND = model.OPT_PULLBACK_KIND

# The user's stop buffer (0.02%), the same one the audit and the book use.
SL_BUFFER = 0.0002


# ---------------------------------------------------------------------------
# configuration
# ---------------------------------------------------------------------------
def _flag(name, default="0"):
    return str(os.getenv(name, default)).strip().lower() in {"1", "true", "yes", "on"}


def _num(name, default):
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return float(default)


def fno_only():
    """Only F&O names may alert.

    The same scope and the same switch as the live pullback entry: the runner's
    non-F&O block (M16_BLOCK_NON_FNO, on by default) bounds both alerts to the
    exchange's F&O universe. Switch it off and this alert widens with it.
    """
    return os.getenv("M16_BLOCK_NON_FNO", "1").strip().lower() not in {"0", "false", "no", "off"}


def is_fno(symbol):
    """True when this stock has an F&O contract, per the runner's own files.

    Fail-closed: a name fno_universe.csv does not list is never tradable by this
    alert, and a name the non-F&O file lists is refused even if both files claim
    it. Both live in the repo root and are the same files the runner splits the
    trade tables with, so there is one definition of "F&O" in the system.
    """
    import m16_movers
    sym = str(symbol or "").strip().upper()
    return bool(sym) and sym in m16_movers.fno_universe() and sym not in m16_movers.extra_universe()


def enabled():
    """ON by default (user ruling 2026-12-26): it alerts unless switched off.

    The switch stays, so the alert can be silenced without a code change:
    ``M16_OPT_PULLBACK=0`` (or false/no/off) turns it off. The live re-entry is
    unaffected either way — it has its own state and its own kind.
    """
    return _flag("M16_OPT_PULLBACK", "1")


def config():
    return dict(
        window_start=str(os.getenv("M16_OPT_WINDOW_START", "10:30:00")).strip(),
        window_end=str(os.getenv("M16_OPT_WINDOW_END", "11:35:00")).strip(),
        min_leg_min=_num("M16_OPT_MIN_LEG_MIN", 30),
        min_rr=_num("M16_OPT_MIN_RR", 1.0),
        stop_floor_pct=_num("M16_OPT_STOP_FLOOR_PCT", 0.75),
        max_stop_pct=_num("M16_OPT_MAX_STOP_PCT", 0.75),
        target_r=_num("M16_OPT_TARGET_R", 1.0),
        require_vwap=_flag("M16_OPT_REQUIRE_VWAP", "1"),
        adjacent_min=_num("M16_OPT_ADJACENT_MIN", 5),
        # BOTH sides (user ruling 2026-12-26). On the 8-session replay the SELL
        # half carries the edge (26 alerts, +0.227R net) and the BUY half is
        # thin (8 alerts, -0.229R at first pass): together 34 alerts at +0.088R
        # net, 7/8 sessions positive. Set M16_OPT_SIDES=SELL to keep only the
        # side with the sample behind it.
        sides={s.strip().upper() for s in
               str(os.getenv("M16_OPT_SIDES", "BUY,SELL")).split(",") if s.strip()},
        movers_exempt=_flag("M16_OPT_MOVERS_EXEMPT", "1"),
    )


def _hhmm(s):
    parts = [int(p) for p in str(s).split(":")]
    while len(parts) < 3:
        parts.append(0)
    return datetime(2000, 1, 1, parts[0], parts[1], parts[2]).time()


# ---------------------------------------------------------------------------
# the rule (pure part — shared by the live state machine and the backtest)
# ---------------------------------------------------------------------------
def _f(bar, key):
    try:
        v = bar.get(key) if isinstance(bar, dict) else None
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _dip_candle(bar):
    """The dip candle's own numbers: the alert quotes them, not just the extreme.

    A BUY dips with a low and a SELL with a high, so `ext` alone cannot say what
    the candle *closed* at or how far past the EMA it got — which is exactly the
    detail the live re-entry alert reports ("Dip closed 0.03% below EMA9 it
    broke"). Kept separate from `ext` so nothing downstream has to guess.
    """
    return dict(close=_f(bar, "close"), high=_f(bar, "high"), low=_f(bar, "low"),
                ema9=_f(bar, "ema9"), ema15=_f(bar, "ema15"))


def _broke(leg, side):
    """Which EMA the dip candle closed beyond — EMA9 first, then EMA15.

    Same order the live re-entry uses to call a candle "past" an EMA, so the two
    alerts describe the same candle the same way.
    """
    close, e9, e15 = leg.get("close"), leg.get("ema9"), leg.get("ema15")
    if close is None:
        return None
    sign = 1 if side == "BUY" else -1
    for name, ref in (("EMA9", e9), ("EMA15", e15)):
        if ref is None:
            continue
        if (close < ref) if sign > 0 else (close > ref):
            return name
    return None


def decide(history, seed_dt, side, vwap=None, cfg=None):
    """Walk the bars after the seed and decide whether this is an OPT re-entry.

    `history` is an ascending list of bar dicts (keys dt/open/high/low/close/
    ema9/ema15, optionally ema10) that includes the seed candle. `vwap` is the
    session VWAP at the candidate candle: a float, or a callable taking the
    candle time (the backtest passes the callable). Returns a dict
    describing the alert, or None when the candle does not qualify — with
    ``reason`` set on the last rejected candidate so the audit can say why.

    The dip candle is the candle that made the pullback leg's own extreme (not
    the first close past EMA9): while the leg keeps pressing to new extremes,
    every one of those candles is still "the dip". The entry is the NEXT candle
    after that extreme closing back through EMA9 — the user's chart definition.
    """
    cfg = cfg or config()
    sign = 1 if side == "BUY" else -1
    seed_dt = model.stamp(seed_dt)
    if side not in cfg["sides"]:
        return None
    leg = None
    last_reject = None
    for bar in history:
        t = model.stamp(bar["dt"]) if not isinstance(bar["dt"], datetime) else bar["dt"]
        if t <= seed_dt:
            continue
        c, e9 = _f(bar, "close"), _f(bar, "ema9")
        if c is None or e9 is None or not pd.notna(e9):
            continue
        if leg is None:
            e15 = _f(bar, "ema15")
            beyond = (c < e9) if sign > 0 else (c > e9)
            if not beyond and e15 is not None:
                beyond = (c < e15) if sign > 0 else (c > e15)
            if beyond:
                ext = _f(bar, "low") if sign > 0 else _f(bar, "high")
                if ext is None:
                    continue
                leg = dict(_dip_candle(bar), dt=t, ext=ext, close=c)
            continue
        h, l = _f(bar, "high"), _f(bar, "low")
        if h is None or l is None:
            continue
        pressed = (l < leg["ext"]) if sign > 0 else (h > leg["ext"])
        if pressed:                       # leg still extending: this is the dip now
            leg.update(_dip_candle(bar), dt=t, ext=(l if sign > 0 else h), close=c)
            continue
        if not ((c > e9) if sign > 0 else (c < e9)):
            continue                      # neither a new extreme nor a reclaim
        # --- a candidate: this candle closed back through EMA9 after the dip.
        out = _assess(history, seed_dt, side, sign, leg, bar, t, c, vwap, cfg)
        if isinstance(out, dict) and out.get("ok"):
            return out
        last_reject = out
    if last_reject:
        return last_reject
    return None


def _assess(history, seed_dt, side, sign, leg, bar, t, c, vwap, cfg):
    """Apply the filters to one candidate reclaim candle."""
    def reject(reason, **kw):
        return dict(ok=False, reason=reason, bar=t.isoformat(), **kw)

    if cfg["adjacent_min"] is not None:
        gap = (t - leg["dt"]).total_seconds() / 60.0
        if gap > cfg["adjacent_min"]:
            return reject("the reclaim was not the candle right after the dip",
                          gap_min=gap)
    if not (model.before(t + timedelta(minutes=5), cfg["window_end"])):
        return reject("candle closes past the window end", window_end=cfg["window_end"])
    if not (t.time() >= _hhmm(cfg["window_start"])):
        return reject("entry before the 10:30 window", window_start=cfg["window_start"])
    leg_min = (leg["dt"] - seed_dt).total_seconds() / 60.0
    if leg_min < cfg["min_leg_min"]:
        return reject("the pullback leg is too short", leg_min=leg_min)
    # Swing target / swing stop over the leg, exactly as the audit measures it.
    leg_bars = []
    for b in history:
        bt = model.stamp(b["dt"]) if not isinstance(b["dt"], datetime) else b["dt"]
        if seed_dt <= bt <= leg["dt"]:
            leg_bars.append(b)
    if not leg_bars:
        return reject("the pullback leg has no bars")
    highs = [v for v in (_f(b, "high") for b in leg_bars) if v is not None]
    lows = [v for v in (_f(b, "low") for b in leg_bars) if v is not None]
    if not highs or not lows:
        return reject("the pullback leg is missing extremes")
    if sign > 0:
        target_swing, stop_ext = max(highs), min(lows)
    else:
        target_swing, stop_ext = min(lows), max(highs)
    natural_sl = stop_ext * (1 - SL_BUFFER) if sign > 0 else stop_ext * (1 + SL_BUFFER)
    risk = (c - natural_sl) * sign
    if risk <= 0:
        return reject("the swing stop is on the wrong side of the entry")
    rr = (target_swing - c) * sign / risk
    if rr < cfg["min_rr"]:
        return reject("target too close for the stop", rr=rr)
    risk_pct = risk / c * 100.0
    if risk_pct > cfg["max_stop_pct"]:
        return reject("the natural stop is wider than the floor", risk_pct=risk_pct)
    if callable(vwap):
        vwap = vwap(t)
    vwap_ok = True
    if cfg["require_vwap"]:
        if vwap is None:
            return reject("VWAP not provable")
        vwap_ok = (c > vwap) if sign > 0 else (c < vwap)
        if not vwap_ok:
            return reject("the close is on the wrong side of VWAP", vwap=vwap)
    lv = levels(c, side, natural_sl, cfg)
    return dict(ok=True, entry=float(c), entry_bar=t.isoformat(), side=side,
                ema9=_f(bar, "ema9"), ema15=_f(bar, "ema15"),
                dip_bar=leg["dt"].isoformat(), dip_ext=float(leg["ext"]),
                # The dip candle's own close/high/low and the EMAs it sat against:
                # the alert quotes them alongside the extreme.
                dip_close=leg.get("close"), dip_high=leg.get("high"), dip_low=leg.get("low"),
                dip_ema9=leg.get("ema9"), dip_ema15=leg.get("ema15"),
                dip_below=_broke(leg, side),
                leg_min=leg_min, gap_min=(t - leg["dt"]).total_seconds() / 60.0,
                rr=float(rr), natural_sl=float(natural_sl), natural_risk_pct=float(risk_pct),
                vwap=(float(vwap) if vwap is not None else None), vwap_ok=bool(vwap_ok),
                target_swing=float(target_swing),
                **lv)


def levels(entry, side, natural_sl, cfg=None):
    """Stop = wider of the swing stop and the floor; target = 1R.

    The floor makes every alert carry the same 0.75% risk, which is the whole
    point: at the book's 0.43% median risk the friction was 0.349R per trade,
    at 0.75% it is 0.163R. ``max_stop_pct`` above rejects the setups where the
    floor would not bind.
    """
    cfg = cfg or config()
    sign = 1 if side == "BUY" else -1
    floor_pct = cfg["stop_floor_pct"] / 100.0
    floor = entry * (1 - floor_pct) if sign > 0 else entry * (1 + floor_pct)
    sl = min(natural_sl, floor) if sign > 0 else max(natural_sl, floor)
    risk = (entry - sl) * sign
    target = entry + sign * cfg["target_r"] * risk
    return dict(sl=float(sl), target=float(target), risk_pct=float(risk / entry * 100.0),
                floored=bool(abs(sl - floor) < 1e-9))


# ---------------------------------------------------------------------------
# live state machine — same contract as m16_model.pullback_reclaim
# ---------------------------------------------------------------------------
def _history(st, symbol, seed_dt, upto):
    """Recorded bars for the symbol from the seed candle through `upto`."""
    bars = (st.get("audit_bars") or {}).get(symbol) or {}
    seed_dt, upto = model.stamp(seed_dt), model.stamp(upto)
    out = []
    for dt, b in bars.items():
        t = model.stamp(dt)
        if t < seed_dt or t > upto:
            continue
        row = dict(b)
        row.setdefault("dt", dt)
        row["dt"] = t
        out.append(row)
    out.sort(key=lambda r: r["dt"])
    return out


def evaluate(st, symbol, bar, now, fresh):
    """Evaluate the optimized re-entry on one completed candle.

    Independent of `pullback_reclaim`: its own ``po_*`` state, its own kind, so
    the live rule keeps firing exactly as before and this one adds to the day
    rather than replacing anything. One alert per symbol per day, same as the
    live rule.
    """
    if not enabled():
        return
    t = model.stamp(bar["dt"])
    if t.strftime("%Y-%m-%d") != st["date"]:
        return
    if fno_only() and not is_fno(symbol):
        # F&O only, the same scope as the live pullback entry. Recorded on the
        # setup so an audit can say why the symbol was never considered; emit()'s
        # own non-F&O block stays behind this as the second line of defence.
        for s in st["setups"].values():
            if s["symbol"] == symbol:
                s["po_skip"] = "non_fno"
        return
    cfg = config()
    # One optimized alert per symbol per day.
    for other in st["setups"].values():
        if other["symbol"] == symbol and (other.get("po_done") or other.get("po_emitted")):
            return
    for s in st["setups"].values():
        if s["symbol"] != symbol or s.get("po_done") or s.get("po_emitted"):
            continue
        seed_dt = model.stamp(s["signal_bar"])
        if t <= seed_dt:
            continue
        history = _history(st, symbol, seed_dt, t)
        if not history or len(history) < 2:
            continue
        # The VWAP must be the CANDIDATE candle's, not this candle's: decide()
        # walks the whole history from the seed and can land on a reclaim that
        # closed earlier in the window. A scalar taken at `t` would let a
        # candidate that was on the wrong side of its own candle's VWAP pass
        # later in the morning, and the alert would then be emitted against a
        # back-dated bar. Pass the causal callable — the same form the backtest,
        # the sweep and the mirror check use.
        vwap = ((lambda when: model.session_vwap(st, symbol, when))
                if cfg["require_vwap"] else None)
        hit = decide(history, seed_dt, s["side"], vwap=vwap, cfg=cfg)
        if not hit:
            continue
        if not hit.get("ok"):
            s["po_last_reject"] = hit
            continue
        if not model.live_ok(s, fresh):
            # Late discovery: recorded for the audit, never delivered as fresh,
            # and the symbol is finished for the day so it cannot re-fire.
            s["po_emitted"] = t.isoformat()
            s["po_done"] = True
            s["po_late"] = True
            _record(s, hit)
            model.emit(st, s, KIND, t, hit["entry"], now, False)
            continue
        s["po_emitted"] = t.isoformat()
        s["po_done"] = True
        _record(s, hit)
        model.emit(st, s, KIND, t, hit["entry"], now, fresh)


def _record(s, hit):
    s["po_hit"] = dict(hit)
    # the VWAP the candidate itself cleared, as decide() measured it
    s["po_reclaim_vwap"] = hit.get("vwap")
    s["po_reclaim_ema9"] = hit.get("ema9")
    s["po_reclaim_ema15"] = hit.get("ema15")
    # The close, not the extreme: `po_dip_close` is quoted as a close.
    s["po_dip_close"] = hit.get("dip_close", hit.get("dip_ext"))
    s["po_anchor_bar"] = s["signal_bar"]


def describe(hit):
    """One-line human summary used by the alert text and the backtest."""
    if not hit:
        return "no alert"
    if not hit.get("ok"):
        return f"rejected: {hit.get('reason')}"
    return (f"{hit['side']} {hit['entry']:.2f} @ {hit['entry_bar'][11:16]} · "
            f"dip {hit['dip_bar'][11:16]} {hit['dip_ext']:.2f} · "
            f"leg {hit['leg_min']:.0f}m · R:R {hit['rr']:.2f} · "
            f"SL {hit['sl']:.2f} ({hit['risk_pct']:.2f}%) · TP {hit['target']:.2f}")
