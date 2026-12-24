#!/usr/bin/env python3
"""m6_choch — LuxAlgo Smart Money Concepts internal-structure port (CHoCH path).

Source of truth: google_drive/indicator.txt — the LuxAlgo SMC Pine script
(CC BY-NC-SA 4.0) whose ChoCH/BOS labels the reference charts display.

Ported semantics (per-bar order matches the Pine main loop):

  1. getCurrentStructure(swingsLengthInput=50)   swing leg/pivot state
  2. getCurrentStructure(5)                      internal leg/pivot state (size hardcoded 5)
  3. displayStructure(internal)                  internal breaks (dashed labels on the chart)
  4. displayStructure(swing)                     swing breaks

  leg(size)   var leg starts at 0 (BEARISH_LEG); per bar:
                  newLegHigh = high[size] > ta.highest(size)   # window [i-size+1 .. i]
                  newLegLow  = low[size]  < ta.lowest(size)
                  newLegHigh -> BEARISH_LEG(0), elif newLegLow -> BULLISH_LEG(1), else unchanged.
              A pivot registers only when the leg FLIPS (ta.change(leg) != 0):
                  flip to bullish -> low pivot : current = low[size],  crossed = False
                  flip to bearish -> high pivot: current = high[size], crossed = False
              (lastLevel keeps the previous current; pivot bar = time[size].)
  breaks      bullish = ta.crossover(close, highPivot.current) and not crossed and extra
              bearish = ta.crossunder(close, lowPivot.current)  and not crossed and extra
              extra(internal) = internalHigh.current != swingHigh.current  (and bullishBar;
              the confluence input defaults to OFF so bullishBar/bearishBar stay true).
              M6 CHoCH evaluation enables Pine's na propagation: an internal break
              then requires BOTH levels to be non-na and unequal.  The generic
              structure_events default retains the legacy M16 BOS-gate behavior;
              layer-specific previous levels are Pine-faithful in both modes.
              on break: tag = CHoCH iff trend bias opposes the break direction,
              crossed := True, bias := break direction.  Each pivot level breaks once.
  crossover   close[i] > level[i] and close[i-1] <= level[i-1] (level = snapshot after bar i-1)

Frame integrity (the other deviation source found vs the charts): the leg() windows
must not span missing bars.  Every completed session in the frame has to end at 15:25
and run 5-min contiguous; a session that stops mid-day (recorded-feed coverage holes)
corrupts the pivots registered right after it.  frame_complete() enforces this for the
seed session and the session before it — older holes re-sync within the first session
of complete bars that follows (leg state and pivots re-converge on the next flip).
A single trailing synthetic 15:30 bar (Yahoo mirrors the official close into the 5-min
history feed; present in every stored history session since 2026-12-21) is tolerated
by `_session_times_ok` and nothing else is: it silenced the whole CHoCH path on
2026-12-22 ("previous session 2026-12-21 incomplete (15:30 of 15:25)").

Entry filters (the user's rule, independent of the port):
  BUY  : close > EMA9, EMA15 (basis = yesterday's + today's 5-min bars),
         session VWAP (cumulative from 09:15, today), first-15-min high (first 3 bars).
  SELL : mirrored — close below all four.
An entry needs a same-bar internal CHoCH (bias-opposing break) plus the seed;
BOS breaks never trigger.  The structure frame is the full history passed in;
the filter basis is yesterday+today only, per spec.
"""
from __future__ import annotations

import math

import pandas as pd

STAGE_NO_EVENT = "no_event"
STAGE_FILTERS = "filters"
STAGE_GAP = "gap"
STAGE_OK = "ok"

SWING_SIZE = 50          # swingsLengthInput default
INTERNAL_SIZE = 5        # getCurrentStructure(5, false, true) — hardcoded in the Pine
BEARISH_LEG = 0
BULLISH_LEG = 1
BULLISH = +1
BEARISH = -1


# --------------------------------------------------------------------------- #
# structure engine (faithful port of leg / getCurrentStructure / displayStructure)
# --------------------------------------------------------------------------- #

class _Pivot:
    __slots__ = ("current", "last", "crossed", "pivot_i")

    def __init__(self):
        self.current = math.nan
        self.last = math.nan
        self.crossed = False
        self.pivot_i = None          # bar index of the pivot bar (time[size])


class _Layer:
    """One structure layer (internal or swing): leg state + two pivots + bias."""

    def __init__(self, size: int):
        self.size = size
        self.leg = BEARISH_LEG       # var leg = 0
        self.high = _Pivot()
        self.low = _Pivot()
        self.bias = 0                # trend.new(0) -> neutral until the first break


