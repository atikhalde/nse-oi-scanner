"""Tests for the optimized pullback re-entry (m16_opt_pullback).

The rule is a filter on the user's own chart definition: a single-candle dip, the
NEXT close back through EMA9, inside 10:30-11:35, after a leg of at least 30
minutes, with the swing target at least as far as the swing stop and that stop
no wider than the 0.75% floor — then executed with a 0.75% stop and a 1R target.
"""
from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta

import pandas as pd

import m16_model as model
import m16_opt_pullback as opt


IST = model.IST
DAY = "2026-12-24"


def bar(hhmm, high, low, close, ema9=100.0, ema15=100.0, volume=1000.0):
    t = model.stamp(datetime.fromisoformat(f"{DAY}T{hhmm}:00"))
    return dict(dt=t, open=close, high=high, low=low, close=close,
                ema9=ema9, ema15=ema15, ema10=(ema9 + ema15) / 2.0, volume=volume)


def sell_series(entry_hhmm="11:00", dip_ext=101.20, entry=100.60,
                leg_start="09:45", leg_low=99.80, entry_ema9=100.70,
                dip_ema9=100.50, hold_above=False):
    """A SELL pullback on the user's chart definition.

    seed (close below EMA9) -> a leg that walks UP to `dip_ext` -> the dip candle
    (the leg extreme, closing above EMA9) -> the next candle closing back below
    EMA9 at `entry`. `hold_above` keeps that candle above EMA9 so the first
    reclaim lands later.
    """
    def T(hhmm):
        return model.stamp(datetime.fromisoformat(f"{DAY}T{hhmm}:00"))

    bars = [bar(leg_start, 100.20, leg_low, 100.00, ema9=100.10)]
    entry_t = T(entry_hhmm)
    dip_t = entry_t - timedelta(minutes=5)
    times = []
    step = T(leg_start) + timedelta(minutes=5)
    while step < dip_t:
        times.append(step)
        step += timedelta(minutes=5)
    # The leg's highs ramp up to just under the dip extreme, so the DIP is the
    # candle that makes the extreme and nothing before it ties.
    for i, t in enumerate(times):
        frac = (i + 1) / (len(times) + 1)
        high = 100.60 + (dip_ext - 0.20 - 100.60) * frac
        bars.append(bar(t.strftime("%H:%M"), high, leg_low + 0.10,
                        100.30 + 0.05 * i, ema9=100.20))
    bars.append(bar(dip_t.strftime("%H:%M"), dip_ext, 100.90, 101.10, ema9=dip_ema9))
    if hold_above:
        bars.append(bar(entry_hhmm, 101.05, 100.75, 100.90, ema9=entry_ema9))
    else:
        bars.append(bar(entry_hhmm, 101.05, entry - 0.05, entry, ema9=entry_ema9))
    return bars, dip_t


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in list(os.environ) if k.startswith("M16_OPT_")}
        for k in self._env:
            os.environ.pop(k, None)
        self.cfg = opt.config()

    def tearDown(self):
        for k in list(os.environ):
            if k.startswith("M16_OPT_"):
                os.environ.pop(k, None)
        for k, v in self._env.items():
            if v is not None:
                os.environ[k] = v

    def test_the_alert_is_on_by_default(self):
        """User ruling 2026-12-26: it sends from the next session, no setup."""
        self.assertTrue(opt.enabled())

    def test_the_alert_can_be_switched_off(self):
        os.environ["M16_OPT_PULLBACK"] = "0"
        self.assertFalse(opt.enabled())

    def test_a_false_word_also_switches_it_off(self):
        for word in ("false", "no", "off", "False"):
            os.environ["M16_OPT_PULLBACK"] = word
            self.assertFalse(opt.enabled(), word)

    def test_a_clean_sell_reentry_qualifies(self):
        bars, dip_t = sell_series()
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=101.5, cfg=self.cfg)
        self.assertIsNotNone(hit)
        self.assertTrue(hit["ok"], hit)
        self.assertEqual(hit["entry"], 100.60)
        self.assertEqual(model.stamp(hit["dip_bar"]), model.stamp(dip_t))
        self.assertEqual(hit["dip_ext"], 101.20)      # the dip candle's high
        self.assertAlmostEqual(hit["risk_pct"], 0.75, places=6)
        self.assertTrue(hit["floored"])

    def test_the_stop_is_the_floor_and_the_target_is_one_r(self):
        bars, _ = sell_series()
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=101.5, cfg=self.cfg)
        entry = hit["entry"]
        self.assertAlmostEqual(hit["sl"], entry * 1.0075, places=6)
        self.assertAlmostEqual(hit["target"], entry - (hit["sl"] - entry), places=6)

    def test_the_buy_path_is_the_mirror_of_the_sell_path(self):
        """The same chart, reflected, must fire BUY on the same candles.

        A SELL pullback reflected about its own price level is a BUY pullback:
        highs become lows, the dip becomes a low, the reclaim becomes a close
        back above EMA9, and the stop/target swap sides. The reflection used is
        geometric (p -> pivot^2 / p) because the rule mixes percentage legs --
        a 0.02% buffer, a 0.75% floor, a 1R target -- so percentage distances
        are what must be preserved. The residual is sub-basis-point on the
        levels; the structure (which candles fire, which risk) must be exact.
        """
        bars, dip_t = sell_series()
        seed = bars[0]["dt"]
        pivot = bars[0]["close"]
        sell = opt.decide(bars, seed, "SELL", vwap=101.10, cfg=self.cfg)
        self.assertTrue(sell["ok"], sell)

        def g(v):
            return pivot * pivot / v

        mirrored = []
        for b in bars:
            m = dict(b)
            m.update(open=g(b["open"]), high=g(b["low"]), low=g(b["high"]),
                     close=g(b["close"]), ema9=g(b["ema9"]), ema15=g(b["ema15"]))
            mirrored.append(m)
        buy = opt.decide(mirrored, seed, "BUY", vwap=g(101.10), cfg=self.cfg)
        self.assertTrue(buy["ok"], buy)

        # the same candles decide it, on both sides
        self.assertEqual(buy["dip_bar"], sell["dip_bar"])
        self.assertEqual(buy["entry_bar"], sell["entry_bar"])
        self.assertAlmostEqual(buy["leg_min"], sell["leg_min"], places=9)
        self.assertEqual(buy["floored"], sell["floored"])
        # ... with the same risk and mirrored levels
        self.assertAlmostEqual(buy["risk_pct"], sell["risk_pct"], places=3)
        # 5e-4 relative = 5 bps: the exact residual of mirroring a percentage
        # floor (0.75% of entry vs the reciprocal of 1.0075) is 0.56 bps here.
        for field in ("entry", "sl", "target", "natural_sl", "target_swing"):
            self.assertAlmostEqual(buy[field] / g(sell[field]), 1.0, places=3,
                                   msg=field)
        # ... and the geometry is 1R on the BUY side, stop below, target above
        self.assertLess(buy["sl"], buy["entry"])
        self.assertGreater(buy["target"], buy["entry"])
        self.assertAlmostEqual(buy["target"] - buy["entry"],
                               buy["entry"] - buy["sl"], places=6)

    def test_a_mirrored_rejection_stays_rejected(self):
        """A setup refused for the window is refused on the mirrored side too."""
        bars, _ = sell_series(entry_hhmm="10:05", leg_start="09:15")
        pivot = bars[0]["close"]

        def g(v):
            return pivot * pivot / v

        mirrored = []
        for b in bars:
            m = dict(b)
            m.update(open=g(b["open"]), high=g(b["low"]), low=g(b["high"]),
                     close=g(b["close"]), ema9=g(b["ema9"]), ema15=g(b["ema15"]))
            mirrored.append(m)
        sell = opt.decide(bars, bars[0]["dt"], "SELL", vwap=101.10, cfg=self.cfg)
        buy = opt.decide(mirrored, bars[0]["dt"], "BUY", vwap=g(101.10), cfg=self.cfg)
        self.assertFalse(sell.get("ok", False))
        self.assertFalse(buy.get("ok", False))
        self.assertEqual(sell["reason"], buy["reason"])

    def test_the_natural_stop_is_reported_next_to_the_floor(self):
        bars, _ = sell_series()
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=101.5, cfg=self.cfg)
        self.assertLess(hit["natural_risk_pct"], 0.75)
        self.assertLess(hit["natural_sl"], hit["sl"])   # the floor is the wider stop

    def test_an_entry_before_1030_is_rejected(self):
        bars, _ = sell_series(entry_hhmm="10:05", leg_start="09:15")
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=101.5, cfg=self.cfg)
        self.assertFalse(hit.get("ok", False))
        self.assertIn("window", hit["reason"])

    def test_a_late_candle_past_the_window_end_is_rejected(self):
        bars, _ = sell_series(entry_hhmm="11:35", leg_start="09:15")
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=101.5, cfg=self.cfg)
        self.assertFalse(hit.get("ok", False))

    def test_a_short_leg_is_rejected(self):
        bars, _ = sell_series(entry_hhmm="11:00", leg_start="10:40")
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=101.5, cfg=self.cfg)
        self.assertFalse(hit.get("ok", False))
        self.assertIn("leg", hit["reason"])

    def test_a_lagged_reclaim_is_rejected(self):
        """The entry must be the candle right after the dip, not three later."""
        bars, dip_t = sell_series(hold_above=True)
        for _ in range(2):
            t = bars[-1]["dt"] + timedelta(minutes=5)
            bars.append(bar(t.strftime("%H:%M"), 101.0, 100.5, 100.9, ema9=100.7))
        t = bars[-1]["dt"] + timedelta(minutes=5)
        bars.append(bar(t.strftime("%H:%M"), 100.9, 100.2, 100.3, ema9=100.7))
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=101.5, cfg=self.cfg)
        self.assertFalse(hit.get("ok", False))
        self.assertIn("right after the dip", hit["reason"])

    def test_a_target_closer_than_the_stop_is_rejected(self):
        # The leg's own low sits just under the entry, so the swing target is
        # nearer than the swing stop: R:R < 1.
        bars, _ = sell_series(leg_low=100.55)
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=101.5, cfg=self.cfg)
        self.assertFalse(hit.get("ok", False))
        self.assertIn("target too close", hit["reason"])

    def test_a_natural_stop_wider_than_the_floor_is_rejected(self):
        # An entry far below the leg's low: the natural stop is already > 0.75%.
        bars, _ = sell_series(entry=100.0, leg_low=97.0)
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=100.5, cfg=self.cfg)
        self.assertFalse(hit.get("ok", False))
        self.assertIn("wider than the floor", hit["reason"])

    def test_a_close_on_the_wrong_side_of_vwap_is_rejected(self):
        bars, _ = sell_series()
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=100.30, cfg=self.cfg)
        self.assertFalse(hit.get("ok", False))
        self.assertIn("VWAP", hit["reason"])

    def test_an_unprovable_vwap_blocks_the_alert(self):
        bars, _ = sell_series()
        hit = opt.decide(bars, bars[0]["dt"], "SELL", vwap=None, cfg=self.cfg)
        self.assertFalse(hit.get("ok", False))
        self.assertIn("VWAP not provable", hit["reason"])

    def test_both_sides_are_the_default(self):
        """User ruling 2026-12-26: BUY and SELL both alert."""
        self.assertEqual(self.cfg["sides"], {"BUY", "SELL"})

    def test_a_side_can_be_switched_off(self):
        os.environ["M16_OPT_SIDES"] = "SELL"
        cfg = opt.config()
        self.assertEqual(cfg["sides"], {"SELL"})
        bars, _ = sell_series()
        self.assertIsNone(opt.decide(bars, bars[0]["dt"], "BUY", vwap=99.0, cfg=cfg))


