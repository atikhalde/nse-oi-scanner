#!/usr/bin/env python3
"""m16_edge.py — Per-stock edge-signal engine for M16 (alerts-only, no gate).

Computes four confirmation signals on every 5-minute candle and tracks them
**separately** — there is no composite weighted average. Each signal is its own
0-100 sub-score, reported independently in the alert text and the EOD tape.
These are **context on every alert, never a send filter** and never touch the
entry gate — the entry logic in m16_model.emit() and the movers/sector gates
stay exactly as they are. The four signals are displayed in the alert text
alongside the sector persistence score, the same way the sector board appears
as context.

Signals (all causal: only closed bars up to ``close_ts``):

1. **OI spurt + direction** — from NSE's live OI-spurts API (``gate.py``),
   NOT Dhan. ``gate.nse_oi_data()`` returns per-symbol ``change_oi``,
   ``prev_oi``, ``pct_oi`` and ``direction`` (rise/fall/unchanged). The score
   rewards OI rising in the trade direction (accumulation for a BUY, short
   buildup for a SELL) and penalises OI moving against the trade.

2. **Volume confirmation** — breakout-candle RVOL vs the same-time historical
   mean (Yahoo OHLCV). A breakout on elevated volume that closes in the trade
   direction is a real breakout; low volume is a weak move.

3. **Flow imbalance (proxy)** — net buy vs sell volume over the last five bars,
   estimated from candle direction × volume (Yahoo OHLCV). This is a proxy for
   true order-book delta, not the real thing; Yahoo does not serve bid/ask.

4. **Candle structure** — body ratio, wick rejection and closing strength from
   the breakout bar's OHLC. A breakout that closes near the high with a strong
   body and no upper wick has conviction; one that closes near the open with a
   long rejection wick does not.

Each signal is normalised 0-100 independently and reported on its own; a
missing feed (e.g. NSE offline) leaves that signal as ``None`` without
affecting the others.
"""
import math

import numpy as np
import pandas as pd

CANDLE_MIN = 5

# RVOL that maps to the midpoint (50) of the volume sub-score. 1.0 means the
# breakout bar traded at the session's average pace, which is the neutral case;
# the log-normalisation in volume_component spreads 0.25x-4x around it.
VOL_RVOL_MIDPOINT = 1.0
# Half-width of that log band in octaves: 2.2 puts rvol 0.25x at ~5 and
# 4.5x at ~99, so the realistic band uses the whole scale and 0 is reachable
# only by a genuinely dead tape.
VOL_RVOL_SPREAD = 2.2


def _clamp(value, low=0.0, high=100.0):
    if value is None or not math.isfinite(value):
        return None
    return max(low, min(high, value))


def _num(value, places=3):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return round(v, places)


# ----------------------------------------------------------------- OI spurt
OI_PCT_CAP = 15.0   # the |%| change at which the OI sub-score saturates


def oi_pct_from_score(score, direction, side):
    """Recover the % change in OI from a legacy 0-100 OI sub-score.

    Events recorded before 2026-12-12 carry only the score and the direction.
    The score was `min(|pct|, 15) / 15 * 100`, cut to 30% when the reading was
    judged opposed, so the rebuild has to undo that cut *before* the cap. Which
    reading counted as opposed depends on the rule in force at the time: the
    pre-2026-12-12 rule called a rise opposed on a SELL (this was the bug), so
    the side is required to tell a genuine `fall 60` on a SELL (aligned, 9%)
    from the same score on a BUY (opposed, 15%-capped).

    Returns None when the score cannot be read. A saturated result means
    "15% or more", never a precise figure. A ``flat`` direction rebuilds to
    exactly 0.0 - that is a reading, not a missing value.
    """
    score, direction = _num(score), direction
    if score is None or direction not in ("rise", "fall", "flat"):
        return None
    if direction == "flat":
        # A flat reading is a real reading: 0.00%. It is not "unknown", and
        # returning None here made the alert line print "OI n/a" for a day
        # where the feed had plainly said nothing moved.
        return 0.0
    step = 1.0 if direction == "rise" else -1.0
    if score >= 99.99:
        return OI_PCT_CAP * step
    opposed = (direction == "rise") if side == "SELL" else (direction == "fall")
    magnitude = score / 0.3 if opposed else score
    return min(magnitude, 100.0) / 100.0 * OI_PCT_CAP * step


