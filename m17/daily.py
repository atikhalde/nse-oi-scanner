"""Completed-session context and rolling-bar helpers for the pinned M17 engine.

Today's incomplete daily bar is always excluded.  Daily bars are useful for a
first-pass work filter, but their close*volume turnover is only an
approximation of the engine's sum of intraday bar turnovers.  When intraday
history is available, ``compute_daily_context_from_intraday_bars`` supplies the
same session aggregation and turnover definition as ``indicators.py``.
The pre-filter never selects the universe and never reads a local symbol list.
"""
from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd

from .config import StrategyConfig, build_early_escalation_config

BAR_COLUMNS = ["timestamp", "symbol", "timeframe", "open", "high", "low", "close", "volume"]


def compute_daily_context_from_daily_bars(
    daily_bars: pd.DataFrame,
    today: date,
    config: StrategyConfig,
) -> dict[str, Any] | None:
    """Compute no-lookahead context from completed sessions before ``today``."""

    if daily_bars is None or len(daily_bars) == 0:
        return None
    df = daily_bars.copy()
    df["session"] = pd.to_datetime(df["timestamp"]).dt.date
    df = (
        df[df["session"] < today]
        .sort_values("session")
        .drop_duplicates(subset=["session"], keep="last")
        .reset_index(drop=True)
    )
    n = len(df)
    if n < 5:
        return None

    vols = pd.to_numeric(df["volume"], errors="coerce").to_numpy(dtype=float)
    closes = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
    highs = pd.to_numeric(df["high"], errors="coerce").to_numpy(dtype=float)
    lows = pd.to_numeric(df["low"], errors="coerce").to_numpy(dtype=float)
    if not all(np.isfinite(values).all() for values in (vols, closes, highs, lows)):
        raise ValueError("non-finite OHLCV in daily context")
    if (vols < 0).any() or (closes <= 0).any() or (highs < lows).any():
        raise ValueError("invalid OHLCV in daily context")
    # Yahoo's 1d bars do not carry the sum of each 5m bar's close*volume.
    # Accept an explicit session_turnover column when intraday aggregation
    # provides it; otherwise retain the target's daily-bar approximation and
    # mark it so the work pre-filter does not treat it as exact.
    if "session_turnover" in df.columns:
        turns = pd.to_numeric(df["session_turnover"], errors="coerce").to_numpy(dtype=float)
        turnover_source = "intraday-sum"
    else:
        turns = closes * vols
        turnover_source = "daily-close-approximation"
    if not np.isfinite(turns).all():
        raise ValueError("non-finite daily turnover in M17 context")

    dry_days = max(1, int(config.dry_days))
    dry_base_days = max(dry_days + 1, int(config.dry_baseline_days))
    rec_5d = float(np.mean(vols[-dry_days:])) if n >= min(2, dry_days) else np.nan
    rec_3d = float(np.mean(vols[-3:])) if n >= 2 else np.nan
    base_20d = float(np.mean(vols[-dry_base_days:])) if n >= min(5, dry_base_days) else np.nan
    dry_5d = rec_5d / base_20d if base_20d and not math.isnan(base_20d) and base_20d > 0 else None
    dry_3d = rec_3d / base_20d if base_20d and not math.isnan(base_20d) and base_20d > 0 else None
    adt_cr = float(np.mean(turns[-dry_base_days:]) / 1e7) if n >= min(5, dry_base_days) else None

    last_close = float(closes[-1])
    prev_day_range_pct = float((highs[-1] - lows[-1]) / last_close) if last_close > 0 else None
    prior_5d_ret = float((closes[-1] - closes[-6]) / closes[-6]) if n >= 6 and closes[-6] > 0 else None
    prior_10d_ret = float((closes[-1] - closes[-11]) / closes[-11]) if n >= 11 and closes[-11] > 0 else None
    close_s = pd.Series(closes)
    ema10 = float(close_s.ewm(span=10, adjust=False).mean().iloc[-1])
    ema20 = float(close_s.ewm(span=20, adjust=False).mean().iloc[-1])
    win20_hi = float(np.max(highs[-20:])) if n >= 10 else np.nan
    win20_lo = float(np.min(lows[-20:])) if n >= 10 else np.nan
    pos_20 = (
        float((last_close - win20_lo) / (win20_hi - win20_lo))
        if not math.isnan(win20_hi) and win20_hi > win20_lo
        else None
    )
    return {
        "history_days": n + 1,
        "last_close": last_close,
        "recent_daily_vol": rec_5d,
        "baseline_daily_vol": base_20d,
        "prior_vol_dry_ratio": dry_5d,
        "prior_vol_dry_ratio_3d": dry_3d,
        "avg_daily_turnover_cr": adt_cr,
        "avg_daily_turnover_source": turnover_source,
        "prev_day_range_pct": prev_day_range_pct,
        "prior_5d_return_pct": prior_5d_ret,
        "prior_10d_return_pct": prior_10d_ret,
        "daily_ema10_above_20": bool(ema10 >= ema20),
        "pos_in_20d_range": pos_20,
    }


