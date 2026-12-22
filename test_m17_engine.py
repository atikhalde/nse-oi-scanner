#!/usr/bin/env python3
"""Offline parity and provenance tests for the pinned M17 F19 engine."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import hashlib
import json
from pathlib import Path
import unittest
from unittest import mock

import pandas as pd

from m17 import ENGINE_COMMIT, live_f19_config, pdf_f19_config
from m17.backtest import BREAKEVEN_EPS, TRADE_COLUMNS, compute_metrics, run_backtest
from m17.execution import ConfirmationError, confirm_core_signal
from m17.indicators import add_features
from m17.models import Signal

ROOT = Path(__file__).resolve().parent


def bars_for(symbol="TEST", periods=6):
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-12-21 10:00", periods=periods, freq="5min"),
            "symbol": symbol,
            "timeframe": "5m",
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 1000.0,
        }
    )
    return frame


def test_config(**changes):
    base = replace(
        pdf_f19_config(),
        max_trades_per_day=None,
        round_trip_cost_bps=0.0,
        sl_buffer_pct=0.0,
        be_trigger_r=None,
        momentum_timeout_bars=None,
    )
    return replace(base, **changes)


def run_with_masks(groups, config, mask_fn):
    def fake_qualify(features, cfg):
        return mask_fn(features, cfg)

    with mock.patch("m17.backtest.qualify_signals", side_effect=fake_qualify):
        return run_backtest(pd.DataFrame(), config=config, precomputed_groups=groups)


def core_setup():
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
        high=101.0,
        low=99.0,
        entry_price=101.0,
        stop_price=99.0,
        tp1_price=105.0,
        be_price=103.0,
        risk_pct=2 / 101,
    )


def metric_row(net, net_r, symbol="TEST"):
    row = {column: 0.0 for column in TRADE_COLUMNS}
    row.update(
        symbol=symbol,
        timeframe="5m",
        session="2026-12-21",
        signal_time=pd.Timestamp("2026-12-21 10:00"),
        entry_time=pd.Timestamp("2026-12-21 10:00"),
        exit_time=pd.Timestamp("2026-12-21 10:05"),
        entry_price=100.0,
        exit_price=100.0 * (1 + net),
        risk=1.0,
        risk_pct=0.01,
        tp1_hit=False,
        exit_reason="eod",
        gross_return=net,
        net_return=net,
        gross_r=net_r,
        net_r=net_r,
        mfe_pct=0.0,
        mae_pct=0.0,
        mfe_r=0.0,
        mae_r=0.0,
        stopped_then_tp1=False,
        holding_bars=1,
        signal_track="core_confirm_high",
        rvol=20.0,
    )
    return row


class ProvenanceTests(unittest.TestCase):
    def test_f19_overlay_and_documented_engine_adaptations(self):
        cfg = pdf_f19_config()
        self.assertEqual(ENGINE_COMMIT, "aff64e06e2647b9c556c300d3c1be7ed660f87b6")
        self.assertEqual(cfg.min_body_to_range, 0.50)
        self.assertTrue(cfg.require_prev_above_all3)
        self.assertEqual(cfg.min_prior_10d_return_pct, 0.0)
        self.assertEqual(cfg.min_prior_atr_pct, 0.0020)
        self.assertTrue(cfg.enable_early_escalation_track)
        self.assertEqual(cfg.entry_mode, "confirm_high")
        self.assertEqual(cfg.max_trades_per_day, 3)
        provenance = json.loads((ROOT / "m17" / "provenance.json").read_text())
        self.assertEqual(provenance["engine_commit"], ENGINE_COMMIT)
        self.assertIn("7 early + 7 core", provenance["research_warning"])
        # Original hashes remain recorded, while each intentional engine
        # adaptation is separately pinned to its reviewed worktree hash.
        for name in ("indicators.py", "backtest.py", "config.py", "models.py", "scanner.py"):
            digest = hashlib.sha256((ROOT / "m17" / name).read_bytes()).hexdigest()
            self.assertNotEqual(digest, provenance["original_aff64e0_file_sha256"][name], name)
            self.assertEqual(digest, provenance["validated_adaptation_sha256"][name], name)
        experiment = provenance["experimental_hybrid_sl"]
        self.assertEqual(experiment["status"], "live_active_core_and_early")
        self.assertIsNone(pdf_f19_config().hybrid_sl_risk_pct)
        self.assertEqual(live_f19_config().hybrid_sl_risk_pct, 0.025)
        self.assertEqual(experiment["risk_cap_pct"], 0.025)
        self.assertEqual(set(experiment["tracks"]), {"core_confirm_high", "early_2bar_close"})
        self.assertTrue(experiment["existing_structural_actual_fill_rejection_preserved"])
        self.assertTrue(experiment["historical_comparison"].startswith("Not run:"))
        for name, expected in experiment["files_sha256"].items():
            digest = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            self.assertEqual(digest, expected, name)
        for name, expected in experiment["live_files_sha256"].items():
            digest = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            self.assertEqual(digest, expected, name)
        self.assertIn("live_f19_config", (ROOT / "m17_runner.py").read_text())


class BreakevenTests(unittest.TestCase):
    def test_lindeindia_style_residual_is_breakeven_not_infinite_win(self):
        residual = 3.165870343657673e-17
        residual_r = 1.1207923932482813e-15
        metrics = compute_metrics(pd.DataFrame([metric_row(residual, residual_r, "LINDEINDIA")]))
        self.assertEqual(metrics["wins"], 0)
        self.assertEqual(metrics["losses"], 0)
        self.assertEqual(metrics["breakeven"], 1)
        self.assertEqual(metrics["profit_factor"], 0.0)
        self.assertEqual(metrics["max_consecutive_wins"], 0)
        self.assertEqual(metrics["max_drawdown"], 0.0)
        self.assertEqual(metrics["total_net_return"], 0.0)
        self.assertEqual(metrics["by_symbol"][0]["win_rate"], 0.0)

    def test_tolerance_boundary_and_real_outcomes(self):
        rows = [
            metric_row(BREAKEVEN_EPS, BREAKEVEN_EPS, "EPS"),
            metric_row(BREAKEVEN_EPS * 2, 0.1, "WIN"),
            metric_row(-BREAKEVEN_EPS * 2, -0.1, "LOSS"),
        ]
        metrics = compute_metrics(pd.DataFrame(rows))
        self.assertEqual((metrics["wins"], metrics["losses"], metrics["breakeven"]), (1, 1, 1))
        self.assertEqual(metrics["max_consecutive_wins"], 1)
        self.assertEqual(metrics["max_consecutive_losses"], 1)

    def test_non_finite_results_are_rejected_not_counted_as_breakeven(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                compute_metrics(pd.DataFrame([metric_row(value, 0.0)]))


class ExecutionParityTests(unittest.TestCase):
    def test_core_fill_uses_next_open_and_actual_risk(self):
        cfg = test_config()
        row = pd.Series(
            {
                "timestamp": pd.Timestamp("2026-12-21 10:05"),
                "open": 102.0,
                "high": 103.0,
                "low": 100.0,
                "close": 102.5,
                "volume": 1200.0,
            }
        )
        entry = confirm_core_signal(core_setup(), row, cfg)
        self.assertEqual(entry.timestamp, datetime(2026, 12, 21, 10, 5))
        self.assertEqual(entry.entry_price, 102.0)
        self.assertEqual(entry.stop_price, 99.0)
        self.assertEqual(entry.tp1_price, 108.0)
        self.assertAlmostEqual(entry.risk_pct, 3 / 102)

    def test_core_rejects_stale_equal_high_gap_and_actual_risk_cap(self):
        cfg = test_config()
        base = {
            "timestamp": pd.Timestamp("2026-12-21 10:05"),
            "open": 100.0,
            "high": 102.0,
            "low": 99.5,
            "close": 101.0,
            "volume": 1000.0,
        }
        with self.assertRaises(ConfirmationError):
            confirm_core_signal(core_setup(), pd.Series({**base, "timestamp": pd.Timestamp("2026-12-21 10:10")}), cfg)
        with self.assertRaises(ConfirmationError):
            confirm_core_signal(core_setup(), pd.Series({**base, "high": 101.0}), cfg)
        with self.assertRaises(ConfirmationError):
            confirm_core_signal(core_setup(), pd.Series({**base, "open": 104.0, "high": 105.0}), cfg)
        with self.assertRaises(ConfirmationError):
            confirm_core_signal(core_setup(), pd.Series({**base, "open": 102.5, "high": 103.0}), cfg)

    def test_backtest_core_entry_and_exits_start_on_following_bar(self):
        cfg = test_config()
        bars = bars_for()
        # Signal bar 1; confirming/entry bar 2 touches both stop and TP.  The
        # pinned engine must ignore both until bar 3, where stop exits.
        bars.loc[2, ["open", "high", "low", "close"]] = [102.0, 110.0, 90.0, 105.0]
        bars.loc[3, ["open", "high", "low", "close"]] = [102.0, 103.0, 98.0, 100.0]
        features = add_features(bars, cfg)

        def masks(frame, active):
            early = bool(getattr(active, "require_two_bar_escalation", False))
            out = pd.Series(False, index=frame.index)
            if not early:
                out.loc[1] = True
            return out

        trades, _ = run_with_masks([("TEST", "5m", features)], cfg, masks)
        self.assertEqual(len(trades), 1)
        trade = trades.iloc[0]
        self.assertEqual(trade["entry_time"], bars.loc[2, "timestamp"])
        self.assertEqual(trade["exit_time"], bars.loc[3, "timestamp"])
        self.assertEqual(trade["entry_price"], 102.0)
        self.assertEqual(trade["exit_price"], 99.0)
        self.assertEqual(trade["exit_reason"], "stop")
        self.assertEqual(trade["holding_bars"], 1)

    def test_backtest_early_close_also_ignores_same_entry_bar_exit(self):
        cfg = test_config()
        bars = bars_for()
        bars.loc[1, ["open", "high", "low", "close"]] = [100.0, 110.0, 99.0, 100.0]
        bars.loc[2, ["open", "high", "low", "close"]] = [100.0, 101.0, 98.0, 100.0]
        features = add_features(bars, cfg)

        def masks(frame, active):
            early = bool(getattr(active, "require_two_bar_escalation", False))
            out = pd.Series(False, index=frame.index)
            if early:
                out.loc[1] = True
            return out

        trades, _ = run_with_masks([("TEST", "5m", features)], cfg, masks)
        self.assertEqual(len(trades), 1)
        trade = trades.iloc[0]
        self.assertEqual(trade["signal_track"], "early_2bar_close")
        self.assertEqual(trade["entry_time"], bars.loc[1, "timestamp"])
        self.assertEqual(trade["exit_time"], bars.loc[2, "timestamp"])
        self.assertEqual(trade["entry_price"], 100.0)
        self.assertEqual(trade["exit_reason"], "stop")

    def test_backtest_rejects_confirm_gap_above_102_percent(self):
        cfg = test_config()
        bars = bars_for()
        bars.loc[2, ["open", "high", "low", "close"]] = [104.0, 105.0, 103.0, 104.5]
        features = add_features(bars, cfg)

        def masks(frame, active):
            out = pd.Series(False, index=frame.index)
            if not bool(getattr(active, "require_two_bar_escalation", False)):
                out.loc[1] = True
            return out

        trades, _ = run_with_masks([("TEST", "5m", features)], cfg, masks)
        self.assertTrue(trades.empty)

    def test_backtest_daily_cap_is_chronological_then_higher_rvol(self):
        cfg = test_config(entry_mode="close", enable_early_escalation_track=False, max_trades_per_day=2)
        groups = []
        for symbol in ("A", "B", "C"):
            features = add_features(bars_for(symbol, periods=5), cfg)
            signal_idx = 2 if symbol == "C" else 1
            features["rvol"] = 5.0
            features.loc[signal_idx, "rvol"] = {"A": 10.0, "B": 20.0, "C": 30.0}[symbol]
            groups.append((symbol, "5m", features))

        def masks(frame, active):
            symbol = str(frame["symbol"].iloc[0])
            out = pd.Series(False, index=frame.index)
            out.loc[2 if symbol == "C" else 1] = True
            return out

        trades, metrics = run_with_masks(groups, cfg, masks)
        self.assertEqual(len(trades), 2)
        self.assertEqual(list(trades["symbol"]), ["B", "A"])
        self.assertEqual(metrics["trades"], 2)
        self.assertEqual(metrics["total_signals"], 3)

    def test_backtest_symbol_day_dedup_and_cap_match_live_claim_rules(self):
        # A has two non-overlapping candidates; B has a later candidate. Live
        # suppresses A's second claim without consuming a slot, so B can still
        # fill the remaining daily capacity.
        for cap, expected_symbols in ((None, ["A", "B"]), (2, ["A", "B"]), (1, ["A"]), (0, []), (-1, [])):
            with self.subTest(cap=cap):
                cfg = test_config(
                    entry_mode="close",
                    enable_early_escalation_track=False,
                    max_trades_per_day=cap,
                )
                groups = []
                for symbol in ("A", "B"):
                    bars = bars_for(symbol, periods=8)
                    if symbol == "A":
                        bars.loc[2, "low"] = 98.0
                        bars.loc[4, "low"] = 98.0
                    features = add_features(bars, cfg)
                    features["rvol"] = 20.0
                    groups.append((symbol, "5m", features))

                def masks(frame, active):
                    out = pd.Series(False, index=frame.index)
                    if str(frame["symbol"].iloc[0]) == "A":
                        out.loc[[1, 3]] = True
                    else:
                        out.loc[5] = True
                    return out

                trades, metrics = run_with_masks(groups, cfg, masks)
                self.assertEqual(list(trades["symbol"]), expected_symbols)
                self.assertEqual(metrics["trades"], len(expected_symbols))
                self.assertEqual(metrics["total_signals"], 3)
                self.assertLessEqual(trades.groupby(["session", "symbol"]).size().max() if len(trades) else 0, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
