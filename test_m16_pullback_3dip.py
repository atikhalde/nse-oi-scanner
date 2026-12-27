"""Regressions for the additive 1--3 dip sector pullback entry."""
from __future__ import annotations

import copy
import json
import os
import unittest
from unittest.mock import patch

import pandas as pd

import m16_audit as A
import m16_model as M
import m16_pullback_3dip as P
import m16_sector as G
import m16_runner as R
import m6_runner as shared
import m16_movers


DAY = "2026-12-24"
SYM = "TESTSYM"


def bar(hhmm, close, ema9=100.0, ema15=100.5, high=None, low=None,
        volume=1000.0, day=DAY):
    t = M.stamp(f"{day}T{hhmm}:00")
    return dict(dt=t.isoformat(), open=close,
                high=close if high is None else high,
                low=close if low is None else low, close=close,
                ema9=ema9, ema15=ema15, ema10=(ema9+ema15)/2,
                volume=volume)


def setup(side="BUY", seed="09:25", ident="k"):
    return dict(id=ident, symbol=SYM, side=side, signal="BUY-EX11" if side == "BUY" else "SELL-EX1",
                signal_bar=f"{DAY}T{seed}:00+05:30", signal_price=100.0,
                phase="armed", bos=99.0 if side == "BUY" else 101.0,
                pullback="x", rally_evidence=dict(ready=True), rally_trail=[])


def board(now, side="BUY", score=70.0, rank=1, missing=None):
    """A complete synthetic board with an explicit home-sector rank."""
    close = now.floor("5min")
    key = "persist_bull" if side == "BUY" else "persist_bear"
    other = "persist_bear" if side == "BUY" else "persist_bull"
    sectors = {"BANK": {key: float(score), other: 10.0}}
    for i in range(rank - 1):
        sectors[f"HIGH{i}"] = {key: min(99.0, float(score) + 10.0), other: 10.0}
    for i in range(max(0, 6 - rank)):
        sectors[f"LOW{i}"] = {key: max(0.0, float(score) - 10.0), other: 90.0}
    return dict(close=close.isoformat(), observed=(close + pd.Timedelta(seconds=10)).isoformat(),
                sectors=sectors, missing_sectors=list(missing or []),
                dormant_members=[], complete=not bool(missing or []))


def buy_bars(dips=1, seed="09:25"):
    """A BUY sequence with a valid sequence extreme and session VWAP."""
    times = ["10:05", "10:10", "10:15", "10:20", "10:25", "10:30"]
    out = [bar(seed, 100.0, high=100.2, low=99.8)]
    for i in range(dips):
        out.append(bar(times[i], 99.0 - i * 0.1, high=99.5 + i * 0.1,
                       low=98.5 - i * 0.1))
    reclaim = times[dips]
    out.append(bar(reclaim, 101.0, high=101.5, low=100.5))
    return out


def sell_bars():
    return [bar("09:25", 100.0, ema9=100.0, ema15=99.5, high=100.2, low=99.8),
            bar("10:05", 101.0, ema9=100.0, ema15=99.5, high=101.5, low=100.5),
            bar("10:10", 99.0, ema9=100.0, ema15=99.5, high=99.5, low=98.5)]


class Harness(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            "M16_MOVERS": "0", "M16_BLOCK_NON_FNO": "0",
            "M16_SECTOR_MODE": "advisory", "M16_LATE_ALERTS": "1",
        }, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.mapping = patch.dict(shared.SECTOR_OF, {SYM: "BANK"})
        self.mapping.start()
        self.addCleanup(self.mapping.stop)
        self.group = patch.object(m16_movers, "group_of", return_value="F&O")
        self.group.start()
        self.addCleanup(self.group.stop)

    def state(self, side="BUY", seats=1):
        st = M.fresh_state(DAY)
        st["mode"] = "live"
        st["sector_gate_required"] = True
        st["setups"]["k"] = setup(side)
        if seats == 2:
            st["setups"]["k2"] = setup(side, seed="09:30", ident="k2")
        return st

    def feed(self, st, bars, side="BUY", score=70.0, rank=1, fresh=True,
             missing=None, now_offset=30):
        for b in bars:
            st.setdefault("audit_bars", {}).setdefault(SYM, {})[b["dt"]] = dict(b)
            now = M.stamp(b["dt"]) + pd.Timedelta(minutes=5, seconds=now_offset)
            st["sector_snapshots"] = [board(now, side=side, score=score, rank=rank,
                                             missing=missing)]
            P.evaluate(st, SYM, b, now, fresh)
        return st

    def events(self, st, kind=P.KIND):
        return [e for e in st["events"] if e["kind"] == kind]


