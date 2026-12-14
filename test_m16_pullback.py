"""The pullback-reclaim re-entry: a second, separate entry alert.

Asked for on 2026-12-14, against three TradingView charts (MFSL, SWIGGY,
ANGELONE). The rule as specified:

    after an original entry, a candle CLOSES below EMA9 or EMA15
    the NEXT candle closes back above EMA9          -> BUY re-entry alert
    mirrored for SELL (close above either, close back below EMA9)

It is deliberately NOT a BOS test: no swing level, no fib band, no second
pullback. The original BOS engine is untouched — this adds a new entry kind
beside it, and these tests pin both the new behaviour and the fact that the old
one still runs unchanged.

The EMA15 point is the subtle one. Every one of the three supplied charts draws
EMA9 *and* EMA15, and the engine only ever computed EMA9/EMA10. "EMA9 or EMA15"
is only meaningful if the dip can be signalled by EMA15 alone — on ANGELONE
2026-12-11 the 10:00 candle closed 381.20, below EMA15 (381.24) but above EMA9
(381.44). If the dip required EMA9 too, that chart would not exist.
"""
import os
import unittest

import pandas as pd

import m16_model as M


IST = "Asia/Kolkata"
SEED = "2026-12-11"


def bar(hhmm, close, ema9, ema15, day=SEED):
    return dict(dt=f"{day}T{hhmm}:00+05:30", close=close, ema9=ema9, ema15=ema15)


def at(hhmm, day=SEED):
    t = pd.Timestamp(f"{day}T{hhmm}:00+05:30")
    return t.tz_convert(IST) if t.tz else t.tz_localize(IST)


def closed_at(hhmm, lag_seconds=30, day=SEED):
    """When a poller actually sees a bar: just after it closed.

    The BOS contract only accepts a completed candle, so a harness that hands
    in the bar's own start time is modelling something that never happens.
    """
    return at(hhmm, day) + pd.Timedelta(minutes=5, seconds=lag_seconds)


def setup(side="BUY", seed="09:25"):
    return dict(id="k", symbol="TESTSYM", side=side, signal="BUY-EX11",
                signal_bar=f"{SEED}T{seed}:00+05:30", signal_price=100.0,
                anchor=0.0, peak=0.0, peak_bar=f"{SEED}T{seed}:00+05:30",
                phase="armed", rally_evidence=dict(ready=True), rally_trail=[],
                last_checked_bar=f"{SEED}T{seed}:00+05:30", bos=0.0, pullback="x")


class Harness(unittest.TestCase):
    def setUp(self):
        os.environ["M16_SECTOR_MODE"] = "advisory"
        self._prev = os.environ.get("M16_MOVERS")
        os.environ["M16_MOVERS"] = "0"

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("M16_MOVERS", None)
        else:
            os.environ["M16_MOVERS"] = self._prev

    def state(self, side="BUY", seed="09:25", entry_bar=None):
        st = M.fresh_state(SEED)
        st["mode"] = "offline_replay"
        st["setups"]["k"] = setup(side, seed)
        # The re-entry anchors on the delivered ENTRY, not the seed. Record one
        # so the harness models a symbol that has actually been entered.
        st["events"].append(dict(
            id="orig", symbol="TESTSYM", side=side, kind="DIRECT_BOS_CONFIRMED",
            bar=entry_bar or f"{SEED}T{seed}:00+05:30", seed=f"{SEED}T{seed}:00+05:30",
            observed=f"{SEED}T{seed}:30+05:30", price=100.0, live=True))
        return st

    def feed(self, st, bars, fresh=True, lag_seconds=30):
        """Feed closes the way a live cycle does: after each candle closes.

        `fresh=True` is the normal live case (a poll seconds after the close).
        `fresh=False` models a bar recovered late -- recorded, never delivered.
        """
        for b in bars:
            M.pullback_reclaim(st, "TESTSYM", b,
                               closed_at(b["dt"][11:16], lag_seconds), fresh)
        return st


