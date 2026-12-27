"""What the optimized alert says, next to what the live re-entry alert says.

The live `PULLBACK_EMA_RECLAIM` alert was given a fuller body in an earlier
revision: the EMA pair, what the dip candle *closed* at and which EMA that was
past, then the original entry's own numbers, whether that original was ever
delivered, and how this price compares with it. The optimized alert carried only
its own definition line, so it was the one entry alert that never answered "after
what?" or "better or worse?" — these tests pin the detail it was missing, and pin
that the live alert's own text did not move.
"""
from __future__ import annotations

import os
import unittest

import m16_model as model
import m16_opt_pullback as opt
import m16_runner as R


def opt_event(**blob):
    """An OPT alert event with the block the emitter would write."""
    dip = dict(bar="2026-12-24T11:20:00+05:30", ext=6363.0, close=6362.5,
               high=6363.0, low=6353.5, ema9=6355.70, ema15=6362.31, below="EMA9")
    dip.update(blob.pop("dip", {}))
    block = dict(
        dip=dip, ema9=6355.26, ema15=6361.21, vwap=6418.13, leg_min=65.0, gap_min=5.0,
        rr=1.31, natural_sl=6378.28, natural_risk_pct=0.39, sl=6401.15, target=6305.85,
        risk_pct=0.75, floored=True, target_swing=6321.0,
        anchor_bar="2026-12-24T10:15:00+05:30", seed_bar="2026-12-24T10:15:00+05:30",
        original=dict(kind=None, bar="2026-12-24T10:15:00+05:30", price=None, observed=None,
                      bos=6362.0, pullback="FIB_0.150_0.382",
                      seed="2026-12-24T10:15:00+05:30", signal="NORMAL SELL",
                      seed_price=6368.5))
    block.update(blob)
    return dict(id="x", symbol="AMBER", side="SELL", kind=model.OPT_PULLBACK_KIND,
                bar="2026-12-24T11:25:00+05:30", observed="2026-12-24T11:25:40+05:30",
                price=6353.5, bos=6362.0, pullback=None, seed="2026-12-24T10:15:00+05:30",
                signal="NORMAL SELL", rally={}, live=True, direct_kind=None,
                movers=None, movers_gate=dict(mode="gate", action="pass_unchecked", reason="exempt"),
                sector_gate={}, sector_mode="advisory", opt_pullback=block)


class EventBlockTests(unittest.TestCase):
    """The dip candle must reach the event, or nothing downstream can quote it."""

    @classmethod
    def setUpClass(cls):
        cls.opt = opt
        import test_m16_opt_pullback as here
        cls.harness = here.EndToEndTests("test_the_optimized_alert_fires_on_a_qualifying_sell")
        cls.harness.setUp()
        os.environ["M16_OPT_PULLBACK"] = "1"
        cls.ev = next(e for e in cls.harness.run_alert(True)["events"] if e["kind"] == opt.KIND)
        cls.dip = cls.ev["opt_pullback"]["dip"]

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("M16_OPT_PULLBACK", None)

    def test_the_dip_carries_its_own_close_not_the_extreme(self):
        self.assertIsNotNone(self.dip["close"])
        self.assertAlmostEqual(self.dip["close"], self.ev["opt_pullback"]["dip"]["close"], places=6)
        # A SELL dips with a HIGH: the ext is the high, the close sits under it.
        self.assertAlmostEqual(self.dip["ext"], self.dip["high"], places=6)
        self.assertLess(self.dip["close"], self.dip["ext"])

    def test_the_dip_carries_the_emas_it_sat_against(self):
        for key in ("ema9", "ema15"):
            self.assertIsNotNone(self.dip[key], key)
            self.assertGreater(self.dip[key], 0, key)
        self.assertIn(self.dip["below"], {"EMA9", "EMA15"})

    def test_the_dip_is_named_by_the_ema_it_closed_past(self):
        below = self.dip["below"]
        ref = self.dip["ema15"] if below == "EMA15" else self.dip["ema9"]
        self.assertGreater(self.dip["close"], ref)      # a SELL dips UP

    def test_the_recorded_dip_close_is_the_close(self):
        hit = self.ev["opt_pullback"]["dip"]
        hits = [s for s in self.harness.run_alert(True)["setups"].values() if s.get("po_dip_close")]
        self.assertTrue(hits, "no setup recorded a dip close")
        self.assertAlmostEqual(hits[0]["po_dip_close"], hit["close"], places=6)


SESSION = "2026-12-24"


def _tape_at_import():
    """The tape as committed, read while the module is imported.

    unittest imports every module before it runs the first test, so this copy is
    taken before any test can replay its own fixtures over `state16.json`. It is
    also the only source available in CI, which runs the suite from a
    `git archive` — a directory with no `.git`, so `git show HEAD:` cannot be
    used there.
    """
    import json
    import pathlib
    path = pathlib.Path(__file__).resolve().parent / "state16.json"
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return state if state.get("date") == SESSION else None


_EARLY_TAPE = _tape_at_import()


def recorded_state():
    """The committed 2026-12-24 tape, whatever the rest of the suite replays."""
    if _EARLY_TAPE is not None:
        return _EARLY_TAPE
    # A single-module run from a worktree another run already replayed: the
    # import-time copy is not this session, so ask git for the committed one.
    import json
    import pathlib
    import subprocess
    live = pathlib.Path(__file__).resolve().parent
    blob = subprocess.run(["git", "show", f"HEAD:state16.json"], cwd=live,
                          capture_output=True, text=True, check=True).stdout
    state = json.loads(blob)
    if state.get("date") != SESSION:
        raise unittest.SkipTest(f"the committed tape is {state.get('date')}, not {SESSION}")
    return state