class RuleTests(Harness):
    def test_kind_is_registered_without_replacing_the_original(self):
        self.assertEqual(P.KIND, "PULLBACK_EMA_RECLAIM_3DIP_SECTOR")
        self.assertIn(P.KIND, M.ALL_ENTRY_KINDS)
        self.assertNotEqual(P.KIND, M.PULLBACK_RECLAIM_KIND)
        self.assertNotIn(P.KIND, M.ENTRY_KINDS)

    def test_one_two_and_three_dip_closes_are_accepted(self):
        for count in (1, 2, 3):
            with self.subTest(count=count):
                st = self.feed(self.state(), buy_bars(count), rank=5)
                events = self.events(st)
                self.assertEqual(len(events), 1)
                self.assertTrue(events[0]["live"])
                self.assertEqual(events[0]["pullback_reclaim"]["dip_count"], count)
                self.assertEqual(events[0]["sector_gate"]["score"], 70.0)
                self.assertEqual(events[0]["sector_gate"]["known_rank"], 5)

    def test_a_fourth_dip_close_voids_the_symbol_day(self):
        st = self.feed(self.state(), buy_bars(4))
        self.assertEqual(self.events(st), [])
        self.assertTrue(st["setups"]["k"]["p3_done"])
        self.assertEqual(st["setups"]["k"]["p3_last_reject"]["reason"], "four_dip_closes")
        # A later clean sequence cannot resurrect the voided symbol-day.
        later = [bar("10:30", 99.0, high=99.5, low=98.5),
                 bar("10:35", 101.0, high=101.5, low=100.5)]
        self.feed(st, later)
        self.assertEqual(self.events(st), [])

    def test_reclaim_must_be_the_immediately_following_candle(self):
        st = self.state()
        self.feed(st, [bar("09:25", 100.0), bar("10:05", 99.0, high=99.5, low=98.5),
                       bar("10:15", 101.0, high=101.5, low=100.5)])
        self.assertEqual(self.events(st), [])
        self.assertEqual(st["setups"]["k"]["p3_last_reject"]["reason"],
                         "feed_gap_not_adjacent")
        # The gap consumes only that sequence; a fresh adjacent sequence works.
        self.feed(st, [bar("10:20", 99.0, high=99.5, low=98.5),
                       bar("10:25", 101.0, high=101.5, low=100.5)])
        self.assertEqual(len(self.events(st)), 1)

    def test_non_five_minute_gap_is_not_an_adjacent_reclaim(self):
        st = self.feed(self.state(), [bar("09:25", 100.0),
                                      bar("10:05", 99.0, high=99.5, low=98.5),
                                      bar("10:06", 101.0, high=101.5, low=100.5)])
        self.assertEqual(self.events(st), [])
        self.assertEqual(st["setups"]["k"]["p3_last_reject"]["reason"],
                         "feed_gap_not_adjacent")

    def test_ema9_equality_is_not_a_reclaim(self):
        st = self.feed(self.state(), [bar("09:25", 100.0),
                                      bar("10:05", 99.0, high=99.5, low=98.5),
                                      bar("10:10", 100.0, ema15=99.5, high=101.0, low=99.5)])
        self.assertEqual(self.events(st), [])
        self.assertEqual(st["setups"]["k"]["p3_last_reject"]["reason"],
                         "ema9_not_reclaimed")

    def test_sequence_extreme_and_vwap_are_preserved(self):
        # The first reclaim clears EMA9 but not the dip's 102 high wick.
        st = self.feed(self.state(), [bar("09:25", 100.0),
                                      bar("10:05", 99.0, high=102.0, low=98.5),
                                      bar("10:10", 101.0, high=101.2, low=100.0)])
        self.assertEqual(self.events(st), [])
        self.assertEqual(st["setups"]["k"]["p3_last_reject"]["reason"],
                         "dip_extreme_not_cleared")
        # A heavy earlier tape can make the VWAP test fail independently.
        st = self.feed(self.state(), [bar("09:25", 200.0, volume=1000000),
                                      bar("10:05", 99.0, high=99.5, low=98.5),
                                      bar("10:10", 101.0, high=101.5, low=100.5)])
        self.assertEqual(self.events(st), [])
        self.assertEqual(st["setups"]["k"]["p3_last_reject"]["reason"],
                         "vwap_not_cleared")

    def test_seed_anchor_ignores_earlier_dips(self):
        st = self.state()
        st["setups"]["k"] = setup(seed="10:30")
        self.feed(st, [bar("10:05", 99.0, high=99.5, low=98.5),
                       bar("10:10", 101.0, high=101.5, low=100.5)])
        self.assertEqual(self.events(st), [])

    def test_cutoff_is_the_base_rule_cutoff(self):
        st = self.feed(self.state(), [bar("09:25", 100.0),
                                      bar("11:25", 99.0, high=99.5, low=98.5),
                                      bar("11:30", 101.0, high=101.5, low=100.5)])
        self.assertEqual(self.events(st), [])

    def test_sell_uses_persist_bear(self):
        st = self.feed(self.state(side="SELL"), sell_bars(), side="SELL", score=70.0)
        event = self.events(st)[0]
        self.assertEqual(event["side"], "SELL")
        self.assertEqual(event["sector_gate"]["score"], 70.0)
        self.assertEqual(event["sector_gate"]["sector"], "BANK")

    def test_only_one_new_entry_per_symbol_across_seats(self):
        st = self.feed(self.state(seats=2), buy_bars(1))
        self.assertEqual(len(self.events(st)), 1)
        self.assertTrue(all(s.get("p3_done") for s in st["setups"].values()))

    def test_original_and_new_kinds_both_fire_and_do_not_suppress_bos(self):
        st = self.state()
        bars = buy_bars(1)
        for b in bars:
            st.setdefault("audit_bars", {}).setdefault(SYM, {})[b["dt"]] = dict(b)
            now = M.stamp(b["dt"]) + pd.Timedelta(minutes=5, seconds=30)
            st["sector_snapshots"] = [board(now)]
            M.pullback_reclaim(st, SYM, b, now, True)
            P.evaluate(st, SYM, b, now, True)
        # A direct BOS on the reclaim candle is a different trade, not a twin.
        b = bars[-1]
        now = M.stamp(b["dt"]) + pd.Timedelta(minutes=5, seconds=30)
        M.emit(st, st["setups"]["k"], "DIRECT_BOS_CONFIRMED",
               M.stamp(b["dt"]), b["close"], now, True)
        kinds = [e["kind"] for e in st["events"]]
        self.assertIn(M.PULLBACK_RECLAIM_KIND, kinds)
        self.assertIn(P.KIND, kinds)
        self.assertIn("DIRECT_BOS_CONFIRMED", kinds)
        self.assertFalse(any(e.get("duplicate_of") for e in st["events"]))

    def test_rank_only_rows_below_persistence_are_not_passing(self):
        for score in (54.59, 58.28, 49.12, 48.74):
            with self.subTest(score=score):
                st = self.feed(self.state(), buy_bars(1), score=score)
                event = self.events(st)[0]
                self.assertEqual(event["sector_gate"]["status"], "block")
                self.assertFalse(event["live"])

    def test_sector_rejection_is_audit_only_and_spends_the_attempt(self):
        st = self.feed(self.state(), buy_bars(1), score=69.99)
        event = self.events(st)[0]
        self.assertFalse(event["live"])
        self.assertFalse(st["outbox"])
        self.assertTrue(st["setups"]["k"]["p3_sector_rejected"])
        self.assertTrue(st["setups"]["k"]["p3_done"])

    def test_rank_above_five_is_rejected(self):
        st = self.feed(self.state(), buy_bars(1), rank=6)
        self.assertEqual(self.events(st)[0]["sector_gate"]["status"], "block")
        self.assertFalse(self.events(st)[0]["live"])

    def test_redelivered_dip_and_reclaim_do_not_create_duplicate_alerts(self):
        st = self.state()
        seed, dip, reclaim = buy_bars(1)
        self.feed(st, [seed, dip, dip, reclaim, reclaim])
        self.assertEqual(len(self.events(st)), 1)
        self.assertEqual(self.events(st)[0]["pullback_reclaim"]["dip_count"], 1)

    def test_late_reclaim_is_audit_only(self):
        st = self.feed(self.state(), buy_bars(1), fresh=False)
        event = self.events(st)[0]
        self.assertFalse(event["live"])
        self.assertFalse(st["outbox"])
        self.assertTrue(st["setups"]["k"]["p3_late"])

    def test_non_fno_block_remains_in_force(self):
        os.environ["M16_BLOCK_NON_FNO"] = "1"
        with patch.object(m16_movers, "group_of", return_value="NON-F&O"):
            st = self.feed(self.state(), buy_bars(1))
        self.assertFalse(self.events(st)[0]["live"])
        self.assertFalse(st["outbox"])

    def test_non_finite_candle_numbers_are_not_evidence(self):
        for field, value in (("close", float("nan")), ("ema9", float("inf")),
                             ("ema15", None), ("close", "not-a-number")):
            with self.subTest(field=field, value=value):
                st = self.state()
                b = bar("10:05", 99.0, high=99.5, low=98.5)
                b[field] = value
                P.evaluate(st, SYM, b, M.stamp(b["dt"]) + pd.Timedelta(minutes=5, seconds=30), True)
                self.assertEqual(self.events(st), [])
                self.assertNotIn("p3_dips", st["setups"]["k"])

    def test_non_finite_vwap_is_not_a_sell_reclaim(self):
        st = self.state(side="SELL")
        seed, dip, reclaim = sell_bars()
        self.feed(st, [seed, dip], side="SELL")
        st.setdefault("audit_bars", {}).setdefault(SYM, {})[reclaim["dt"]] = dict(reclaim)
        now = M.stamp(reclaim["dt"]) + pd.Timedelta(minutes=5, seconds=30)
        st["sector_snapshots"] = [board(now, side="SELL")]
        with patch.object(M, "session_vwap", return_value=float("inf")):
            P.evaluate(st, SYM, reclaim, now, True)
        self.assertEqual(self.events(st), [])
        self.assertEqual(st["setups"]["k"]["p3_last_reject"]["reason"],
                         "missing_dip_extreme_or_vwap")

    def test_new_rule_does_not_mutate_legacy_pullback_state(self):
        st = self.state()
        st["setups"]["k"].update(
            pb_dip={"bar": "2026-12-24T10:05:00+05:30", "close": 99.0},
            pb_done=False, pb_emitted="2026-12-24T10:10:00+05:30",
            po_hit={"dip_bar": "2026-12-24T10:05:00+05:30"}, po_done=False)
        before = {k: copy.deepcopy(v) for k, v in st["setups"]["k"].items()
                  if k.startswith(("pb_", "po_"))}
        self.feed(st, buy_bars(4))
        after = {k: v for k, v in st["setups"]["k"].items()
                 if k.startswith(("pb_", "po_"))}
        self.assertEqual(after, before)
        self.assertTrue(st["setups"]["k"]["p3_done"])

    def test_new_state_and_event_are_json_serializable(self):
        st = self.feed(self.state(), buy_bars(2))
        json.dumps(st, allow_nan=False)

    def test_stale_sector_reason_is_not_mislabelled_as_unpublished(self):
        st = self.feed(self.state(), buy_bars(1))
        event = self.events(st)[0]
        event["live"] = False
        event["sector_gate"] = dict(event["sector_gate"],
                                    status="unknown", reason="sector board stale")
        text = R.alert_text(event)
        self.assertIn("sector board stale", text)
        self.assertNotIn("board not published", text)

    def test_audit_separates_mandatory_sector_gate_from_legacy_advisory(self):
        st = self.feed(self.state(), buy_bars(1))
        event = self.events(st)[0]
        event["movers_gate"] = dict(action="block", reason="off the list")
        coverage = '\n'.join(A.section(st, 'Executive summary and coverage'))
        rules = '\n'.join(A.section(st, 'Rules and interpretation'))
        self.assertIn("Sector mode: gate", coverage)
        self.assertNotIn("legacy fail-closed gate", coverage)
        self.assertIn("separate mandatory gate", coverage)
        self.assertIn("every fresh legacy signal", rules)
        self.assertIn("mandatory even in advisory mode", rules)
        self.assertIn("not delivery suppressions", A.movers_gate_line(st))

    def test_mixed_report_marks_advisory_board_as_legacy_only(self):
        st = self.feed(self.state(), buy_bars(1))
        legacy = copy.deepcopy(self.events(st)[0])
        legacy.update(id="legacy", kind="RUNNING_BREAK", sector_mode="advisory",
                      sector_gate_rule=None, movers_exempt_3dip_sector=False)
        legacy.pop("movers_gate", None)
        st["events"].append(legacy)
        coverage = '\n'.join(A.section(st, 'Executive summary and coverage'))
        self.assertIn("board is CONTEXT on legacy alerts", coverage)
        self.assertIn("separate mandatory gate", coverage)

    def test_alert_names_the_new_rule_and_its_evidence(self):
        st = self.feed(self.state(), buy_bars(2), rank=5)
        text = R.alert_text(self.events(st)[0])
        self.assertIn("3-DIP SECTOR RE-ENTRY", text)
        self.assertIn("2 consecutive dip close(s)", text)
        self.assertIn("sector rank 5", text)
        self.assertIn("persistence 70.00", text)


