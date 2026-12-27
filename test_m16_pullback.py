"""The pullback-reclaim re-entry: a second, separate entry alert.

Asked for on 2026-12-14, against three TradingView charts (MFSL, SWIGGY,
ANGELONE). The rule as specified:

    after an original entry, a candle CLOSES below EMA9 or EMA15
    the NEXT candle closes back above EMA9          -> BUY re-entry alert
    mirrored for SELL (close above either, close back below EMA9)

The dip must be a SINGLE candle (ruled 2026-12-14): a second candle also
closing beyond the EMA after the seed voids the pullback AND disqualifies
the symbol for the rest of the day -- no re-entry at all, not even from a
later, clean single-dip pullback. A slide is not a pullback. A redelivery
of the same dip candle is not a second dip; dips before the seed never
count.

Tightened 2026-12-16 (user ruling): the reclaim candle must ALSO clear
the dip candle's own extreme and close beyond the session VWAP — BUY:
(close > dip high OR wick high > dip high) AND close > VWAP; SELL:
(close < dip low OR wick low < dip low) AND close < VWAP. Refined the
same day: the dip-extreme test may be met by the close OR the reclaim
candle's own wick, but the EMA9 reclaim and the VWAP test stay
close-based — a wick alone never sends the alert, all three conditions
must hold together. The VWAP is the normal chart one — typical price x
volume, cumulative from the open of the session — and cannot be
computed (no volume) means the reclaim is blocked. A reclaim that
clears EMA9 but fails these conditions consumes that pullback only: the
dip is dropped, the symbol stays eligible for a fresh single dip; only
consecutive closes beyond the EMA still void and disqualify the day.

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


def bar(hhmm, close, ema9, ema15, day=SEED, high=None, low=None, volume=1000.0):
    """A synthetic 5-minute candle.

    high/low default to the close (a wickless bar) unless a test sets them:
    since the 2026-12-16 ruling the reclaim must close beyond the DIP
    candle's own extreme, and a wickless default keeps the original
    fixtures' intent (reclaim close is already beyond the dip close) while
    new tests can raise a real wick. volume feeds the session VWAP, which
    the reclaim is also ruled against.
    """
    return dict(dt=f"{day}T{hhmm}:00+05:30", close=close, ema9=ema9, ema15=ema15,
                high=close if high is None else high,
                low=close if low is None else low,
                volume=volume)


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
        # The anchor is the SEED, so nothing has to be delivered for the rule
        # to work. A delivered entry is still recorded here because a real
        # symbol has one; `entry_bar` lets a test place it away from the seed.
        st["events"].append(dict(
            id="orig", symbol="TESTSYM", side=side, kind="DIRECT_BOS_CONFIRMED",
            bar=entry_bar or f"{SEED}T{seed}:00+05:30", seed=f"{SEED}T{seed}:00+05:30",
            observed=f"{SEED}T{seed}:30+05:30", price=100.0, live=True))
        return st

    def feed(self, st, bars, fresh=True, lag_seconds=30):
        """Feed closes the way a live cycle does: after each candle closes.

        `fresh=True` is the normal live case (a poll seconds after the close).
        `fresh=False` models a bar recovered late -- recorded, never delivered.

        The runner records every completed bar in `st["audit_bars"]` BEFORE
        evaluating the reclaim (m16_runner.apply); the session VWAP the
        reclaim is ruled against reads that record, so the harness stores
        the bars the same way.
        """
        for b in bars:
            st.setdefault("audit_bars", {}).setdefault("TESTSYM", {})[b["dt"]] = dict(b)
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


class FullDetailAlertTests(Harness):
    """A re-entry alert must carry the detail a BOS alert carries.

    The Context block (sector / movers / edge / conviction / combo) and the
    Risk notes already ride on the same event; what was missing was the
    original entry's own numbers and a like-for-like comparison against it.
    """

    def _fire(self, **kw):
        st = self.state(**kw)
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        return st, [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND][0]

    def test_the_original_entry_is_quoted_with_its_numbers(self):
        import m16_runner as R
        st = self.state()
        st["setups"]["k"].update(bos=98.5, pullback="FIB_0.150_0.382")
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        e = [x for x in st["events"] if x["kind"] == M.PULLBACK_RECLAIM_KIND][0]
        text = R.alert_text(e)
        self.assertIn("Original entry", text)
        self.assertIn("09:25 direct BOS", text)
        self.assertIn("BOS 98.50", text)
        self.assertIn("pullback FIB_0.150_0.382", text)
        self.assertIn("This entry", text)

    def test_a_seed_that_was_never_delivered_never_invents_a_send_time(self):
        import m16_runner as R
        st = M.fresh_state(SEED)
        st["mode"] = "offline_replay"
        st["setups"]["k"] = setup()          # no event recorded at all
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        e = [x for x in st["events"] if x["kind"] == M.PULLBACK_RECLAIM_KIND][0]
        text = R.alert_text(e)
        self.assertIn("Not delivered", text)
        self.assertNotIn("Sent ", text)      # nothing to quote, so nothing quoted

    def test_this_entry_says_whether_it_is_better_or_worse_than_the_original(self):
        import m16_runner as R
        st = self.state()
        st["events"][0]["price"] = 100.0     # original entered at 100
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        e = [x for x in st["events"] if x["kind"] == M.PULLBACK_RECLAIM_KIND][0]
        text = R.alert_text(e)
        # BUY at 101 against an original at 100 is the worse price.
        self.assertIn("Worse than the original entry by 1.00%", text)
        # The direction is spelled out: a BUY paying more is the worse price.
        self.assertIn("(100.00 → 101.00, higher)", text)

    def test_a_cheaper_reentry_is_reported_as_better(self):
        import m16_runner as R
        st = self.state()
        st["events"][0]["price"] = 102.0
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        e = [x for x in st["events"] if x["kind"] == M.PULLBACK_RECLAIM_KIND][0]
        self.assertIn("Better than the original entry by 0.98%", R.alert_text(e))

    def test_the_bos_alert_text_is_untouched(self):
        """Adding a section to the re-entry must not alter any BOS alert."""
        import m16_runner as R
        ev = dict(id="x", symbol="TESTSYM", side="BUY", kind="DIRECT_BOS_CONFIRMED",
                  bar=f"{SEED}T10:00:00+05:30", observed=f"{SEED}T10:05:30+05:30",
                  price=101.0, bos=100.5, pullback="FIB_0.150_0.382", seed=f"{SEED}T09:45:00+05:30",
                  signal="BUY-EX11", rally={}, live=True, direct_kind="DIRECT_BOS_CONFIRMED",
                  movers=None, movers_gate=dict(mode="off", action="off", reason="movers disabled"),
                  sector_gate={}, sector_mode="advisory")
        text = R.alert_text(ev)
        self.assertNotIn("Original entry", text)
        self.assertNotIn("This entry", text)
        self.assertIn("BOS 100.50", text)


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

    def test_a_multi_candle_dip_voids_the_pullback(self):
        """A dip spanning several candles NEVER alerts (ruled 2026-12-14).

        Only the pattern single dip candle -> immediately-next reclaim fires.
        Three dips then a close back above the EMAs is a slide, not a
        pullback: no re-entry, and the symbol is spent for the day.
        """
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 99.2, 100.1, 100.6),
            bar("10:15", 99.4, 100.2, 100.7),
            bar("10:20", 101.0, 100.3, 100.8),   # reclaims after three dips -> must NOT
        ])
        self.assertEqual([e for e in st["events"]
                          if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])
        self.assertEqual(len(st["events"]), 1)   # the original only
        self.assertTrue(st["setups"]["k"].get("pb_done"))   # disqualified, day spent
        self.assertIsNone(st["setups"]["k"].get("pb_dip"))

    def test_a_multi_candle_dip_disqualifies_the_symbol_for_the_day(self):
        """Any multi-candle dip after the seed kills the WHOLE day.

        Tightened ruling (2026-12-14): not even a later, clean single
        dip -> next-candle reclaim may fire once a multi-candle dip has
        voided the pullback.
        """
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),    # dip 1
            bar("10:10", 99.2, 100.1, 100.6),    # dip 2 -> symbol voided for the day
            bar("10:15", 101.0, 100.2, 100.7),   # close back: nothing
            bar("10:45", 99.0, 100.3, 100.8),    # fresh SINGLE dip
            bar("10:50", 101.5, 100.4, 100.9),   # next candle reclaims -> must NOT
        ])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND]
        self.assertEqual(pb, [])
        self.assertTrue(st["setups"]["k"].get("pb_done"))

    def test_a_feed_gap_does_not_launder_a_second_dip(self):
        """Two observed dip closes with a gap between them are still two dips.

        The second observed close beyond the EMA disqualifies the symbol even
        though the candles are not adjacent; the adjacent reclaim of the
        second one must not alert.
        """
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),    # dip
            bar("10:15", 99.2, 100.1, 100.6),    # second observed dip (10:10 missing)
            bar("10:20", 101.0, 100.2, 100.7),   # adjacent reclaim -> must NOT
        ])
        self.assertEqual([e for e in st["events"]
                          if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])
        self.assertTrue(st["setups"]["k"].get("pb_done"))

    def test_a_redelivered_dip_candle_is_not_a_second_dip(self):
        """The same dip bar handed in twice is one candle, not two.

        A feed redelivery must not disqualify a symbol whose pullback is a
        clean single dip.
        """
        st = self.state()
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:05", 99.0, 100.0, 100.5)])   # same candle again
        self.feed(st, [bar("10:10", 101.0, 100.2, 100.6)])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND]
        self.assertEqual(len(pb), 1)
        self.assertEqual(pb[0]["bar"], f"{SEED}T10:10:00+05:30")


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
    """"The original entry" is the indicator signal -- the same BOS seed.

    Clarified by the user. It is NOT the later BOS confirmation: the engine can
    hold a setup for hours before that lands (MTARTECH was seeded SELL-EX1 at
    09:35 and only close-confirmed at 11:40). The dip we want is the one after
    the SIGNAL, so the anchor is `signal_bar`.

    Note the anchor is therefore independent of delivery: a seed is tracked
    whether or not an alert for it ever went out.
    """

    def test_the_anchor_is_the_seed_not_the_bos_confirmation(self):
        """MTARTECH's shape: seed 09:35, BOS close-confirmed 11:40."""
        st = self.state(seed="09:35", entry_bar=f"{SEED}T11:40:00+05:30")
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND]
        self.assertEqual(len(pb), 1)          # fires on the seed, by design
        self.assertEqual(pb[0]["pullback_reclaim"]["anchor_bar"],
                         f"{SEED}T09:35:00+05:30")

    def test_a_dip_before_the_seed_is_ignored(self):
        st = self.state(seed="10:30")
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_a_seed_with_no_delivered_entry_still_anchors(self):
        """The rule follows the signal, not the mail queue."""
        st = M.fresh_state(SEED)
        st["mode"] = "offline_replay"
        st["setups"]["k"] = setup("BUY", "09:25")     # no event recorded at all
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6)])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND]
        self.assertEqual(len(pb), 1)

    def test_a_reentry_is_not_a_seed_for_another(self):
        self.assertNotIn(M.PULLBACK_RECLAIM_KIND, M.ENTRY_KINDS)

    def test_mtartech_shape_seed_0935_reclaims_at_1010(self):
        """The case the user ruled on: a 09:35 SELL seed, dip 10:05, reclaim 10:10.

        Under the delivered-entry anchor this symbol lost its re-entry because
        its BOS confirmation only landed at 11:40. The seed is the original
        entry, so 10:10 is right.
        """
        st = self.state(seed="09:35", side="SELL")
        self.feed(st, [bar("10:05", 101.0, 100.0, 100.4),
                       bar("10:10", 99.5, 100.0, 100.2)])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND]
        self.assertEqual([e["bar"][11:16] for e in pb], ["10:10"])

    def test_one_reentry_per_SYMBOL_even_with_two_seats(self):
        """GMRAIRPORT and SRF each carried two seeds on 12-11 and fired twice.

        The once-per-day flag lives on the setup, so a second seat for the same
        symbol starts with an empty `pb_done` and re-enters the same name.
        """
        st = self.state(seed="09:25")
        second = dict(st["setups"]["k"])
        second.update(id="k2", signal="BUY-EX3", signal_bar=f"{SEED}T09:40:00+05:30")
        st["setups"]["k2"] = second
        self.feed(st, [bar("10:05", 99.0, 100.0, 100.5),
                       bar("10:10", 101.0, 100.2, 100.6),
                       bar("10:45", 99.0, 100.0, 100.3),
                       bar("10:50", 101.0, 100.2, 100.6)])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND]
        self.assertEqual(len(pb), 1)
        self.assertEqual(pb[0]["bar"][11:16], "10:10")


