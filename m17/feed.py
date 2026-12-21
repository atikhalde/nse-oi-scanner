"""M17 market-data adapter over the existing M6 feed transport.

Yahoo remains primary and Dhan is only a fallback, exactly as in feeds.py.
This module adds M17's schema normalization and completed-bar checks; it does
not modify the shared feed or introduce yfinance/the target repository's feed.
"""
from __future__ import annotations

from datetime import datetime
import os

import numpy as np
import pandas as pd

import feeds

from .daily import BAR_COLUMNS

IST = "Asia/Kolkata"


def normalize_bars(raw, symbol: str, timeframe: str = "5m") -> pd.DataFrame:
    """Convert feeds.py's ``dt`` frame to the pinned engine's naive-IST schema."""

    if raw is None or len(raw) == 0:
        return pd.DataFrame(columns=BAR_COLUMNS)
    if "dt" not in raw.columns:
        raise ValueError("M6 feed response has no dt column")
    out = pd.DataFrame(index=raw.index)
    try:
        parsed = pd.to_datetime(raw["dt"], errors="coerce")
        if parsed.dt.tz is None:
            dt = parsed.dt.tz_localize(IST).dt.tz_localize(None)
        else:
            dt = parsed.dt.tz_convert(IST).dt.tz_localize(None)
    except Exception as exc:
        raise ValueError(f"invalid M6 feed timestamps: {exc}") from exc
    out["timestamp"] = dt
    out["symbol"] = str(symbol).strip().upper()
    out["timeframe"] = timeframe
    for col in ("open", "high", "low", "close", "volume"):
        if col not in raw.columns:
            raise ValueError(f"M6 feed response has no {col} column")
        out[col] = pd.to_numeric(raw[col], errors="coerce")
    out = out.dropna(subset=["timestamp", "open", "high", "low", "close", "volume"])
    numeric = out[["open", "high", "low", "close", "volume"]].to_numpy(dtype=float)
    finite = pd.Series(np.isfinite(numeric).all(axis=1), index=out.index)
    out = out[
        finite
        & (out["volume"] >= 0)
        & (out["open"] > 0)
        & (out["close"] > 0)
        & (out["high"] >= out[["open", "close", "low"]].max(axis=1))
        & (out["low"] <= out[["open", "close"]].min(axis=1))
    ]
    if timeframe == "5m":
        # A last-quote row at e.g. 10:03:17 is not a completed five-minute bar.
        out = out[(out["timestamp"].dt.minute % 5 == 0) & (out["timestamp"].dt.second == 0)]
    out = (
        out.drop_duplicates(subset=["timestamp"], keep="last")
        .sort_values("timestamp")
        .reset_index(drop=True)
    )
    return out[BAR_COLUMNS]


class M6Feed:
    """ Injectable M6-feed adapter used by preparation and live cycles. """

    def __init__(self, security_ids=None, *, yahoo_fetch=None, today_fetch=None, dhan_fetch=None):
        self.security_ids = {str(k).upper(): str(v) for k, v in (security_ids or {}).items()}
        self.yahoo_fetch = yahoo_fetch or feeds.fetch_bars_yahoo
        self.today_fetch = today_fetch or feeds.fetch_today
        self.dhan_fetch = dhan_fetch or feeds.fetch_bars_dhan

    def daily(self, symbol: str) -> pd.DataFrame:
        raw = self.yahoo_fetch(symbol, "3mo", interval="1d", timeout=(4, 12))
        return normalize_bars(raw, symbol, "1d")

    def warmup(self, symbol: str, now: datetime) -> tuple[pd.DataFrame, str]:
        # Request up to a month of 5m history for F19's daily dry/turnover
        # context.  Yahoo still applies its own 5m retention limit; no
        # synthetic or subset history is substituted, and short responses are
        # rejected or marked as fallback by preparation.
        range_str = os.getenv("M17_WARMUP_RANGE", "1mo").strip() or "1mo"
        raw = self.yahoo_fetch(symbol, range_str, interval="5m", timeout=(4, 10))
        frame = normalize_bars(raw, symbol, "5m")
        if len(frame):
            return frame, f"yahoo-{range_str}"
        # A Yahoo miss may use Dhan only when both dedicated token and a Dhan
        # instrument id exist.  Dhan supplies today; insufficient warmup history
        # is rejected by preparation rather than padded or synthesized.
        sid = self.security_ids.get(symbol, "")
        if sid and feeds.dhan_ok():
            try:
                raw = self.dhan_fetch(
                    sid,
                    now.strftime("%Y-%m-%d 09:15:00"),
                    now.strftime("%Y-%m-%d %H:%M:%S"),
                    "5",
                )
                frame = normalize_bars(raw, symbol, "5m")
                if len(frame):
                    return frame, "dhan-fallback-today"
            except Exception:
                pass
        return pd.DataFrame(columns=BAR_COLUMNS), "none"

    def intraday(self, symbol: str, now: datetime) -> tuple[pd.DataFrame, str]:
        sid = self.security_ids.get(symbol, "")
        # fetch_today() falls back to Dhan whenever a token exists, even if
        # security_id is blank.  Keep M17's documented id+token requirement
        # explicit and never send an authenticated request with an empty id.
        if sid and feeds.dhan_ok():
            raw, source = self.today_fetch(symbol, sid, now)
        else:
            raw = self.yahoo_fetch(symbol, "1d", interval="5m", timeout=(4, 10))
            source = "yahoo" if raw is not None and len(raw) else "none"
        return normalize_bars(raw, symbol, "5m"), source


def load_security_ids(path) -> dict[str, str]:
    """Load Dhan ids only as an optional feed fallback, never as a universe."""

    import csv

    out: dict[str, str] = {}
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            symbol = str(row.get("symbol") or "").strip().upper()
            sid = str(row.get("securityId") or "").strip()
            if symbol and sid.isdigit():
                out[symbol] = sid
    return out
