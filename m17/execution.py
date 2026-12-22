"""M17 live-entry adaptations with explicit aff64e0 backtest parity rules."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import math

import pandas as pd

from .config import StrategyConfig
from .hybrid_sl import apply_hybrid_sl_cap, validate_hybrid_sl_risk_pct
from .models import Signal


class ConfirmationError(ValueError):
    """A core setup did not produce a valid next-bar confirm-high entry."""


@dataclass(frozen=True)
class IntrabarTrigger:
    """Provisional forming-candle observation; never an entry or cap claim."""

    signal: Signal
    setup_timestamp: datetime
    forming_timestamp: datetime
    observed_at: datetime
    observed_high: float
    setup_high: float


def _timestamp(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("Asia/Kolkata").tz_localize(None)
    return ts


def _core_signal_for_bar(
    setup: Signal,
    row,
    config: StrategyConfig,
    *,
    interval_minutes: int,
    observed_at=None,
) -> Signal:
    """Shared Core numeric rules for completed and explicitly forming adapters."""

    if setup.track != "core_confirm_high" or config.entry_mode != "confirm_high":
        raise ConfirmationError("not a core confirm-high setup")
    if config.sl_mode != "candle_low":
        raise ConfirmationError("M17 F19 live parity supports candle_low stops only")
    hybrid_cap = validate_hybrid_sl_risk_pct(getattr(config, "hybrid_sl_risk_pct", None))

    entry_ts = _timestamp(row["timestamp"] if "timestamp" in row else row["dt"])
    setup_ts = _timestamp(setup.timestamp)
    expected_ts = setup_ts + pd.Timedelta(minutes=interval_minutes)
    if entry_ts != expected_ts:
        raise ConfirmationError(
            f"stale confirmation bar: setup={setup_ts.isoformat()} bar={entry_ts.isoformat()} expected={expected_ts.isoformat()}"
        )
    if observed_at is not None:
        observed_ts = _timestamp(observed_at)
        if observed_ts < entry_ts or observed_ts >= entry_ts + pd.Timedelta(minutes=interval_minutes):
            raise ConfirmationError("Core trigger observation is outside the forming candle")

    sig_high = float(setup.high if setup.high is not None else setup.entry_price or setup.close)
    sig_low = float(setup.low if setup.low is not None else setup.stop_price)
    next_open = float(row["open"])
    next_high = float(row["high"])
    next_low = float(row["low"])
    next_close = float(row["close"])
    next_volume = float(row["volume"])
    values = (sig_high, sig_low, next_open, next_high, next_low, next_close, next_volume)
    if not all(math.isfinite(value) for value in values):
        raise ConfirmationError("non-finite Core setup/confirming OHLCV")
    if sig_high <= 0 or sig_low <= 0 or next_open <= 0 or next_close <= 0 or next_volume < 0:
        raise ConfirmationError("invalid Core setup/confirming OHLCV")
    if next_high < max(next_open, next_close, next_low) or next_low > min(next_open, next_close):
        raise ConfirmationError("invalid Core confirming candle price ordering")
    if next_high <= sig_high:
        raise ConfirmationError("next bar did not break the signal high")
    if next_open > sig_high * 1.02:
        raise ConfirmationError("next open gap exceeds 102% of signal high")

    entry_price = max(next_open, sig_high)
    structural_stop_price = sig_low * (1.0 - float(config.sl_buffer_pct))
    structural_risk = entry_price - structural_stop_price
    if entry_price <= 0 or structural_risk <= 0:
        raise ConfirmationError("non-positive structural entry risk")
    structural_risk_pct = structural_risk / entry_price
    # Never let the hybrid cap rescue a trade rejected by the existing rule.
    if config.enforce_entry_risk_cap and config.max_risk_pct is not None:
        if structural_risk_pct > config.max_risk_pct:
            raise ConfirmationError("actual-fill structural risk exceeds max_risk_pct")

    stop_price, sl_cap_applied = apply_hybrid_sl_cap(entry_price, structural_stop_price, hybrid_cap)
    risk = entry_price - stop_price
    if risk <= 0:
        raise ConfirmationError("non-positive final entry risk")
    risk_pct = risk / entry_price
    tp1_price = entry_price + float(config.tp1_rr) * risk
    be_price = (
        entry_price + float(config.be_trigger_r) * risk
        if config.be_trigger_r is not None and config.be_trigger_r > 0
        else None
    )
    trail_trigger_r = getattr(config, "trail_trigger_r", None)
    trail_arm_price = (
        entry_price + float(trail_trigger_r) * risk if trail_trigger_r is not None else None
    )
    momentum_target_price = entry_price + float(getattr(config, "momentum_min_r", 1.0)) * risk
    return replace(
        setup,
        timestamp=entry_ts.to_pydatetime(),
        close=next_close,
        volume=next_volume,
        open=next_open,
        high=next_high,
        low=next_low,
        entry_price=entry_price,
        stop_price=stop_price,
        tp1_price=tp1_price,
        be_price=be_price,
        trail_arm_price=trail_arm_price,
        momentum_target_price=momentum_target_price,
        risk_pct=risk_pct,
        structural_stop_price=structural_stop_price,
        structural_risk_pct=structural_risk_pct,
        hybrid_sl_risk_pct=hybrid_cap,
        sl_cap_applied=sl_cap_applied,
        track="core_confirm_high",
    )


def confirm_core_signal(
    setup: Signal,
    confirming_bar,
    config: StrategyConfig,
    *,
    interval_minutes: int = 5,
) -> Signal:
    """Return an entry only from the exact next **completed** confirming bar.

    The runner's completed-bar guard must supply ``confirming_bar``. The next
    high must be strictly above the signal high; an open above 102% of that high
    rejects the trade; fill is ``max(next_open, signal_high)``. Structural
    actual-fill risk is checked before the optional hybrid cap. The returned
    timestamp is the confirming candle's start, matching backtest entry_time.

    Exits start at ``entry_idx + 1`` in the pinned backtest. M17 remains
    entry-alert-only and places no orders.
    """

    return _core_signal_for_bar(
        setup,
        confirming_bar,
        config,
        interval_minutes=interval_minutes,
    )


def observe_core_trigger(
    setup: Signal,
    forming_bar,
    config: StrategyConfig,
    *,
    observed_at: datetime,
    interval_minutes: int = 5,
) -> IntrabarTrigger:
    """Observe a Core break on a forming bar without confirming an entry.

    Numeric entry/risk checks are shared with :func:`confirm_core_signal`, but
    the result is deliberately a separate provisional type. It cannot consume
    the daily cap or suppress the normal completed-bar follow-up.
    """

    signal = _core_signal_for_bar(
        setup,
        forming_bar,
        config,
        interval_minutes=interval_minutes,
        observed_at=observed_at,
    )
    observed_ts = _timestamp(observed_at)
    return IntrabarTrigger(
        signal=signal,
        setup_timestamp=_timestamp(setup.timestamp).to_pydatetime(),
        forming_timestamp=_timestamp(signal.timestamp).to_pydatetime(),
        observed_at=observed_ts.to_pydatetime(),
        observed_high=float(forming_bar["high"]),
        setup_high=float(setup.high if setup.high is not None else setup.entry_price or setup.close),
    )


def entry_event_key(symbol: str, timeframe: str, setup_timestamp: datetime, track: str) -> str:
    """Stable idempotency key; no credentials or chat IDs are included."""

    ts = _timestamp(setup_timestamp).isoformat()
    return f"{symbol.upper()}|{timeframe}|{ts}|{track}"


def intrabar_trigger_key(symbol: str, timeframe: str, setup_timestamp: datetime) -> str:
    """Distinct provisional key, allowing a separate confirmed follow-up."""

    return "PROVISIONAL|" + entry_event_key(symbol, timeframe, setup_timestamp, "core_confirm_high")


def entry_candidate_sort_key(
    *,
    entry_timestamp,
    setup_timestamp,
    relative_volume,
    symbol: str,
    timeframe: str,
    track: str,
) -> tuple:
    """Shared deterministic backtest/live ordering for daily-cap candidates.

    Earlier entries win; exact entry-time ties go to higher RVOL. Remaining
    fields make ties independent of feed completion and input group order.
    """

    rvol = float(relative_volume)
    # NaN sorts last; infinities retain their numeric ordering. This keeps the
    # key total and deterministic even for directly supplied feature rows.
    rvol_rank = math.inf if math.isnan(rvol) else -rvol
    return (
        _timestamp(entry_timestamp),
        rvol_rank,
        str(symbol).upper(),
        str(timeframe),
        _timestamp(setup_timestamp),
        str(track),
    )