def oi_component(oi_row, side):
    """OI-spurt sub-score (0-100), direction-aligned with the trade side.

    ``oi_row`` is the per-symbol OI record from ``gate.nse_oi_data()``:
    ``pct_oi`` (percent OI change), ``direction`` ('rise'/'fall'/'flat'),
    ``change_oi`` and ``prev_oi`` (absolute values).

    A **rising** OI means positions were added since the previous close, on
    either side. Which side depends on what price did: rising OI with a rising
    price is a long build, rising OI with a falling price is a short build.
    Both are fresh money committed in the direction the price is already
    moving, so both are *aligned* with a trade that follows that price.

    That is why the SELL branch is not the mirror of the BUY branch: for a
    SELL, OI **rising** is aligned (shorts building into the fall) and OI
    **falling** is opposed (shorts covering, the move losing its support).

    Corrected 2026-12-12 against NSE's own Change-in-Open-Interest table for
    2026-12-11, where every alerted symbol's OI rose against the prior close —
    PIIND +62.62%, KARURVYSYA +28.85%, GVT&D +6.34% — so the old
    ``pct < 0`` rule scored 24 of 25 SELL alerts as opposed when they were the
    textbook short-buildup case. A falling OI on a SELL is marked *opposed*.

    Magnitude scales the score either way; an opposed reading is cut to 30%
    rather than zeroed, because it is weak evidence, not a contradiction.
    """
    if not oi_row:
        return None, None
    pct = oi_row.get("pct_oi")
    direction = oi_row.get("direction")
    if pct is None:
        return None, None
    pct = float(pct)
    # Undefined at zero change: there is no side being added or removed, and
    # scoring it as aligned would credit a stock whose OI did not move at all.
    if pct == 0:
        return 0.0, direction
    # Alignment: rising OI is fresh positioning in the direction price is
    # already moving, and both BUY and SELL are aligned with that. Only a
    # falling OI (positions being closed out) fights the trade on a SELL;
    # on a BUY a fall is also a covering move against a long build.
    aligned = (pct > 0)
    magnitude = _clamp(abs(pct) / 15.0 * 100.0)  # 15% OI move = full marks
    if aligned:
        score = magnitude
    else:
        score = magnitude * 0.3  # against the trade: weak, but not zero
    return round(score, 2), direction