def compute_daily_context_from_intraday_bars(
    intraday_bars: pd.DataFrame,
    today: date,
    config: StrategyConfig,
) -> dict[str, Any] | None:
    """Build completed-session context using the engine's exact aggregation.

    ``indicators.py`` defines session turnover as the sum of each intraday
    bar's ``close * volume``, not the daily close times daily volume.  This
    helper performs that aggregation before applying the same no-lookahead
    context calculations.  Only sessions strictly before ``today`` are used;
    a partially formed current session can therefore never leak into a signal.
    """

    if intraday_bars is None or len(intraday_bars) == 0:
        return None
    required = {"timestamp", "symbol", "open", "high", "low", "close", "volume"}
    missing = required - set(intraday_bars.columns)
    if missing:
        raise ValueError(f"intraday context is missing columns: {', '.join(sorted(missing))}")
    work = intraday_bars.copy()
    if work["symbol"].astype(str).str.upper().str.strip().nunique() != 1:
        raise ValueError("intraday context must contain exactly one symbol")
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")
    if work["timestamp"].isna().any():
        raise ValueError("invalid timestamp in intraday context")
    for col in ("open", "high", "low", "close", "volume"):
        work[col] = pd.to_numeric(work[col], errors="coerce")
    values = work[["open", "high", "low", "close", "volume"]].to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("non-finite OHLCV in intraday context")
    work = work[
        (work["volume"] >= 0)
        & (work["open"] > 0)
        & (work["close"] > 0)
        & (work["high"] >= work[["open", "close", "low"]].max(axis=1))
        & (work["low"] <= work[["open", "close"]].min(axis=1))
    ]
    work["session"] = work["timestamp"].dt.date
    work = work[work["session"] < today].sort_values("timestamp")
    if work.empty:
        return None
    work["session_turnover"] = work["close"] * work["volume"]
    daily = (
        work.groupby("session", sort=True, as_index=False)
        .agg(
            timestamp=("timestamp", "last"),
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
            session_turnover=("session_turnover", "sum"),
        )
    )
    return compute_daily_context_from_daily_bars(daily, today, config)


def is_daily_eligible(
    ctx: dict[str, Any] | None,
    config: StrategyConfig,
    *,
    exact_turnover: bool = False,
) -> bool:
    """Return a conservative work-filter result, not a final entry decision.

    A prior close cannot safely exclude a stock: an overnight gap can move it
    above ``min_close``.  Daily-bar turnover is also not the engine's intraday
    turnover sum, so that approximate value is not used to discard Early
    candidates.  Final qualification still runs on every intraday bar with
    the exact context when history is available.

    Once intraday history has rebuilt the context, ``exact_turnover=True`` may
    also apply the Early ADT cap.  This is safe only for an ``intraday-sum``
    context with the same history depth that activates the engine's ADT gate;
    approximate or shallow contexts remain fail-open.  Core eligibility is
    always evaluated independently, so an Early-only rejection never removes a
    symbol that can still produce a Core setup.
    """

    if ctx is None:
        return False
    # Do not use last_close < min_close*0.80 here.  Gaps are unbounded, so
    # that target-era shortcut can discard a valid current-bar entry.
    early_cfg = build_early_escalation_config(config) if config.enable_early_escalation_track else None
    try:
        history_days = int(ctx.get("history_days") or 0)
    except (TypeError, ValueError):
        history_days = 0
    # Match qualify_signals: PDR/dryness/ADT activate at six sessions, while
    # Core's prior-10d return and daily-trend gates wait for twelve.  A shallow
    # history must remain fail-open rather than acquiring a stricter live rule.
    has_multiday_hist = history_days >= 6
    has_12d_hist = history_days >= 12

    core_ok = True
    if has_multiday_hist and config.min_prev_day_range_pct is not None and config.min_prev_day_range_pct > 0:
        pdr = ctx.get("prev_day_range_pct")
        if pdr is None or pdr < config.min_prev_day_range_pct:
            core_ok = False
    if has_multiday_hist and core_ok and config.max_prior_vol_ratio is not None and config.max_prior_vol_ratio > 0:
        d5 = ctx.get("prior_vol_dry_ratio")
        if d5 is None or d5 > config.max_prior_vol_ratio:
            core_ok = False
    if has_12d_hist and core_ok and config.min_prior_10d_return_pct is not None:
        r10 = ctx.get("prior_10d_return_pct")
        if r10 is not None and r10 < config.min_prior_10d_return_pct:
            core_ok = False

    early_ok = False
    if early_cfg is not None:
        early_ok = True
        if has_multiday_hist and early_cfg.min_prev_day_range_pct is not None and early_cfg.min_prev_day_range_pct > 0:
            pdr = ctx.get("prev_day_range_pct")
            if pdr is None or pdr < early_cfg.min_prev_day_range_pct:
                early_ok = False
        if has_multiday_hist and early_ok and early_cfg.max_prior_vol_ratio is not None and early_cfg.max_prior_vol_ratio > 0:
            d5 = ctx.get("prior_vol_dry_ratio")
            d3 = ctx.get("prior_vol_dry_ratio_3d")
            eff = min(d5, d3) if d5 is not None and d3 is not None else (d5 if d5 is not None else d3)
            if eff is None or eff > early_cfg.max_prior_vol_ratio:
                early_ok = False
        # ADT is deliberately not a pre-filter rejection for an approximate
        # daily close*volume value: it can be on either side of the Early cap.
        # After exact intraday aggregation, however, the same completed-session
        # value used by qualify_signals can safely reduce live work.
        max_adt = early_cfg.max_avg_daily_turnover_cr
        if early_ok and exact_turnover and has_multiday_hist and max_adt is not None and max_adt > 0:
            exact_source = ctx.get("avg_daily_turnover_source") == "intraday-sum"
            if exact_source:
                adt = ctx.get("avg_daily_turnover_cr")
                try:
                    exact_adt_invalid = adt is None or not math.isfinite(float(adt)) or float(adt) > max_adt
                except (TypeError, ValueError):
                    exact_adt_invalid = True
                if exact_adt_invalid:
                    early_ok = False
    return core_ok or early_ok


