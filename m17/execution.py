"""M17 live-entry adaptations with explicit aff64e0 backtest parity rules."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import math

import pandas as pd

from .config import StrategyConfig
from .models import Signal


class ConfirmationError(ValueError):
    """A core setup did not produce a valid next-bar confirm-high entry."""


def _timestamp(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("Asia/Kolkata").tz_localize(None)
    return ts


def confirm_core_signal(
    setup: Signal,
    confirming_bar,
    config: StrategyConfig,
    *,
    interval_minutes: int = 5,
) -> Signal:
    """Return the actual next-bar entry, or raise ``ConfirmationError``.

    Mirrors run_backtest() at aff64e0 for the F19 ``confirm_high``/``candle_low``
    configuration: the next bar's high must be strictly above the signal high;
    an open above 102% of that high rejects the trade; fill is
    max(next_open, signal_high); initial risk uses the signal candle low; and
    the actual-fill risk cap is enforced.  The returned timestamp is the
    confirming candle's start, matching the backtest's entry_time field.

    Exits are deliberately not evaluated here.  The pinned backtest starts its
    exit loop at entry_idx + 1, so same-entry-bar highs/lows must not be used as
    exits.  M17's live runner is entry-alert-only and places no orders.
    """

    if setup.track != "core_confirm_high" or config.entry_mode != "confirm_high":
        raise ConfirmationError("not a core confirm-high setup")
    if config.sl_mode != "candle_low":
        raise ConfirmationError("M17 F19 live parity supports candle_low stops only")

    row = confirming_bar
    entry_ts = _timestamp(row["timestamp"] if "timestamp" in row else row["dt"])
    setup_ts = _timestamp(setup.timestamp)
    expected_ts = setup_ts + pd.Timedelta(minutes=interval_minutes)
    if entry_ts != expected_ts:
        raise ConfirmationError(
            f"stale confirmation bar: setup={setup_ts.isoformat()} bar={entry_ts.isoformat()} expected={expected_ts.isoformat()}"
        )

    sig_high = float(setup.high if setup.high is not None else setup.entry_price or setup.close)
    sig_low = float(setup.low if setup.low is not None else setup.stop_price)
    next_open = float(row["open"])
    next_high = float(row["high"])
    next_low = float(row["low"])
    next_close = float(row["close"])
    next_volume = float(row["volume"])
    if next_high <= sig_high:
        raise ConfirmationError("next bar did not break the signal high")
    if next_open > sig_high * 1.02:
        raise ConfirmationError("next open gap exceeds 102% of signal high")

    entry_price = max(next_open, sig_high)
    stop_price = sig_low * (1.0 - float(config.sl_buffer_pct))
    risk = entry_price - stop_price
    if entry_price <= 0 or risk <= 0:
        raise ConfirmationError("non-positive entry risk")
    risk_pct = risk / entry_price
    if config.enforce_entry_risk_cap and config.max_risk_pct is not None:
        if risk_pct > config.max_risk_pct:
            raise ConfirmationError("actual-fill risk exceeds max_risk_pct")

    tp1_price = entry_price + float(config.tp1_rr) * risk
    be_price = (
        entry_price + float(config.be_trigger_r) * risk
        if config.be_trigger_r is not None and config.be_trigger_r > 0
        else None
    )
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
        risk_pct=risk_pct,
        track="core_confirm_high",
    )


def entry_event_key(symbol: str, timeframe: str, setup_timestamp: datetime, track: str) -> str:
    """Stable idempotency key; no credentials or chat IDs are included."""

    ts = _timestamp(setup_timestamp).isoformat()
    return f"{symbol.upper()}|{timeframe}|{ts}|{track}"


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