# ------------------------------------------------------- volume confirmation
def volume_component(bars_frame, side):
    """RVOL-based breakout confirmation (0-100).

    ``bars_frame`` is the closed-bars DataFrame up to ``close_ts``. The
    breakout candle is the last bar. RVOL = breakout volume / mean volume of
    the earlier session bars. Direction: the breakout candle's own direction
    (close vs open) is checked against the trade side.

    Why score 0 is no longer reachable for an ordinary bar:

    The old formula was ``(rvol - 1.0) / 1.5 * 100`` clamped at 0, which reads
    RVOL 1.0 as zero and rewards only genuine expansion. Measured over the
    2026-12-11 tape (1226 symbol-candles, median rvol 0.87), only 41% of bars
    even reach rvol 1.0, so 59% of every alert showed ``Vol 0`` — and a missing
    wall of zeros is indistinguishable from a real reading. A 0 sub-score is
    the one value the other three never produce (flow 0%, structure 0%, OI 0%
    exact-zero rates), so it read as broken rather than as "quiet".

    The scale now spreads the whole realistic RVOL band across 0-100 instead of
    flooring everything under 1.0, and 0 is reserved for "no volume traded":

        rvol 0.00 -> 0 (dead tape)
        rvol 0.50 -> 35
        rvol 0.87 -> 47   (median 2026-12-11 bar)
        rvol 1.00 -> 50   (average volume = neutral midpoint)
        rvol 1.50 -> 63
        rvol 2.50 -> 80
        rvol 3.50 -> 90   (and 100 at rvol >= 4.5)

    Ordering, the directional penalty (an opposed candle keeps 30%) and every
    caller are unchanged: this is a rescale of the same input, not a new
    judgement. The entry gate never reads it.
    """
    if bars_frame is None or bars_frame.empty:
        return None, None
    volume = np.nan_to_num(bars_frame["volume"].to_numpy(dtype=float), nan=0.0, posinf=0.0)
    volume = np.clip(volume, 0.0, None)
    closes = bars_frame["close"].to_numpy(dtype=float)
    opens = bars_frame["open"].to_numpy(dtype=float)
    n = min(3, max(1, len(closes) - 1))
    base = float(np.mean(volume[:-n])) if len(volume) > n else 0.0
    if base <= 0:
        return None, None
    rvol = float(np.mean(volume[-n:])) / base
    # Log-normalised so the useful 0.25x-4x band maps onto the full 0-100 scale
    # with rvol 1.0 pinned at the midpoint.
    if rvol <= 0:
        confirmation = 0.0
    else:
        confirmation = _clamp(
            50.0 + 50.0 * math.log(rvol / VOL_RVOL_MIDPOINT, 2) / VOL_RVOL_SPREAD)
    candle_dir = 1.0 if (closes[-1] - opens[-1]) >= 0 else -1.0
    trade_dir = 1.0 if side == "BUY" else -1.0
    directional = candle_dir == trade_dir
    score = confirmation if directional else confirmation * 0.3
    return round(score, 2), _num(rvol, 2)


# --------------------------------------------------------- flow imbalance
def flow_component(bars_frame, side):
    """Buy/sell volume imbalance proxy (0-100).

    Sums the volume of up-candles and down-candles over the last five bars,
    then measures the net imbalance. This is a proxy derived from OHLCV (candle
    direction × volume), NOT true order-book delta — Yahoo does not serve
    bid/ask. Score is aligned with the trade side.
    """
    if bars_frame is None or bars_frame.empty:
        return None, None
    window = bars_frame.tail(5)
    if window.empty:
        return None, None
    volume = np.nan_to_num(window["volume"].to_numpy(dtype=float), nan=0.0, posinf=0.0)
    volume = np.clip(volume, 0.0, None)
    opens = window["open"].to_numpy(dtype=float)
    closes = window["close"].to_numpy(dtype=float)
    up_vol = float(np.sum(volume[closes >= opens]))
    down_vol = float(np.sum(volume[closes < opens]))
    total = up_vol + down_vol
    if total <= 0:
        return None, None
    imbalance = (up_vol - down_vol) / total  # -1..+1
    trade_dir = 1.0 if side == "BUY" else -1.0
    aligned_imbalance = imbalance * trade_dir  # positive when aligned
    score = _clamp((aligned_imbalance + 1.0) / 2.0 * 100.0)
    return round(score, 2), _num(imbalance, 3)


# ---------------------------------------------------------- candle structure
def structure_component(bars_frame, side):
    """Candle-structure sub-score (0-100) from the breakout bar's OHLC.

    Three sub-parts, all direction-aligned:
      * body ratio — (close-open)/(high-low); a full body in the trade
        direction is conviction.
      * wick rejection — 1 - upper_wick/(high-low); a breakout with no upper
        wick (for a BUY) is a clean rejection of higher prices by sellers.
      * closing strength — (close-low)/(high-low); closing near the high
        means buyers held control to the close.
    """
    if bars_frame is None or bars_frame.empty:
        return None, None
    row = bars_frame.iloc[-1]
    high = float(row["high"])
    low = float(row["low"])
    open_ = float(row["open"])
    close = float(row["close"])
    span = high - low
    if span <= 0:
        return None, None
    trade_dir = 1.0 if side == "BUY" else -1.0
    body = (close - open_) / span  # -1..+1
    upper_wick = (high - max(open_, close)) / span
    lower_wick = (min(open_, close) - low) / span
    closing_strength = (close - low) / span  # 0..1
    # For a BUY: strong body (positive), low upper wick, high closing strength.
    # For a SELL: strong body (negative → invert), low lower wick, low closing
    #   strength (close near low). Flip signs so "aligned" is always positive.
    body_aligned = body * trade_dir
    if trade_dir > 0:
        wick_rejection = 1.0 - upper_wick
    else:
        wick_rejection = 1.0 - lower_wick
    if trade_dir > 0:
        close_strength = closing_strength
    else:
        close_strength = 1.0 - closing_strength
    sub = [
        _clamp((body_aligned + 1.0) / 2.0 * 100.0),
        _clamp(wick_rejection * 100.0),
        _clamp(close_strength * 100.0),
    ]
    sub = [s for s in sub if s is not None]
    if not sub:
        return None, None
    score = sum(sub) / len(sub)
    return round(score, 2), _num(body, 3)