def merge_intraday_bars(
    existing: pd.DataFrame | None,
    incoming: pd.DataFrame | None,
    max_rows: int = 500,
) -> pd.DataFrame:
    """Merge normalized candle-start bars without duplicating timestamps."""

    frames = [x for x in (existing, incoming) if x is not None and len(x) > 0]
    if not frames:
        return pd.DataFrame(columns=BAR_COLUMNS)
    out = frames[0].copy() if len(frames) == 1 else pd.concat(frames, ignore_index=True)
    out = (
        out.drop_duplicates(subset=["timestamp"], keep="last")
        .sort_values("timestamp")
        .tail(max_rows)
        .reset_index(drop=True)
    )
    return out


def completed_bars(bars: pd.DataFrame, now: datetime, interval_minutes: int = 5) -> pd.DataFrame:
    """Drop forming/future candles using candle-start timestamps."""

    if bars is None or len(bars) == 0:
        return pd.DataFrame(columns=BAR_COLUMNS)
    cutoff = pd.Timestamp(now) - pd.Timedelta(minutes=interval_minutes)
    out = bars[pd.to_datetime(bars["timestamp"]) <= cutoff]
    return out.reset_index(drop=True)


def require_expected_bar(
    bars: pd.DataFrame,
    expected: datetime,
    now: datetime,
    interval_minutes: int = 5,
) -> pd.DataFrame:
    """Fail closed unless the exact expected completed candle is present.

    The returned frame is truncated at ``expected`` so a delayed response can
    never leak a later candle into the signal calculation.
    """

    expected_ts = pd.Timestamp(expected)
    now_ts = pd.Timestamp(now)
    if expected_ts + pd.Timedelta(minutes=interval_minutes) > now_ts:
        raise ValueError(f"expected bar is still forming: {expected_ts.isoformat()}")
    if bars is None or len(bars) == 0:
        raise ValueError("empty bar response")
    out = bars[pd.to_datetime(bars["timestamp"]) <= expected_ts].copy()
    timestamps = set(pd.to_datetime(out["timestamp"]))
    if expected_ts not in timestamps:
        latest = pd.to_datetime(bars["timestamp"]).max()
        raise ValueError(
            f"stale/missing completed bar expected={expected_ts.isoformat()} latest={latest.isoformat()}"
        )
    row = out[pd.to_datetime(out["timestamp"]) == expected_ts]
    if len(row) != 1:
        raise ValueError(f"duplicate/incomplete expected bar: {expected_ts.isoformat()}")
    values = row[["open", "high", "low", "close", "volume"]].iloc[0]
    if not np.isfinite(values.to_numpy(dtype=float)).all():
        raise ValueError(f"non-finite expected bar: {expected_ts.isoformat()}")
    return out.sort_values("timestamp").reset_index(drop=True)