class BosCoexistenceTests(Harness):
    """The re-entry must never cost the BOS entry its delivery.

    Both alerts are wanted; they are different trades at different prices.
    """

    def _both_on_one_candle(self):
        import pandas as pd
        st = M.fresh_state(SEED)
        st["mode"] = "live"             # deliverable, not a replay
        st["setups"]["k"] = dict(setup(), bos=100.0, pullback="FIB_0.150_0.382",
                                 phase="confirmed",
                                 pb_dip=dict(bar=f"{SEED}T10:00:00+05:30", close=99.0,
                                             ema9=100.0, ema15=100.5, below="EMA9",
                                             high=99.5, low=98.9))
        b = bar("10:05", 101.2, 100.5, 100.6)
        # The reclaim reads the session VWAP from the recorded bars (runner
        # stores them before evaluating); seed the dip candle and this one.
        st.setdefault("audit_bars", {}).setdefault("TESTSYM", {})
        st["audit_bars"]["TESTSYM"][f"{SEED}T10:00:00+05:30"] = dict(
            dt=f"{SEED}T10:00:00+05:30", open=99.4, high=99.5, low=98.9,
            close=99.0, volume=1000.0)
        st["audit_bars"]["TESTSYM"][b["dt"]] = dict(b)
        now = M.stamp(b["dt"]) + pd.Timedelta(minutes=5, seconds=30)
        # apply() evaluates the re-entry BEFORE the BOS engine on each candle.
        M.pullback_reclaim(st, "TESTSYM", b, now, True)
        M.emit(st, st["setups"]["k"], "DIRECT_BOS_CONFIRMED",
               M.stamp(b["dt"]), 101.2, now, True)
        return st

    def test_a_reentry_and_a_bos_entry_on_one_candle_both_deliver(self):
        """Regression: the pullback run first used to swallow the BOS alert.

        `duplicate_twin` was widened to ALL_ENTRY_KINDS when the re-entry was
        added, so the BOS entry saw the earlier re-entry as its own twin and
        was suppressed. The two are different trades, not duplicates.
        """
        st = self._both_on_one_candle()
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND][0]
        bos = [e for e in st["events"] if e["kind"] == "DIRECT_BOS_CONFIRMED"][0]
        self.assertTrue(pb["live"], "the re-entry itself must deliver")
        self.assertTrue(bos["live"], "the BOS entry must NOT be swallowed")
        self.assertIsNone(bos.get("duplicate_of"))

    def test_running_then_close_on_one_candle_is_still_suppressed(self):
        """The original twin rule still holds for two BOS events."""
        import pandas as pd
        st = M.fresh_state(SEED)
        st["mode"] = "live"
        st["setups"]["k"] = setup()
        b = bar("10:05", 101.2, 100.5, 100.6)
        now = M.stamp(b["dt"]) + pd.Timedelta(minutes=5, seconds=30)
        M.emit(st, st["setups"]["k"], "RUNNING_BREAK", M.stamp(b["dt"]), 101.0, now, True)
        M.emit(st, st["setups"]["k"], "CLOSE_CONFIRMED", M.stamp(b["dt"]), 101.2, now, True)
        close = [e for e in st["events"] if e["kind"] == "CLOSE_CONFIRMED"][0]
        self.assertFalse(close["live"])
        self.assertIsNotNone(close.get("duplicate_of"))