def _update(layer: _Layer, i: int, highs, lows) -> None:
    """getCurrentStructure(): leg flip -> register the pivot `size` bars back."""
    size = layer.size
    if i < size:                    # ta.highest(size)/high[size] still na -> no change
        return
    new = layer.leg
    if highs[i - size] > highs[i - size + 1:i + 1].max():
        new = BEARISH_LEG
    elif lows[i - size] < lows[i - size + 1:i + 1].min():
        new = BULLISH_LEG
    if new == layer.leg:            # ta.change(leg) == 0 -> no pivot event
        return
    layer.leg = new
    if new == BULLISH_LEG:
        p, val = layer.low, float(lows[i - size])
    else:
        p, val = layer.high, float(highs[i - size])
    p.last = p.current              # lastLevel := currentLevel (before overwrite)
    p.current = val
    p.crossed = False
    p.pivot_i = i - size


def _na(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def _try_breaks(layer: _Layer, i: int, closes, dts, name: str, events: list,
                prev: dict, other: _Layer | None, strict_na: bool = False) -> None:
    """displayStructure(): one-shot close-cross of the layer's pivots.

    ``strict_na`` is the Pine comparison behavior used by the M6 CHoCH path.
    The default is the legacy internal-confluence behavior retained for M16's
    existing BOS gate; previous-level snapshots are layer-specific in both.
    """
    if i == 0:
        return
    # Each written displayStructure() call has its own Pine history scope.  The
    # internal and swing calls must never read each other's previous levels.
    previous_high = prev["ih" if name == "internal" else "sh"]
    previous_low = prev["il" if name == "internal" else "sl"]
    # ---- bullish: crossover(close, highPivot.current) ----
    lvl = layer.high.current
    extra = True
    if name == "internal":
        sw = other.high.current
        # Pine: (internalHigh.currentLevel != swingHigh.currentLevel) and bullishBar.
        if strict_na:
            # A comparison with na does not pass, including when either side is na.
            extra = not _na(lvl) and not _na(sw) and lvl != sw
        elif not _na(lvl) and not _na(sw) and lvl == sw:
            # Legacy M16 BOS-gate behavior; M6 check() uses strict_na=True.
            extra = False
    if (extra and not layer.high.crossed and not _na(lvl)
            and closes[i] > lvl and closes[i - 1] <= previous_high):
        tag = "CHoCH" if layer.bias == BEARISH else "BOS"
        layer.high.crossed = True
        layer.bias = BULLISH
        events.append({"bar": dts[i], "layer": name, "tag": tag, "dir": +1,
                       "level": lvl,
                       "pivot_bar": dts[layer.high.pivot_i]
                       if layer.high.pivot_i is not None else None})

    # ---- bearish: crossunder(close, lowPivot.current) ----
    lvl = layer.low.current
    extra = True
    if name == "internal":
        sw = other.low.current
        if strict_na:
            extra = not _na(lvl) and not _na(sw) and lvl != sw
        elif not _na(lvl) and not _na(sw) and lvl == sw:
            extra = False
    if (extra and not layer.low.crossed and not _na(lvl)
            and closes[i] < lvl and closes[i - 1] >= previous_low):
        tag = "CHoCH" if layer.bias == BULLISH else "BOS"
        layer.low.crossed = True
        layer.bias = BEARISH
        events.append({"bar": dts[i], "layer": name, "tag": tag, "dir": -1,
                       "level": lvl,
                       "pivot_bar": dts[layer.low.pivot_i]
                       if layer.low.pivot_i is not None else None})


def structure_events(bars: pd.DataFrame,
                     internal_size: int = INTERNAL_SIZE,
                     swing_size: int = SWING_SIZE,
                     strict_na: bool = False) -> list:
    """Run the port over `bars`; return every internal/swing break, in bar order.

    Each event: {bar, layer ('internal'|'swing'), tag ('CHoCH'|'BOS'),
                 dir (+1 bullish / -1 bearish), level, pivot_bar}.
    Events at bar i depend only on bars <= i (causal) even when the frame
    extends past the bar of interest.

    ``strict_na=True`` applies Pine's na propagation to the internal/swing
    confluence comparison.  It is enabled by the M6 CHoCH entry check.  The
    default preserves the pre-existing M16 BOS-gate behavior; the layer-specific
    previous-level snapshots are used in either mode.
    """
    n = len(bars)
    if n == 0:
        return []
    highs = bars["high"].to_numpy(dtype=float)
    lows = bars["low"].to_numpy(dtype=float)
    closes = bars["close"].to_numpy(dtype=float)
    dts = bars["dt"].tolist()

    swing = _Layer(swing_size)
    internal = _Layer(internal_size)
    events = []
    # level snapshots AFTER the previous bar (the [1] term of ta.crossover)
    prev = {"ih": math.nan, "il": math.nan, "sh": math.nan, "sl": math.nan}

    for i in range(n):
        # -- 1+2: structure updates (Pine: swing first, then internal)
        _update(swing, i, highs, lows)
        _update(internal, i, highs, lows)
        # -- 3: internal breaks (extraCondition vs the swing layer)
        _try_breaks(internal, i, closes, dts, "internal", events, prev,
                    other=swing, strict_na=strict_na)
        # -- 4: swing breaks (extra always true)
        _try_breaks(swing, i, closes, dts, "swing", events, prev, other=None)
        # -- snapshot levels for the next bar's [1] terms
        prev["ih"] = internal.high.current
        prev["il"] = internal.low.current
        prev["sh"] = swing.high.current
        prev["sl"] = swing.low.current
    return events


# --------------------------------------------------------------------------- #
# entry filters (spec: EMA basis = yesterday+today; VWAP/ORH15 = today)
# --------------------------------------------------------------------------- #

def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def _filters(etime: str, today: pd.DataFrame, yd: pd.DataFrame | None) -> dict:
    """Filters through the seed bar only (causal): today rows <= etime."""
    t = today["dt"].dt.strftime("%H:%M")
    today = today[t <= etime]
    basis = today if yd is None else pd.concat([yd, today], ignore_index=True)
    close = basis["close"].astype(float)
    ema9 = float(_ema(close, 9).iloc[-1])
    ema15 = float(_ema(close, 15).iloc[-1])
    tp = (today["high"].astype(float) + today["low"].astype(float)
          + today["close"].astype(float)) / 3.0
    vol = today["volume"].astype(float)
    denom = float(vol.sum())
    vwap = float((tp * vol).sum() / denom) if denom > 0 else math.nan
    orh15 = float(today["high"].iloc[:3].max())   # first 3 bars = 09:15/09:20/09:25
    return {"ema9": ema9, "ema15": ema15, "vwap": vwap, "orh15": orh15}


# --------------------------------------------------------------------------- #
# frame integrity (see module docstring: gap-corrupted leg windows were the
# reason offline CHoCH events diverged from the reference charts)
# --------------------------------------------------------------------------- #

def _expected_times(start: str, end: str) -> list:
    out, h, m = [], int(start[:2]), int(start[3:])
    while True:
        t = f"{h:02d}:{m:02d}"
        if t > end:
            return out
        out.append(t)
        m += 5
        if m == 60:
            h, m = h + 1, 0


def _session_times_ok(have: list, want: list) -> bool:
    # Yahoo mirrors the official 15:30 close into the 5-min history feed, so a
    # stored history session ends with a synthetic 15:30 bar on top of the real
    # 09:15..15:25 day (the scanner's own `sanitize_index_5m` comment records
    # the same behaviour). Since 2026-12-21 every prior session in
    # `data/history/{sym}.csv` carries it, and the old exact-equality check
    # rejected EVERY frame as incomplete ("previous session 2026-12-21
    # incomplete (15:30 of 15:25)"), silencing CHoCH for the whole of 22/12
    # (101 eval / 0 pass). Drop that single trailing synthetic bar — and
    # nothing else: a real hole or a short session is still incomplete.
    have = list(have)
    if have and have[-1] == "15:30" and "15:30" not in want:
        have = have[:-1]
    if have == want:
        return True
    # Yahoo drops the 15:20 bar on nearly every symbol (the runner re-synthesizes
    # it for the exit path) — a full session WITHOUT 15:20 is still a complete
    # day, so accept that single known variant and nothing else.
    if "15:20" in want:
        return have == [t for t in want if t != "15:20"]
    return False


def frame_complete(bars: pd.DataFrame, day: str, etime: str) -> tuple:
    """(ok, reason): the seed session must run 09:15..etime with no missing
    5-min bar, and the previous session must be a full 09:15..15:25 day.
    Older holes are tolerated — a full session of bars after them re-syncs
    the leg state and pivots (next flip registers the same level again)."""
    dts = pd.to_datetime(bars["dt"], utc=True).dt.tz_convert("Asia/Kolkata")
    dates = dts.dt.strftime("%Y-%m-%d")
    times = dts.dt.strftime("%H:%M")
    prior = sorted({d for d in dates.unique() if d < day})
    if prior:
        p = prior[-1]
        pt = times[dates == p].tolist()
        if not _session_times_ok(pt, _expected_times("09:15", "15:25")):
            return False, (f"previous session {p} incomplete "
                           f"({pt[-1] if pt else 'none'} of 15:25)")
    st = times[(dates == day) & (times <= etime)].tolist()
    if not _session_times_ok(st, _expected_times("09:15", etime)):
        return False, f"seed session gap (have {len(st)} of {len(_expected_times('09:15', etime))} bars to {etime})"
    return True, ""


# --------------------------------------------------------------------------- #
# check(): one seed evaluation
# --------------------------------------------------------------------------- #

def check(side: str, etime: str, bars: pd.DataFrame, day: str,
          internal_size: int = INTERNAL_SIZE,
          swing_size: int = SWING_SIZE) -> dict:
    """Evaluate a seed at `etime` on session `day`.

    `bars` is the symbol's FULL 5-min history (tz-aware IST, ascending,
    including every bar of `day` — structure needs the depth the reference
    chart has; filters reduce to yesterday+today through the seed).

    Returns {'ok', 'stage', 'why', 'event', 'ema9', 'ema15', 'vwap', 'orh15'}.
    """
    out = {"ok": False, "stage": STAGE_NO_EVENT, "why": "", "event": None,
           "ema9": math.nan, "ema15": math.nan, "vwap": math.nan,
           "orh15": math.nan}
    if bars is None or len(bars) == 0:
        out["why"] = "no bars"
        return out
    # normalize once: a concat of history (Asia/Kolkata labels) with today's
    # bars (UTC+05:30 labels) lands as object dtype — every downstream .dt
    # access needs a real datetime64 column.
    bars = bars.copy()
    bars["dt"] = pd.to_datetime(bars["dt"], utc=True).dt.tz_convert("Asia/Kolkata")
    dts = bars["dt"]
    times = dts.dt.strftime("%H:%M")
    dates = dts.dt.strftime("%Y-%m-%d")
    today_mask = dates == day
    if not today_mask.any():
        out["why"] = "no bars for day"
        return out
    if not (today_mask & (times == etime)).any():
        out["why"] = "seed bar not in frame"
        return out

    # ---- frame integrity: gap-corrupted leg windows must not be evaluated ---
    ok, reason = frame_complete(bars, day, etime)
    if not ok:
        out["stage"] = STAGE_GAP
        out["why"] = reason
        return out

    # ---- structure over the FULL frame (causal at every bar) ----------------
    events = structure_events(bars, internal_size=internal_size,
                              swing_size=swing_size, strict_na=True)
    want_dir = +1 if side == "BUY" else -1
    hit = None
    for ev in events:
        if ev["layer"] != "internal" or ev["tag"] != "CHoCH" or ev["dir"] != want_dir:
            continue
        b = pd.Timestamp(ev["bar"])
        if b.tzinfo is not None:
            b = b.tz_convert("Asia/Kolkata")
        if b.strftime("%Y-%m-%d") == day and b.strftime("%H:%M") == etime:
            hit = ev
            break
    if hit is None:
        out["why"] = "no internal CHoCH on seed bar"
        return out
    out["event"] = hit

    # ---- filters: yesterday+today basis, through the seed -------------------
    prior = sorted({d for d in dates.unique() if d < day})
    today_df = bars.loc[today_mask].reset_index(drop=True)
    yd_df = (bars.loc[dates == prior[-1]].reset_index(drop=True)
             if prior else None)
    f = _filters(etime, today_df, yd_df)
    out.update(f)
    row = bars.loc[today_mask & (times == etime)]
    close = float(row["close"].iloc[-1])
    if side == "BUY":
        fails = [n for n, v in (("EMA9", close <= f["ema9"]),
                                ("EMA15", close <= f["ema15"]),
                                ("VWAP", close <= f["vwap"]),
                                ("ORH15", close <= f["orh15"])) if v]
    else:
        fails = [n for n, v in (("EMA9", close >= f["ema9"]),
                                ("EMA15", close >= f["ema15"]),
                                ("VWAP", close >= f["vwap"]),
                                ("ORH15", close >= f["orh15"])) if v]
    if fails:
        out["stage"] = STAGE_FILTERS
        out["why"] = "close not beyond " + "/".join(fails)
        return out
    out["ok"] = True
    out["stage"] = STAGE_OK
    out["why"] = "pass"
    return out