class LevelTests(unittest.TestCase):
    def test_the_floor_binds_on_a_tight_natural_stop(self):
        entry, natural = 100.0, 100.4          # SELL, 0.40% away
        lv = opt.levels(entry, "SELL", natural, dict(stop_floor_pct=0.75, target_r=1.0))
        self.assertAlmostEqual(lv["sl"], 100.75, places=6)
        self.assertTrue(lv["floored"])
        self.assertAlmostEqual(lv["risk_pct"], 0.75, places=6)
        self.assertAlmostEqual(lv["target"], 99.25, places=6)

    def test_a_wide_natural_stop_is_never_narrowed_by_the_floor(self):
        entry, natural = 100.0, 101.5          # SELL, 1.5% away
        lv = opt.levels(entry, "SELL", natural, dict(stop_floor_pct=0.75, target_r=1.0))
        self.assertAlmostEqual(lv["sl"], 101.5, places=6)
        self.assertFalse(lv["floored"])


class WiringTests(unittest.TestCase):
    def test_the_kind_is_a_model_entry_kind(self):
        self.assertEqual(opt.KIND, "PULLBACK_OPT_RECLAIM")
        self.assertIn(opt.KIND, model.ALL_ENTRY_KINDS)
        self.assertNotEqual(opt.KIND, model.PULLBACK_RECLAIM_KIND)

    def test_the_live_rule_is_untouched_by_the_new_alert(self):
        """The two alerts keep separate state: one firing never blocks the other."""
        import inspect
        src = inspect.getsource(model.pullback_reclaim)
        self.assertNotIn("po_", src)
        self.assertNotIn("OPT_PULLBACK", src)

    def test_evaluate_does_nothing_when_switched_off(self):
        os.environ["M16_OPT_PULLBACK"] = "0"
        self.addCleanup(os.environ.pop, "M16_OPT_PULLBACK", None)
        st = model.fresh_state(DAY)
        st["audit_bars"] = {"SYM": {}}
        st["setups"] = {"k": dict(id="k", symbol="SYM", side="SELL",
                                  signal_bar=f"{DAY}T09:45:00+05:30", signal="SELL-EX1",
                                  phase="rally", signal_price=100.0)}
        opt.evaluate(st, "SYM", bar("11:00", 101.0, 100.2, 100.9), model.stamp(f"{DAY}T11:00:00"), True)
        self.assertEqual(st["events"], [])