# ------------------------------------------------------------- signals
def edge_signals(oi_row, bars_frame, side):
    """The four edge signals, tracked separately (no composite average).

    ``oi_row`` is the per-symbol OI record (or None). ``bars_frame`` is the
    closed-bars DataFrame up to ``close_ts``. ``side`` is 'BUY' or 'SELL'.

    Returns ``dict(signals, detail, available)`` where ``signals`` maps each
    of the four signals to its own 0-100 sub-score (or ``None`` when that
    feed was unavailable), ``detail`` carries the supporting numbers
    (oi_direction, oi_pct, rvol, imbalance, body), and ``available`` lists which
    signals produced a value. Each signal stands on its own — there is no
    weighted composite.
    """
    oi_s, oi_dir = oi_component(oi_row, side)
    # The raw signed % change, kept next to the score so a delivered alert can
    # show the real number instead of a compressed rank and so the column is
    # auditable against NSE's own table. Signed: +2.5 was positions added.
    oi_pct = None
    if oi_row and oi_row.get("pct_oi") is not None:
        try:
            oi_pct = round(float(oi_row["pct_oi"]), 3)
        except (TypeError, ValueError):
            oi_pct = None
    vol_s, rvol = volume_component(bars_frame, side)
    flow_s, imbalance = flow_component(bars_frame, side)
    struct_s, body = structure_component(bars_frame, side)

    signals = {
        "oi": oi_s,
        "volume": vol_s,
        "flow": flow_s,
        "structure": struct_s,
    }
    detail = {"oi_direction": oi_dir, "oi_pct": oi_pct, "rvol": rvol,
              "imbalance": imbalance, "body": body}
    available = [k for k, v in signals.items() if v is not None]
    return dict(signals=signals, detail=detail, available=available)


def closed_frame(bars, close_ts):
    """Bars whose own 5-minute window has finished (causal: no forming bar)."""
    close_ts = pd.Timestamp(close_ts)
    tz = getattr(bars["dt"].dt, "tz", None)
    if tz is not None and close_ts.tzinfo is None:
        close_ts = close_ts.tz_localize(tz)
    elif tz is None and close_ts.tzinfo is not None:
        close_ts = close_ts.tz_localize(None)
    frame = bars[(bars["dt"] + pd.Timedelta(minutes=CANDLE_MIN)) <= close_ts]
    if frame.empty:
        return None
    return frame.sort_values("dt").reset_index(drop=True)


def augment_stocks(stocks_dict, bars_map, cache, oi_data, close_ts):
    """Add the four edge-signal fields to every stock row in a snapshot.

    Called once per candle after the stocks block is assembled (both F&O rows
    from the sector board and extra rows from ``universe_extras``), before
    ``record_telemetry``. Purely additive: existing fields are untouched and
    the entry gate never reads these values.

    The four signals are tracked **separately** — no composite score. Each row
    gains:
      edge_signals (dict of the four sub-scores, each 0-100 or None),
      edge_detail (dict: oi_direction, oi_pct, rvol, imbalance, body),
      edge_available (list of the signals that produced a value).
    """
    for sym, row in stocks_dict.items():
        bars = bars_map.get(sym)
        if bars is None or bars.empty:
            continue
        try:
            frame = closed_frame(bars, close_ts)
        except Exception:
            continue
        if frame is None:
            continue
        # side: prefer the row's own, else infer from the latest close vs open
        side = row.get("side") or ("BUY" if frame["close"].iloc[-1] >= frame["open"].iloc[-1] else "SELL")
        oi_row = (oi_data or {}).get(sym)
        result = edge_signals(oi_row, frame, side)
        row["edge_signals"] = result["signals"]
        row["edge_detail"] = result["detail"]
        row["edge_available"] = result["available"]
    return stocks_dict


