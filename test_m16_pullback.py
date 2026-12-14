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

    def state(self, side="BUY", seed="09:25"):
        st = M.fresh_state(SEED)
        st["mode"] = "offline_replay"
        st["setups"]["k"] = setup(side, seed)
        return st

    def feed(self, st, bars, fresh=False):
        for b in bars:
            M.pullback_reclaim(st, "TESTSYM", b, at(b["dt"][11:16]), fresh)
        return st


class BuyReclaimTests(Harness):
    def test_dip_then_reclaim_emits_one_entry(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),    # below both: the dip
            bar("10:10", 101.0, 100.2, 100.6),   # back above EMA9: the re-entry
        ])
        self.assertEqual(len(st["events"]), 1)
        event = st["events"][0]
        self.assertEqual(event["kind"], M.PULLBACK_RECLAIM_KIND)
        self.assertEqual(event["side"], "BUY")
        self.assertEqual(event["price"], 101.0)
        self.assertEqual(event["bar"], f"{SEED}T10:10:00+05:30")

    def test_the_dip_is_carried_on_the_event_for_the_alert_to_state(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ])
        dip = st["events"][0]["pullback_reclaim"]["dip"]
        self.assertEqual(dip["bar"], f"{SEED}T10:05:00+05:30")
        self.assertEqual(dip["close"], 99.0)

    def test_ema15_alone_can_signal_the_dip(self):
        """ANGELONE's shape: below EMA15 but still above EMA9."""
        st = self.feed(self.state(), [
            bar("10:00", 100.5, 100.0, 101.0),   # below EMA15 only
            bar("10:05", 102.0, 100.2, 100.9),   # reclaims EMA9
        ])
        self.assertEqual(len(st["events"]), 1)
        self.assertEqual(st["events"][0]["pullback_reclaim"]["dip"]["below"], "EMA15")

    def test_ema9_alone_can_signal_the_dip(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.5, 100.0, 99.0),     # below EMA9 only
            bar("10:10", 100.5, 100.2, 99.1),
        ])
        self.assertEqual(len(st["events"]), 1)
        self.assertEqual(st["events"][0]["pullback_reclaim"]["dip"]["below"], "EMA9")

    def test_both_emas_are_named_when_both_are_broken(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ])
        self.assertEqual(st["events"][0]["pullback_reclaim"]["dip"]["below"], "EMA9+EMA15")


class MirrorAndLimitTests(Harness):
    def test_sell_mirror_requires_a_close_back_below_ema9(self):
        st = self.feed(self.state("SELL"), [
            bar("10:05", 105.0, 103.0, 102.5),   # above both: the dip for a SELL
            bar("10:10", 101.0, 103.2, 102.7),   # back below EMA9: the re-entry
        ])
        self.assertEqual(len(st["events"]), 1)
        self.assertEqual(st["events"][0]["side"], "SELL")
        self.assertEqual(st["events"][0]["price"], 101.0)

    def test_sell_does_not_fire_on_a_close_that_stays_above_ema9(self):
        st = self.feed(self.state("SELL"), [
            bar("10:05", 105.0, 103.0, 102.5),
            bar("10:10", 103.5, 103.2, 102.7),   # still above EMA9: no reclaim
        ])
        self.assertEqual(st["events"], [])

    def test_only_the_first_reclaim_fires_then_the_symbol_is_done(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),   # first reclaim -> alert
            bar("10:15", 99.0, 100.3, 100.7),    # another dip
            bar("10:20", 102.0, 100.4, 100.8),   # would reclaim again -> must NOT
        ])
        self.assertEqual(len(st["events"]), 1)

    def test_a_second_dip_before_the_reclaim_extends_the_same_pullback(self):
        """A long shallow pullback still produces exactly one honest re-entry."""
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 99.2, 100.1, 100.6),
            bar("10:15", 99.4, 100.2, 100.7),
            bar("10:20", 101.0, 100.3, 100.8),   # reclaims after three dips
        ])
        self.assertEqual(len(st["events"]), 1)
        self.assertEqual(st["events"][0]["bar"], f"{SEED}T10:20:00+05:30")
        # The dip reported is the LAST one, the candle actually reclaimed from.
        self.assertEqual(st["events"][0]["pullback_reclaim"]["dip"]["bar"],
                         f"{SEED}T10:15:00+05:30")


class GuardTests(Harness):
    def test_a_dip_before_the_original_entry_is_ignored(self):
        st = self.feed(self.state(seed="10:30"), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 102.0, 100.2, 99.6),
        ])
        self.assertEqual(st["events"], [])

    def test_no_dip_means_no_reentry(self):
        st = self.feed(self.state(), [
            bar("10:05", 101.0, 100.0, 99.5),
            bar("10:10", 102.0, 100.2, 99.6),
        ])
        self.assertEqual(st["events"], [])

    def test_a_feed_gap_is_not_a_reclaim(self):
        """Two closes 15 minutes apart are not adjacent candles."""
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:20", 102.0, 100.2, 100.6),   # gap: not "the next candle"
        ])
        self.assertEqual(st["events"], [])

    def test_missing_ema_data_does_not_raise_or_emit(self):
        st = self.state()
        M.pullback_reclaim(st, "TESTSYM", dict(dt=f"{SEED}T10:05:00+05:30", close=99.0),
                           at("10:05"), False)
        self.assertEqual(st["events"], [])

    def test_a_bar_from_another_session_is_ignored(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5, day="2026-12-10"),
            bar("10:10", 102.0, 100.2, 100.6, day="2026-12-10"),
        ])
        self.assertEqual(st["events"], [])


class AlertTextTests(Harness):
    def test_the_reentry_alert_reads_as_a_pullback_not_a_bos(self):
        import m16_runner as R
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ])
        text = R.alert_text(st["events"][0])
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
        text = R.alert_text(st["events"][0])
        self.assertIn("PULLBACK RE-ENTRY", text)
        self.assertIn("below EMA9", text)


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
