#!/usr/bin/env python3
"""Verify M17 uses the existing M6 Yahoo→Dhan transport without modifying it."""
from __future__ import annotations

from datetime import datetime
import unittest
from unittest import mock

import numpy as np
import pandas as pd

from m17.feed import M6Feed

NOW = datetime(2026, 12, 21, 10, 0, 1)


def raw():
    return pd.DataFrame(
        {
            "dt": pd.to_datetime(["2026-12-21 09:55:00+05:30"]),
            "open": [100.0],
            "high": [101.0],
            "low": [99.0],
            "close": [100.5],
            "volume": [1000.0],
        }
    )


class FeedTransportTests(unittest.TestCase):
    def test_intraday_delegates_to_m6_fetch_today_with_optional_dhan_id(self):
        calls = []

        def today(symbol, security_id, now):
            calls.append((symbol, security_id, now))
            return raw(), "yahoo"

        feed = M6Feed({"TEST": "123"}, today_fetch=today)
        with mock.patch("m17.feed.feeds.dhan_ok", return_value=True):
            frame, source = feed.intraday("TEST", NOW)
        self.assertEqual(source, "yahoo")
        self.assertEqual(calls, [("TEST", "123", NOW)])
        self.assertEqual(frame.iloc[0]["close"], 100.5)
        self.assertEqual(str(frame.iloc[0]["timestamp"]), "2026-12-21 09:55:00")

    def test_intraday_without_id_never_attempts_dhan(self):
        calls = []

        def yahoo(symbol, rng, **kwargs):
            calls.append((symbol, rng, kwargs))
            return raw()

        def forbidden_today(*args):
            raise AssertionError("blank-id Dhan fallback must not be called")

        feed = M6Feed({}, yahoo_fetch=yahoo, today_fetch=forbidden_today)
        with mock.patch("m17.feed.feeds.dhan_ok", return_value=True):
            frame, source = feed.intraday("TEST", NOW)
        self.assertEqual(source, "yahoo")
        self.assertEqual(len(frame), 1)
        self.assertEqual(calls[0][0:2], ("TEST", "1d"))

    def test_non_finite_ohlcv_is_rejected_before_the_engine(self):
        frame = raw()
        frame = pd.concat([frame, frame, frame], ignore_index=True)
        frame.loc[1, "open"] = float("inf")
        frame.loc[2, "volume"] = float("nan")
        normalized = M6Feed(yahoo_fetch=lambda *args, **kwargs: frame).intraday("TEST", NOW)[0]
        self.assertEqual(len(normalized), 1)
        self.assertTrue(np.isfinite(normalized[["open", "high", "low", "close", "volume"]].to_numpy()).all())

    def test_daily_uses_m6_yahoo_with_three_month_context(self):
        calls = []

        def yahoo(symbol, rng, **kwargs):
            calls.append((symbol, rng, kwargs))
            return raw()

        feed = M6Feed(yahoo_fetch=yahoo)
        frame = feed.daily("TEST")
        self.assertEqual(len(frame), 1)
        self.assertEqual(calls[0][0:2], ("TEST", "3mo"))
        self.assertEqual(calls[0][2]["interval"], "1d")

    def test_warmup_requests_intraday_history_for_exact_daily_context(self):
        calls = []

        def yahoo(symbol, rng, **kwargs):
            calls.append((symbol, rng, kwargs))
            return raw()

        feed = M6Feed(yahoo_fetch=yahoo)
        frame, source = feed.warmup("TEST", NOW)
        self.assertEqual(len(frame), 1)
        self.assertEqual(source, "yahoo-1mo")
        self.assertEqual(calls[0][0:2], ("TEST", "1mo"))

    def test_warmup_yahoo_miss_can_fall_back_to_dhan_only_with_token_and_id(self):
        calls = []

        def yahoo(symbol, rng, **kwargs):
            return None

        def dhan(sid, start, end, interval):
            calls.append((sid, start, end, interval))
            return raw()

        feed = M6Feed({"TEST": "123"}, yahoo_fetch=yahoo, dhan_fetch=dhan)
        with mock.patch("m17.feed.feeds.dhan_ok", return_value=True):
            frame, source = feed.warmup("TEST", NOW)
        self.assertEqual(source, "dhan-fallback-today")
        self.assertEqual(len(frame), 1)
        self.assertEqual(calls[0][0], "123")
        self.assertEqual(calls[0][3], "5")

        missing_id = M6Feed({}, yahoo_fetch=yahoo, dhan_fetch=dhan)
        with mock.patch("m17.feed.feeds.dhan_ok", return_value=True):
            frame, source = missing_id.warmup("OTHER", NOW)
        self.assertTrue(frame.empty)
        self.assertEqual(source, "none")
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