class BuyReclaimTests(Harness):
    def test_dip_then_reclaim_emits_one_entry(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),    # below both: the dip
            bar("10:10", 101.0, 100.2, 100.6),   # back above EMA9: the re-entry
        ])
        self.assertEqual(len(st["events"]), 2)   # the original entry + the re-entry
        event = st["events"][-1]
        self.assertEqual(event["kind"], M.PULLBACK_RECLAIM_KIND)
        self.assertEqual(event["side"], "BUY")
        self.assertEqual(event["price"], 101.0)
        self.assertEqual(event["bar"], f"{SEED}T10:10:00+05:30")

    def test_the_dip_is_carried_on_the_event_for_the_alert_to_state(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ])
        dip = st["events"][-1]["pullback_reclaim"]["dip"]
        self.assertEqual(dip["bar"], f"{SEED}T10:05:00+05:30")
        self.assertEqual(dip["close"], 99.0)

    def test_ema15_alone_can_signal_the_dip(self):
        """ANGELONE's shape: below EMA15 but still above EMA9."""
        st = self.feed(self.state(), [
            bar("10:00", 100.5, 100.0, 101.0),   # below EMA15 only
            bar("10:05", 102.0, 100.2, 100.9),   # reclaims EMA9
        ])
        self.assertEqual(len(st["events"]), 2)   # original + re-entry
        self.assertEqual(st["events"][-1]["pullback_reclaim"]["dip"]["below"], "EMA15")

    def test_ema9_alone_can_signal_the_dip(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.5, 100.0, 99.0),     # below EMA9 only
            bar("10:10", 100.5, 100.2, 99.1),
        ])
        self.assertEqual(len(st["events"]), 2)   # original + re-entry
        self.assertEqual(st["events"][-1]["pullback_reclaim"]["dip"]["below"], "EMA9")

    def test_both_emas_are_named_when_both_are_broken(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ])
        self.assertEqual(st["events"][-1]["pullback_reclaim"]["dip"]["below"], "EMA9+EMA15")


class MirrorAndLimitTests(Harness):
    def test_sell_mirror_requires_a_close_back_below_ema9(self):
        st = self.feed(self.state("SELL"), [
            bar("10:05", 105.0, 103.0, 102.5),   # above both: the dip for a SELL
            bar("10:10", 101.0, 103.2, 102.7),   # back below EMA9: the re-entry
        ])
        self.assertEqual(len(st["events"]), 2)   # original + re-entry
        self.assertEqual(st["events"][-1]["side"], "SELL")
        self.assertEqual(st["events"][-1]["price"], 101.0)

    def test_sell_does_not_fire_on_a_close_that_stays_above_ema9(self):
        st = self.feed(self.state("SELL"), [
            bar("10:05", 105.0, 103.0, 102.5),
            bar("10:10", 103.5, 103.2, 102.7),   # still above EMA9: no reclaim
        ])
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_only_the_first_reclaim_fires_then_the_symbol_is_done(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),   # first reclaim -> alert
            bar("10:15", 99.0, 100.3, 100.7),    # another dip
            bar("10:20", 102.0, 100.4, 100.8),   # would reclaim again -> must NOT
        ])
        self.assertEqual(len(st["events"]), 2)   # original + exactly one re-entry

    def test_a_second_dip_before_the_reclaim_extends_the_same_pullback(self):
        """A long shallow pullback still produces exactly one honest re-entry."""
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 99.2, 100.1, 100.6),
            bar("10:15", 99.4, 100.2, 100.7),
            bar("10:20", 101.0, 100.3, 100.8),   # reclaims after three dips
        ])
        self.assertEqual(len(st["events"]), 2)   # original + one re-entry
        self.assertEqual(st["events"][-1]["bar"], f"{SEED}T10:20:00+05:30")
        # The dip reported is the LAST one, the candle actually reclaimed from.
        self.assertEqual(st["events"][-1]["pullback_reclaim"]["dip"]["bar"],
                         f"{SEED}T10:15:00+05:30")


class GuardTests(Harness):
    def test_a_dip_before_the_original_entry_is_ignored(self):
        st = self.feed(self.state(seed="10:30"), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 102.0, 100.2, 99.6),
        ])
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_no_dip_means_no_reentry(self):
        st = self.feed(self.state(), [
            bar("10:05", 101.0, 100.0, 99.5),
            bar("10:10", 102.0, 100.2, 99.6),
        ])
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_a_feed_gap_is_not_a_reclaim(self):
        """Two closes 15 minutes apart are not adjacent candles."""
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:20", 102.0, 100.2, 100.6),   # gap: not "the next candle"
        ])
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_missing_ema_data_does_not_raise_or_emit(self):
        st = self.state()
        M.pullback_reclaim(st, "TESTSYM", dict(dt=f"{SEED}T10:05:00+05:30", close=99.0),
                           at("10:05"), False)
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_a_bar_from_another_session_is_ignored(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5, day="2026-12-10"),
            bar("10:10", 102.0, 100.2, 100.6, day="2026-12-10"),
        ])
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])