if __name__ == "__main__":
    unittest.main()


class EndToEndTests(unittest.TestCase):
    """Drive the real state machine: evaluate() -> emit() -> an alert event."""

    DAY = "2026-12-11"
    side = "SELL"

    def setUp(self):
        import test_m16_pullback as live
        self.live = live
        os.environ["M16_SECTOR_MODE"] = "advisory"
        os.environ["M16_MOVERS"] = "0"
        os.environ.pop("M16_OPT_PULLBACK", None)

    def tearDown(self):
        os.environ.pop("M16_OPT_PULLBACK", None)

    def series(self):
        """A SELL pullback that satisfies every leg of the optimized rule.

        A heavy-volume morning around 106.0 (so the session VWAP sits above the
        entry), a sell-off, then a leg that climbs to a 10:55 dip at 106.40 and
        an 11:00 close back below EMA9 at 105.70 — 0.68% from the dip high, so
        the 0.75% floor binds, and 1.25:1 to the leg's low.
        """
        b = self.live.bar
        d = self.DAY
        bars = [b("09:25", 106.20, 106.00, 106.10, day=d, high=106.30, low=106.00, volume=40000),
                b("09:30", 105.95, 105.95, 105.80, day=d, high=106.05, low=105.70, volume=40000),
                b("09:35", 105.70, 105.90, 105.60, day=d, high=105.90, low=105.50, volume=40000),
                b("09:40", 105.45, 105.80, 105.40, day=d, high=105.70, low=105.20, volume=40000),
                b("09:45", 105.20, 105.70, 105.10, day=d, high=105.50, low=104.80, volume=40000),
                b("09:50", 105.35, 105.60, 105.10, day=d, high=105.60, low=105.10, volume=800),
                b("09:55", 105.55, 105.55, 105.20, day=d, high=105.75, low=105.30, volume=800)]
        close, high = 105.55, 105.75
        hh, mm = 10, 0
        while (hh, mm) < (10, 55):
            bars.append(b(f"{hh:02d}:{mm:02d}", close + 0.04, 105.50, 105.40, day=d,
                          high=high + 0.04, low=close - 0.10, volume=800))
            close += 0.04
            high += 0.04
            mm += 5
            if mm == 60:
                hh, mm = hh + 1, 0
        bars.append(b("10:55", 106.05, 105.70, 106.10, day=d, high=106.30,
                      low=106.00, volume=800))          # the dip: the leg's high
        bars.append(b("11:00", 105.60, 105.95, 105.90, day=d, high=105.80,
                      low=105.40, volume=800))          # the reclaim candle
        return bars

    def buy_series(self, base=200.0):
        """The same rules on the BUY side: every price mirrored through `base`.

        A BUY pullback is the SELL one upside down, so the mirror is exact
        except for the 0.02% stop buffer (it sits above the high on a BUY and
        below the low on a SELL). The mirror therefore lands a whisker over the
        0.75% cap; the dip's mirrored low is lifted 0.10 to put it back inside,
        which is exactly the kind of marginal case the cap is meant to decide.
        """
        out = []
        for b in self.series():
            nb = dict(b)
            nb["close"] = base - b["close"]
            nb["high"] = base - b["low"]
            nb["low"] = base - b["high"]
            nb["open"] = base - b.get("open", b["close"])
            nb["ema9"] = base - b["ema9"]
            nb["ema15"] = base - b["ema15"]
            nb["ema10"] = base - b.get("ema10", b["ema9"])
            out.append(nb)
        # The swing stop on a BUY is the LOWEST low of the leg, so the seed and
        # the dip both set it: lift each a little to bring the natural stop back
        # inside the 0.75% cap that the buffer pushed it over.
        out[0]["low"] += 0.15                      # the seed candle
        out[-2]["low"] += 0.10                     # the dip candle
        return out

    SYMBOL = "DMART"          # a real F&O name: the alert only trades F&O

    def run_alert(self, flag, series=None, symbol=None, side=None):
        os.environ["M16_OPT_PULLBACK"] = "1" if flag else "0"
        sym = symbol or self.SYMBOL
        st = model.fresh_state(self.DAY)
        st["mode"] = "offline_replay"
        st["setups"]["k"] = dict(self.live.setup(side or self.side, "09:25"), symbol=sym)
        for b in (series or self.series()):
            st.setdefault("audit_bars", {}).setdefault(sym, {})[b["dt"]] = dict(b)
            now = model.stamp(b["dt"]) + pd.Timedelta(minutes=5, seconds=30)
            opt.evaluate(st, sym, b, now, True)
        return st

    def test_the_optimized_alert_fires_on_a_qualifying_sell(self):
        st = self.run_alert(True)
        kinds = [e["kind"] for e in st["events"]]
        self.assertIn(opt.KIND, kinds)
        ev = next(e for e in st["events"] if e["kind"] == opt.KIND)
        blob = ev["opt_pullback"]
        self.assertAlmostEqual(blob["risk_pct"], 0.75, places=6)
        self.assertEqual(blob["dip"]["bar"][11:16], "10:55")
        self.assertTrue(blob["floored"])
        self.assertAlmostEqual(blob["target"], ev["price"] - (blob["sl"] - ev["price"]), places=4)
        self.assertEqual(blob["leg_min"], 90.0)

    def test_the_alert_is_silent_when_switched_off(self):
        st = self.run_alert(False)
        self.assertNotIn(opt.KIND, [e["kind"] for e in st["events"]])

    def test_the_live_reentry_is_identical_whether_the_new_alert_is_on_or_off(self):
        """The additional alert must not change the rule it sits beside."""
        off = [e for e in self.run_alert(False)["events"]
               if e["kind"] == model.PULLBACK_RECLAIM_KIND]
        on = [e for e in self.run_alert(True)["events"]
              if e["kind"] == model.PULLBACK_RECLAIM_KIND]
        self.assertEqual([(e["bar"], e["price"]) for e in off],
                         [(e["bar"], e["price"]) for e in on])

    def test_the_buy_side_alerts_too(self):
        """Both sides ship by default (2026-12-26), so BUY is proven end to end."""
        self.side = "BUY"
        st = self.run_alert(True, self.buy_series())
        ev = next((e for e in st["events"] if e["kind"] == opt.KIND), None)
        self.assertIsNotNone(ev, "the BUY side produced no alert")
        blob = ev["opt_pullback"]
        self.assertEqual(ev["side"], "BUY")
        self.assertLess(blob["risk_pct"], 0.7501)
        self.assertTrue(blob["floored"])
        self.assertLess(blob["sl"], ev["price"])             # stop below a BUY
        self.assertGreater(blob["target"], ev["price"])      # target above a BUY
        self.assertAlmostEqual(blob["target"], ev["price"] + (ev["price"] - blob["sl"]),
                               places=4)                     # exactly 1R
        self.assertEqual(blob["dip"]["bar"][11:16], "10:55")

    def lagging_vwap_series(self):
        """A BUY reclaim that closes UNDER its own candle's VWAP.

        Heavy morning volume around 100.9 pins the session VWAP near 100.6, a
        dip presses to 99.80 at 10:30, and the 10:35 reclaim closes 100.30 --
        above EMA9, through the dip high, but 0.3 under the VWAP. Afterwards
        five huge low-volume-price candles at 99.90 (never under 99.80, so the
        leg is not re-pressed) drag the CUMULATIVE VWAP down to about 99.95,
        i.e. under the 10:35 close. Read against a later candle's VWAP the
        reclaim looks legal; read against its own, it is not.
        """
        b = self.live.bar
        d = self.DAY
        bars = [b("09:15", 100.90, 100.80, 100.70, day=d, high=101.00, low=100.70, volume=200000),
                b("09:20", 100.85, 100.80, 100.75, day=d, high=101.00, low=100.75, volume=200000),
                b("09:25", 100.80, 100.80, 100.78, day=d, high=100.95, low=100.70, volume=200000),
                b("09:30", 100.50, 101.00, 101.10, day=d, high=101.00, low=100.40,
                  volume=50000)]                       # the seed: close below EMA9
        hh, mm, close = 9, 35, 100.25
        while (hh, mm) <= (10, 25):
            bars.append(b(f"{hh:02d}:{mm:02d}", close, 100.60, 100.70, day=d,
                          high=max(close + 0.05, 100.35), low=min(close - 0.10, 100.00),
                          volume=20000))
            close -= 0.02
            mm += 5
            if mm == 60:
                hh, mm = hh + 1, 0
        bars.append(b("10:30", 99.85, 100.30, 100.40, day=d, high=99.95, low=99.80,
                      volume=30000))                   # the dip: the leg's low
        bars.append(b("10:35", 100.30, 100.25, 100.35, day=d, high=100.35, low=100.10,
                      volume=30000))                   # the reclaim, under its own VWAP
        for hhmm in ("10:40", "10:45", "10:50", "10:55", "11:00"):
            bars.append(b(hhmm, 99.90, 100.25, 100.30, day=d, high=99.95, low=99.82,
                          volume=2000000))                 # drags the cumulative VWAP down
        return bars

    def test_a_reclaim_is_measured_against_its_own_candle_vwap(self):
        """The VWAP test must be causal, not the VWAP of whichever candle is running.

        evaluate() walks the whole morning every time it is called, so a
        candidate closed earlier can be re-examined minutes later. Passing the
        VWAP taken at the CURRENT candle let such a candidate through on a
        later, friendlier VWAP and then emitted the alert against a back-dated
        bar -- exactly the three phantom BUY seats (ABB 11:05, HYUNDAI 10:35,
        POWERINDIA 10:30) that the 2026-12-26 seed audit found. The candidate
        here is on the wrong side of its own VWAP and must stay rejected no
        matter how far the morning runs.
        """
        series = self.lagging_vwap_series()
        st = self.run_alert(True, series=series, side="BUY")
        self.assertEqual([e for e in st["events"] if e["kind"] == opt.KIND], [])
        # The premise: the reclaim fails its own candle's VWAP, but a later
        # candle's VWAP would have passed it.
        hist = [b for b in series if b["dt"] <= f"{self.DAY}T10:35:00+05:30"]
        own = model.session_vwap({"audit_bars": {self.SYMBOL: {b["dt"]: b for b in hist}}},
                                 self.SYMBOL, model.stamp(f"{self.DAY}T10:35:00"))
        later = model.session_vwap({"audit_bars": {self.SYMBOL: {b["dt"]: b for b in series}}},
                                   self.SYMBOL, model.stamp(f"{self.DAY}T11:00:00"))
        self.assertGreater(own, 100.30)
        self.assertLess(later, 100.30)

    def test_the_recorded_reclaim_vwap_is_the_candidates(self):
        """The audit field must carry the VWAP the candidate itself cleared."""
        st = self.run_alert(True)
        setup = st["setups"]["k"]
        reclaim = model.stamp(setup["po_hit"]["entry_bar"])
        expect = model.session_vwap(st, self.SYMBOL, reclaim)
        self.assertAlmostEqual(setup["po_reclaim_vwap"], expect, places=4)
        ev = next(e for e in st["events"] if e["kind"] == opt.KIND)
        self.assertAlmostEqual(ev["opt_pullback"]["vwap"], expect, places=4)

    def test_only_one_optimized_alert_per_symbol_per_day(self):
        st = self.run_alert(True)
        self.assertEqual(len([e for e in st["events"] if e["kind"] == opt.KIND]), 1)

    def test_a_non_fno_stock_never_alerts(self):
        """F&O only (2026-12-26): the same scope as the live pullback entry.

        AARTIIND is on the runner's non-F&O list, and the qualifying series is
        identical to the one that alerts above — the gate, not the geometry,
        is what refuses it.
        """
        self.assertFalse(opt.is_fno("AARTIIND"))
        st = self.run_alert(True, symbol="AARTIIND")
        self.assertNotIn(opt.KIND, [e["kind"] for e in st["events"]])
        self.assertEqual(st["setups"]["k"].get("po_skip"), "non_fno")
        # and it is the universe, not the bars: the same series alerts on an
        # F&O name in the test above, and here nothing was even evaluated
        self.assertEqual(st["setups"]["k"].get("po_hit"), None)

    def test_the_fno_gate_is_the_live_switch(self):
        """One switch bounds both alerts: M16_BLOCK_NON_FNO."""
        os.environ["M16_BLOCK_NON_FNO"] = "0"
        self.addCleanup(os.environ.pop, "M16_BLOCK_NON_FNO", None)
        self.assertFalse(opt.fno_only())
        st = self.run_alert(True, symbol="AARTIIND")
        self.assertIn(opt.KIND, [e["kind"] for e in st["events"]])

    def test_the_universe_files_are_the_runners_own(self):
        """F&O is defined once, by the files the runner splits trade tables with."""
        import m16_movers
        self.assertTrue(opt.is_fno("DMART"))
        self.assertFalse(opt.is_fno("AARTIIND"))
        self.assertFalse(opt.is_fno(""))
        self.assertFalse(opt.is_fno("NOT_A_SYMBOL_AT_ALL"))
        self.assertEqual(opt.fno_only(), True)
        self.assertIn("DMART", m16_movers.fno_universe())