class BosParityTests(Harness):
    """Every other rule must be the BOS rule -- the same cutoffs, the same
    freshness policy, the same "post-cutoff is an observation, not an entry"."""

    def test_the_confirmation_cutoff_applies_like_bos(self):
        """A candle CLOSING at or after 11:35 can never be a re-entry."""
        st = self.feed(self.state(), [
            bar("11:25", 99.0, 100.0, 100.5),    # dip, closes 11:30 -> allowed
            bar("11:30", 101.0, 100.2, 100.6),   # closes 11:35 -> refused
        ])
        self.assertEqual([e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_a_close_before_the_cutoff_still_fires(self):
        st = self.feed(self.state(), [
            bar("11:20", 99.0, 100.0, 100.5),
            bar("11:25", 101.0, 100.2, 100.6),   # closes 11:30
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
        """The bug this parity fix removes. `expire()` retires a setup at 11:35;
        before the fix that made the setup terminal, its pending dip was skipped
        for the rest of the session. A dip recorded at 11:20 whose reclaim lands
        at 11:25 must still alert, even though the cycle ends in expiry."""
        st = self.state()
        self.feed(st, [bar("11:20", 99.0, 100.0, 100.5)])
        self.assertIsNotNone(st["setups"]["k"].get("pb_dip"))
        # a mid-window expiry is a no-op at 11:25 (the BOS cutoff is 11:35)
        M.expire(st, at("11:25"))
        self.assertEqual(st["setups"]["k"]["phase"], "armed")
        self.feed(st, [bar("11:25", 101.0, 100.2, 100.6)])
        self.assertEqual(len(st["events"]), 2)   # original + re-entry

    def test_expiry_at_the_cutoff_records_why_it_stopped(self):
        st = self.state()
        # a dip whose candle closed at 11:30 is inside the window; the expiry
        # at 11:35 then finds it still unreclaimed
        self.feed(st, [bar("11:25", 99.0, 100.0, 100.5)])
        M.expire(st, at("11:35"))
        self.assertEqual(st["setups"]["k"]["phase"], "expired")
        self.assertIn("11:35 cutoff", st["setups"]["k"]["pb_dropped_note"])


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


class ReclaimQualityTests(Harness):
    """The 2026-12-16 tightening: dip extreme + session VWAP, both sides."""

    def test_a_reclaim_that_does_not_clear_the_dip_high_does_not_fire(self):
        """BUY: close back beyond EMA9 but not above the dip's HIGH is no reclaim.

        The failed attempt consumes THIS pullback only — the symbol must
        stay eligible for a fresh single dip later in the day.
        """
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5, high=101.0),  # dip with a high wick at 101
            bar("10:10", 101.0, 100.2, 100.6),             # >= EMA9 but NOT > 101.0
            bar("10:15", 99.0, 100.3, 100.7),              # fresh single dip
            bar("10:20", 101.5, 100.4, 100.8),             # clears dip high + VWAP
        ])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND]
        self.assertEqual([e["bar"][11:16] for e in pb], ["10:20"],
                         "only the clean reclaim may fire; the wick-blocked one must not")
        self.assertTrue(st["setups"]["k"].get("pb_done"))

    def test_a_failed_reclaim_does_not_disqualify_the_symbol_for_the_day(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5, high=101.0),  # fails the dip-high test
            bar("10:10", 101.0, 100.2, 100.6),
        ])
        self.assertEqual([e for e in st["events"]
                          if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])
        self.assertFalse(st["setups"]["k"].get("pb_done"),
                         "a quality miss consumes the pullback, not the day")

    def test_a_reclaim_below_the_session_vwap_does_not_fire(self):
        """BUY: clears the dip high but sits under the VWAP — blocked.

        The pre-dip rally at 105 pulls the session VWAP above the reclaim
        close, so the close cannot prove it is above the line.
        """
        st = self.feed(self.state(), [
            bar("10:00", 105.0, 100.0, 99.5),              # rally bar, no dip
            bar("10:05", 99.0, 100.0, 100.5),              # the dip
            bar("10:10", 100.5, 100.2, 100.6),             # > dip high, >= EMA9, < VWAP
        ])
        self.assertEqual([e for e in st["events"]
                          if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])
        self.assertIsNone(st["setups"]["k"].get("pb_dip"))

    def test_the_sell_mirror_requires_below_the_dip_low_and_below_vwap(self):
        st = self.feed(self.state("SELL"), [
            bar("10:05", 101.0, 100.0, 99.0, low=99.5),    # dip with a low wick at 99.5
            bar("10:10", 100.0, 100.5, 99.1),              # <= EMA9 but NOT < 99.5
        ])
        self.assertEqual([e for e in st["events"]
                          if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_a_sell_reclaim_below_the_dip_low_but_above_vwap_does_not_fire(self):
        """SELL: a low session VWAP (early weakness) sits under the reclaim."""
        st = self.feed(self.state("SELL"), [
            bar("10:00", 96.0, 100.0, 101.0),              # weak bar, not a SELL dip
            bar("10:05", 101.0, 100.0, 99.0),              # the dip
            bar("10:10", 100.0, 100.5, 99.1),              # < dip low, but > VWAP
        ])
        self.assertEqual([e for e in st["events"]
                          if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])

    def test_no_session_vwap_blocks_the_reclaim(self):
        """No volume anywhere -> no computable VWAP -> unprovable, so blocked."""
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5, volume=0.0),
            bar("10:10", 101.0, 100.2, 100.6, volume=0.0),
        ])
        self.assertEqual([e for e in st["events"]
                          if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])
        self.assertIsNone(st["setups"]["k"].get("pb_dip"))

    def test_a_clean_reclaim_records_the_vwap_it_was_ruled_against(self):
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ])
        e = [x for x in st["events"] if x["kind"] == M.PULLBACK_RECLAIM_KIND][0]
        self.assertEqual(e["pullback_reclaim"]["vwap"], 100.0)   # mean(99, 101)
        self.assertEqual(e["pullback_reclaim"]["dip"]["high"], 99.0)

    def test_the_alert_states_the_dip_high_and_vwap_evidence(self):
        import m16_runner as R
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ])
        text = R.alert_text(st["events"][-1])
        self.assertIn("reclaimed by the next close 101.00 back above EMA9", text)
        self.assertIn("· above dip high 99.00 and VWAP 100.00", text)

    def test_the_sell_alert_states_below_dip_low_and_vwap(self):
        import m16_runner as R
        st = self.feed(self.state("SELL"), [
            bar("10:05", 105.0, 103.0, 102.5),
            bar("10:10", 101.0, 103.2, 102.7),
        ])
        text = R.alert_text(st["events"][-1])
        self.assertIn("· below dip low 105.00 and VWAP 103.00", text)

    def test_the_wick_can_clear_the_dip_high_when_the_close_cannot(self):
        """BUY: the close stays under the dip's HIGH, the wick goes above it.

        The other two conditions (close >= EMA9, close > VWAP) still hold,
        so the reclaim fires — the wick counts for the dip extreme only.
        """
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5, high=100.8),    # dip, wick to 100.8
            bar("10:10", 100.6, 100.2, 100.6, high=101.0),   # close 100.6 < 100.8, wick 101.0 > 100.8
        ])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND]
        self.assertEqual(len(pb), 1)
        import m16_runner as R
        text = R.alert_text(pb[0])
        # The line names the wick so it never implies the close cleared it.
        self.assertIn("above dip high 100.80 (reclaim high 101.00) and VWAP", text)

    def test_the_sell_wick_can_clear_the_dip_low_when_the_close_cannot(self):
        st = self.feed(self.state("SELL"), [
            bar("10:05", 101.0, 100.0, 99.5, low=100.2),     # dip, wick to 100.2
            # close 100.3 is back on the safe side of BOTH EMAs (a close
            # above either would be another dip), stays above the dip low
            # 100.2, and the wick 99.8 goes below it; close < VWAP too.
            bar("10:10", 100.3, 100.5, 100.4, low=99.8),
        ])
        pb = [e for e in st["events"] if e["kind"] == M.PULLBACK_RECLAIM_KIND]
        self.assertEqual(len(pb), 1)
        import m16_runner as R
        self.assertIn("below dip low 100.20 (reclaim low 99.80) and VWAP",
                      R.alert_text(pb[0]))

    def test_the_wick_cannot_reach_over_the_vwap_for_the_close(self):
        """BUY: wick above both lines but the CLOSE sits under the VWAP.

        The VWAP test stays close-based — the wick alone never sends the
        alert ("close > ema9, close or wick > dip high, close > vwap").
        """
        st = self.feed(self.state(), [
            bar("10:00", 104.0, 100.0, 99.5),                # rally bar pulls the VWAP up
            bar("10:05", 99.0, 100.0, 100.5),                # the dip
            bar("10:10", 100.5, 100.2, 100.6, high=103.0),   # clears dip extreme, close < VWAP
        ])
        self.assertEqual([e for e in st["events"]
                          if e["kind"] == M.PULLBACK_RECLAIM_KIND], [])
        self.assertIsNone(st["setups"]["k"].get("pb_dip"))

    def test_an_event_without_a_recorded_vwap_keeps_the_original_line(self):
        """Events recorded before the ruling render verbatim (replay/audit)."""
        import m16_runner as R
        st = self.feed(self.state(), [
            bar("10:05", 99.0, 100.0, 100.5),
            bar("10:10", 101.0, 100.2, 100.6),
        ])
        e = st["events"][-1]
        e["pullback_reclaim"].pop("vwap")
        text = R.alert_text(e)
        self.assertIn("reclaimed by the next close 101.00 back above EMA9", text)
        self.assertNotIn("VWAP", text)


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
