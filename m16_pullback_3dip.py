#!/usr/bin/env python3
"""Additive 1--3 consecutive-dip pullback re-entry with a sector filter.

This module is deliberately independent of ``m16_model.pullback_reclaim`` and
``m16_opt_pullback``.  The original single-dip rule keeps its ``pb_*`` state and
kind; the optimized rule keeps ``po_*``; this rule uses ``p3_*`` and
``PULLBACK_EMA_RECLAIM_3DIP_SECTOR``.

A dip is a completed candle whose CLOSE is beyond EMA9 or EMA15 in the trade's
opposite direction.  One, two, or three such closes form one sequence.  The
reclaim must be the immediately following five-minute candle and close back
through EMA9.  For a multi-candle sequence the sequence's highest high (BUY) or
lowest low (SELL) is the extreme that the reclaim must clear, by close or by
the reclaim candle's own wick.  The reclaim close must also be beyond the
session VWAP.  A fourth consecutive dip close voids the symbol-day for this
rule, just as a second dip close voids the original single-dip rule.

The sector test is mandatory for this new entry, independently of the legacy
sector advisory/gate mode: at the reclaim observation, the latest fully
published directional board must have rank <= 5 and persist_bull (BUY) or
persist_bear (SELL) >= 70.  ``m16_sector.pullback_entry_decision`` owns the
board selection and fail-closed rules.  Movers membership is replaced by this
sector test for this kind only; non-F&O, freshness, cutoff, and duplicate
handling remain in force.
"""
from __future__ import annotations

import math

import pandas as pd

import m16_model as model
import m16_sector


KIND = model.PULLBACK_3DIP_SECTOR_KIND
MAX_DIP_CANDLES = 3
SECTOR_RANK_MAX = 5
SECTOR_SCORE_MIN = 70.0


def _number(value):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if pd.notna(result) and math.isfinite(result) else None


def _symbol_done(st, symbol):
    """One technical re-entry attempt per symbol/day for this rule only."""
    return any(s.get("symbol") == symbol
               and (s.get("p3_done") or s.get("p3_emitted"))
               for s in (st.get("setups") or {}).values())


def _finish_symbol(st, symbol, setup, reason):
    """Spend the symbol-day across all seats, without touching pb_/po_ state."""
    for other in (st.get("setups") or {}).values():
        if other.get("symbol") == symbol:
            other["p3_done"] = True
    setup["p3_done_reason"] = reason


def _reject(setup, bar, reason, **detail):
    setup["p3_last_reject"] = dict(
        bar=model.stamp(bar["dt"]).isoformat(), reason=reason, **detail)


def _dip(bar, t, close, ema9, ema15, broke):
    """JSON-serializable evidence for one dip close."""
    return dict(
        bar=t.isoformat(), close=close, ema9=ema9, ema15=ema15,
        below="+".join(broke),
        high=_number(bar.get("high")), low=_number(bar.get("low")),
    )


def _sequence_summary(sequence):
    """The sequence extreme and the last dip candle's chart details.

    The high/low aggregate is intentional: for a multi-candle dip the reclaim
    must clear the whole sequence, not merely the final candle.  Missing wicks
    on an individual candle do not get invented; if no usable extreme exists,
    the caller rejects the reclaim.
    """
    last = sequence[-1]
    highs = [d["high"] for d in sequence if d.get("high") is not None]
    lows = [d["low"] for d in sequence if d.get("low") is not None]
    return dict(
        bar=last["bar"], close=last["close"], ema9=last["ema9"],
        ema15=last["ema15"], below=last["below"],
        high=max(highs) if highs else None,
        low=min(lows) if lows else None,
        start_bar=sequence[0]["bar"], count=len(sequence),
    )