class SendTimeTests(unittest.TestCase):
    """The movers exemption must survive to the moment of sending."""

    def setUp(self):
        import m16_runner as R
        self.R = R
        os.environ["M16_MOVERS"] = "1"
        os.environ.pop("M16_OPT_MOVERS_EXEMPT", None)

    def tearDown(self):
        os.environ.pop("M16_MOVERS", None)
        os.environ.pop("M16_OPT_MOVERS_EXEMPT", None)

    def event(self, kind):
        return dict(kind=kind, symbol="TESTSYM", side="SELL",
                    movers_gate=dict(action="block", reason="not on losers list"))

    def test_the_optimized_alert_is_not_re_gated_at_send(self):
        e = self.event(model.OPT_PULLBACK_KIND)
        self.assertTrue(self.R.movers_gate_ok(None, e, model.stamp("2026-12-24T11:00:00")))

    def test_the_exemption_can_be_switched_off(self):
        os.environ["M16_OPT_MOVERS_EXEMPT"] = "0"
        e = self.event(model.OPT_PULLBACK_KIND)
        self.assertFalse(self.R.movers_gate_ok(None, e, model.stamp("2026-12-24T11:00:00")))

    def test_the_live_reentry_still_faces_the_gate(self):
        e = self.event(model.PULLBACK_RECLAIM_KIND)
        self.assertFalse(self.R.movers_gate_ok(None, e, model.stamp("2026-12-24T11:00:00")))
