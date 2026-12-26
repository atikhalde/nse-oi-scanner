"""Tests for the chart-vs-tape drift classifier (analysis/m16-seed-drift.py).

The classifier exists because the tape stores one code per bar and the chart
paints a stack: a disagreement can mean three very different things — the same
label stamped on another candle (repaint), the same family renumbered by an
advancing counter, or the condition settling on the other side. These tests pin
that vocabulary on synthetic rows and then on the five names actually recorded
for 2026-12-24.
"""
from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("drift", HERE / "analysis" / "m16-seed-drift.py")
drift = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drift)


def row(signal, hhmm, code=101, decision="confirmed"):
    return dict(bar=f"2026-12-24T{hhmm}:00+05:30", code=code, signal=signal,
                side=drift.side_of(signal, code), decision=decision, reason="")


def chart(signal, hhmm):
    return dict(symbol="X", side=drift.side_of(signal, 0), signal=signal,
                bar=f"2026-12-24T{hhmm}:00+05:30", source="test", note="")


class Stem(unittest.TestCase):
    def test_the_family_drops_the_exception_index(self):
        self.assertEqual(drift.stem("SELL-EX5"), "SELL-EX")
        self.assertEqual(drift.stem("BUY-EX"), "BUY-EX")
        self.assertEqual(drift.stem("BUY-REVERSAL3"), "BUY-REVERSAL")
        self.assertEqual(drift.stem("BUY-EX5S"), "BUY-EX")
        self.assertEqual(drift.stem("NORMAL SELL"), "NORMAL SELL")

    def test_the_side_comes_off_the_name_not_the_number(self):
        self.assertEqual(drift.side_of("BUY-EX12", 111), "BUY")
        self.assertEqual(drift.side_of("SELL-EX15", 216), "SELL")
        self.assertEqual(drift.side_of("", 216), "SELL")
        self.assertEqual(drift.side_of("", 111), "BUY")


class Bars(unittest.TestCase):
    def test_delta_counts_five_minute_candles_signed(self):
        self.assertEqual(drift.bars_between("2026-12-24T10:10:00+05:30",
                                            "2026-12-24T10:15:00+05:30"), 1)
        self.assertEqual(drift.bars_between("2026-12-24T09:40:00+05:30",
                                            "2026-12-24T09:35:00+05:30"), -1)
        self.assertEqual(drift.bars_between("2026-12-24T09:30:00+05:30",
                                            "2026-12-24T09:20:00+05:30"), -2)
        self.assertEqual(drift.bars_between("2026-12-24T10:20:00+05:30",
                                            "2026-12-24T11:15:00+05:30"), 11)


class Classify(unittest.TestCase):
    def test_the_same_code_on_another_candle_is_a_move(self):
        shape, delta, _ = drift.classify([row("BUY-EX", "10:10")], chart("BUY-EX", "10:15"))
        self.assertEqual((shape, delta), ("moved", 1))

    def test_the_same_code_on_the_same_candle_agrees(self):
        shape, delta, _ = drift.classify([row("BUY-EX", "10:10")], chart("BUY-EX", "10:10"))
        self.assertEqual((shape, delta), ("agreed", 0))

    def test_a_new_exception_index_is_a_renumber(self):
        shape, delta, _ = drift.classify([row("SELL-EX1", "09:30", 201)],
                                         chart("SELL-EX5", "09:20"))
        self.assertEqual((shape, delta), ("renumbered", -2))

    def test_a_family_the_tape_never_stored_is_not_called_a_swap(self):
        shape, delta, _ = drift.classify([row("BUY-EX11", "09:40", 110)],
                                         chart("BUY-REVERSAL3", "09:35"))
        self.assertEqual((shape, delta), ("other_family", -1))

    def test_the_other_side_is_a_swap(self):
        shape, delta, _ = drift.classify([row("BUY-EX12", "10:20", 111)],
                                         chart("SELL-EX15", "11:15"))
        self.assertEqual((shape, delta), ("swapped_side", 11))

    def test_a_symbol_with_no_rows_is_chart_only(self):
        shape, delta, match = drift.classify([], chart("BUY-EX12", "10:15"))
        self.assertEqual((shape, delta, match), ("chart_only", None, {}))

    def test_an_earlier_reading_of_the_same_code_still_counts_as_a_move(self):
        tape = [row("BUY-EX11", "09:40", 110), row("BUY-EX11", "09:35", 110)]
        shape, delta, match = drift.classify(tape, chart("BUY-EX11", "09:35"))
        self.assertEqual(shape, "agreed")
        self.assertEqual(delta, 0)
        self.assertEqual(str(match["bar"])[11:16], "09:35")


