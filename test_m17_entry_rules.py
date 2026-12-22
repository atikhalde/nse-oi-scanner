#!/usr/bin/env python3
"""Independent M17 F19 entry-gate and live-context regression tests.

These tests exercise the actual qualify_signals masks, causal history gates,
and the live adapter's context/feed boundaries.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
import unittest

import numpy as np
import pandas as pd

from m17 import pdf_f19_config
from m17.config import build_early_escalation_config
from m17.daily import (
    compute_daily_context_from_daily_bars,
    compute_daily_context_from_intraday_bars,
    is_daily_eligible,
)
from m17.indicators import add_features, qualify_signals
from m17.models import Signal
from m17.telegram import format_m17_alert


DAY = date(2026, 12, 21)


def alert_signal(symbol="TEST", track="early_2bar_close"):
    core = track == "core_confirm_high"
    return Signal(
        symbol=symbol,
        timeframe="5m",
        timestamp=datetime(2026, 12, 21, 9, 55),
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


def feature_row(**changes) -> pd.DataFrame:
    """One otherwise-qualified F19 row, with explicit independent inputs."""

    row = {
        "symbol": "TEST",
        "timeframe": "5m",
        "session": DAY,
        "clock_slot": "10:00",
        "_daily_hist_days": 30,
        "rvol": 20.0,
        "close": 100.0,
        "prior_range_high": 90.0,
        "volume": 1_000_000.0,
        "turnover": 100_000_000.0,
        "body_pct": 0.02,
        "body_to_range": 0.60,
        "close_pos": 0.80,
        "candle_risk_pct": 0.02,
        "atr_mult": 6.0,
        "prior_atr_pct": 0.003,
        "above_vwap": True,
        "above_ema9_ema15": True,
        "ema_trend_ok": True,
        "coil_spread_pct": 0.005,
        "prev_coil_spread_pct": 0.006,
        "prior_vol_dry_ratio": 0.50,
        "prior_vol_dry_ratio_3d": 0.40,
        "prior_10d_return_pct": 0.01,
        "prev_day_range_pct": 0.03,
        "prior_session_high": 90.0,
        "prior_session_high_ex_open": 90.0,
        "vwap": 98.0,
        # Early-track inputs.  They are inert for the Core configuration.
        "same_session_prev": True,
        "prev_bar_rvol": 6.0,
        "vol_accel_ratio": 2.0,
        "prev_bar_high": 99.0,
        "prev_above_all3": True,
        "bars_above_all3": 1,
        "bars_below_all3": 2,
        "bar_vol_pct_of_recent_daily": 0.60,
        "avg_daily_turnover_cr": 20.0,
    }
    row.update(changes)
    return pd.DataFrame([row])


def intraday_fixture():
    """Variable-price/volume sessions make turnover and EMA checks meaningful."""

    days = pd.bdate_range("2026-11-02", periods=23)
    rows = []
    for day_index, day in enumerate(days):
        # The final day is the current session and has only its first bar.
        for bar_index in range(2 if day_index < len(days) - 1 else 1):
            price = 100.0 + day_index * 0.7 + bar_index * 1.3
            rows.append(
                {
                    "timestamp": pd.Timestamp(day) + pd.Timedelta(hours=9, minutes=15 + 5 * bar_index),
                    "symbol": "TEST",
                    "timeframe": "5m",
                    "open": price - 0.2,
                    "high": price + 0.8,
                    "low": price - 0.5,
                    "close": price,
                    "volume": 1000.0 + day_index * 37.0 + bar_index * 101.0,
                }
            )
    frame = pd.DataFrame(rows)
    today = days[-1].date()
    return frame, frame[frame["timestamp"].dt.date < today], today


class EntryGateTests(unittest.TestCase):
    def setUp(self):
        self.core = replace(pdf_f19_config(), enable_early_escalation_track=False)
        self.early = build_early_escalation_config(pdf_f19_config())

    def assert_rejected(self, config, **changes):
        frame = feature_row(**changes)
        self.assertFalse(bool(qualify_signals(frame, config).iloc[0]), changes)

    def test_core_row_passes_and_each_active_core_gate_rejects(self):
        self.assertTrue(bool(qualify_signals(feature_row(), self.core).iloc[0]))
        cases = [
            {"rvol": 14.99},
            {"close": 9.99},
            {"prior_range_high": 100.0},
            {"turnover": 9_999_999.0},
            {"body_pct": 0.0149},
            {"body_to_range": 0.49},
            {"close_pos": 0.69},
            {"candle_risk_pct": 0.009},
            {"candle_risk_pct": 0.033},
            {"atr_mult": 4.99},
            {"prior_atr_pct": 0.0019},
            {"above_vwap": False},
            {"above_ema9_ema15": False},
            {"ema_trend_ok": False},
            {"coil_spread_pct": 0.0081},
            {"prior_vol_dry_ratio": 0.6501},
            {"prior_10d_return_pct": -0.0001},
            {"prev_day_range_pct": 0.0199},
            {"prior_session_high": 100.0},
            {"clock_slot": "09:55"},
            {"clock_slot": "14:35"},
            {"clock_slot": "12:30"},
            {"vwap": 90.0},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                self.assert_rejected(self.core, **changes)

    def test_early_row_passes_and_escalation_overlay_gates_reject(self):
        self.assertTrue(bool(qualify_signals(feature_row(), self.early).iloc[0]))
        cases = [
            {"same_session_prev": False},
            {"prev_bar_rvol": 4.99},
            {"vol_accel_ratio": 1.49},
            {"prev_bar_high": 100.0},
            {"prev_above_all3": False},
            {"prev_coil_spread_pct": 0.0071},
            {"bars_above_all3": 5},
            {"bar_vol_pct_of_recent_daily": 0.49},
            {"avg_daily_turnover_cr": 25.01},
            {"prior_vol_dry_ratio": 0.90, "prior_vol_dry_ratio_3d": 0.90},
            {"prior_session_high_ex_open": 100.0},
            {"candle_risk_pct": 0.046},
            {"close_pos": 0.64},
            {"atr_mult": 3.99},
            {"prior_atr_pct": 0.0019},
            {"body_to_range": 0.49},
            {"vwap": 90.0},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                self.assert_rejected(self.early, **changes)

    def test_core_does_not_silently_inherit_early_only_prev_all3_gate(self):
        # This is the pinned engine's actual F19 wiring: prevAll3 is inside
        # the two-bar branch, while Core retains its own explicit gates.
        frame = feature_row(prev_above_all3=False)
        self.assertTrue(bool(qualify_signals(frame, self.core).iloc[0]))
        self.assertFalse(bool(qualify_signals(frame, self.early).iloc[0]))

    def test_future_sessions_cannot_change_an_earlier_rows_qualification(self):
        # The first row lacks prior-day range. It is eligible while fewer than
        # six sessions are available, but must not become ineligible merely
        # because a full-frame backtest also contains later sessions.
        first = feature_row(_daily_hist_days=0, prev_day_range_pct=np.nan)
        future = [
            feature_row(
                session=(pd.Timestamp(DAY) + pd.Timedelta(days=offset)).date(),
                _daily_hist_days=0,
                prev_day_range_pct=0.03,
            )
            for offset in range(1, 6)
        ]
        frame = pd.concat([first, *future], ignore_index=True)
        full_mask = qualify_signals(frame, self.core).tolist()
        for end in range(1, len(frame) + 1):
            with self.subTest(end=end):
                prefix_mask = qualify_signals(frame.iloc[:end], self.core).tolist()
                self.assertEqual(full_mask[end - 1], prefix_mask[-1])
        self.assertTrue(full_mask[0])

    def test_injected_completed_history_still_activates_history_gates(self):
        # Live context supplies history_days including the current session.
        # Five days leaves the six-session gate off; six activates it and the
        # missing prior-day range must then fail closed.
        five = feature_row(_daily_hist_days=5, prev_day_range_pct=np.nan)
        six = feature_row(_daily_hist_days=6, prev_day_range_pct=np.nan)
        self.assertTrue(bool(qualify_signals(five, self.core).iloc[0]))
        self.assertFalse(bool(qualify_signals(six, self.core).iloc[0]))


class DailyContextTests(unittest.TestCase):
    def test_intraday_context_matches_engine_session_aggregation(self):
        frame, prior, today = intraday_fixture()
        config = pdf_f19_config()
        actual = compute_daily_context_from_intraday_bars(prior, today, config)
        self.assertIsNotNone(actual)
        features = add_features(frame, config)
        expected = features[features["session"] == today].iloc[0]
        for column in (
            "recent_daily_vol",
            "baseline_daily_vol",
            "prior_vol_dry_ratio",
            "prior_vol_dry_ratio_3d",
            "avg_daily_turnover_cr",
            "prior_5d_return_pct",
            "prior_10d_return_pct",
            "pos_in_20d_range",
            "prev_day_range_pct",
        ):
            with self.subTest(column=column):
                self.assertTrue(np.isclose(float(actual[column]), float(expected[column]), equal_nan=True))
        self.assertEqual(bool(actual["daily_ema10_above_20"]), bool(expected["daily_ema10_above_20"]))
        self.assertEqual(actual["avg_daily_turnover_source"], "intraday-sum")

    def test_daily_close_turnover_is_not_mistaken_for_intraday_sum(self):
        frame, prior, today = intraday_fixture()
        config = pdf_f19_config()
        exact = compute_daily_context_from_intraday_bars(prior, today, config)
        daily = (
            prior.assign(session=prior["timestamp"].dt.date)
            .groupby("session", as_index=False)
            .agg(timestamp=("timestamp", "last"), open=("open", "first"), high=("high", "max"),
                 low=("low", "min"), close=("close", "last"), volume=("volume", "sum"))
        )
        approximate = compute_daily_context_from_daily_bars(daily, today, config)
        self.assertEqual(approximate["avg_daily_turnover_source"], "daily-close-approximation")
        self.assertNotAlmostEqual(exact["avg_daily_turnover_cr"], approximate["avg_daily_turnover_cr"])

    def test_prefilter_keeps_gap_and_approximate_turnover_candidates(self):
        config = pdf_f19_config()
        gap = {
            "history_days": 30,
            "last_close": 7.0,
            "prev_day_range_pct": 0.03,
            "prior_vol_dry_ratio": 0.50,
            "prior_vol_dry_ratio_3d": 0.40,
            "avg_daily_turnover_cr": 5.0,
            "prior_10d_return_pct": 0.01,
        }
        self.assertTrue(is_daily_eligible(gap, config))
        early_only = dict(gap, prior_vol_dry_ratio=0.90, prior_10d_return_pct=-0.10,
                          avg_daily_turnover_cr=100.0)
        # Core is rejected, Early remains a candidate for exact intraday ADT
        # evaluation rather than being discarded using daily-close turnover.
        self.assertTrue(is_daily_eligible(early_only, config))

    def test_exact_turnover_filter_is_lossless_for_core_and_fail_open_for_fallbacks(self):
        config = pdf_f19_config()
        early_only = {
            "history_days": 12,
            "prev_day_range_pct": 0.03,
            "prior_vol_dry_ratio": 0.90,
            "prior_vol_dry_ratio_3d": 0.40,
            "prior_10d_return_pct": -0.10,
            "avg_daily_turnover_cr": 100.0,
            "avg_daily_turnover_source": "intraday-sum",
        }
        # Core is rejected by dryness/return, so exact Early ADT can remove it.
        self.assertTrue(is_daily_eligible(early_only, config))
        self.assertFalse(is_daily_eligible(early_only, config, exact_turnover=True))
        # The same approximate value must not discard a possible Early signal.
        approximate = dict(early_only, avg_daily_turnover_source="daily-close-approximation")
        self.assertTrue(is_daily_eligible(approximate, config, exact_turnover=True))
        # Shallow exact context has not activated the engine's history gates.
        shallow = dict(early_only, history_days=5)
        self.assertTrue(is_daily_eligible(shallow, config, exact_turnover=True))
        # At six sessions Core's 10d-return gate is still inactive.  High Early
        # ADT therefore must not remove an otherwise-qualified Core candidate.
        core_before_12d = dict(early_only, history_days=6, prior_vol_dry_ratio=0.50)
        self.assertTrue(is_daily_eligible(core_before_12d, config, exact_turnover=True))
        self.assertTrue(bool(qualify_signals(feature_row(
            _daily_hist_days=6, prior_10d_return_pct=-0.10,
        ), replace(config, enable_early_escalation_track=False)).iloc[0]))
        # A high-ADT symbol remains live when Core independently qualifies.
        core = dict(
            early_only,
            prior_vol_dry_ratio=0.50,
            prior_10d_return_pct=0.01,
        )
        self.assertTrue(is_daily_eligible(core, config, exact_turnover=True))
        # Lower exact ADT retains an Early-only candidate; missing exact ADT
        # cannot pass Early, while an approximate missing value stays fail-open.
        low_adt = dict(early_only, avg_daily_turnover_cr=25.0)
        self.assertTrue(is_daily_eligible(low_adt, config, exact_turnover=True))
        missing_adt = dict(early_only, avg_daily_turnover_cr=None)
        self.assertFalse(is_daily_eligible(missing_adt, config, exact_turnover=True))
        approximate_missing = dict(missing_adt, avg_daily_turnover_source="daily-close-approximation")
        self.assertTrue(is_daily_eligible(approximate_missing, config, exact_turnover=True))

    def test_shallow_prefilter_does_not_activate_engine_history_gates(self):
        config = pdf_f19_config()
        shallow = {
            "history_days": 5,
            "prev_day_range_pct": None,
            "prior_vol_dry_ratio": None,
            "prior_vol_dry_ratio_3d": None,
            "prior_10d_return_pct": -0.50,
            "avg_daily_turnover_cr": 1000.0,
            "avg_daily_turnover_source": "intraday-sum",
        }
        self.assertTrue(is_daily_eligible(shallow, config, exact_turnover=True))
        core = replace(config, enable_early_escalation_track=False)
        row = feature_row(
            _daily_hist_days=5,
            prev_day_range_pct=np.nan,
            prior_vol_dry_ratio=np.nan,
            prior_10d_return_pct=-0.50,
        )
        self.assertTrue(bool(qualify_signals(row, core).iloc[0]))

    def test_non_finite_context_fails_closed(self):
        frame, prior, today = intraday_fixture()
        broken = prior.copy()
        broken.loc[broken.index[0], "close"] = float("inf")
        with self.assertRaises(ValueError):
            compute_daily_context_from_intraday_bars(broken, today, pdf_f19_config())


class AlertWordingTests(unittest.TestCase):
    def test_core_wording_describes_confirmed_paper_fill_not_live_order(self):
        core = alert_signal("TEST", "core_confirm_high")
        text = format_m17_alert(core, rank=1, max_per_day=3, dispatch_latency_s=1.0,
                                setup_timestamp=core.timestamp)
        self.assertIn("CORE CONFIRM-HIGH (PAPER ENTRY)", text)
        self.assertIn("simulated fill", text)
        self.assertIn("no tick-level guarantee", text)
        self.assertNotIn("ENTER NOW", text)
        self.assertIn("M17 sends no exit alerts or orders", text)

    def test_early_wording_is_explicitly_paper_only(self):
        early = alert_signal("TEST", "early_2bar_close")
        text = format_m17_alert(early, rank=1, max_per_day=3, dispatch_latency_s=1.0,
                                setup_timestamp=early.timestamp)
        self.assertIn("EARLY 2-BAR CLOSE (PAPER ENTRY)", text)
        self.assertNotIn("CORE CONFIRM-HIGH", text)
        self.assertNotIn("ENTER NOW", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