class SectorDecisionTests(unittest.TestCase):
    def setUp(self):
        self.mapping = patch.dict(shared.SECTOR_OF, {SYM: "BANK"})
        self.mapping.start()
        self.addCleanup(self.mapping.stop)

    def test_missing_future_and_stale_boards_fail_closed(self):
        now = M.stamp(f"{DAY}T10:00:30")
        self.assertEqual(G.pullback_entry_decision({}, SYM, "BUY", now)["status"], "unknown")
        future = board(now)
        future["observed"] = (now + pd.Timedelta(seconds=1)).isoformat()
        self.assertEqual(G.pullback_entry_decision(
            {"sector_snapshots": [future]}, SYM, "BUY", now)["status"], "unknown")
        stale = board(M.stamp(f"{DAY}T09:55:00"))
        stale["observed"] = M.stamp(f"{DAY}T09:55:01").isoformat()
        stale_now = M.stamp(f"{DAY}T10:00:01")
        self.assertEqual(G.pullback_entry_decision(
            {"sector_snapshots": [stale]}, SYM, "BUY", stale_now)["status"], "unknown")

    def test_latest_fully_published_board_and_observed_tie_break(self):
        now = M.stamp(f"{DAY}T10:00:30")
        old = board(M.stamp(f"{DAY}T09:55:00"), score=80.0)
        old["observed"] = M.stamp(f"{DAY}T09:55:40").isoformat()
        future = board(M.stamp(f"{DAY}T10:00:00"), score=10.0)
        future["observed"] = M.stamp(f"{DAY}T10:00:40").isoformat()
        st = {"sector_snapshots": [future, old]}
        result = G.pullback_entry_decision(st, SYM, "BUY", now)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["score"], 80.0)
        # Once the newer board is published, it is the causal board and its
        # low score must not be hidden by the older passing one.
        result = G.pullback_entry_decision(
            st, SYM, "BUY", M.stamp(f"{DAY}T10:00:41"))
        self.assertEqual(result["status"], "block")
        self.assertEqual(result["score"], 10.0)
        same_close_old = board(M.stamp(f"{DAY}T09:55:00"), score=80.0)
        same_close_old["observed"] = M.stamp(f"{DAY}T09:55:40").isoformat()
        same_close_new = board(M.stamp(f"{DAY}T09:55:00"), score=60.0)
        same_close_new["observed"] = M.stamp(f"{DAY}T09:56:00").isoformat()
        result = G.pullback_entry_decision(
            {"sector_snapshots": [same_close_old, same_close_new]}, SYM, "BUY",
            M.stamp(f"{DAY}T09:56:30"))
        self.assertEqual(result["status"], "block")
        self.assertEqual(result["score"], 60.0)

    def test_malformed_board_values_fail_closed(self):
        now = M.stamp(f"{DAY}T10:00:30")
        cases = []
        bad_metric = board(now)
        bad_metric["sectors"]["OTHER"] = None
        cases.append(bad_metric)
        non_finite = board(now)
        non_finite["sectors"]["OTHER"] = {"persist_bull": float("nan")}
        cases.append(non_finite)
        bad_dormant = board(now)
        bad_dormant["dormant_members"] = 42
        cases.append(bad_dormant)
        bad_missing = board(now)
        bad_missing["missing_sectors"] = 42
        cases.append(bad_missing)
        bad_observed = board(now)
        bad_observed["observed"] = None
        cases.append(bad_observed)
        for snap in cases:
            with self.subTest(reason=snap.get("reason")):
                result = G.pullback_entry_decision(
                    {"sector_snapshots": [snap]}, SYM, "BUY", now)
                self.assertEqual(result["status"], "unknown")
        self.assertEqual(G.pullback_entry_decision(
            {"sector_snapshots": [board(now)]}, SYM, "BUY", None)["status"], "unknown")

    def test_fail_closed_responses_keep_rule_identity_and_handle_bad_sides(self):
        now = M.stamp(f"{DAY}T10:00:30")
        missing = G.pullback_entry_decision({}, SYM, "BUY", now)
        self.assertEqual(missing["status"], "unknown")
        self.assertEqual(missing["rule"], P.KIND)
        for side in ([], {}):
            with self.subTest(side=type(side).__name__):
                result = G.pullback_entry_decision(
                    {"sector_snapshots": [board(now)]}, SYM, side, now)
                self.assertEqual(result["status"], "unknown")
                self.assertEqual(result["reason"], "invalid side")
                self.assertEqual(result["rule"], P.KIND)

    def test_missing_sectors_cannot_make_rank_five_a_pass(self):
        now = M.stamp(f"{DAY}T10:00:30")
        snap = board(now, score=80.0, rank=5, missing=["UNKNOWN"])
        result = G.pullback_entry_decision(
            {"sector_snapshots": [snap]}, SYM, "BUY", now)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["known_rank"], 5)
        self.assertEqual(result["worst_rank"], 6)