class AnchorTests(Harness):
    """The re-entry anchors on the delivered ENTRY, not on the seed.

    Found on the 2026-12-11 archive: MTARTECH was seeded at 09:35 but its entry
    alert only went out at 11:45. Anchoring on the seed fired a re-entry at
    10:00 -- an hour and three quarters before the trader had been told to
    enter at all. These tests pin the entry anchor.
    """

    def test_no_reentry_before_any_original_entry_exists(self):
        st = M.fresh_state(SEED)
        st["mode"] = "offline_replay"
        st["setups"]["k"] = setup()          # a seed, but no entry event yet
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_a_dip_between_the_seed_and_the_entry_is_ignored(self):
        """MTARTECH's shape: seed 09:35, entry 11:45."""
        st = self.state(seed="09:35", entry_bar=f"{SEED}T11:40:00+05:30")
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_a_dip_after_the_entry_still_fires(self):
        st = self.state(seed="09:35", entry_bar=f"{SEED}T10:00:00+05:30")
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND]
        self.assertEqual(len(pb), 1)

    def test_the_latest_entry_is_the_anchor(self):
        """Two originals: the dip must be after the SECOND one."""
        st = self.state(seed="09:25", entry_bar=f"{SEED}T09:25:00+05:30")
        st["events"].append(dict(id="orig2", symbol="TESTSYM", side="BUY",
                                 kind="CLOSE_CONFIRMED", bar=f"{SEED}T11:00:00+05:30",
                                 seed=f"{SEED}T09:25:00+05:30",
                                 observed=f"{SEED}T11:00:30+05:30", price=101.0, live=True))
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        # 10:05 is after 09:25 but BEFORE the 11:00 entry
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_a_reentry_is_not_an_anchor_for_another(self):
        self.assertNotIn(M.PULLBACK_RECLAIM_KIND, M.ENTRY_KINDS)


class SeedVsEntryWordingTests(Harness):
    """The alert must not call the seed "the original entry".

    22 of the 102 entries in the 12-11 archive have seed != entry bar, some by
    30 minutes (M&M 09:30 -> 09:55). The anchor is the ENTRY, and the text has
    to say so or a reader is told to look for a dip after the wrong candle.
    """

    def test_a_seed_that_differs_from_the_entry_is_named_separately(self):
        import m16_runner as R
        st = self.state(seed="09:30", entry_bar=f"{SEED}T09:55:00+05:30")
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND][0]
        text = R.alert_text(pb)
        self.assertIn("after the 09:55 original entry (seed 09:30)", text)
        self.assertEqual(pb["pullback_reclaim"]["anchor_bar"], f"{SEED}T09:55:00+05:30")
        self.assertEqual(pb["pullback_reclaim"]["seed_bar"], f"{SEED}T09:30:00+05:30")

    def test_when_seed_and_entry_agree_the_parenthetical_is_dropped(self):
        import m16_runner as R
        st = self.state(seed="09:25", entry_bar=f"{SEED}T09:25:00+05:30")
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND][0]
        text = R.alert_text(pb)
        self.assertIn("after the 09:25 original entry", text)
        self.assertNotIn("(seed", text)