def _technical_reclaim(st, symbol, setup, sequence, bar, t, close, ema9, ema15):
    """Return a hit dict, or clear a failed sequence and return None.

    A failed extreme/VWAP/EMA reclaim consumes only this sequence.  It does not
    spend the symbol-day; only a fourth dip close or a completed technical
    reclaim does that.
    """
    sign = 1 if setup["side"] == "BUY" else -1
    summary = _sequence_summary(sequence)
    last_t = model.stamp(sequence[-1]["bar"])
    if t <= last_t:
        return None
    # The reclaim must be the immediately following candle, not a later close
    # after a feed gap.  A gap consumes this sequence but leaves the symbol
    # eligible for a fresh sequence, matching the base rule's anti-laundering
    # behavior without allowing a gap to launder a second dip.
    if t - last_t != pd.Timedelta(minutes=5):
        setup["p3_dips"] = []
        _reject(setup, bar, "feed_gap_not_adjacent")
        return None

    # "Through EMA9" is a close-based, strict test.  A wick cannot satisfy it.
    # The `broke` branch above has already ensured that the close is not still
    # beyond EMA15; equality with EMA9 is not a reclaim.
    reclaimed_ema9 = close > ema9 if sign > 0 else close < ema9
    if not reclaimed_ema9:
        setup["p3_dips"] = []
        _reject(setup, bar, "ema9_not_reclaimed", close=close, ema9=ema9)
        return None

    extreme = summary["high"] if sign > 0 else summary["low"]
    wick = _number(bar.get("high") if sign > 0 else bar.get("low"))
    try:
        # VWAP is evidence too: infinity or NaN must never become a directional
        # pass (in particular, close < infinity would otherwise pass a SELL).
        vwap = _number(model.session_vwap(st, symbol, t))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError):
        vwap = None
    if extreme is None or vwap is None:
        setup["p3_dips"] = []
        _reject(setup, bar, "missing_dip_extreme_or_vwap")
        return None
    clears_extreme = close > extreme if sign > 0 else close < extreme
    if wick is not None:
        clears_extreme = clears_extreme or (wick > extreme if sign > 0 else wick < extreme)
    if not clears_extreme:
        setup["p3_dips"] = []
        _reject(setup, bar, "dip_extreme_not_cleared", extreme=extreme)
        return None
    if not (close > vwap if sign > 0 else close < vwap):
        setup["p3_dips"] = []
        _reject(setup, bar, "vwap_not_cleared", close=close, vwap=vwap)
        return None

    # Keep the complete sequence as well as the aggregate.  The alert and the
    # saved audit can therefore show both the number of dip closes and the
    # exact candles used for the sequence extreme.
    candles = [dict(d) for d in sequence]
    hit = dict(
        ok=True, side=setup["side"], entry=close, entry_bar=t.isoformat(),
        seed_bar=model.stamp(setup["signal_bar"]).isoformat(),
        dip_bar=summary["bar"], dip_start_bar=summary["start_bar"],
        dip_count=len(sequence), dip_close=summary["close"],
        dip_high=summary["high"], dip_low=summary["low"],
        dip_ext=extreme, dip_ema9=summary["ema9"], dip_ema15=summary["ema15"],
        dip_below=summary["below"], dip_candles=candles,
        reclaim_bar=t.isoformat(), reclaim_close=close,
        reclaim_high=_number(bar.get("high")), reclaim_low=_number(bar.get("low")),
        reclaim_ema9=ema9, reclaim_ema15=ema15, reclaim_ext=wick,
        vwap=vwap,
    )
    setup["p3_hit"] = hit
    setup["p3_dip_summary"] = summary
    setup["p3_dip_count"] = len(sequence)
    setup["p3_dip_start"] = summary["start_bar"]
    setup["p3_dip_candles"] = candles
    setup["p3_reclaim_vwap"] = vwap
    setup["p3_reclaim_ema9"] = ema9
    setup["p3_reclaim_ema15"] = ema15
    setup["p3_reclaim_ext"] = wick
    setup["p3_anchor_bar"] = model.stamp(setup["signal_bar"]).isoformat()
    setup["p3_dips"] = []
    return hit