class DeliveryTests(Harness):
    def test_movers_is_replaced_only_for_the_new_kind(self):
        event = dict(kind=P.KIND, symbol=SYM, side="BUY",
                     movers_gate=dict(action="block"))
        with patch.object(m16_movers, "enabled", return_value=True), \
             patch.object(m16_movers, "gate_mode", return_value="gate"), \
             patch.object(m16_movers, "decision", return_value=dict(action="block")):
            self.assertTrue(R.movers_gate_ok(None, event, M.stamp(f"{DAY}T10:20:30")))
            event["kind"] = M.PULLBACK_RECLAIM_KIND
            self.assertFalse(R.movers_gate_ok(None, event, M.stamp(f"{DAY}T10:20:30")))

    def test_movers_block_is_context_not_a_suppression_warning(self):
        event = dict(kind=P.KIND, movers=None, movers_exempt_3dip_sector=True,
                     movers_gate=dict(action="block", reason="off the list"))
        _line, note = R.movers_context_line(event)
        self.assertIn("replaced by the mandatory 3-dip sector gate", note)
        self.assertNotIn("would be blocked", note)

    def test_send_time_sector_recheck_fail_closed(self):
        st = self.feed(self.state(), buy_bars(1))
        event = self.events(st)[0]
        now = M.stamp(event["observed"])
        self.assertTrue(R.sector_send_ok(st, event, now))
        st["sector_snapshots"][0]["sectors"]["BANK"]["persist_bull"] = 69.0
        self.assertFalse(R.sector_send_ok(st, event, now + pd.Timedelta(seconds=1)))


if __name__ == "__main__":
    unittest.main()
