"""Tests for the chart-seed overlay the sweep applies before it walks the tape.

``state16.json`` keeps one code per bar - the scanner table cell the old runner
seeded from - so where the app's chart paints a different label, or the same
label on a different candle, the tape cannot correct itself.  The chart is the
reference: ``analysis/m16-chart-seeds-2026-12-24.json`` records those readings
and ``opt_buy_sweep`` replaces *all* of that symbol's tape seeds with them, so a
label the chart never paints cannot survive as a phantom seat.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "analysis"))

import opt_buy_sweep as sweep  # noqa: E402


class ChartSeedFile(unittest.TestCase):
    def test_file_is_pinned_to_the_swept_session(self):
        doc = json.loads(sweep.CHART_SEEDS.read_text())
        self.assertEqual(str(doc["session"]), sweep.SESSION)

    def test_every_reading_has_a_side_a_bar_and_the_tape_row_it_replaces(self):
        doc = json.loads(sweep.CHART_SEEDS.read_text())
        self.assertTrue(doc["seeds"])
        for item in doc["seeds"]:
            self.assertIn(str(item["side"]).upper(), ("BUY", "SELL"), item)
            self.assertIn("T", str(item["bar"]), item)
            self.assertTrue(item.get("signal"), item)
            self.assertTrue(item.get("note"), f"{item['symbol']} records no reason")

    def test_load_reports_both_readings_and_the_symbols_it_replaces(self):
        overrides, meta = sweep.load_chart_overrides()
        self.assertEqual(meta["replaced_symbols"], ["SONACOMS", "VMM"])
        self.assertEqual(len(meta["used"]), 2)
        self.assertEqual(meta["file"], "analysis/m16-chart-seeds-2026-12-24.json")
        for sym in ("SONACOMS", "VMM"):
            self.assertEqual(len(overrides[sym]), 1)
            self.assertEqual(overrides[sym][0]["seed_source"], "chart")

    def test_the_two_readings_are_the_chart_values(self):
        overrides, _ = sweep.load_chart_overrides()
        vmm = overrides["VMM"][0]
        self.assertEqual((vmm["side"], vmm["signal"], vmm["seed"]), ("SELL", "SELL-EX15", "11:15"))
        sona = overrides["SONACOMS"][0]
        self.assertEqual((sona["side"], sona["signal"], sona["seed"]), ("BUY", "BUY-EX", "10:15"))


class Overlay(unittest.TestCase):
    def setUp(self):
        self.tape = [
            dict(symbol="VMM", side="BUY", signal="BUY-EX12", seed="10:20", seed_dt="t"),
            dict(symbol="VMM", side="SELL", signal="SELL-EX4", seed="10:05", seed_dt="t"),
            dict(symbol="SONACOMS", side="BUY", signal="BUY-EX", seed="10:10", seed_dt="t"),
            dict(symbol="DMART", side="SELL", signal="SELL-EX1", seed="10:00", seed_dt="t"),
        ]
        self.overrides, _ = sweep.load_chart_overrides()

    def test_both_sides_of_an_overridden_symbol_are_dropped(self):
        out = sweep.apply_chart_overrides(self.tape, self.overrides)
        vmm = [s for s in out if s["symbol"] == "VMM"]
        self.assertEqual([(s["side"], s["signal"], s["seed"]) for s in vmm],
                         [("SELL", "SELL-EX15", "11:15")])
        self.assertNotIn("BUY-EX12", [s["signal"] for s in out])

    def test_the_chart_candle_replaces_the_tapes_candle(self):
        out = sweep.apply_chart_overrides(self.tape, self.overrides)
        sona = [s for s in out if s["symbol"] == "SONACOMS"]
        self.assertEqual(len(sona), 1)
        self.assertEqual((sona[0]["seed"], sona[0]["seed_source"]), ("10:15", "chart"))

    def test_untouched_symbols_keep_their_tape_seeds(self):
        out = sweep.apply_chart_overrides(self.tape, self.overrides)
        dmart = [s for s in out if s["symbol"] == "DMART"]
        self.assertEqual(len(dmart), 1)
        self.assertEqual((dmart[0]["seed"], dmart[0]["seed_source"]), ("10:00", "tape"))

    def test_every_seed_says_where_it_came_from(self):
        out = sweep.apply_chart_overrides(self.tape, self.overrides)
        self.assertEqual({s["seed_source"] for s in out}, {"tape", "chart"})

    def test_the_overlay_does_not_mutate_the_seeds_it_is_given(self):
        before = json.dumps(self.tape, sort_keys=True)
        sweep.apply_chart_overrides(self.tape, self.overrides)
        self.assertEqual(json.dumps(self.tape, sort_keys=True), before)

    def test_no_overrides_leaves_every_seed_in_place(self):
        out = sweep.apply_chart_overrides(self.tape, {})
        self.assertEqual(len(out), len(self.tape))
        self.assertEqual({s["seed_source"] for s in out}, {"tape"})

    def test_a_session_nobody_read_the_chart_for_is_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            missing = Path(d) / "chart.json"
            self.assertEqual(sweep.load_chart_overrides(missing), ({}, {}))


class BadFile(unittest.TestCase):
    def write(self, d, doc):
        p = Path(d) / "chart.json"
        p.write_text(json.dumps(doc))
        return p

    def test_a_file_for_another_session_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.write(d, dict(session="2026-12-23", seeds=[]))
            with self.assertRaises(SystemExit):
                sweep.load_chart_overrides(p)

    def test_a_reading_without_a_side_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.write(d, dict(session=sweep.SESSION, seeds=[
                dict(symbol="VMM", side="", bar="2026-12-24T11:15:00+05:30", signal="SELL-EX15")]))
            with self.assertRaises(SystemExit):
                sweep.load_chart_overrides(p)

    def test_a_reading_without_a_bar_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.write(d, dict(session=sweep.SESSION, seeds=[
                dict(symbol="VMM", side="SELL", bar="", signal="SELL-EX15")]))
            with self.assertRaises(SystemExit):
                sweep.load_chart_overrides(p)


class SweepOutput(unittest.TestCase):
    """The committed sweep must be the one the overlay produces."""

    def test_the_sweep_names_the_chart_file_and_its_readings(self):
        p = sweep.OUT
        if not p.exists():
            self.skipTest("no sweep output to inspect")
        doc = json.loads(p.read_text())
        meta = doc.get("meta", {}).get("chart_seeds") or {}
        self.assertEqual(meta.get("replaced_symbols"), ["SONACOMS", "VMM"])
        self.assertEqual(len(meta.get("used") or []), 2)

    def test_no_row_keeps_a_tape_seed_the_chart_overrides(self):
        p = sweep.OUT
        if not p.exists():
            self.skipTest("no sweep output to inspect")
        doc = json.loads(p.read_text())
        meta = doc.get("meta", {}).get("chart_seeds") or {}
        chart = {u["symbol"]: (u["side"], u["signal"], u["seed"]) for u in meta.get("used") or []}
        for side in ("BUY", "SELL"):
            for row in doc[side]["rows"]:
                if row["symbol"] not in chart:
                    self.assertEqual(row.get("seed_source", "tape"), "tape", row["symbol"])
                    continue
                self.assertEqual(row.get("seed_source"), "chart", row["symbol"])
                self.assertEqual((row["side"], row["seed_signal"], row["seed"]),
                                 chart[row["symbol"]], row["symbol"])

    def test_vmm_has_no_alert_and_sonacoms_keeps_the_charts_candle(self):
        p = sweep.OUT
        if not p.exists():
            self.skipTest("no sweep output to inspect")
        doc = json.loads(p.read_text())
        rows = {r["symbol"]: r for side in ("BUY", "SELL") for r in doc[side]["rows"]}
        self.assertNotIn("VMM", rows)
        self.assertEqual(rows["SONACOMS"]["seed"], "10:15")
        self.assertLess(rows["SONACOMS"]["net_r"], 0)


if __name__ == "__main__":
    unittest.main()