def evaluate(st, symbol, bar, now, fresh):
    """Evaluate the additive rule on one completed candle.

    The runner records the bar in ``audit_bars`` before calling this function,
    so ``session_vwap`` includes the reclaim candle itself.  Redelivery of the
    same candle is not a new dip and cannot create a second alert.
    """
    try:
        t = model.stamp(bar["dt"])
        now = model.stamp(now)
        close = _number(bar.get("close"))
        ema9 = _number(bar.get("ema9"))
        ema15 = _number(bar.get("ema15"))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return
    if close is None or ema9 is None or ema15 is None:
        return
    end = t + pd.Timedelta(minutes=5)
    if (t.strftime("%Y-%m-%d") != st.get("date") or end > now
            or not model.before(end, "11:35:00")):
        return
    if _symbol_done(st, symbol):
        return

    # Sort ids only for deterministic behavior when several seats exist.  The
    # symbol-level done check above prevents a second seat from re-entering.
    setups = sorted((s for s in (st.get("setups") or {}).values()
                     if s.get("symbol") == symbol), key=lambda s: str(s.get("id", "")))
    for setup in setups:
        if setup.get("p3_done") or setup.get("p3_emitted") or _symbol_done(st, symbol):
            continue
        seed = model.stamp(setup["signal_bar"])
        if t <= seed:
            continue
        sign = 1 if setup["side"] == "BUY" else -1
        broke = []
        if close < ema9 if sign > 0 else close > ema9:
            broke.append("EMA9")
        if close < ema15 if sign > 0 else close > ema15:
            broke.append("EMA15")

        if broke:
            sequence = list(setup.get("p3_dips") or [])
            if sequence and t > model.stamp(sequence[-1]["bar"]):
                sequence.append(_dip(bar, t, close, ema9, ema15, broke))
                if len(sequence) > MAX_DIP_CANDLES:
                    setup["p3_dips"] = sequence
                    setup["p3_last_reject"] = dict(
                        bar=t.isoformat(), reason="four_dip_closes",
                        dip_count=len(sequence))
                    _finish_symbol(st, symbol, setup, "four_dip_closes")
                    return
                setup["p3_dips"] = sequence
                continue
            if not sequence:
                setup["p3_dips"] = [_dip(bar, t, close, ema9, ema15, broke)]
                continue
            # Same-bar redelivery or an older bar is not another dip close.
            continue

        sequence = list(setup.get("p3_dips") or [])
        if not sequence:
            continue
        last_t = model.stamp(sequence[-1]["bar"])
        if t == last_t:
            continue
        hit = _technical_reclaim(st, symbol, setup, sequence, bar, t, close, ema9, ema15)
        if hit is None:
            continue

        # A technical reclaim is the one re-entry attempt for this symbol-day,
        # even when its sector evidence is missing or its delivery is late.
        # This matches the replay's seat_done/symbol_done control and prevents
        # a later, friendlier board from rewriting the same candle's verdict.
        gate = m16_sector.pullback_entry_decision(st, symbol, setup["side"], now)
        setup["p3_sector_gate"] = gate
        setup["p3_emitted"] = t.isoformat()
        timely = bool(model.live_ok(setup, fresh))
        if not timely:
            setup["p3_late"] = True
        if gate.get("status") != "pass":
            setup["p3_sector_rejected"] = True
            _finish_symbol(st, symbol, setup, "sector_gate")
            model.emit(st, setup, KIND, t, close, now, False)
            continue
        _finish_symbol(st, symbol, setup, "emitted")
        model.emit(st, setup, KIND, t, close, now, timely)
        return


__all__ = [
    "KIND", "MAX_DIP_CANDLES", "SECTOR_RANK_MAX", "SECTOR_SCORE_MIN",
    "evaluate",
]
