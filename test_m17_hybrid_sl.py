#!/usr/bin/env python3
"""Regressions for the opt-in M17 2.5% hybrid-SL backtest variant."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import pandas as pd

from m17 import live_f19_config, pdf_f19_config
from m17.backtest import HYBRID_TRADE_COLUMNS, TRADE_COLUMNS, run_backtest
from m17.config import build_early_escalation_config
from m17.execution import ConfirmationError, confirm_core_signal, observe_core_trigger
from m17.hybrid_sl import apply_hybrid_sl_cap
from m17.indicators import add_features
from m17.models import Signal
from m17.scanner import scan_bars
import m17_hybrid_sl_backtest as comparison

UNSET = object()


def test_config(**changes):
    base = replace(
        pdf_f19_config(),
        max_trades_per_day=None,
        round_trip_cost_bps=0.0,
        sl_buffer_pct=0.0,
        be_trigger_r=1.0,
        trail_trigger_r=1.5,
        momentum_timeout_bars=12,
        momentum_min_r=1.0,
    )
    return replace(base, **changes)


def bars_for(periods=6):
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-12-21 10:00", periods=periods, freq="5min"),
            "symbol": "TEST",
            "timeframe": "5m",
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 1000.0,
        }
    )


def run_masked(bars, config, *, early: bool, cap=UNSET):
    active_config = config if cap is UNSET else replace(config, hybrid_sl_risk_pct=cap)
    features = add_features(bars, active_config)

    def masks(frame, active):
        is_early = bool(getattr(active, "require_two_bar_escalation", False))
        out = pd.Series(False, index=frame.index)
        if is_early == early:
            out.loc[1] = True
        return out

    with mock.patch("m17.backtest.qualify_signals", side_effect=masks):
        return run_backtest(
            pd.DataFrame(),
            config=active_config,
            precomputed_groups=[("TEST", "5m", features)],
        )


def core_wide_fixture():
    bars = bars_for()
    bars.loc[1, ["open", "high", "low", "close"]] = [100.0, 101.0, 99.0, 100.5]
    bars.loc[2, ["open", "high", "low", "close"]] = [102.0, 103.0, 100.0, 102.5]
    bars.loc[3:, ["open", "high", "low", "close"]] = [100.0, 101.0, 100.0, 100.0]
    return bars


def early_wide_fixture():
    bars = bars_for()
    bars.loc[1, ["open", "high", "low", "close"]] = [100.0, 110.0, 96.0, 100.0]
    bars.loc[2:, ["open", "high", "low", "close"]] = [100.0, 101.0, 98.0, 100.0]
    return bars


class HybridStopHelperTests(unittest.TestCase):
    def test_cap_raises_only_a_wide_structural_stop(self):
        stop, applied = apply_hybrid_sl_cap(100.0, 96.0, 0.025)
        self.assertAlmostEqual(stop, 97.5)
        self.assertTrue(applied)

    def test_tighter_or_equal_structural_stop_is_not_loosened(self):
        for structural in (98.0, 97.5):
            with self.subTest(structural=structural):
                stop, applied = apply_hybrid_sl_cap(100.0, structural, 0.025)
                self.assertEqual(stop, structural)
                self.assertFalse(applied)

    def test_none_preserves_the_structural_stop(self):
        stop, applied = apply_hybrid_sl_cap(100.0, 96.0, None)
        self.assertEqual(stop, 96.0)
        self.assertFalse(applied)


class HybridBacktestTests(unittest.TestCase):
    def test_default_and_explicit_none_are_identical(self):
        cfg = test_config()
        baseline, baseline_metrics = run_masked(core_wide_fixture(), cfg, early=False)
        disabled, disabled_metrics = run_masked(core_wide_fixture(), cfg, early=False, cap=None)
        pd.testing.assert_frame_equal(baseline, disabled)
        self.assertEqual(baseline_metrics, disabled_metrics)
        self.assertEqual(list(baseline.columns), TRADE_COLUMNS)
        self.assertNotIn("hybrid_sl_risk_pct", baseline_metrics)
        self.assertEqual(baseline.iloc[0]["stop_price"], 99.0)
        self.assertEqual(baseline.iloc[0]["tp1_price"], 108.0)

    def test_core_wide_stop_is_capped_and_all_r_levels_are_recalculated(self):
        trades, metrics = run_masked(core_wide_fixture(), test_config(), early=False, cap=0.025)
        self.assertEqual(len(trades), 1)
        trade = trades.iloc[0]
        self.assertEqual(trade["signal_track"], "core_confirm_high")
        self.assertEqual(trade["entry_price"], 102.0)
        self.assertEqual(trade["structural_stop_price"], 99.0)
        self.assertAlmostEqual(trade["structural_risk_pct"], 3.0 / 102.0)
        self.assertAlmostEqual(trade["stop_price"], 99.45)
        self.assertAlmostEqual(trade["risk"], 2.55)
        self.assertAlmostEqual(trade["risk_pct"], 0.025)
        self.assertAlmostEqual(trade["tp1_price"], 107.10)
        self.assertAlmostEqual(trade["be_price"], 104.55)
        self.assertAlmostEqual(trade["trail_arm_price"], 105.825)
        self.assertAlmostEqual(trade["momentum_target_price"], 104.55)
        self.assertTrue(bool(trade["sl_cap_applied"]))
        self.assertEqual(list(trades.columns), TRADE_COLUMNS + HYBRID_TRADE_COLUMNS)
        self.assertEqual(metrics["hybrid_sl_risk_pct"], 0.025)
        self.assertEqual(metrics["sl_cap_applied_trades"], 1)

    def test_early_wide_stop_is_capped_and_all_r_levels_are_recalculated(self):
        trades, metrics = run_masked(early_wide_fixture(), test_config(), early=True, cap=0.025)
        self.assertEqual(len(trades), 1)
        trade = trades.iloc[0]
        self.assertEqual(trade["signal_track"], "early_2bar_close")
        self.assertEqual(trade["entry_price"], 100.0)
        self.assertEqual(trade["structural_stop_price"], 96.0)
        self.assertAlmostEqual(trade["structural_risk_pct"], 0.04)
        self.assertAlmostEqual(trade["stop_price"], 97.5)
        self.assertAlmostEqual(trade["risk"], 2.5)
        self.assertAlmostEqual(trade["risk_pct"], 0.025)
        self.assertAlmostEqual(trade["tp1_price"], 105.0)
        self.assertAlmostEqual(trade["be_price"], 102.5)
        self.assertAlmostEqual(trade["trail_arm_price"], 103.75)
        self.assertAlmostEqual(trade["momentum_target_price"], 102.5)
        self.assertTrue(bool(trade["sl_cap_applied"]))
        self.assertEqual(metrics["sl_cap_applied_trades"], 1)

    def test_early_tighter_structural_stop_is_unchanged(self):
        bars = bars_for()
        bars.loc[1, ["open", "high", "low", "close"]] = [100.0, 101.0, 99.0, 100.0]
        bars.loc[2:, ["open", "high", "low", "close"]] = [100.0, 101.0, 99.5, 100.0]
        trades, metrics = run_masked(bars, test_config(), early=True, cap=0.025)
        self.assertEqual(len(trades), 1)
        trade = trades.iloc[0]
        self.assertEqual(trade["structural_stop_price"], 99.0)
        self.assertEqual(trade["stop_price"], 99.0)
        self.assertEqual(trade["tp1_price"], 102.0)
        self.assertFalse(bool(trade["sl_cap_applied"]))
        self.assertEqual(metrics["sl_cap_applied_trades"], 0)

    def test_existing_actual_fill_risk_rejection_is_not_relaxed(self):
        cases = (
            ("core", False, 98.0),   # 4 / 102 = 3.92% > Core 3.2%
            ("early", True, 95.0),  # 5 / 100 = 5.0% > Early 4.5%
        )
        for name, early, signal_low in cases:
            with self.subTest(track=name):
                bars = core_wide_fixture() if not early else early_wide_fixture()
                bars.loc[1, "low"] = signal_low
                for cap in (UNSET, 0.025):
                    with self.subTest(track=name, cap=cap):
                        trades, _ = run_masked(bars, test_config(), early=early, cap=cap)
                        self.assertTrue(trades.empty)

    def test_empty_hybrid_runs_keep_their_audit_schema_and_metrics(self):
        for kwargs in (
            {"bars": bars_for(periods=0)},
            {"bars": pd.DataFrame(), "precomputed_groups": []},
        ):
            with self.subTest(kwargs=kwargs):
                trades, metrics = run_backtest(
                    **kwargs,
                    config=test_config(hybrid_sl_risk_pct=0.025),
                )
                self.assertTrue(trades.empty)
                self.assertEqual(list(trades.columns), TRADE_COLUMNS + HYBRID_TRADE_COLUMNS)
                self.assertEqual(metrics["hybrid_sl_risk_pct"], 0.025)
                self.assertEqual(metrics["sl_cap_applied_trades"], 0)

    def test_invalid_caps_fail_even_when_there_are_no_bars(self):
        for value in (0.0, -0.1, 1.0, 1.1, float("nan"), float("inf"), "bad"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                run_backtest(
                    pd.DataFrame(),
                    config=test_config(hybrid_sl_risk_pct=value),
                    precomputed_groups=[],
                )

    def test_non_candle_low_structural_mode_is_not_silently_reinterpreted(self):
        with self.assertRaises(ValueError):
            run_backtest(
                pd.DataFrame(),
                config=test_config(sl_mode="ema9", hybrid_sl_risk_pct=0.025),
                precomputed_groups=[],
            )


class HybridComparisonRunnerTests(unittest.TestCase):
    def test_csv_loader_accepts_valid_naive_ist_candles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bars.csv"
            bars_for().to_csv(path, index=False)
            loaded = comparison.load_bars(path)
        self.assertEqual(len(loaded), 6)
        self.assertIsNone(loaded["timestamp"].dt.tz)

    def test_csv_loader_rejects_dirty_or_ambiguous_data(self):
        cases = (
            "missing_column", "duplicate", "non_finite", "invalid_high", "nonpositive_low",
            "aware_timestamp", "blank_symbol",
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bars.csv"
            for case in cases:
                with self.subTest(case=case):
                    frame = bars_for()
                    if case == "missing_column":
                        frame = frame.drop(columns=["volume"])
                    elif case == "duplicate":
                        frame = pd.concat([frame, frame], ignore_index=True)
                    elif case == "non_finite":
                        frame.loc[0, "open"] = float("nan")
                    elif case == "invalid_high":
                        frame.loc[0, "high"] = 99.0
                    elif case == "nonpositive_low":
                        frame.loc[0, "low"] = 0.0
                    elif case == "aware_timestamp":
                        frame["timestamp"] = pd.date_range(
                            "2026-12-21 10:00",
                            periods=6,
                            freq="5min",
                            tz="Asia/Kolkata",
                        )
                    elif case == "blank_symbol":
                        frame.loc[0, "symbol"] = ""
                    frame.to_csv(path, index=False)
                    with self.assertRaises(ValueError):
                        comparison.load_bars(path)

    def test_paired_runner_uses_the_same_input_and_reports_deltas(self):
        bars = pd.DataFrame({"symbol": ["TEST"]})
        cfg = test_config()
        calls = []

        def fake_run(input_bars, config):
            cap = getattr(config, "hybrid_sl_risk_pct", None)
            calls.append((input_bars, config, cap))
            if cap is None:
                return (
                    pd.DataFrame({"risk_pct": [0.03]}),
                    {"trades": 1, "expectancy_r": 0.5, "avg_risk_pct": 0.03},
                )
            return (
                pd.DataFrame({"risk_pct": [0.025]}),
                {
                    "trades": 1,
                    "expectancy_r": 0.25,
                    "avg_risk_pct": 0.025,
                    "sl_cap_applied_trades": 1,
                },
            )

        with mock.patch.object(comparison, "run_backtest", side_effect=fake_run):
            baseline, hybrid, payload = comparison.compare_bars(bars, cfg, risk_cap_pct=0.025)

        self.assertEqual(len(calls), 2)
        self.assertIs(calls[0][0], bars)
        self.assertIs(calls[1][0], bars)
        self.assertIsNot(calls[0][1], cfg)
        self.assertIsNot(calls[1][1], cfg)
        self.assertIsNone(calls[0][1].hybrid_sl_risk_pct)
        self.assertEqual(calls[1][1].hybrid_sl_risk_pct, 0.025)
        self.assertIsNone(calls[0][2])
        self.assertEqual(calls[1][2], 0.025)
        self.assertEqual(baseline.iloc[0]["risk_pct"], 0.03)
        self.assertEqual(hybrid.iloc[0]["risk_pct"], 0.025)
        summary = payload["summary"]
        self.assertEqual(summary["baseline_max_risk_pct"], 0.03)
        self.assertEqual(summary["hybrid_max_risk_pct"], 0.025)
        self.assertEqual(summary["sl_cap_applied_trades"], 1)
        self.assertEqual(summary["metrics"]["expectancy_r"]["baseline"], 0.5)
        self.assertEqual(summary["metrics"]["expectancy_r"]["hybrid"], 0.25)
        self.assertEqual(summary["metrics"]["expectancy_r"]["delta_hybrid_minus_baseline"], -0.25)
        self.assertTrue(summary["existing_signal_and_actual_fill_rejections_preserved"])


def live_core_setup(low=99.0):
    return Signal(
        symbol="TEST",
        timeframe="5m",
        timestamp=datetime(2026, 12, 21, 10, 0),
        close=100.0,
        volume=1000.0,
        relative_volume=20.0,
        breakout_line=99.0,
        vwap=99.0,
        atr=1.0,
        track="core_confirm_high",
        open=100.0,
        high=102.0,
        low=low,
        entry_price=102.0,
        stop_price=low,
        tp1_price=108.0,
        risk_pct=(102.0 - low) / 102.0,
    )


def live_core_row():
    return pd.Series(
        {
            "timestamp": pd.Timestamp("2026-12-21 10:05"),
            "open": 101.0,
            "high": 103.0,
            "low": 100.0,
            "close": 102.5,
            "volume": 1200.0,
        }
    )


class LiveHybridActivationTests(unittest.TestCase):
    def test_live_preset_enables_both_tracks_without_changing_research_baseline(self):
        baseline = pdf_f19_config()
        live = live_f19_config()
        self.assertIsNone(baseline.hybrid_sl_risk_pct)
        self.assertEqual(live.hybrid_sl_risk_pct, 0.025)
        self.assertEqual(build_early_escalation_config(live).hybrid_sl_risk_pct, 0.025)

    def test_live_core_actual_fill_uses_cap_after_structural_rejection(self):
        cfg = test_config(hybrid_sl_risk_pct=0.025)
        confirmed = confirm_core_signal(live_core_setup(), live_core_row(), cfg)
        self.assertEqual(confirmed.entry_price, 102.0)
        self.assertEqual(confirmed.structural_stop_price, 99.0)
        self.assertAlmostEqual(confirmed.stop_price, 99.45)
        self.assertAlmostEqual(confirmed.risk_pct, 0.025)
        self.assertAlmostEqual(confirmed.tp1_price, 107.10)
        self.assertAlmostEqual(confirmed.be_price, 104.55)
        self.assertAlmostEqual(confirmed.trail_arm_price, 105.825)
        self.assertAlmostEqual(confirmed.momentum_target_price, 104.55)
        self.assertTrue(confirmed.sl_cap_applied)
        paired, _ = run_masked(core_wide_fixture(), cfg, early=False, cap=0.025)
        paired_row = paired.iloc[0]
        for field in (
            "entry_price", "structural_stop_price", "structural_risk_pct", "stop_price",
            "risk_pct", "tp1_price", "be_price", "trail_arm_price", "momentum_target_price",
        ):
            with self.subTest(track="core", field=field):
                self.assertAlmostEqual(getattr(confirmed, field), paired_row[field])
        self.assertEqual(confirmed.sl_cap_applied, bool(paired_row["sl_cap_applied"]))

        provisional = observe_core_trigger(
            live_core_setup(),
            live_core_row(),
            cfg,
            observed_at=datetime(2026, 12, 21, 10, 7),
        )
        self.assertEqual(provisional.forming_timestamp, datetime(2026, 12, 21, 10, 5))
        self.assertAlmostEqual(provisional.signal.stop_price, confirmed.stop_price)
        self.assertAlmostEqual(provisional.signal.tp1_price, confirmed.tp1_price)
        self.assertAlmostEqual(provisional.signal.be_price, confirmed.be_price)
        self.assertAlmostEqual(provisional.signal.trail_arm_price, confirmed.trail_arm_price)
        self.assertAlmostEqual(
            provisional.signal.momentum_target_price, confirmed.momentum_target_price
        )
        with self.assertRaises(ConfirmationError):
            observe_core_trigger(
                live_core_setup(),
                live_core_row(),
                cfg,
                observed_at=datetime(2026, 12, 21, 10, 10),
            )

    def test_live_core_cap_cannot_rescue_structural_risk_rejection(self):
        with self.assertRaisesRegex(ConfirmationError, "structural risk"):
            confirm_core_signal(
                live_core_setup(low=95.0),
                live_core_row(),
                test_config(hybrid_sl_risk_pct=0.025),
            )

    def test_live_early_scanner_applies_the_same_cap(self):
        def masks(frame, active):
            out = pd.Series(False, index=frame.index)
            if bool(getattr(active, "require_two_bar_escalation", False)):
                out.loc[1] = True
            return out

        with mock.patch("m17.scanner.qualify_signals", side_effect=masks):
            signals = scan_bars(
                early_wide_fixture(),
                test_config(hybrid_sl_risk_pct=0.025),
            )
        self.assertEqual(len(signals), 1)
        early = signals[0]
        self.assertEqual(early.track, "early_2bar_close")
        self.assertEqual(early.entry_price, 100.0)
        self.assertEqual(early.structural_stop_price, 96.0)
        self.assertAlmostEqual(early.stop_price, 97.5)
        self.assertAlmostEqual(early.tp1_price, 105.0)
        self.assertAlmostEqual(early.be_price, 102.5)
        self.assertAlmostEqual(early.trail_arm_price, 103.75)
        self.assertAlmostEqual(early.momentum_target_price, 102.5)
        self.assertTrue(early.sl_cap_applied)
        cfg = test_config(hybrid_sl_risk_pct=0.025)
        paired, _ = run_masked(early_wide_fixture(), cfg, early=True)
        paired_row = paired.iloc[0]
        for field in (
            "entry_price", "structural_stop_price", "structural_risk_pct", "stop_price",
            "risk_pct", "tp1_price", "be_price", "trail_arm_price", "momentum_target_price",
        ):
            with self.subTest(track="early", field=field):
                self.assertAlmostEqual(getattr(early, field), paired_row[field])
        self.assertEqual(early.sl_cap_applied, bool(paired_row["sl_cap_applied"]))

    def test_legacy_keyword_override_still_disables_a_configured_cap(self):
        trades, metrics = run_backtest(
            pd.DataFrame(),
            config=test_config(hybrid_sl_risk_pct=0.025),
            precomputed_groups=[],
            hybrid_sl_risk_pct=None,
        )
        self.assertEqual(list(trades.columns), TRADE_COLUMNS)
        self.assertNotIn("hybrid_sl_risk_pct", metrics)


if __name__ == "__main__":
    unittest.main(verbosity=2)