class PreviewCodes(unittest.TestCase):
    """ENTRY BUY / ENTRY SELL are the scanner cell, not a seed."""

    def setUp(self):
        self.state = dict(date="2026-12-24", signal_audit=[
            dict(symbol="X", bar="2026-12-24T09:20:00+05:30", code=90, signal="ENTRY BUY"),
            dict(symbol="X", bar="2026-12-24T10:20:00+05:30", code=111, signal="BUY-EX12"),
            dict(symbol="Y", bar="2026-12-24T09:30:00+05:30", code=290, signal="ENTRY SELL"),
        ])

    def test_the_preview_cell_is_dropped(self):
        self.assertEqual([r["signal"] for r in drift.tape_rows(self.state, "X")], ["BUY-EX12"])
        self.assertEqual(drift.tape_rows(self.state, "Y"), [])

    def test_a_symbol_whose_only_row_is_a_preview_cell_is_chart_only(self):
        # Y holds one ENTRY SELL and nothing else, so there is no seed to disagree
        # with: the chart's label cannot be "moved", "renumbered" or "swapped".
        shape, _, _ = drift.classify(drift.tape_rows(self.state, "Y"), chart("SELL-EX1", "09:30"))
        self.assertEqual(shape, "chart_only")


class CommittedEvidence(unittest.TestCase):
    """The nine readings recorded for 2026-12-24, as the script classifies them."""

    @classmethod
    def setUpClass(cls):
        state = json.loads((HERE / "state16.json").read_text())
        if state.get("date") != "2026-12-24":
            raise unittest.SkipTest("state16.json is not the 2026-12-24 tape")
        cls.rows = drift.build(state)
        cls.stats = drift.summarise(cls.rows)
        cls.by = {}
        for r in cls.rows:
            cls.by.setdefault((r["chart"]["symbol"], r["chart"]["signal"]), r)

    def test_all_nine_readings_are_classified(self):
        self.assertEqual(self.stats["readings"], 9)

    def test_no_reading_agrees_with_the_tape(self):
        self.assertEqual(self.stats["agreed"], 0)

    def test_the_ex_family_carries_most_of_the_drift(self):
        self.assertGreaterEqual(self.stats["ex_family"], 6)

    def test_sonacoms_is_the_same_code_one_candle_later(self):
        r = self.by[("SONACOMS", "BUY-EX")]
        self.assertEqual((r["shape"], r["delta"]), ("moved", 1))

    def test_trent_ex11_moved_one_candle_earlier_and_ex10_renumbered(self):
        self.assertEqual(self.by[("TRENT", "BUY-EX11")]["shape"], "moved")
        self.assertEqual(self.by[("TRENT", "BUY-EX11")]["delta"], -1)
        self.assertEqual(self.by[("TRENT", "BUY-EX10")]["shape"], "renumbered")

    def test_nestleind_sell_ex1_became_ex5_two_candles_earlier(self):
        r = self.by[("NESTLEIND", "SELL-EX5")]
        self.assertEqual((r["shape"], r["delta"]), ("renumbered", -2))

    def test_vmm_is_the_one_reading_on_the_other_side(self):
        r = self.by[("VMM", "SELL-EX15")]
        self.assertEqual((r["shape"], r["delta"]), ("swapped_side", 11))
        self.assertEqual({t["side"] for t in r["tape"]}, {"BUY"})

    def test_indusindbk_is_chart_only(self):
        self.assertEqual(self.by[("INDUSINDBK", "BUY-EX12")]["shape"], "chart_only")

    def test_the_moves_go_both_ways_so_this_is_not_a_fixed_lag(self):
        deltas = {r["delta"] for r in self.rows if r["shape"] in ("moved", "renumbered")}
        self.assertLess(min(deltas), 0)
        self.assertGreater(max(deltas), 0)

    def test_the_note_names_every_shape_it_used(self):
        text = drift.md(self.rows, self.stats, dict(date="2026-12-24"))
        for shape in {"moved", "renumbered", "swapped_side", "other_family", "chart_only"}:
            self.assertIn(f"`{shape}`", text)
        self.assertIn("both ways", text)
        self.assertIn("barstate.isconfirmed", text)


class RefusesAnotherSession(unittest.TestCase):
    def test_a_tape_for_another_day_is_refused(self):
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            p.write_text(json.dumps(dict(date="2026-12-21", setups={}, signal_audit=[])))
            out = subprocess.run([sys.executable, str(HERE / "analysis" / "m16-seed-drift.py"),
                                  "--state", str(p), "--no-write"],
                                 capture_output=True, text=True)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("not 2026-12-24", out.stderr)


if __name__ == "__main__":
    unittest.main()
