"""Causal, provisional M17 accumulation warnings for forming 5m candles.

This module is deliberately separate from completed-bar qualification and
backtest execution. A watch is anchored to completed candles only. A trigger
uses that anchor plus the current forming row and an explicitly labelled
elapsed-time volume projection; it never claims an entry or consumes a cap.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import math

import pandas as pd

from .config import StrategyConfig, build_early_escalation_config
from .daily import BAR_COLUMNS, merge_intraday_bars
from .hybrid_sl import apply_hybrid_sl_cap
from .indicators import qualify_signals
from .models import Signal
from .scanner import prepare_scan_features


class AccumulationError(ValueError):
    """A forming observation is stale, malformed, or inconsistent with its watch."""


@dataclass(frozen=True)
class AccumulationWatch:
    """A selective completed-base anchor for one following forming candle."""

    symbol: str
    timeframe: str
    anchor_timestamp: datetime
    forming_timestamp: datetime
    previous_high: float
    base_high: float
    breakout_line: float
    session_high_line: float
    trigger_line: float
    base_range_pct: float
    coil_spread_pct: float
    breakout_distance_pct: float


@dataclass(frozen=True)
class AccumulationTrigger:
    """A non-authoritative forming observation with explicit volume projection."""

    signal: Signal
    watch: AccumulationWatch
    setup_timestamp: datetime
    forming_timestamp: datetime
    observed_at: datetime
    elapsed_seconds: float
    observed_close: float
    observed_volume: float
    projected_volume: float
    projected_rvol: float
    projected_turnover_cr: float


def _timestamp(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("Asia/Kolkata").tz_localize(None)
    return ts


def _finite(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def accumulation_event_key(symbol: str, timeframe: str, day) -> str:
    """One provisional accumulation warning per symbol/timeframe/day."""

    return f"ACCUMULATION|{symbol.upper()}|{str(timeframe).lower()}|{_timestamp(day).date().isoformat()}"


def _exact_early_context(context: dict | None, config: StrategyConfig) -> bool:
    """Apply Early's completed-history gates without Core's fail-open fallback."""

    if not context or context.get("avg_daily_turnover_source") != "intraday-sum":
        return False
    raw_history = context.get("history_days")
    if raw_history is None or isinstance(raw_history, bool):
        return False
    try:
        history_days = int(raw_history)
        numeric_history = float(raw_history)
    except (TypeError, ValueError, OverflowError):
        return False
    if history_days < 1 or history_days != numeric_history:
        return False
    if history_days < 6:
        return True
    early = build_early_escalation_config(config)
    pdr = _finite(context.get("prev_day_range_pct"))
    if early.min_prev_day_range_pct is not None and (
        pdr is None or pdr < float(early.min_prev_day_range_pct)
    ):
        return False
    dry5 = _finite(context.get("prior_vol_dry_ratio"))
    dry3 = _finite(context.get("prior_vol_dry_ratio_3d"))
    available = [value for value in (dry5, dry3) if value is not None]
    if early.max_prior_vol_ratio is not None:
        if not available or min(available) > float(early.max_prior_vol_ratio):
            return False
    adt = _finite(context.get("avg_daily_turnover_cr"))
    if early.max_avg_daily_turnover_cr is not None and (
        adt is None or adt > float(early.max_avg_daily_turnover_cr)
    ):
        return False
    return True


def build_accumulation_watch(
    closed: pd.DataFrame,
    features: pd.DataFrame,
    config: StrategyConfig,
    *,
    daily_context: dict | None,
    forming_timestamp: datetime,
) -> AccumulationWatch | None:
    """Return a watch only when the latest completed bar is a tight, nearby base."""

    if not getattr(config, "enable_early_escalation_track", False) or closed.empty or features.empty:
        return None
    if not _exact_early_context(daily_context, config):
        return None
    symbols = closed["symbol"].astype(str).str.strip().str.upper().unique()
    timeframes = closed["timeframe"].astype(str).str.strip().str.lower().unique()
    if len(symbols) != 1 or len(timeframes) != 1 or timeframes[0] != "5m":
        raise AccumulationError("accumulation history must contain one symbol and 5m timeframe")
    closed = closed.sort_values("timestamp").reset_index(drop=True)
    anchor = _timestamp(closed["timestamp"].iloc[-1])
    forming = _timestamp(forming_timestamp)
    if forming != anchor + pd.Timedelta(minutes=5) or forming.date() != anchor.date():
        return None
    if _timestamp(features["timestamp"].iloc[-1]) != anchor:
        raise AccumulationError("feature anchor does not match the latest completed candle")
    if str(closed["timeframe"].iloc[-1]).lower() != "5m":
        return None
    clock = forming.strftime("%H:%M")
    if config.entry_start_time and clock < config.entry_start_time:
        return None
    if config.entry_end_time and clock > config.entry_end_time:
        return None
    if getattr(config, "skip_lunch_window", False) and "12:30" <= clock < "13:30":
        return None

    early = build_early_escalation_config(config)
    lookback = max(3, int(config.breakout_lookback))
    base = closed.tail(lookback)
    if len(base) != lookback:
        return None
    latest = closed.iloc[-1]
    feature_row = features.iloc[-1]
    # The warning is for the FIRST forming ignition/accumulation bar after a
    # quiet base, not a later bar after volume/price expansion already completed.
    anchor_rvol = _finite(feature_row.get("rvol"))
    anchor_accel = _finite(feature_row.get("vol_accel_ratio"))
    anchor_atr_mult = _finite(feature_row.get("atr_mult"))
    # Below every current-bar RVOL threshold also proves that neither
    # authoritative track qualified on the anchor, without rescanning history.
    quiet_rvol_ceiling = min(
        float(early.prev_bar_min_rvol),
        float(config.rvol_threshold),
        float(early.rvol_threshold),
    )
    if not math.isfinite(quiet_rvol_ceiling) or quiet_rvol_ceiling <= 0:
        raise AccumulationError("accumulation quiet-base RVOL ceiling must be finite and positive")
    if anchor_rvol is None or anchor_rvol >= quiet_rvol_ceiling:
        return None
    if anchor_accel is None or anchor_accel >= float(early.min_vol_accel_ratio):
        return None
    if early.min_atr_mult and (
        anchor_atr_mult is None or anchor_atr_mult >= float(early.min_atr_mult)
    ):
        return None
    close = _finite(latest["close"])
    previous_high = _finite(latest["high"])
    base_high = _finite(base["high"].max())
    base_low = _finite(base["low"].min())
    if close is None or close < float(config.min_close) or previous_high is None or base_high is None or base_low is None:
        return None
    if min(close, previous_high, base_high, base_low) <= 0:
        return None

    breakout_line = base_high * (1.0 + float(early.breakout_buffer_pct))
    session = closed[pd.to_datetime(closed["timestamp"]).dt.date == anchor.date()]
    exclude_until = str(early.session_high_exclude_open_until or "09:30")
    session = session[pd.to_datetime(session["timestamp"]).dt.strftime("%H:%M") >= exclude_until]
    if session.empty:
        return None
    session_high = _finite(session["high"].max())
    if session_high is None or session_high <= 0:
        return None
    session_buffer = early.session_high_buffer_pct
    if session_buffer is None:
        session_buffer = early.breakout_buffer_pct
    session_high_line = session_high * (1.0 + float(session_buffer))
    trigger_line = max(previous_high, breakout_line, session_high_line)
    distance = (trigger_line - close) / close
    max_distance = _finite(getattr(config, "accumulation_max_breakout_distance_pct", 0.02))
    if max_distance is None or max_distance < 0:
        raise AccumulationError("accumulation maximum breakout distance must be finite and non-negative")
    if not math.isfinite(distance) or distance < 0 or distance > max_distance:
        return None

    base_range = (base_high - base_low) / close
    max_base_range = _finite(getattr(config, "accumulation_max_base_range_pct", 0.03))
    if max_base_range is None or max_base_range <= 0:
        raise AccumulationError("accumulation maximum base range must be finite and positive")
    if not math.isfinite(base_range) or not 0 < base_range <= max_base_range:
        return None
    coil_values = [_finite(feature_row.get(name)) for name in ("ema9", "ema15", "vwap")]
    if any(value is None or value <= 0 for value in coil_values):
        return None
    coil_spread = (max(coil_values) - min(coil_values)) / close
    max_coil = early.max_coil_spread_pct
    if max_coil is not None and (not math.isfinite(coil_spread) or coil_spread > float(max_coil)):
        return None

    return AccumulationWatch(
        symbol=str(latest["symbol"]).strip().upper(),
        timeframe="5m",
        anchor_timestamp=anchor.to_pydatetime(),
        forming_timestamp=forming.to_pydatetime(),
        previous_high=previous_high,
        base_high=base_high,
        breakout_line=breakout_line,
        session_high_line=session_high_line,
        trigger_line=trigger_line,
        base_range_pct=base_range,
        coil_spread_pct=coil_spread,
        breakout_distance_pct=distance,
    )


def select_accumulation_watches(watches, limit: int) -> list[AccumulationWatch]:
    """Deterministically bound best-effort polling without changing entry scans."""

    limit = int(limit)
    if limit < 1:
        raise ValueError("accumulation watch limit must be positive")
    ordered = sorted(
        watches,
        key=lambda watch: (
            watch.breakout_distance_pct,
            watch.base_range_pct,
            watch.coil_spread_pct,
            watch.symbol,
            watch.forming_timestamp,
        ),
    )
    return ordered[:limit]


def _forming_frame(row) -> pd.DataFrame:
    if isinstance(row, pd.DataFrame):
        if len(row) != 1:
            raise AccumulationError("expected exactly one forming candle")
        row = row.iloc[0]
    try:
        return pd.DataFrame([{column: row[column] for column in BAR_COLUMNS}])
    except Exception as exc:
        raise AccumulationError(f"incomplete forming candle: {exc}") from exc


def observe_accumulation_trigger(
    closed: pd.DataFrame,
    forming_bar,
    config: StrategyConfig,
    *,
    watch: AccumulationWatch,
    daily_context: dict | None,
    observed_at: datetime,
    min_elapsed_seconds: float | None = None,
) -> AccumulationTrigger | None:
    """Evaluate one forming row without using any future candle or final close."""

    observed = _timestamp(observed_at)
    forming = _timestamp(watch.forming_timestamp)
    anchor = _timestamp(watch.anchor_timestamp)
    elapsed = (observed - forming).total_seconds()
    minimum = float(
        getattr(config, "accumulation_min_elapsed_seconds", 60.0)
        if min_elapsed_seconds is None
        else min_elapsed_seconds
    )
    if not math.isfinite(minimum) or not 0 < minimum < 300:
        raise AccumulationError("accumulation minimum elapsed seconds must be in (0, 300)")
    if elapsed < 0 or elapsed >= 300:
        raise AccumulationError("accumulation observation is outside the forming candle")
    if elapsed < minimum:
        return None
    if str(getattr(config, "volume_baseline_mode", "sma")).lower().strip() == "sma_inclusive":
        raise AccumulationError("accumulation projection requires a prior-only volume baseline")
    if closed.empty or _timestamp(closed["timestamp"].max()) != anchor:
        raise AccumulationError("accumulation watch anchor is not the latest completed candle")
    anchor_rows = closed[pd.to_datetime(closed["timestamp"]) == anchor]
    if len(anchor_rows) != 1:
        raise AccumulationError("accumulation watch anchor is missing or duplicated")
    anchor_row = anchor_rows.iloc[0]
    if (
        str(anchor_row["symbol"]).strip().upper() != watch.symbol
        or str(anchor_row["timeframe"]).strip().lower() != "5m"
    ):
        raise AccumulationError("accumulation watch anchor symbol/timeframe does not match")
    if forming != anchor + pd.Timedelta(minutes=5) or forming.date() != anchor.date():
        raise AccumulationError("accumulation watch timestamps are not consecutive")

    frame = _forming_frame(forming_bar)
    if _timestamp(frame["timestamp"].iloc[0]) != forming:
        raise AccumulationError("forming candle timestamp does not match the watch")
    if (
        str(frame["symbol"].iloc[0]).strip().upper() != watch.symbol
        or str(frame["timeframe"].iloc[0]).strip().lower() != "5m"
    ):
        raise AccumulationError("forming candle symbol/timeframe does not match the watch")
    values = frame[["open", "high", "low", "close", "volume"]].iloc[0]
    numeric = [_finite(value) for value in values]
    if any(value is None for value in numeric):
        raise AccumulationError("non-finite forming OHLCV")
    open_px, high, low, close, volume = numeric
    if min(open_px, high, low, close) <= 0 or volume < 0:
        raise AccumulationError("invalid forming OHLCV")
    if high < max(open_px, close, low) or low > min(open_px, close):
        raise AccumulationError("invalid forming candle price ordering")

    merged = merge_intraday_bars(closed, frame)
    features = prepare_scan_features(merged, config, daily_context=daily_context)
    if features.empty or _timestamp(features["timestamp"].iloc[-1]) != forming:
        raise AccumulationError("forming candle could not be evaluated causally")
    current = features.iloc[-1]
    current_previous_high = _finite(current.get("prev_bar_high"))
    current_base_high = _finite(current.get("prior_range_high"))
    if current_previous_high is None or not math.isclose(
        current_previous_high, watch.previous_high, rel_tol=0, abs_tol=1e-9
    ):
        raise AccumulationError("forming history does not match the watch anchor")
    if current_base_high is None or not math.isclose(
        current_base_high, watch.base_high, rel_tol=0, abs_tol=1e-9
    ):
        raise AccumulationError("forming breakout base does not match the watch anchor")

    fraction = elapsed / 300.0
    projected_volume = volume / fraction
    if not math.isfinite(projected_volume):
        raise AccumulationError("non-finite projected forming volume")
    baseline = _finite(current.get("volume_baseline"))
    previous_volume = _finite(current.get("prev_bar_vol"))
    if baseline is None or baseline <= 0 or previous_volume is None or previous_volume <= 0:
        return None
    projected_rvol = projected_volume / baseline
    projected_accel = projected_volume / previous_volume
    projected_turnover = projected_volume * close
    if not all(math.isfinite(value) for value in (projected_rvol, projected_accel, projected_turnover)):
        raise AccumulationError("non-finite projected forming qualification value")
    recent_daily = _finite(current.get("recent_daily_vol"))
    baseline_daily = _finite(current.get("baseline_daily_vol"))

    # Qualify a copy with projected full-bar volume fields. Raw OHLC and all
    # lagged price/history features remain the actual observations at this time.
    projected = features.copy()
    idx = projected.index[-1]
    projected.at[idx, "volume"] = projected_volume
    projected.at[idx, "rvol"] = projected_rvol
    projected.at[idx, "turnover"] = projected_turnover
    projected.at[idx, "vol_accel_ratio"] = projected_accel
    current_local_rvol = _finite(current.get("local_rvol"))
    projected_local_rvol = (
        current_local_rvol / fraction if current_local_rvol is not None else float("nan")
    )
    if current_local_rvol is not None and not math.isfinite(projected_local_rvol):
        raise AccumulationError("non-finite projected local RVOL")
    projected.at[idx, "local_rvol"] = projected_local_rvol
    projected_recent_ratio = (
        projected_volume / recent_daily if recent_daily is not None and recent_daily > 0 else None
    )
    projected_baseline_ratio = (
        projected_volume / baseline_daily if baseline_daily is not None and baseline_daily > 0 else None
    )
    if any(
        value is not None and not math.isfinite(value)
        for value in (projected_recent_ratio, projected_baseline_ratio)
    ):
        raise AccumulationError("non-finite projected daily-volume ratio")
    if projected_recent_ratio is not None:
        projected.at[idx, "bar_vol_pct_of_recent_daily"] = projected_recent_ratio
    if projected_baseline_ratio is not None:
        projected.at[idx, "bar_vol_pct_of_daily"] = projected_baseline_ratio

    early = build_early_escalation_config(config)
    # The authoritative two-bar rule requires the previous bar already to have
    # RVOL >= 5. This earlier warning intentionally replaces only that confirmation
    # requirement with a tight completed base plus current projected expansion.
    warning_config = replace(early, require_two_bar_escalation=False)
    if not bool(qualify_signals(projected, warning_config).iloc[-1]):
        return None
    # Disabling two-bar escalation must not silently drop these Early gates;
    # only the previous bar's minimum-RVOL ignition requirement is replaced.
    if not bool(current.get("same_session_prev", False)):
        return None
    if early.require_prev_above_vwap and not bool(current.get("prev_above_vwap", False)):
        return None
    if early.require_prev_above_all3 and not bool(current.get("prev_above_all3", False)):
        return None
    if (
        close <= watch.previous_high
        or close <= watch.breakout_line
        or close <= watch.session_high_line
        or projected_accel < float(early.min_vol_accel_ratio)
    ):
        return None

    structural_stop = low * (1.0 - float(config.sl_buffer_pct))
    structural_risk = close - structural_stop
    if structural_risk <= 0:
        return None
    structural_risk_pct = structural_risk / close
    if config.enforce_entry_risk_cap and structural_risk_pct > float(early.max_risk_pct):
        return None
    stop, cap_applied = apply_hybrid_sl_cap(close, structural_stop, config.hybrid_sl_risk_pct)
    risk = close - stop
    if risk <= 0:
        return None
    be_r = config.be_trigger_r
    trail_r = getattr(config, "trail_trigger_r", None)
    dry5 = _finite(current.get("prior_vol_dry_ratio"))
    dry3 = _finite(current.get("prior_vol_dry_ratio_3d"))
    dry_values = [value for value in (dry5, dry3) if value is not None]
    signal = Signal(
        symbol=watch.symbol,
        timeframe="5m",
        timestamp=forming.to_pydatetime(),
        close=close,
        volume=volume,
        relative_volume=projected_rvol,
        breakout_line=watch.breakout_line,
        vwap=float(current["vwap"]),
        atr=_finite(current.get("atr")),
        track="accumulation_forming",
        open=open_px,
        high=high,
        low=low,
        entry_price=close,
        stop_price=stop,
        tp1_price=close + float(config.tp1_rr) * risk,
        be_price=close + float(be_r) * risk if be_r is not None and be_r > 0 else None,
        trail_arm_price=close + float(trail_r) * risk if trail_r is not None else None,
        momentum_target_price=close + float(getattr(config, "momentum_min_r", 1.0)) * risk,
        risk_pct=risk / close,
        structural_stop_price=structural_stop,
        structural_risk_pct=structural_risk_pct,
        hybrid_sl_risk_pct=config.hybrid_sl_risk_pct,
        sl_cap_applied=cap_applied,
        turnover_cr=projected_turnover / 1e7,
        body_pct=_finite(current.get("body_pct")),
        body_to_range=_finite(current.get("body_to_range")),
        atr_mult=_finite(current.get("atr_mult")),
        vwap_ext_pct=(close - float(current["vwap"])) / float(current["vwap"]),
        dry_ratio=min(dry_values) if dry_values else None,
        bar_vol_pct_of_5d_daily=projected_recent_ratio,
        prev_day_range_pct=_finite(current.get("prev_day_range_pct")),
        prior_10d_return_pct=_finite(current.get("prior_10d_return_pct")),
        ema9=_finite(current.get("ema9")),
    )
    return AccumulationTrigger(
        signal=signal,
        watch=watch,
        setup_timestamp=anchor.to_pydatetime(),
        forming_timestamp=forming.to_pydatetime(),
        observed_at=observed.to_pydatetime(),
        elapsed_seconds=elapsed,
        observed_close=close,
        observed_volume=volume,
        projected_volume=projected_volume,
        projected_rvol=projected_rvol,
        projected_turnover_cr=projected_turnover / 1e7,
    )
