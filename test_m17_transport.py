#!/usr/bin/env python3
"""Offline tests for M17-only Yahoo pacing and 429 circuit breaking."""
from __future__ import annotations

from datetime import datetime
import os
import unittest
from unittest import mock

import feeds
from m17 import transport
from m17.feed import M6Feed


class YahooBudgetTests(unittest.TestCase):
    def setUp(self):
        self.original_fetch = feeds.fetch_bars_yahoo
        self.original_budget = transport._budget
        transport._budget = transport.YahooBudget()

    def tearDown(self):
        feeds.fetch_bars_yahoo = self.original_fetch
        transport._budget = self.original_budget

    def test_first_429_blocks_next_call_without_network_and_install_is_idempotent(self):
        calls = []

        def limited(symbol, *args, **kwargs):
            calls.append(symbol)
            kwargs["on_error"](
                {"host": "query1", "reason": "rate_limited", "http_status": 429, "retry_after": 90}
            )
            return None

        errors = []
        with mock.patch.object(feeds, "fetch_bars_yahoo", new=limited), mock.patch.dict(
            os.environ, {"M17_YAHOO_REQUEST_INTERVAL": "0"}
        ):
            self.assertFalse(getattr(feeds.fetch_bars_yahoo, "_m17_coordinated", False))
            transport.install()
            wrapped = feeds.fetch_bars_yahoo
            transport.install()
            self.assertIs(feeds.fetch_bars_yahoo, wrapped)
            self.assertIsNone(wrapped("FIRST", on_error=errors.append, log=lambda _message: None))
            self.assertIsNone(wrapped("SECOND", on_error=errors.append, log=lambda _message: None))
        self.assertEqual(calls, ["FIRST"])
        self.assertEqual(errors[-1]["host"], "shared-m17-budget")
        self.assertEqual(errors[-1]["http_status"], 429)
        status = transport.status()
        self.assertEqual(status["rate_limit_events"], 1)
        self.assertEqual(status["blocked_requests"], 1)
        self.assertGreater(status["cooldown_seconds"], 0)

    def test_blocked_call_honors_raise_errors_without_transport_request(self):
        transport._budget.trip(30)

        def forbidden(*args, **kwargs):
            raise AssertionError("network forbidden")

        with mock.patch.object(feeds, "fetch_bars_yahoo", new=forbidden):
            transport.install()
            with self.assertRaises(feeds.YahooFetchError) as caught:
                feeds.fetch_bars_yahoo("TEST", raise_errors=True)
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(caught.exception.host, "shared-m17-budget")

    def test_real_m17_adapter_and_fetch_today_share_the_same_circuit(self):
        calls = []

        def limited(symbol, *args, **kwargs):
            calls.append(symbol)
            kwargs["on_error"](
                {"host": "query1", "reason": "rate_limited", "http_status": 429, "retry_after": 30}
            )
            return None

        with mock.patch.object(feeds, "fetch_bars_yahoo", new=limited), mock.patch.dict(
            os.environ, {"M17_YAHOO_REQUEST_INTERVAL": "0", "DHAN_TOKEN": ""}
        ):
            transport.install()
            # This is the real runner order: install first, then construct M6Feed.
            adapter = M6Feed({})
            self.assertTrue(adapter.daily("FIRST").empty)
            self.assertTrue(adapter.daily("SECOND").empty)
            frame, source = feeds.fetch_today("THIRD", "", datetime(2026, 12, 21, 10, 0, 1))
        self.assertEqual(calls, ["FIRST"])
        self.assertIsNone(frame)
        self.assertEqual(source, "none")
        self.assertEqual(transport.status()["blocked_requests"], 2)

    def test_default_request_interval_matches_the_validated_workflow(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertAlmostEqual(transport.YahooBudget.request_interval(), 0.08)

    def test_request_interval_spaces_callers(self):
        now = [100.0]
        sleeps = []

        def sleep(delay):
            sleeps.append(delay)
            now[0] += delay

        budget = transport.YahooBudget(clock=lambda: now[0], sleeper=sleep)
        with mock.patch.dict(os.environ, {"M17_YAHOO_REQUEST_INTERVAL": "0.20"}):
            self.assertEqual(budget.acquire(), 0)
            self.assertEqual(budget.acquire(), 0)
            status = budget.status()
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], 0.2)
        self.assertAlmostEqual(now[0], 100.2)
        self.assertEqual(status["requests_started"], 2)

    def test_cooldown_honors_retry_after_then_grows_on_repeat_429(self):
        now = [100.0]
        budget = transport.YahooBudget(clock=lambda: now[0], sleeper=lambda _delay: None)
        self.assertEqual(budget.trip(90), 90)
        self.assertEqual(budget.status()["cooldown_seconds"], 90)
        self.assertEqual(budget.acquire(), 90)
        now[0] += 91
        self.assertEqual(budget.trip(None), 60)
        self.assertEqual(budget.status()["strikes"], 2)
        self.assertEqual(budget.status()["cooldown_seconds"], 60)

    def test_inflight_429s_during_cooldown_do_not_multiply_backoff(self):
        now = [100.0]
        budget = transport.YahooBudget(clock=lambda: now[0], sleeper=lambda _delay: None)
        self.assertEqual(budget.trip(None), 30)
        now[0] = 110.0
        self.assertEqual(budget.trip(None), 20)
        now[0] = 120.0
        self.assertEqual(budget.trip(90), 90)
        status = budget.status()
        self.assertEqual(status["strikes"], 1)
        self.assertEqual(status["rate_limit_events"], 3)
        self.assertEqual(status["cooldown_seconds"], 90)
        now[0] = 211.0
        self.assertEqual(budget.trip(None), 60)
        self.assertEqual(budget.status()["strikes"], 2)

    def test_invalid_pacing_configuration_fails_closed(self):
        for value in ("nan", "inf", "-1", "not-a-number"):
            with self.subTest(value=value), mock.patch.dict(
                os.environ, {"M17_YAHOO_REQUEST_INTERVAL": value}
            ):
                with self.assertRaisesRegex(ValueError, "M17_YAHOO_REQUEST_INTERVAL"):
                    transport._budget.acquire()


if __name__ == "__main__":
    unittest.main(verbosity=2)