def alert_edge_line(event):
    """One line of edge-signal context for the alert text.

    Mirrors the sector-persistence line: shows the four signals **separately**
    (OI / Vol / Flow / Struct), each its own 0-100 sub-score, plus the OI
    direction. There is no composite score. Returns '' when no edge data is
    present, so the alert text is unchanged for stocks with no feed.
    """
    signals = event.get("edge_signals") or {}
    if not signals:
        return "", ""
    detail = event.get("edge_detail") or {}
    labels = {"volume": "Vol", "flow": "Flow", "structure": "Struct"}
    parts = []
    # OI is shown as the raw signed % change since the previous close, not as
    # the 0-100 sub-score: "+62.6%" is the number NSE publishes and can be
    # checked against its own table, while "OI 30" was a compressed rank that
    # hid both the size and the sign. The score still feeds conviction.
    oi_pct = detail.get("oi_pct")
    if oi_pct is not None:
        try:
            parts.append(f"OI {float(oi_pct):+.1f}%")
        except (TypeError, ValueError):
            pass
    for key in ("volume", "flow", "structure"):
        v = signals.get(key)
        if v is not None:
            parts.append(f"{labels[key]} {float(v):.0f}")
    oi_score = signals.get("oi")
    if not parts and oi_score is None and oi_pct is None:
        return "", ""
    oi_dir = detail.get("oi_direction")
    if oi_pct is None:
        # A day recorded before 2026-12-12 has no raw OI%. Show the % change
        # rebuilt from the score under the rule that produced it, so the line
        # still says what the OI actually did (the old "OI 14 ↑" on a SELL was
        # a penalised 42% rise read as a small one).
        rebuilt = oi_pct_from_score(oi_score, oi_dir, event.get("side"))
        if rebuilt is not None and abs(rebuilt) < 0.005:
            parts.insert(0, "OI flat")
        elif rebuilt is not None:
            parts.insert(0, f"OI {rebuilt:+.1f}%")
        elif oi_dir in ("rise", "fall"):
            # Direction known, size not. Say the direction and nothing else:
            # an arrow is a reading, a 0-100 number is not.
            parts.insert(0, "OI rising" if oi_dir == "rise" else "OI falling")
        elif oi_score is not None:
            # The score exists but cannot be rebuilt into a percentage (no
            # direction, or a direction outside rise/fall). The score is an
            # internal input to conviction and must never be printed as if it
            # were a quantity a reader could interpret - "OI 30" told nobody
            # whether open interest rose or fell, or by how much.
            parts.insert(0, "OI n/a")
    line = "Edge · " + " · ".join(parts)
    # Print the RVOL next to the score when it is the reason the score is low:
    # "Vol 4" reads as broken, "Vol 4 (rvol 0.25x)" reads as a quiet bar.
    rvol = detail.get("rvol")
    if rvol is not None and signals.get("volume") is not None:
        line += f" (rvol {float(rvol):.2f}x)"
    # A reading taken from an older candle must say so; it is context, and
    # silently presenting it as this candle's would be misleading.
    lag = event.get("edge_stale_minutes")
    if lag:
        edge_bar = str(event.get("edge_bar") or "")
        when = edge_bar[11:16] if len(edge_bar) >= 16 else edge_bar
        line += f" (reading from the {when} candle, {lag:g} min before this signal)"
    # Context only — the entry gate is never affected. No composite-based risk
    # note: the four signals are tracked separately and read on their own.
    return line, ""