class AlertTextTests(unittest.TestCase):
    """The alert must answer the same questions the live re-entry alert answers."""

    def text(self, **blob):
        return R.alert_text(opt_event(**blob), markup=False)

    def test_the_ema_pair_is_quoted_like_the_live_alert(self):
        text = self.text()
        self.assertIn("EMA9 6355.26 / EMA15 6361.21", text)

    def test_the_dip_candle_is_quoted_by_close_and_ema(self):
        text = self.text()
        self.assertIn("Dip 11:20 high 6363.00, closed 6362.50 above EMA9 6355.70", text)
        self.assertIn("reclaimed by the next close 6353.50 back below EMA9 6355.26", text)

    def test_the_gap_and_the_swing_target_are_named(self):
        text = self.text()
        self.assertIn("gap 5 min", text)
        self.assertIn("swing R:R 1.31 (swing target 6321.00)", text)

    def test_the_provenance_lines_name_the_original_entry(self):
        text = self.text()
        self.assertIn("🔁 Original entry · 10:15 NORMAL SELL seed · BOS 6362.00", text)
        self.assertIn("pullback FIB_0.150_0.382", text)

    def test_an_undelivered_seed_says_so_and_invents_no_send_time(self):
        text = self.text()
        self.assertIn("Not delivered — the seed was never alerted · seed 10:15", text)
        self.assertNotIn("Sent ", text)

    def test_a_delivered_original_quotes_its_send_time_and_price(self):
        text = self.text(original=dict(kind="DIRECT_BOS_CONFIRMED",
                                       bar="2026-12-24T10:15:00+05:30", price=6368.5,
                                       observed="2026-12-24T10:16:03+05:30",
                                       bos=6362.0, pullback="FIB_0.150_0.382",
                                       seed="2026-12-24T10:15:00+05:30",
                                       signal="NORMAL SELL", seed_price=6368.5))
        self.assertIn("🔁 Original entry · 10:15 direct BOS · BOS 6362.00", text)
        self.assertIn("pullback FIB_0.150_0.382 · entry 6368.50", text)
        self.assertIn("Sent 10:16:03 IST at 6368.50 · seed 10:15 · NORMAL SELL · tier A", text)
        # A SELL wants the higher price: 6368.50 -> 6353.50 sold lower, so worse.
        # A SELL sold lower than the original: lower price, worse for a short.
        self.assertIn("Worse than the original entry by 0.24% (6368.50 → 6353.50, lower)", text)

    def test_a_buy_reentry_under_the_original_price_is_the_better_price(self):
        ev = opt_event()
        ev.update(side="BUY", price=973.10)
        ev["opt_pullback"].update(
            dip=dict(bar="2026-12-24T11:20:00+05:30", ext=973.10, close=974.95, high=974.95,
                     low=973.10, ema9=977.00, ema15=976.87, below="EMA9"),
            original=dict(kind="DIRECT_BOS_CONFIRMED", bar="2026-12-24T10:15:00+05:30",
                          price=977.20, observed="2026-12-24T10:16:03+05:30", bos=976.80,
                          pullback="FIB_0.150_0.382", seed="2026-12-24T10:15:00+05:30",
                          signal="BUY-EX", seed_price=978.40))
        text = R.alert_text(ev, markup=False)
        self.assertIn("Better than the original entry by 0.42% (977.20 → 973.10, lower)", text)
        self.assertIn("Dip 11:20 low 973.10, closed 974.95 below EMA9 977.00", text)

    def test_the_dip_depth_is_reported_against_the_ema_it_broke(self):
        self.assertIn("Dip closed 0.11% above EMA9 it broke", self.text())

    def test_the_floor_only_claims_to_have_bound_when_it_did(self):
        self.assertIn("widened to the 0.75% floor", self.text())
        loose = self.text(floored=False)
        self.assertIn("inside the 0.75% floor, not widened", loose)
        self.assertNotIn("widened to the 0.75% floor", loose)

    def test_a_legacy_event_without_the_dip_candle_still_renders(self):
        """Events recorded before the dip block carried a close must not crash."""
        text = self.text(dip=dict(close=None, high=None, low=None, ema9=None, ema15=None,
                                  below=None))
        self.assertIn("Dip 11:20 high 6363.00", text)
        self.assertNotIn("closed None", text)
        self.assertIn("swing R:R 1.31", text)

    def test_the_live_reentry_alert_text_is_untouched(self):
        """The reclaim alert keeps its own wording: this change is OPT-only."""
        e = next(x for x in recorded_state()["events"]
                 if x["kind"] == model.PULLBACK_RECLAIM_KIND)
        text = R.alert_text(e, markup=False)
        self.assertIn("PULLBACK RE-ENTRY — EMA9 RECLAIMED", text)
        self.assertIn("Pullback after the", text)
        self.assertIn("Dip 09:45 closed 512.80 below EMA9", text)
        self.assertIn("reclaimed by the next close 514.00 back above EMA9", text)
        # The optimized wording must not leak into it.
        self.assertNotIn("Optimized re-entry after", text)
        self.assertNotIn("swing R:R", text)


if __name__ == "__main__":
    unittest.main()
