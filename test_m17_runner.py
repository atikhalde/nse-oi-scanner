#!/usr/bin/env python3
"""Offline scheduling, freshness, state, coverage, and batch-dispatch M17 tests."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

import pandas as pd

import m17_runner as runner_module
from m17 import live_f19_config
from m17.accumulation import (
    AccumulationError,
    accumulation_event_key,
    build_accumulation_watch,
    observe_accumulation_trigger,
    select_accumulation_watches,
)
from m17.daily import BAR_COLUMNS, completed_bars, require_expected_bar
from m17.execution import confirm_core_signal, observe_core_trigger
from m17.feed import normalize_bars
from m17.models import Signal
from m17.scanner import prepare_scan_features, scan_bars, scan_prepared_features
from m17.state import EntryBook, StateError
from m17.telegram import (
    TelegramDelivery,
    credentials,
    format_accumulation_alert,
    format_m17_alert,
)
from m17.universe import Universe, UniverseError
from m17_runner import (
    AuditLog,
    EntryEvent,
    M17Runner,
    PreparationError,
    ProvisionalMonitor,
    SymbolResult,
    next_wake_time,
    session_closes,
)

DAY = date(2026, 12, 21)
BOUNDARY = datetime(2026, 12, 21, 10, 0, 0)  # candle close
NOW = datetime(2026, 12, 21, 10, 0, 1)       # close+1 dispatch clock
EXPECTED = datetime(2026, 12, 21, 9, 55)     # candle start
URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"


class Clock:
    def __init__(self, value=None):
        self.value = NOW if value is None else value

    def __call__(self):
        return self.value


def signal(symbol="TEST", track="early_2bar_close", timestamp=EXPECTED):
    core = track == "core_confirm_high"
    return Signal(
        symbol=symbol,
        timeframe="5m",
        timestamp=timestamp,
        close=100.0,
        volume=1000.0,
        relative_volume=20.0,
        breakout_line=99.0,
        vwap=99.0,
        atr=1.0,
        track=track,
        open=100.0,
        high=101.0,
        low=99.0,
        entry_price=101.0 if core else 100.0,
        stop_price=99.0,
        tp1_price=105.0 if core else 102.0,
        be_price=103.0 if core else 101.0,
        risk_pct=0.02,
        turnover_cr=1.0,
        body_pct=0.02,
        body_to_range=0.6,
        atr_mult=6.0,
        vwap_ext_pct=0.01,
    )


def engine_frame(symbol, timestamps, *, open=100.0, high=101.0, low=99.0, close=100.0):
    count = len(timestamps)
    return pd.DataFrame(
        {
            "timestamp": list(timestamps),
            "symbol": symbol,
            "timeframe": "5m",
            "open": [open] * count,
            "high": [high] * count,
            "low": [low] * count,
            "close": [close] * count,
            "volume": [1000.0] * count,
        }
    )[BAR_COLUMNS]


def raw_frame(timestamps):
    count = len(timestamps)
    return pd.DataFrame(
        {
            "dt": list(timestamps),
            "open": [100.0] * count,
            "high": [101.0] * count,
            "low": [99.0] * count,
            "close": [100.0] * count,
            "volume": [1000.0] * count,
        }
    )


def accumulation_fixture():
    """Chart-shaped synthetic base; not actual OSWALPUMPS ticks or performance data."""

    config = live_f19_config()
    start = datetime(2026, 12, 23, 9, 15)
    timestamps = [start + timedelta(minutes=5 * index) for index in range(30)]
    rows = []
    for index, timestamp in enumerate(timestamps):
        last = index == len(timestamps) - 1
        rows.append(
            {
                "timestamp": timestamp,
                "symbol": "TEST",
                "timeframe": "5m",
                "open": 100.5 if last else 100.0,
                "high": 101.0 if last else 100.2,
                "low": 99.8,
                "close": 100.5 if last else 100.0,
                "volume": 1000.0,
            }
        )
    closed = pd.DataFrame(rows)[BAR_COLUMNS]
    context = {
        "avg_daily_turnover_source": "intraday-sum",
        "history_days": 20,
        "prev_day_range_pct": 0.03,
        "prior_vol_dry_ratio": 0.3,
        "prior_vol_dry_ratio_3d": 0.3,
        "avg_daily_turnover_cr": 10.0,
        "recent_daily_vol": 100000.0,
        "baseline_daily_vol": 100000.0,
        "prior_5d_return_pct": 0.01,
        "prior_10d_return_pct": 0.02,
        "daily_ema10_above_20": True,
        "pos_in_20d_range": 0.5,
    }
    features = prepare_scan_features(closed, config, daily_context=context)
    forming_timestamp = timestamps[-1] + timedelta(minutes=5)
    watch = build_accumulation_watch(
        closed,
        features,
        config,
        daily_context=context,
        forming_timestamp=forming_timestamp,
    )
    forming = pd.DataFrame(
        [
            {
                "timestamp": forming_timestamp,
                "symbol": "TEST",
                "timeframe": "5m",
                "open": 101.0,
                "high": 105.0,
                "low": 100.5,
                "close": 104.0,
                "volume": 12000.0,
            }
        ]
    )[BAR_COLUMNS]
    return config, closed, features, context, watch, forming


def make_runner(clock=None, **kwargs):
    clock = clock or Clock()
    options = dict(
        clock=clock,
        dry_run=True,
        book=EntryBook(None, clock().date().isoformat()),
        audit=AuditLog(None, clock=clock),
        workers=4,
        retry_offsets=(0.0,),
        max_lag_seconds=120,
        min_coverage=0.8,
    )
    options.update(kwargs)
    return M17Runner(**options)


class ScheduleAndFreshnessTests(unittest.TestCase):
    def test_m6_schedule_and_next_second_wake(self):
        closes = session_closes(DAY)
        self.assertEqual(len(closes), 74)
        self.assertEqual(closes[0], datetime(2026, 12, 21, 9, 20))
        self.assertEqual(closes[-1], datetime(2026, 12, 21, 15, 25))
        wake, close = next_wake_time(datetime(2026, 12, 21, 9, 19, 59), 1.0)
        self.assertEqual(close, datetime(2026, 12, 21, 9, 20))
        self.assertEqual(wake, datetime(2026, 12, 21, 9, 20, 1))
        wake, close = next_wake_time(datetime(2026, 12, 21, 15, 25, 2), 1.0)
        self.assertIsNone(wake)
        wake, close = next_wake_time(datetime(2026, 12, 18, 15, 26), 1.0, True)
        self.assertEqual(close.date(), DAY)

    def test_once_rejects_weekend_before_feed_preparation(self):
        sunday = datetime(2026, 12, 20, 10, 0, 1)
        runner = make_runner(clock=Clock(sunday))
        with mock.patch.object(runner, "prepare_session", side_effect=AssertionError("feed must not be called")):
            with self.assertRaisesRegex(PreparationError, "weekend"):
                runner.run_once()

    def test_session_skips_closed_market_before_any_feed_preparation(self):
        # Exact shape of failed Actions run 50915480259: manual session at
        # 04:03 IST.  It must be a successful no-op, not a Yahoo coverage run.
        closed = datetime(2026, 12, 22, 4, 3, 0)
        runner = make_runner(clock=Clock(closed))
        with mock.patch.object(runner, "prepare_session", side_effect=AssertionError("feed must not be called")):
            runner.run_session(stop_after_ist="14:40")
        skipped = next(r for r in runner.audit.records if r.get("event") == "session_skipped")
        self.assertEqual(skipped["reason"], "before 08:45 IST preparation window")

    def test_once_rejects_closed_or_stale_market_before_feed_preparation(self):
        for now, message in (
            (datetime(2026, 12, 22, 4, 3, 0), "no completed M6 close"),
            (datetime(2026, 12, 21, 16, 0, 0), "stale"),
        ):
            with self.subTest(now=now):
                runner = make_runner(clock=Clock(now))
                with mock.patch.object(runner, "prepare_session", side_effect=AssertionError("feed must not be called")):
                    with self.assertRaisesRegex(PreparationError, message):
                        runner.run_once()

    def test_once_is_completed_bar_only_and_restores_session_configuration(self):
        runner = make_runner(clock=Clock(NOW), accumulation_alerts=True)
        runner.prepare_session = mock.Mock(return_value={"universe": 1, "ready": 1})
        observed = []

        def cycle(close, retry_offsets=None):
            observed.append((close, retry_offsets, runner.accumulation_alerts))
            return []

        runner.run_boundary_cycle = mock.Mock(side_effect=cycle)
        self.assertEqual(runner.run_once(), [])
        self.assertEqual(observed, [(BOUNDARY, (0.0,), False)])
        self.assertTrue(runner.accumulation_alerts)
        audit = next(item for item in runner.audit.records if item.get("event") == "accumulation_once")
        self.assertTrue(audit["enabled"])
        self.assertFalse(audit["forming_monitor"])
        self.assertEqual(audit["watches"], 0)

    def test_non_finite_timing_configuration_fails_closed(self):
        for changes in (
            {"wake_offset": float("nan")},
            {"max_lag_seconds": float("inf")},
            {"min_coverage": float("nan")},
            {"retry_offsets": (0.0, float("nan"))},
            {"retry_offsets": (0.0, float("inf"))},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                make_runner(**changes)

    def test_only_exact_completed_expected_bar_is_accepted(self):
        stamps = pd.to_datetime(["2026-12-21 09:55+05:30", "2026-12-21 10:00+05:30"])
        normalized = normalize_bars(raw_frame(stamps), "TEST")
        completed = completed_bars(normalized, BOUNDARY)
        self.assertEqual(list(completed["timestamp"]), [pd.Timestamp(EXPECTED)])
        closed = require_expected_bar(completed, EXPECTED, BOUNDARY)
        self.assertEqual(len(closed), 1)
        with self.assertRaisesRegex(ValueError, "still forming"):
            require_expected_bar(completed, EXPECTED, datetime(2026, 12, 21, 9, 59, 59))
        wrong_bar = engine_frame("TEST", [EXPECTED - timedelta(minutes=5)])
        with self.assertRaisesRegex(ValueError, "stale/missing"):
            require_expected_bar(wrong_bar, EXPECTED, BOUNDARY)

    def test_off_grid_quote_and_invalid_ohlc_cannot_signal(self):
        stamps = pd.to_datetime(["2026-12-21 09:55:01+05:30", "2026-12-21 09:55:00+05:30"])
        raw = raw_frame(stamps)
        raw.loc[1, "high"] = 99.0  # below open/close: malformed candle
        normalized = normalize_bars(raw, "TEST")
        self.assertTrue(normalized.empty)


class StateAndTelegramTests(unittest.TestCase):
    def test_daily_cap_is_atomic_under_concurrent_claims(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state17.json"
            book = EntryBook(path, DAY.isoformat())

            def claim(index):
                sym = f"S{index}"
                sig = signal(sym)
                return book.claim(
                    f"key-{index}", sym, sig,
                    setup_timestamp=sig.timestamp,
                    claimed_at=BOUNDARY.isoformat(),
                    max_per_day=3,
                )

            with ThreadPoolExecutor(max_workers=10) as pool:
                records = list(pool.map(claim, range(10)))
            self.assertEqual(sum(record is not None for record in records), 3)
            self.assertEqual(book.daily_count(), 3)
            persisted = json.loads(path.read_text())
            self.assertEqual(len(persisted["entries"]), 3)
            self.assertIsNone(claim(0))
            self.assertEqual(book.daily_count(), 3)

    def test_one_symbol_per_day_and_corrupt_state_fail_closed(self):
        book = EntryBook(None, DAY.isoformat())
        first = signal("A")
        self.assertIsNotNone(book.claim("a1", "A", first, setup_timestamp=first.timestamp, claimed_at="x", max_per_day=3))
        second = signal("A", timestamp=EXPECTED + timedelta(minutes=5))
        self.assertIsNone(book.claim("a2", "A", second, setup_timestamp=second.timestamp, claimed_at="x", max_per_day=3))
        other = signal("B")
        self.assertIsNotNone(book.claim("b1", "B", other, setup_timestamp=other.timestamp, claimed_at="x", max_per_day=3))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state17.json"
            path.write_text("{not-json")
            with self.assertRaises(StateError):
                EntryBook(path, DAY.isoformat())

    def test_failed_state_write_rolls_back_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = EntryBook(Path(tmp) / "state17.json", DAY.isoformat())
            sig = signal()
            with mock.patch("m17.state.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(StateError):
                    book.claim("key", "TEST", sig, setup_timestamp=sig.timestamp, claimed_at="x", max_per_day=3)
            self.assertEqual(book.daily_count(), 0)

    def test_only_dedicated_m17_credentials_are_accepted(self):
        with self.assertRaises(RuntimeError):
            credentials({"TELEGRAM_BOT_TOKEN": "shared", "TELEGRAM_CHAT_ID": "shared", "M16_BOT_TOKEN": "m16"})
        self.assertEqual(credentials({"M17_BOT_TOKEN": "token", "M17_CHAT_ID": "chat"}), ("token", "chat"))
        calls = []

        def sender(token, chat, text):
            calls.append((token, chat, text))
            return True

        delivery = TelegramDelivery("token", "chat", workers=1, sender=sender)
        try:
            ok, _ = delivery.send("hello")
            self.assertTrue(ok)
            self.assertEqual(calls, [("token", "chat", "hello")])
        finally:
            delivery.close()

        failed = TelegramDelivery("token", "chat", workers=1, sender=lambda *_: False)
        try:
            ok, _ = failed.send("hello")
            self.assertFalse(ok)
            self.assertEqual(failed.failed_count, 1)
        finally:
            failed.close()


class PreparationTests(unittest.TestCase):
    class Feed:
        def __init__(self, symbols, bad_daily=()):
            self.symbols = symbols
            self.bad_daily = set(bad_daily)
            self.daily_calls = []
            self.warmup_calls = []

        def daily(self, symbol):
            self.daily_calls.append(symbol)
            if symbol in self.bad_daily:
                return pd.DataFrame(columns=["timestamp", "symbol", "timeframe", "open", "high", "low", "close", "volume"])
            stamps = pd.date_range(end="2026-12-18", periods=25, freq="B")
            frame = engine_frame(symbol, stamps)
            frame["timeframe"] = "1d"
            frame["high"] = 103.0
            frame["low"] = 97.0
            return frame

        def warmup(self, symbol, now):
            self.warmup_calls.append(symbol)
            stamps = pd.date_range(end="2026-12-18 15:25", periods=60, freq="5min")
            return engine_frame(symbol, stamps), "fake"

    def universe(self, symbols):
        return Universe(tuple(symbols), URL, "test-hash", len(symbols), "now")

    def test_full_attempt_and_eighty_percent_coverage_guard(self):
        symbols = [f"S{index}" for index in range(10)]
        feed = self.Feed(symbols, bad_daily={"S8", "S9"})
        runner = make_runner(feed=feed, universe_provider=lambda: self.universe(symbols), min_coverage=0.8)
        with mock.patch.object(runner_module, "ABSOLUTE_MINIMUM_EQ", 10), mock.patch.object(
            runner_module, "is_daily_eligible", return_value=True
        ):
            stats = runner.prepare_session(DAY)
        self.assertEqual(stats["universe"], 10)
        self.assertEqual(stats["ready"], 8)
        self.assertEqual(set(feed.daily_calls), set(symbols))
        self.assertEqual(set(feed.warmup_calls), set(symbols[:8]))

    def test_exact_context_filter_reduces_live_work_without_reducing_feed_coverage(self):
        symbols = [f"S{index}" for index in range(10)]
        feed = self.Feed(symbols)
        runner = make_runner(feed=feed, universe_provider=lambda: self.universe(symbols))
        # Ten initial daily-prefilter decisions, then one post-warmup rejection.
        decisions = [True] * 10 + [False] + [True] * 9
        with mock.patch.object(runner_module, "ABSOLUTE_MINIMUM_EQ", 10), mock.patch.object(
            runner_module, "is_daily_eligible", side_effect=decisions
        ):
            stats = runner.prepare_session(DAY)
        self.assertEqual(stats["warmup_usable"], 10)
        self.assertEqual(stats["ready"], 9)
        self.assertEqual(stats["exact_context_filtered"], 1)
        self.assertEqual(stats["warmup_coverage"], 1.0)
        self.assertAlmostEqual(
            stats["live_headroom_s"], stats["live_freshness_budget_s"] - stats["live_paced_seconds"]
        )
        self.assertEqual(len(runner.eligible_symbols), 9)
        self.assertEqual(len(runner.buffers), 9)
        coverage = next(r for r in runner.audit.records if r.get("event") == "warmup_coverage")
        self.assertEqual((coverage["usable"], coverage["coverage"]), (10, 1.0))
        filtered = next(r for r in runner.audit.records if r.get("event") == "exact_context_work_filter")
        self.assertEqual((filtered["usable_before"], filtered["ready_after"]), (10, 9))

    def test_preparation_rejects_live_pacing_that_cannot_fit_freshness(self):
        symbols = [f"S{index}" for index in range(10)]
        for interval, budget, fits in ((0.20, 1.0, False), (0.20, 2.0, False), (0.10, 2.0, True)):
            with self.subTest(interval=interval, budget=budget, fits=fits):
                feed = self.Feed(symbols)
                runner = make_runner(
                    feed=feed,
                    universe_provider=lambda: self.universe(symbols),
                    max_lag_seconds=budget,
                    wake_offset=0.0,
                )
                with mock.patch.dict(os.environ, {"M17_YAHOO_REQUEST_INTERVAL": str(interval)}), mock.patch.object(
                    runner_module, "ABSOLUTE_MINIMUM_EQ", 10
                ), mock.patch.object(runner_module, "is_daily_eligible", return_value=True):
                    if fits:
                        stats = runner.prepare_session(DAY)
                        self.assertAlmostEqual(stats["live_paced_seconds"], 1.0)
                    else:
                        with self.assertRaisesRegex(PreparationError, "live throughput.*freshness budget"):
                            runner.prepare_session(DAY)
                        rejected = next(
                            record for record in runner.audit.records
                            if record.get("event") == "live_throughput_rejected"
                        )
                        self.assertEqual(rejected["ready_symbols"], 10)
                        self.assertEqual(rejected["request_interval_s"], interval)
                        self.assertEqual(rejected["max_lag_s"], budget)
                self.assertEqual(runner.eligible_symbols, [] if not fits else symbols)

    def test_log_scale_ready_universe_is_rejected_before_live_scanning(self):
        runner = make_runner()
        with mock.patch.dict(os.environ, {"M17_YAHOO_REQUEST_INTERVAL": "0.20"}):
            with self.assertRaisesRegex(PreparationError, "777 symbols.*155.4s.*120.0s"):
                runner._validate_live_throughput(777)
        rejected = next(
            record for record in runner.audit.records
            if record.get("event") == "live_throughput_rejected"
        )
        self.assertAlmostEqual(rejected["paced_seconds"], 155.4)
        self.assertEqual(rejected["ready_symbols"], 777)
        with mock.patch.dict(os.environ, {"M17_YAHOO_REQUEST_INTERVAL": "0.08"}):
            self.assertAlmostEqual(runner._validate_live_throughput(579), 46.32)
            with self.assertRaisesRegex(PreparationError, "1500 symbols.*120.0s.*120.0s"):
                runner._validate_live_throughput(1500)

    def test_low_coverage_aborts_before_warmup_or_scanning(self):
        symbols = [f"S{index}" for index in range(10)]
        feed = self.Feed(symbols, bad_daily={"S7", "S8", "S9"})
        runner = make_runner(feed=feed, universe_provider=lambda: self.universe(symbols), min_coverage=0.8)
        with mock.patch.object(runner_module, "ABSOLUTE_MINIMUM_EQ", 10):
            with self.assertRaisesRegex(PreparationError, "refusing a partial-universe scan"):
                runner.prepare_session(DAY)
        self.assertEqual(feed.warmup_calls, [])
        self.assertEqual(runner.eligible_symbols, [])

    def test_runner_rejects_small_injected_universe_independently(self):
        runner = make_runner(universe_provider=lambda: self.universe(["A", "B"]))
        with self.assertRaisesRegex(PreparationError, "full-NSE floor"):
            runner.prepare_session(DAY)

    def test_short_warmup_cannot_silently_redefine_sma50(self):
        symbols = [f"S{index}" for index in range(10)]
        feed = self.Feed(symbols)
        feed.warmup = lambda symbol, now: (engine_frame(symbol, pd.date_range(periods=20, freq="5min")), "fake")
        runner = make_runner(feed=feed, universe_provider=lambda: self.universe(symbols), min_warmup_bars=1)
        self.assertGreaterEqual(runner.min_warmup_bars, 50)
        with mock.patch.object(runner_module, "ABSOLUTE_MINIMUM_EQ", 10), mock.patch.object(
            runner_module, "is_daily_eligible", return_value=True
        ):
            with self.assertRaisesRegex(PreparationError, "warmup coverage"):
                runner.prepare_session(DAY)

    def test_rate_limit_retries_only_missing_symbols_after_cooldown(self):
        runner = make_runner()
        runner.prepare_rate_limit_retries = 1
        runner.prepare_retry_max_wait = 90
        calls = []

        def operation(symbols):
            calls.append(list(symbols))
            if len(calls) == 1:
                return (
                    {"A": engine_frame("A", [EXPECTED])},
                    {"A": "yahoo"},
                    {"B": "HTTP 429"},
                )
            frames = {symbol: engine_frame(symbol, [EXPECTED]) for symbol in symbols}
            return frames, {symbol: "yahoo" for symbol in symbols}, {}

        def budget(events, blocked, cooldown):
            return {
                "rate_limit_events": events,
                "blocked_requests": blocked,
                "cooldown_seconds": cooldown,
            }

        with mock.patch.object(
            runner_module.yahoo_transport,
            "status",
            side_effect=[budget(0, 0, 0), budget(1, 2, 30), budget(1, 2, 0), budget(1, 2, 0)],
        ), mock.patch.object(runner, "_wait_for_rate_limit_retry") as wait:
            frames, sources, errors, limited = runner._preparation_phase("warmup", ["A", "B"], operation)
        self.assertEqual(calls, [["A", "B"], ["B"]])
        self.assertEqual(set(frames), {"A", "B"})
        self.assertEqual(set(sources), {"A", "B"})
        self.assertEqual(errors, {})
        self.assertTrue(limited)
        wait.assert_called_once_with(30.05)

    def test_rate_limit_retry_is_bounded_and_error_remains_visible(self):
        runner = make_runner()
        runner.prepare_rate_limit_retries = 0
        calls = []

        def operation(symbols):
            calls.append(list(symbols))
            return {}, {}, {symbol: "HTTP 429" for symbol in symbols}

        status = {"rate_limit_events": 1, "blocked_requests": 2, "cooldown_seconds": 120}
        with mock.patch.object(runner_module.yahoo_transport, "status", side_effect=[status, status]), mock.patch.object(
            runner, "_wait_for_rate_limit_retry"
        ) as wait:
            frames, _, errors, limited = runner._preparation_phase("warmup", ["A"], operation)
        self.assertEqual(calls, [["A"]])
        self.assertEqual(frames, {})
        self.assertTrue(limited)
        self.assertIn("cooldown 120.0s", errors["A"])
        wait.assert_not_called()


class CliTests(unittest.TestCase):
    def test_universe_check_status_and_live_credential_gate(self):
        universe = Universe(("A", "B"), URL, "hash", 2, "now")
        with mock.patch.object(runner_module, "load_universe", return_value=universe):
            self.assertEqual(runner_module.main(["--check-universe"]), 0)
        with mock.patch.object(runner_module, "load_universe", side_effect=UniverseError("offline")):
            self.assertEqual(runner_module.main(["--check-universe"]), 1)
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            runner_module, "now_ist", return_value=NOW
        ), mock.patch.object(
            runner_module, "M6Feed", side_effect=AssertionError("feed must not be constructed")
        ):
            self.assertEqual(runner_module.main(["--session"]), 1)

    def test_closed_market_session_needs_no_credentials_or_feed(self):
        closed = datetime(2026, 12, 22, 4, 3, 0)
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            runner_module, "now_ist", return_value=closed
        ), mock.patch.object(
            runner_module, "M6Feed", side_effect=AssertionError("feed must not be constructed")
        ), mock.patch.object(
            runner_module, "TelegramDelivery", side_effect=AssertionError("delivery must not be constructed")
        ):
            self.assertEqual(runner_module.main(["--session", "--stop-after-ist", "14:40", "--report-dir", ""]), 0)


class BoundaryDispatchTests(unittest.TestCase):
    def test_boundary_batch_waits_for_slow_symbol_and_uses_higher_rvol(self):
        clock = Clock()
        fast_processed = threading.Event()
        slow_started = threading.Event()
        release_slow = threading.Event()

        class SignalingAudit(AuditLog):
            def append(self, record):
                super().append(record)
                if record.get("event") == "symbol_processed" and record.get("symbol") == "FAST":
                    fast_processed.set()

        runner = make_runner(clock=clock, audit=SignalingAudit(None, clock=clock))
        runner.config = replace(runner.config, max_trades_per_day=1)
        runner.eligible_symbols = ["SLOW", "FAST"]
        fast_signal = replace(signal("FAST"), relative_volume=10.0)
        slow_signal = replace(signal("SLOW"), relative_volume=50.0)

        def analyze(symbol, expected, now):
            if symbol == "SLOW":
                slow_started.set()
                if not release_slow.wait(3):
                    raise TimeoutError("test did not release slow symbol")
                selected = slow_signal
            else:
                selected = fast_signal
            return SymbolResult(
                symbol,
                pd.DataFrame(columns=BAR_COLUMNS),
                [EntryEvent(selected, selected.timestamp)],
                None,
                "fake",
            )

        runner._analyze_symbol = analyze
        outcome = []

        def cycle():
            outcome.extend(runner.run_boundary_cycle(BOUNDARY, retry_offsets=(0.0,)))

        thread = threading.Thread(target=cycle)
        thread.start()
        self.assertTrue(slow_started.wait(1))
        self.assertTrue(fast_processed.wait(1), "FAST was not processed")
        claims_before_release = runner.book.daily_count()
        release_slow.set()
        thread.join(3)
        self.assertFalse(thread.is_alive())

        self.assertEqual(claims_before_release, 0, "a fast result consumed the cap before the batch was complete")
        self.assertEqual([item.symbol for item in outcome], ["SLOW"])
        claims = [r for r in runner.audit.records if r.get("event") == "entry_claimed"]
        self.assertEqual([(r["symbol"], r["rank"]) for r in claims], [("SLOW", 1)])
        complete = next(r for r in runner.audit.records if r.get("event") == "cycle_complete")
        self.assertEqual((complete["attempted"], complete["processed"], complete["coverage"]), (2, 2, 1.0))
        self.assertGreaterEqual(complete["cycle_wall_s"], 0.0)
        self.assertEqual(complete["cycle_lag_s"], 1.0)
        self.assertEqual(complete["max_lag_s"], 120)
        self.assertTrue(complete["within_freshness_budget"])

    def test_retry_result_competes_for_cap_before_any_claim(self):
        clock = Clock()
        runner = make_runner(clock=clock)
        runner.config = replace(runner.config, max_trades_per_day=1)
        runner.eligible_symbols = ["SLOW", "FAST"]
        attempts = {"SLOW": 0, "FAST": 0}

        def analyze(symbol, expected, now):
            attempts[symbol] += 1
            if symbol == "SLOW" and attempts[symbol] == 1:
                raise TimeoutError("missing first-pass bar")
            selected = replace(
                signal(symbol),
                relative_volume=50.0 if symbol == "SLOW" else 10.0,
            )
            return SymbolResult(
                symbol,
                pd.DataFrame(columns=BAR_COLUMNS),
                [EntryEvent(selected, selected.timestamp)],
                None,
                "fake",
            )

        runner._analyze_symbol = analyze
        outcome = runner.run_boundary_cycle(BOUNDARY, retry_offsets=(0.0, 0.0))
        self.assertEqual(attempts, {"SLOW": 2, "FAST": 1})
        self.assertEqual([item.symbol for item in outcome], ["SLOW"])
        passes = [r for r in runner.audit.records if r.get("event") == "cycle_pass"]
        self.assertEqual(len(passes), 2)
        self.assertEqual([r["candidates_this_pass"] for r in passes], [1, 1])
        self.assertTrue(all(r["claimed_this_pass"] == 0 for r in passes))
        dispatch = next(r for r in runner.audit.records if r.get("event") == "cycle_dispatch")
        self.assertEqual((dispatch["candidates"], dispatch["claimed"]), (2, 1))

    def test_batch_entries_becoming_stale_while_waiting_are_not_claimed(self):
        clock = Clock()
        fast_processed = threading.Event()
        release_slow = threading.Event()

        class SignalingAudit(AuditLog):
            def append(self, record):
                super().append(record)
                if record.get("event") == "symbol_processed" and record.get("symbol") == "FAST":
                    fast_processed.set()

        runner = make_runner(clock=clock, audit=SignalingAudit(None, clock=clock))
        runner.eligible_symbols = ["SLOW", "FAST"]

        def analyze(symbol, expected, now):
            if symbol == "SLOW" and not release_slow.wait(3):
                raise TimeoutError("test did not release slow symbol")
            selected = signal(symbol)
            return SymbolResult(
                symbol,
                pd.DataFrame(columns=BAR_COLUMNS),
                [EntryEvent(selected, selected.timestamp)],
                None,
                "fake",
            )

        runner._analyze_symbol = analyze
        outcome = []
        thread = threading.Thread(
            target=lambda: outcome.extend(runner.run_boundary_cycle(BOUNDARY, retry_offsets=(0.0,)))
        )
        thread.start()
        self.assertTrue(fast_processed.wait(1))
        clock.value = BOUNDARY + timedelta(seconds=121)
        release_slow.set()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome, [])
        self.assertEqual(runner.book.daily_count(), 0)
        stale = [r for r in runner.audit.records if r.get("event") == "stale_entry_rejected"]
        self.assertEqual(len(stale), 2)
        complete = next(r for r in runner.audit.records if r.get("event") == "cycle_complete")
        self.assertEqual(complete["cycle_lag_s"], 121.0)
        self.assertFalse(complete["within_freshness_budget"])

    def test_stale_entry_is_not_claimed_or_sent(self):
        clock = Clock(BOUNDARY + timedelta(seconds=121))
        runner = make_runner(clock=clock)
        sig = signal()
        self.assertFalse(runner._dispatch_event(EntryEvent(sig, sig.timestamp), BOUNDARY))
        self.assertEqual(runner.book.daily_count(), 0)
        self.assertTrue(any(r.get("event") == "stale_entry_rejected" for r in runner.audit.records))

    def test_early_entry_requires_exact_intraday_turnover_context(self):
        runner = make_runner(clock=Clock())
        frame = engine_frame("TEST", [EXPECTED])

        class Feed:
            def intraday(self, symbol, now):
                return frame, "fake"

        runner.feed = Feed()
        early = signal("TEST", "early_2bar_close")
        with mock.patch.object(runner_module, "scan_prepared_features", return_value=[early]):
            runner.daily_contexts = {"TEST": {"avg_daily_turnover_source": "daily-close-approximation"}}
            rejected = runner._analyze_symbol("TEST", EXPECTED, BOUNDARY)
            self.assertEqual(rejected.events, [])
            self.assertTrue(any(r.get("event") == "entry_rejected_context" for r in runner.audit.records))
            runner.daily_contexts = {"TEST": {"avg_daily_turnover_source": "intraday-sum"}}
            accepted = runner._analyze_symbol("TEST", EXPECTED, BOUNDARY)
        self.assertEqual(len(accepted.events), 1)

    def test_core_setup_claims_only_after_next_bar_confirmation(self):
        clock = Clock()
        setup = signal("TEST", "core_confirm_high", EXPECTED - timedelta(minutes=5))
        runner = make_runner(clock=clock, accumulation_alerts=False)
        runner.pending_setups["TEST"] = setup
        confirming = engine_frame(
            "TEST", [EXPECTED], open=100.0, high=102.0, low=99.5, close=101.0
        )

        class Feed:
            def intraday(self, symbol, now):
                return confirming, "fake"

        runner.feed = Feed()
        with mock.patch.object(
            runner_module, "prepare_scan_features", side_effect=AssertionError("confirmed bar was rescanned")
        ) as prepare:
            result = runner._analyze_symbol("TEST", EXPECTED, BOUNDARY)
        prepare.assert_not_called()
        self.assertEqual(runner.book.daily_count(), 0)
        self.assertEqual(len(result.events), 1)
        self.assertEqual(result.events[0].signal.track, "core_confirm_high")
        self.assertTrue(runner._dispatch_event(result.events[0], BOUNDARY))
        self.assertEqual(runner.book.daily_count(), 1)
        self.assertTrue(any(r.get("event") == "entry_queued" for r in runner.audit.records))


class AccumulationWarningTests(unittest.TestCase):
    def test_accumulation_feature_failure_preserves_core_confirmation(self):
        setup = signal("TEST", "core_confirm_high", EXPECTED - timedelta(minutes=5))
        confirming = engine_frame(
            "TEST", [EXPECTED], open=100.0, high=102.0, low=99.5, close=101.0
        )

        class Feed:
            def intraday(self, symbol, now):
                return confirming, "fake"

        runner = make_runner(clock=Clock(), feed=Feed(), accumulation_alerts=True)
        runner.pending_setups["TEST"] = setup
        with mock.patch.object(
            runner_module, "prepare_scan_features", side_effect=ValueError("provisional feature failure")
        ):
            result = runner._analyze_symbol("TEST", EXPECTED, BOUNDARY)
        self.assertEqual(len(result.events), 1)
        self.assertEqual(result.events[0].signal.track, "core_confirm_high")
        self.assertIsNone(result.accumulation_watch)
        self.assertTrue(any(item.get("event") == "accumulation_watch_error" for item in runner.audit.records))

    def test_accumulation_watch_failure_preserves_early_candidate(self):
        frame = engine_frame("TEST", [EXPECTED])

        class Feed:
            def intraday(self, symbol, now):
                return frame, "fake"

        runner = make_runner(clock=Clock(), feed=Feed(), accumulation_alerts=True)
        runner.daily_contexts["TEST"] = {"avg_daily_turnover_source": "intraday-sum"}
        early = signal("TEST", "early_2bar_close")
        with mock.patch.object(runner_module, "scan_prepared_features", return_value=[early]), mock.patch.object(
            runner_module, "build_accumulation_watch", side_effect=AccumulationError("bad watch")
        ):
            result = runner._analyze_symbol("TEST", EXPECTED, BOUNDARY)
        self.assertEqual(len(result.events), 1)
        self.assertEqual(result.events[0].signal.track, "early_2bar_close")
        self.assertIsNone(result.accumulation_watch)
        self.assertTrue(any(item.get("event") == "accumulation_watch_error" for item in runner.audit.records))

    def test_accumulation_ranking_failure_preserves_authoritative_dispatch(self):
        frame = engine_frame("TEST", [EXPECTED])

        class Feed:
            def intraday(self, symbol, now):
                return frame, "fake"

        runner = make_runner(clock=Clock(), feed=Feed(), accumulation_alerts=True)
        runner.daily_contexts["TEST"] = {"avg_daily_turnover_source": "intraday-sum"}
        runner.eligible_symbols = ["TEST"]
        early = signal("TEST", "early_2bar_close")
        with mock.patch.object(runner_module, "scan_prepared_features", return_value=[early]), mock.patch.object(
            runner_module, "select_accumulation_watches", side_effect=ValueError("bad ranking")
        ):
            fired = runner.run_boundary_cycle(BOUNDARY, retry_offsets=(0.0,))
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].track, "early_2bar_close")
        self.assertEqual(runner.book.daily_count(), 1)
        self.assertTrue(any(item.get("event") == "accumulation_watch_error" for item in runner.audit.records))

    def test_first_forming_breakout_warning_is_causal_and_not_an_authoritative_entry(self):
        config, closed, features, context, watch, forming = accumulation_fixture()
        self.assertIsNotNone(watch)
        forming_timestamp = watch.forming_timestamp
        self.assertLess(float(features.iloc[-1]["rvol"]), 5.0)
        self.assertIsNone(
            observe_accumulation_trigger(
                closed,
                forming,
                config,
                watch=watch,
                daily_context=context,
                observed_at=forming_timestamp + timedelta(seconds=30),
            )
        )
        trigger = observe_accumulation_trigger(
            closed,
            forming,
            config,
            watch=watch,
            daily_context=context,
            observed_at=forming_timestamp + timedelta(seconds=60),
        )
        self.assertIsNotNone(trigger)
        self.assertEqual(trigger.setup_timestamp, datetime(2026, 12, 23, 11, 40))
        self.assertEqual(trigger.forming_timestamp, datetime(2026, 12, 23, 11, 45))
        self.assertEqual(trigger.observed_volume, 12000.0)
        self.assertEqual(trigger.projected_volume, 60000.0)
        self.assertEqual(trigger.projected_rvol, 60.0)
        self.assertLess(12000.0 / 1000.0, config.rvol_threshold)
        self.assertEqual(trigger.signal.track, "accumulation_forming")
        self.assertAlmostEqual(trigger.signal.entry_price, 104.0)
        self.assertAlmostEqual(trigger.signal.stop_price, 101.4)
        self.assertTrue(trigger.signal.sl_cap_applied)

        # Treating that same first bar as completed does not relax the existing
        # two-bar Early rule; the warning and authoritative scanner stay separate.
        authoritative = scan_bars(
            pd.concat([closed, forming], ignore_index=True),
            config,
            daily_context=context,
            last_bar_only=True,
        )
        self.assertNotIn("early_2bar_close", [item.track for item in authoritative])
        text = format_accumulation_alert(trigger)
        self.assertIn("FORMING 5m, NOT CONFIRMED", text)
        self.assertIn("estimate, not final", text)
        self.assertIn("no daily entry-cap slot was consumed", text)

    def test_warning_preserves_the_configured_previous_bar_trend_gate(self):
        config, closed, _, context, _, forming = accumulation_fixture()
        below_cluster = closed.copy()
        below_cluster.loc[below_cluster.index[-1], "close"] = 99.9
        features = prepare_scan_features(below_cluster, config, daily_context=context)
        self.assertFalse(bool(features.iloc[-1]["above_all3"]))
        watch = build_accumulation_watch(
            below_cluster,
            features,
            config,
            daily_context=context,
            forming_timestamp=forming.iloc[0]["timestamp"],
        )
        self.assertIsNotNone(watch)
        observed_at = watch.forming_timestamp + timedelta(seconds=60)
        self.assertIsNone(
            observe_accumulation_trigger(
                below_cluster,
                forming,
                config,
                watch=watch,
                daily_context=context,
                observed_at=observed_at,
            )
        )
        self.assertIsNotNone(
            observe_accumulation_trigger(
                below_cluster,
                forming,
                replace(config, require_prev_above_all3=False),
                watch=watch,
                daily_context=context,
                observed_at=observed_at,
            )
        )

    def test_accumulation_rejects_stale_future_malformed_and_unwatchable_data(self):
        config, closed, features, context, watch, forming = accumulation_fixture()
        forming_timestamp = watch.forming_timestamp
        with self.assertRaises(AccumulationError):
            observe_accumulation_trigger(
                pd.concat([closed, forming], ignore_index=True),
                forming,
                config,
                watch=watch,
                daily_context=context,
                observed_at=forming_timestamp + timedelta(seconds=60),
            )
        with self.assertRaises(AccumulationError):
            observe_accumulation_trigger(
                closed,
                forming,
                config,
                watch=watch,
                daily_context=context,
                observed_at=forming_timestamp + timedelta(minutes=5),
            )
        malformed = forming.copy()
        malformed.loc[0, "low"] = 102.0
        with self.assertRaises(AccumulationError):
            observe_accumulation_trigger(
                closed,
                malformed,
                config,
                watch=watch,
                daily_context=context,
                observed_at=forming_timestamp + timedelta(seconds=60),
            )
        for column, value in (("symbol", "OTHER"), ("timeframe", "1m")):
            with self.subTest(mismatched_column=column):
                mismatched = forming.copy()
                mismatched.loc[0, column] = value
                with self.assertRaises(AccumulationError):
                    observe_accumulation_trigger(
                        closed,
                        mismatched,
                        config,
                        watch=watch,
                        daily_context=context,
                        observed_at=forming_timestamp + timedelta(seconds=60),
                    )
        for changes in (
            {"accumulation_max_base_range_pct": 0.001},
            {"accumulation_max_breakout_distance_pct": 0.001},
        ):
            with self.subTest(changes=changes):
                self.assertIsNone(
                    build_accumulation_watch(
                        closed,
                        features,
                        replace(config, **changes),
                        daily_context=context,
                        forming_timestamp=forming_timestamp,
                    )
                )
        self.assertIsNone(
            build_accumulation_watch(
                closed,
                features,
                config,
                daily_context=dict(context, avg_daily_turnover_source="daily-bar-fallback"),
                forming_timestamp=forming_timestamp,
            )
        )
        high_volume_base = closed.copy()
        high_volume_base.loc[high_volume_base.index[-1], "volume"] = 6000.0
        high_volume_features = prepare_scan_features(high_volume_base, config, daily_context=context)
        self.assertGreaterEqual(float(high_volume_features.iloc[-1]["rvol"]), 5.0)
        self.assertIsNone(
            build_accumulation_watch(
                high_volume_base,
                high_volume_features,
                config,
                daily_context=context,
                forming_timestamp=forming_timestamp,
            )
        )
        for bad_history in (None, True, 0, -1, 2.5, float("inf"), "bad"):
            with self.subTest(bad_history=bad_history):
                bad_context = dict(context, history_days=bad_history)
                self.assertIsNone(
                    build_accumulation_watch(
                        closed,
                        features,
                        config,
                        daily_context=bad_context,
                        forming_timestamp=forming_timestamp,
                    )
                )
        with self.assertRaises(AccumulationError):
            observe_accumulation_trigger(
                closed,
                forming,
                replace(config, volume_baseline_mode="sma_inclusive"),
                watch=watch,
                daily_context=context,
                observed_at=forming_timestamp + timedelta(seconds=60),
            )
        for changes in (
            {"accumulation_max_base_range_pct": float("nan")},
            {"accumulation_max_breakout_distance_pct": float("inf")},
        ):
            with self.subTest(invalid_config=changes):
                with self.assertRaises(AccumulationError):
                    build_accumulation_watch(
                        closed,
                        features,
                        replace(config, **changes),
                        daily_context=context,
                        forming_timestamp=forming_timestamp,
                    )
                with self.assertRaises(ValueError):
                    make_runner(config=replace(config, **changes))

    def test_accumulation_watch_cap_is_deterministic(self):
        *_, watch, _ = accumulation_fixture()
        watches = [
            replace(watch, symbol=f"S{index:02d}", breakout_distance_pct=(40 - index) / 1000.0)
            for index in range(40)
        ]
        selected = select_accumulation_watches(watches, 32)
        self.assertEqual(len(selected), 32)
        self.assertEqual(selected[0].symbol, "S39")
        self.assertEqual(selected[-1].symbol, "S08")
        self.assertNotIn("S00", {item.symbol for item in selected})

    def test_monitor_dispatches_immediately_dedups_and_preserves_entry_cap_and_followup(self):
        config, closed, _, context, watch, forming = accumulation_fixture()
        forming_timestamp = watch.forming_timestamp
        quiet = forming.copy()
        quiet.loc[0, ["open", "high", "low", "close", "volume"]] = [100.5, 101.2, 100.4, 100.8, 100.0]

        class Feed:
            def intraday(self, symbol, now):
                current = forming if now >= forming_timestamp + timedelta(seconds=60) else quiet
                return pd.concat([closed, current], ignore_index=True), "fake"

        clock = Clock(forming_timestamp + timedelta(seconds=0.3))
        runner = make_runner(
            clock=clock,
            feed=Feed(),
            provisional_alerts=False,
            accumulation_alerts=True,
        )
        runner.config = replace(runner.config, max_trades_per_day=1)
        runner.buffers["TEST"] = closed.iloc[:-1].reset_index(drop=True)
        runner.daily_contexts["TEST"] = context
        runner.eligible_symbols = ["TEST"]
        runner.run_boundary_cycle(forming_timestamp, retry_offsets=(0.0,))
        self.assertEqual(set(runner.accumulation_watch), {"TEST"})
        watch_audit = next(item for item in runner.audit.records if item.get("event") == "accumulation_watch")
        self.assertEqual(watch_audit["candidates"], 1)
        self.assertEqual(watch_audit["selected"], 1)
        self.assertEqual(watch_audit["authoritative_universe_count"], 1)
        monitor = ProvisionalMonitor(runner, forming_timestamp, poll_seconds=0.01)
        self.assertEqual(monitor.symbols, ["TEST"])
        self.assertEqual(monitor.setups, {})

        # The earlier quiet snapshot does not get selected with hindsight.
        clock.value = forming_timestamp + timedelta(seconds=30)
        self.assertEqual(monitor._poll_once(), 0)
        clock.value = forming_timestamp + timedelta(seconds=60)
        self.assertEqual(monitor._poll_once(), 1)
        self.assertEqual(monitor._poll_once(), 0)
        self.assertEqual(runner.book.daily_count(), 0)
        self.assertEqual(runner.session_accumulation_alerts, 1)
        self.assertEqual(runner.session_provisional_alerts, 0)
        snapshot = runner.book.snapshot()
        key = accumulation_event_key("TEST", "5m", forming_timestamp)
        self.assertEqual(set(snapshot["provisional"]), {key})
        self.assertEqual(snapshot["provisional"][key]["signal"]["track"], "accumulation_forming")
        self.assertEqual(snapshot["provisional"][key]["signal"]["volume"], 12000.0)
        self.assertTrue(any(item.get("event") == "accumulation_claimed" for item in runner.audit.records))
        with mock.patch.object(runner_module, "scan_prepared_features", return_value=[]):
            deduped = runner._analyze_symbol("TEST", watch.anchor_timestamp, clock.value)
        self.assertIsNone(deduped.accumulation_watch)

        # Construct the next candle only now. It is future data at +60s and must
        # not change the forming observation, even if included in a feed response.
        final_first = forming.copy()
        final_first.loc[0, "volume"] = 60000.0
        second_timestamp = forming_timestamp + timedelta(minutes=5)
        second = pd.DataFrame(
            [
                {
                    "timestamp": second_timestamp,
                    "symbol": "TEST",
                    "timeframe": "5m",
                    "open": 106.0,
                    "high": 110.0,
                    "low": 105.5,
                    "close": 109.0,
                    "volume": 120000.0,
                }
            ]
        )[BAR_COLUMNS]
        with_future = runner._observe_accumulation(
            "TEST", watch, pd.concat([closed, forming, second], ignore_index=True)
        )
        self.assertIsNotNone(with_future)
        self.assertEqual(with_future.observed_volume, 12000.0)
        self.assertEqual(with_future.projected_volume, 60000.0)
        self.assertEqual(with_future.observed_at, forming_timestamp + timedelta(seconds=60))

        # The unchanged authoritative scanner independently qualifies the next
        # completed bar as Early; prepared and delegated scanning must agree.
        later = pd.concat([closed, final_first, second], ignore_index=True)
        prepared = prepare_scan_features(later, config, daily_context=context)
        authoritative = scan_prepared_features(prepared, config, last_bar_only=True)
        delegated = scan_bars(later, config, daily_context=context, last_bar_only=True)
        self.assertEqual([item.as_dict() for item in authoritative], [item.as_dict() for item in delegated])
        self.assertEqual(len(authoritative), 1)
        early = authoritative[0]
        self.assertEqual(early.track, "early_2bar_close")
        self.assertEqual(early.timestamp, second_timestamp)
        self.assertTrue(early.sl_cap_applied)

        confirmation_boundary = second_timestamp + timedelta(minutes=5)
        clock.value = confirmation_boundary + timedelta(seconds=1)
        self.assertTrue(
            runner._dispatch_event(
                EntryEvent(early, early.timestamp),
                confirmation_boundary,
            )
        )
        self.assertEqual(runner.book.daily_count(), 1)
        claimed = next(item for item in runner.audit.records if item.get("event") == "entry_claimed")
        self.assertTrue(claimed["provisional_followup"])
        self.assertTrue(claimed["accumulation_followup"])
        self.assertFalse(claimed["core_provisional_followup"])
        followup_text = format_m17_alert(
            early,
            rank=1,
            max_per_day=1,
            dispatch_latency_s=1.0,
            setup_timestamp=early.timestamp,
            provisional_followup=True,
            accumulation_followup=True,
        )
        self.assertIn("earlier provisional accumulation warning", followup_text)

        disabled = make_runner(
            clock=clock,
            feed=Feed(),
            provisional_alerts=False,
            accumulation_alerts=False,
        )
        disabled.accumulation_watch = {"TEST": watch}
        disabled_monitor = ProvisionalMonitor(disabled, forming_timestamp, poll_seconds=0.01)
        self.assertEqual(disabled_monitor.symbols, [])
        self.assertEqual(disabled_monitor._poll_once(), 0)

    def test_accumulation_fake_delivery_and_restart_dedup(self):
        config, closed, _, context, watch, forming = accumulation_fixture()
        observed_at = watch.forming_timestamp + timedelta(seconds=60)
        trigger = observe_accumulation_trigger(
            closed,
            forming,
            config,
            watch=watch,
            daily_context=context,
            observed_at=observed_at,
        )
        self.assertIsNotNone(trigger)
        key = accumulation_event_key("TEST", "5m", watch.forming_timestamp)
        telegram_now = [datetime(2026, 12, 23, 11, 46, 0, 123456)]
        sent = []

        def sender(token, chat, text):
            sent.append((token, chat, text))
            return True

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state17.json"
            book = EntryBook(path, observed_at.date().isoformat())
            delivery = TelegramDelivery(
                "token",
                "chat",
                workers=1,
                sender=sender,
                clock=lambda: telegram_now[0],
            )
            runner = make_runner(
                clock=Clock(observed_at),
                book=book,
                notifier=delivery,
                dry_run=False,
                accumulation_alerts=True,
            )
            try:
                self.assertTrue(runner._dispatch_accumulation(trigger))
            finally:
                delivery.close()
            self.assertEqual(len(sent), 1)
            self.assertIn("FORMING 5m, NOT CONFIRMED", sent[0][2])
            record = book.snapshot()["provisional"][key]
            self.assertEqual(record["status"], "sent")
            self.assertEqual(record["delivery"]["send_attempted_at"], telegram_now[0].isoformat())
            self.assertEqual(book.daily_count(), 0)

            reloaded = EntryBook(path, observed_at.date().isoformat())
            self.assertTrue(reloaded.has_provisional(key))
            restarted = make_runner(
                clock=Clock(observed_at),
                book=reloaded,
                dry_run=True,
                accumulation_alerts=True,
            )
            self.assertFalse(restarted._dispatch_accumulation(trigger))
            self.assertEqual(restarted.session_accumulation_alerts, 0)
            self.assertEqual(reloaded.daily_count(), 0)
            self.assertEqual(len(reloaded.snapshot()["provisional"]), 1)

    def test_accumulation_state_failure_is_fatal_not_a_feed_miss(self):
        config, closed, _, context, watch, forming = accumulation_fixture()

        class Feed:
            def intraday(self, symbol, now):
                return forming, "fake"

        clock = Clock(watch.forming_timestamp + timedelta(seconds=60))
        runner = make_runner(clock=clock, feed=Feed(), accumulation_alerts=True)
        runner.buffers["TEST"] = closed
        runner.daily_contexts["TEST"] = context
        runner.accumulation_watch = {"TEST": watch}
        monitor = ProvisionalMonitor(runner, watch.forming_timestamp, poll_seconds=0.01)
        with mock.patch.object(runner, "_dispatch_accumulation", side_effect=StateError("read-only state")):
            self.assertEqual(monitor._poll_once(), 0)
        self.assertTrue(runner._stop.is_set())
        self.assertIsInstance(runner._fatal_error, StateError)
        self.assertEqual(runner.book.daily_count(), 0)
        self.assertTrue(
            any(item.get("event") == "provisional_monitor_fatal" for item in runner.audit.records)
        )

    def test_accumulation_only_session_stops_and_joins_monitor(self):
        events = []

        class FakeMonitor:
            def __init__(self, runner, boundary):
                events.append(("init", boundary))

            def start(self):
                events.append(("start", BOUNDARY))

            def stop(self):
                events.append(("stop", BOUNDARY))

            def join(self):
                events.append(("join", BOUNDARY))

        runner = make_runner(
            clock=Clock(BOUNDARY + timedelta(seconds=1)),
            provisional_alerts=False,
            accumulation_alerts=True,
        )
        runner.prepare_session = mock.Mock(return_value={"universe": 1, "ready": 1})
        runner._sleep_until = mock.Mock()
        runner.run_boundary_cycle = mock.Mock(return_value=[])
        with mock.patch.object(runner_module, "ProvisionalMonitor", FakeMonitor), mock.patch.object(
            runner_module, "session_closes", return_value=[BOUNDARY]
        ):
            runner.run_session(stop_after_ist="10:05")
        self.assertIn(("start", BOUNDARY), events)
        self.assertIn(("join", BOUNDARY), events)
        self.assertLess(events.index(("start", BOUNDARY)), events.index(("stop", BOUNDARY)))
        self.assertLess(events.index(("stop", BOUNDARY)), events.index(("join", BOUNDARY)))


class FullLiveTimingAndProvisionalTests(unittest.TestCase):
    def test_faster_defaults_and_provisional_opt_in_are_explicit(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            runner = make_runner(wake_offset=None, retry_offsets=None)
            self.assertEqual(runner.wake_offset, 0.3)
            self.assertEqual(runner.retry_offsets, (0.3, 2.5, 6.0, 12.0))
            self.assertFalse(runner.provisional_alerts)
            self.assertTrue(runner.accumulation_alerts)
            self.assertEqual(runner.accumulation_min_elapsed_seconds, 60.0)
            self.assertEqual(runner.accumulation_max_watch, 32)
            self.assertEqual(runner.provisional_poll_seconds, 1.0)
        wake, close = next_wake_time(datetime(2026, 12, 21, 9, 19, 59))
        self.assertEqual(close, datetime(2026, 12, 21, 9, 20))
        self.assertEqual(wake, datetime(2026, 12, 21, 9, 20, 0, 300000))
        with mock.patch.dict(os.environ, {"M17_CORE_PROVISIONAL_ALERTS": "not-a-boolean"}):
            with self.assertRaises(ValueError):
                make_runner()
        with mock.patch.dict(os.environ, {"M17_PROVISIONAL_POLL_SECONDS": "0"}):
            with self.assertRaises(ValueError):
                make_runner()
        for name, value in (
            ("M17_ACCUMULATION_ALERTS", "not-a-boolean"),
            ("M17_ACCUMULATION_MIN_ELAPSED_SECONDS", "0"),
            ("M17_ACCUMULATION_MAX_WATCH", "0"),
        ):
            with self.subTest(name=name), mock.patch.dict(os.environ, {name: value}):
                with self.assertRaises(ValueError):
                    make_runner()

    def _setup_and_forming(self):
        setup = replace(
            signal("TEST", "core_confirm_high", EXPECTED),
            high=102.0,
            low=99.0,
            entry_price=102.0,
            stop_price=99.0,
        )
        setup_row = engine_frame(
            "TEST", [EXPECTED], open=100.0, high=102.0, low=99.0, close=100.0
        )
        forming = engine_frame(
            "TEST", [BOUNDARY], open=101.0, high=103.0, low=100.0, close=102.5
        )
        return setup, setup_row, forming

    def test_provisional_notice_is_opt_in_deduplicated_and_cap_independent(self):
        setup, setup_row, forming = self._setup_and_forming()
        frame = pd.concat([setup_row, forming], ignore_index=True)

        class Feed:
            def intraday(self, symbol, now):
                return frame, "fake"

        clock = Clock(BOUNDARY + timedelta(seconds=0.3))
        runner = make_runner(clock=clock, feed=Feed(), provisional_alerts=True)
        runner.config = replace(runner.config, max_trades_per_day=1)
        with mock.patch.object(runner_module, "scan_prepared_features", return_value=[setup]):
            result = runner._analyze_symbol("TEST", EXPECTED, clock.value)
        self.assertEqual(result.events, [])
        self.assertEqual(len(result.provisional), 1)
        self.assertEqual(runner.book.daily_count(), 0)
        self.assertEqual(runner._dispatch_provisional_candidates(result.provisional), 1)
        self.assertEqual(runner._dispatch_provisional_candidates(result.provisional), 0)
        self.assertEqual(runner.book.daily_count(), 0)
        self.assertEqual(len(runner.book.snapshot()["provisional"]), 1)

        # The exact same forming row is now supplied as a completed bar at the
        # next boundary. It produces a separate authoritative entry claim.
        confirmed = confirm_core_signal(setup, forming.iloc[0], runner.config)
        clock.value = BOUNDARY + timedelta(minutes=5, seconds=0.3)
        event = EntryEvent(confirmed, setup.timestamp)
        self.assertTrue(runner._dispatch_event(event, BOUNDARY + timedelta(minutes=5)))
        self.assertEqual(runner.book.daily_count(), 1)
        claimed = next(r for r in runner.audit.records if r.get("event") == "entry_claimed")
        self.assertTrue(claimed["provisional_followup"])
        self.assertEqual(claimed["rank"], 1)
        self.assertAlmostEqual(claimed["stop_price"], 99.45)

        disabled = make_runner(
            clock=Clock(BOUNDARY + timedelta(seconds=0.3)),
            feed=Feed(),
            provisional_alerts=False,
            accumulation_alerts=False,
        )
        with mock.patch.object(runner_module, "scan_prepared_features", return_value=[setup]):
            disabled_result = disabled._analyze_symbol("TEST", EXPECTED, disabled.clock())
        self.assertEqual(disabled_result.provisional, [])
        self.assertEqual(disabled.book.snapshot()["provisional"], {})

    def test_session_stops_and_joins_each_provisional_monitor(self):
        events = []
        instances = []

        class FakeMonitor:
            def __init__(self, runner, boundary):
                self.boundary = boundary
                self.stopped = False
                self.joined = False
                instances.append(self)
                events.append(("init", boundary))

            def start(self):
                events.append(("start", self.boundary))

            def stop(self):
                self.stopped = True
                events.append(("stop", self.boundary))

            def join(self):
                self.joined = True
                events.append(("join", self.boundary))

        runner = make_runner(clock=Clock(BOUNDARY + timedelta(seconds=1)), provisional_alerts=True)
        runner.prepare_session = mock.Mock(return_value={"universe": 1, "ready": 1})
        runner._sleep_until = mock.Mock()
        runner.run_boundary_cycle = mock.Mock(
            side_effect=lambda boundary, retry_offsets=None: events.append(("cycle", boundary)) or []
        )
        closes = [BOUNDARY, BOUNDARY + timedelta(minutes=5), BOUNDARY + timedelta(minutes=10)]
        with mock.patch.object(runner_module, "ProvisionalMonitor", FakeMonitor), mock.patch.object(
            runner_module, "session_closes", return_value=closes
        ):
            runner.run_session(stop_after_ist="10:05")
        self.assertEqual(len(instances), 2)
        self.assertTrue(all(item.stopped and item.joined for item in instances))
        first_stop = events.index(("stop", BOUNDARY))
        second_cycle = events.index(("cycle", BOUNDARY + timedelta(minutes=5)))
        self.assertLess(first_stop, second_cycle)

    def test_monitor_observes_a_later_forming_break_without_entry_claim(self):
        setup, _, _ = self._setup_and_forming()
        clock = Clock(BOUNDARY + timedelta(seconds=1))
        frames = [
            engine_frame("TEST", [BOUNDARY], open=101.0, high=101.0, low=100.0, close=100.5),
            engine_frame("TEST", [BOUNDARY], open=101.0, high=103.0, low=100.0, close=102.5),
        ]

        class Feed:
            def __init__(self):
                self.calls = 0

            def intraday(self, symbol, now):
                frame = frames[min(self.calls, len(frames) - 1)]
                self.calls += 1
                return frame, "fake"

        feed = Feed()
        runner = make_runner(clock=clock, feed=feed, provisional_alerts=True)
        runner.book.replace_setup("TEST", setup)
        runner.book.replace_setup("OLD", replace(setup, symbol="OLD", timestamp=EXPECTED - timedelta(minutes=5)))
        monitor = ProvisionalMonitor(runner, BOUNDARY, poll_seconds=0.01)
        self.assertEqual(set(monitor.setups), {"TEST"})
        self.assertEqual(monitor._poll_once(), 0)
        self.assertEqual(monitor._poll_once(), 1)
        self.assertEqual(monitor._poll_once(), 0)
        self.assertEqual(runner.book.daily_count(), 0)
        self.assertEqual(len(runner.book.snapshot()["provisional"]), 1)
        monitor.stop()
        self.assertEqual(monitor._poll_once(), 0)

    def test_fake_telegram_records_exact_attempt_time_for_both_alert_kinds(self):
        setup, _, forming = self._setup_and_forming()
        clock = Clock(BOUNDARY + timedelta(seconds=1))
        book = EntryBook(None, DAY.isoformat())
        telegram_now = [datetime(2026, 12, 21, 10, 0, 1, 123456)]
        sent = []

        def sender(token, chat, text):
            sent.append((token, chat, text, telegram_now[0]))
            return True

        delivery = TelegramDelivery(
            "token", "chat", workers=1, sender=sender, clock=lambda: telegram_now[0]
        )
        runner = make_runner(
            clock=clock,
            dry_run=False,
            book=book,
            notifier=delivery,
            provisional_alerts=True,
        )
        trigger = observe_core_trigger(
            setup,
            forming.iloc[0],
            runner.config,
            observed_at=clock.value,
        )
        try:
            self.assertTrue(runner._dispatch_provisional(trigger))
            confirmed = confirm_core_signal(setup, forming.iloc[0], runner.config)
            clock.value = BOUNDARY + timedelta(minutes=5, seconds=1)
            telegram_now[0] = datetime(2026, 12, 21, 10, 5, 1, 654321)
            self.assertTrue(
                runner._dispatch_event(
                    EntryEvent(confirmed, setup.timestamp),
                    BOUNDARY + timedelta(minutes=5),
                )
            )
        finally:
            delivery.close()

        self.assertEqual(len(sent), 2)
        snapshot = book.snapshot()
        provisional_record = next(iter(snapshot["provisional"].values()))
        entry_record = next(iter(snapshot["entries"].values()))
        self.assertEqual(
            provisional_record["delivery"]["send_attempted_at"],
            "2026-12-21T10:00:01.123456",
        )
        self.assertEqual(
            entry_record["delivery"]["send_attempted_at"],
            "2026-12-21T10:05:01.654321",
        )
        attempts = [r for r in runner.audit.records if r.get("event") == "telegram_send_attempt"]
        self.assertEqual(
            {r["alert_kind"]: r["send_attempted_at"] for r in attempts},
            {
                "provisional": "2026-12-21T10:00:01.123456",
                "entry": "2026-12-21T10:05:01.654321",
            },
        )
        self.assertEqual(provisional_record["status"], "sent")
        self.assertEqual(entry_record["status"], "sent")
        self.assertEqual(delivery.failed_count, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