class BosParityTests(Harness):
    """Every other rule must be the BOS rule -- the same cutoffs, the same
    freshness policy, the same "post-cutoff is an observation, not an entry"."""

    def test_the_confirmation_cutoff_applies_like_bos(self):
        """A candle CLOSING at or after 12:30 can never be a re-entry."""
        st = self.feed(self.state(), [
            bar("12:20", 99.0, 100.0, 100.5),    # dip, closes 12:25 -> allowed
            bar("12:25", 101.0, 100.2, 100.6),   # closes 12:30 -> refused
        ])
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_a_close_before_the_cutoff_still_fires(self):
        st = self.feed(self.state(), [
            bar("12:15", 99.0, 100.0, 100.5),
            bar("12:20", 101.0, 100.2, 100.6),   # closes 12:25
        ])
        self.assertEqual(len(st["events"]), 2)   # original + re-entry
        # `live` also depends on the sector/movers gates, which this harness
        # does not set up; what matters here is that the bar was allowed
        # through the cutoff at all.
        self.assertNotIn("pb_late", st["setups"]["k"])
        self.assertIn("PULLBACK RE-ENTRY", __import__("m16_runner").alert_text(st["events"][-1]))

    def test_a_bar_that_has_not_closed_yet_is_not_evidence(self):
        st = self.state()
        M.pullback_reclaim(st, "TESTSYM", bar("10:05", 99.0, 100.0, 100.5),
                           at("10:07"), True)      # candle closes at 10:10
        self.assertIsNone(st["setups"]["k"].get("pb_dip"))

    def test_a_late_reclaim_is_recorded_but_never_delivered(self):
        """The BOS contract: post-cutoff is an observation, not an entry."""
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ], fresh=False)
        self.assertEqual(len(st["events"]), 2)   # original + audit-only record
        self.assertFalse(st["events"][-1]["live"])
        self.assertTrue(st["setups"]["k"]["pb_late"])

    def test_late_alerts_off_turns_a_reclaim_into_an_observation(self):
        os.environ["M16_LATE_ALERTS"] = "0"
        try:
            st = self.feed(self.state(), [
                bar("10:05", 99.0, 100.0, 100.5),
                bar("10:10", 101.0, 100.2, 100.6),
            ], fresh=True)
        finally:
            os.environ.pop("M16_LATE_ALERTS", None)
        self.assertEqual(len(st["events"]), 2)   # original + audit-only record
        self.assertFalse(st["events"][-1]["live"])

    def test_expiry_inside_the_window_would_have_killed_the_dip(self):
        """The bug this parity fix removes. `expire()` retires a setup at 12:30;
        before the fix that made the setup terminal, its pending dip was skipped
        for the rest of the session. A dip recorded at 12:15 whose reclaim lands
        at 12:25 must still alert, even though the cycle ends in expiry."""
        st = self.state()
        self.feed(st, [bar("12:15", 99.0, 100.0, 100.5)])
        self.assertIsNotNone(st["setups"]["k"].get("pb_dip"))
        # a mid-window expiry is a no-op at 12:20 (the BOS cutoff is 12:30)
        M.expire(st, at("12:20"))
        self.assertEqual(st["setups"]["k"]["phase"], "armed")
        self.feed(st, [bar("12:20", 101.0, 100.2, 100.6)])
        self.assertEqual(len(st["events"]), 2)   # original + re-entry

    def test_expiry_at_the_cutoff_records_why_it_stopped(self):
        st = self.state()
        # a dip whose candle closed at 12:25 is inside the window; the expiry
        # at 12:30 then finds it still unreclaimed
        self.feed(st, [bar("12:20", 99.0, 100.0, 100.5)])
        M.expire(st, at("12:30"))
        self.assertEqual(st["setups"]["k"]["phase"], "expired")
        self.assertIn("12:30 cutoff", st["setups"]["k"]["pb_dropped_note"])


class AlertTextTests(Harness):
    def test_the_reentry_alert_reads_as_a_pullback_not_a_bos(self):
        import m16_runner as R
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ])
        text = R.alert_text(st["events"][-1])
        self.assertIn("PULLBACK RE-ENTRY", text)
        self.assertIn("EMA9 RECLAIMED", text)
        self.assertIn("Dip 10:05 closed 99.00 below EMA9+EMA15", text)
        self.assertIn("reclaimed by the next close 101.00 back above EMA9", text)
        self.assertIn("Pullback after the 09:25 original entry", text)
        self.assertIn("Reclaim candle 10:10", text)
        # It must never claim a BOS it does not have.
        self.assertNotIn("beyond BOS", text)
        self.assertNotIn("BOS 0.00", text)

    def test_a_sell_reentry_says_below_ema9(self):
        import m16_runner as R
        st = self.feed(self.state("SELL"), [
            bar("10:05", 105.0, 103.0, 102.5),
            bar("10:10", 101.0, 103.2, 102.7),
        ])
        text = R.alert_text(st["events"][-1])
        self.assertIn("PULLBACK RE-ENTRY", text)
        self.assertIn("below EMA9", text)

    def test_an_undelivered_reclaim_says_not_an_entry(self):
        import m16_runner as R
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ], fresh=False)
        text = R.alert_text(st["events"][-1])
        self.assertIn("(not an entry)", text)


class WiringTests(unittest.TestCase):
    def test_the_new_kind_counts_as_an_entry_everywhere(self):
        self.assertIn(M.PULLBACK_RECLAIM_KIND, M.ALL_ENTRY_KINDS)
        import m16_runner as R
        import m16_eod_compare as C
        self.assertIn(M.PULLBACK_RECLAIM_KIND, R.ENTRY_KINDS)
        self.assertIn(M.PULLBACK_RECLAIM_KIND, C.ENTRY_KINDS)

    def test_the_bos_engine_still_uses_ema9_and_ema10(self):
        """The re-entry must not have changed what arms a BOS setup."""
        b = dict(close=100.0, ema9=99.0, ema10=99.5)
        self.assertTrue(M.ema_holds(b, 1))

    def test_ema15_is_computed_by_the_engine(self):
        """A column the re-entry depends on must be built from the frame."""
        import inspect
        import m16_runner as R
        source = inspect.getsource(R.analyze)
        self.assertIn("span=15", source)
        self.assertIn('"ema15"', source)


if __name__ == "__main__":
    unittest.main()
