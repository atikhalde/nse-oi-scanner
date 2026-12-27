"""Tests for the per-alert movers lookup (analysis/m16-alert-movers.py).

The question is narrow — where was each alert on the movers ranking at the
minute its pullback signal printed — but three things can quietly go wrong and
each is pinned here:

  * the wrong bucket. The ranking must come from the snapshot the engine was
    holding at that minute, so a synthetic tape proves the lookup takes the
    bucket it is given and never the freshest one;
  * the wrong side. A SELL is measured against the losers list and a BUY against
    the gainers list; a name on the *other* side must not count as on the list;
  * the wrong denominator. Own-bars ranks only count names that can be priced at
    that bar, so a symbol with no candle at the bar must not be ranked as flat.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("alertmovers", HERE / "analysis" / "m16-alert-movers.py")
am = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(am)

BAR = "2026-12-24T10:35:00+05:30"


def tape(into):
    """Swap the session tape for a synthetic one for the duration of a test."""
    real = am.movers_tape
    am.movers_tape = lambda session=am.SESSION: into
    return real


def state(symbols, bars=None, prev=None):
    """A tape with one flat bar per symbol, keyed the way the engine keys them."""
    bars = bars if bars is not None else {s: [BAR] for s in symbols}
    prev = prev if prev is not None else {s: 100.0 for s in symbols}
    return {
        "date": am.SESSION,
        "session_prev_close": prev,
        "audit_bars": {
            s: {(b if "T" in b else f"2026-12-24T{b}:00+05:30"): {"close": 100.0}
                for b in bars[s]}
            for s in symbols
        },
        "events": [],
        "setups": {},
    }


def sweep(rows):
    return {"BUY": {"rows": [r for r in rows if r["side"] == "BUY"]},
            "SELL": {"rows": [r for r in rows if r["side"] == "SELL"]}}


def alert(symbol, side, signal="10:35", seed="10:00"):
    return dict(symbol=symbol, side=side, seed=seed, seed_signal=f"{side}-EX1",
                seed_source="tape", entry=signal, entry_dt=f"2026-12-24T{signal}:00+05:30",
                px=100.0, net_r=0.0)


def snapshot(losers=(), gainers=(), as_of="2026-12-24T10:32:21+05:30", status="OK", age=200):
    def rows(names):
        return [dict(symbol=s, rank=i + 1, per_change=p) for i, (s, p) in enumerate(names)]
    return {"t": "10:35", "status": status, "as_of": as_of, "age_seconds": age,
            "nse_ts": "24-Dec-2026 10:31:33", "source": "NSE",
            "F&O": {"losers": rows(losers), "gainers": rows(gainers)}}


class Lookup(unittest.TestCase):
    def tearDown(self):
        am.movers_tape = am._real_tape if hasattr(am, "_real_tape") else am.movers_tape

    def run_one(self, snap, alert_row, st):
        real = tape({"10:35": snap})
        am._real_tape = real
        try:
            return am.analyse(st, sweep([alert_row]))[0]
        finally:
            am.movers_tape = real

    def test_a_name_on_its_own_side_carries_the_rank_the_snapshot_published(self):
        st = state(["AAA", "BBB"])
        r = self.run_one(snapshot(losers=[("AAA", -2.1), ("ZZZ", -1.4)]),
                         alert("AAA", "SELL"), st)
        self.assertTrue(r["on_list"])
        self.assertEqual(r["rank"], 1)
        self.assertEqual(r["list_rows"], 2)
        self.assertEqual(r["as_of"], "2026-12-24T10:32:21+05:30")

    def test_the_other_side_does_not_count(self):
        st = state(["AAA"])
        r = self.run_one(snapshot(gainers=[("AAA", 1.9)]), alert("AAA", "SELL"), st)
        self.assertFalse(r["on_list"])
        self.assertIsNone(r["rank"])

    def test_the_buy_side_is_read_from_gainers(self):
        st = state(["AAA"])
        r = self.run_one(snapshot(gainers=[("AAA", 1.9)]), alert("AAA", "BUY"), st)
        self.assertTrue(r["on_list"])
        self.assertEqual(r["list"], "gainers")

    def test_a_name_off_the_list_still_gets_its_distance_to_the_cut(self):
        st = state(["AAA"], prev={"AAA": 100.0})
        st["audit_bars"]["AAA"][BAR] = {"close": 99.0}          # -1.00%
        r = self.run_one(snapshot(losers=[("ZZZ", -2.5)]), alert("AAA", "SELL"), st)
        self.assertFalse(r["on_list"])
        self.assertAlmostEqual(r["pct"], -1.0, places=6)
        self.assertAlmostEqual(r["gap_to_cut"], 1.5, places=6)
        self.assertEqual(r["cut_symbol"], "ZZZ")

    def test_the_rank_denominator_is_the_names_with_a_candle_at_that_bar(self):
        st = state(["AAA", "BBB"])
        st["audit_bars"]["BBB"] = {}                            # priced nowhere
        r = self.run_one(snapshot(losers=[("ZZZ", -2.5)]), alert("AAA", "SELL"), st)
        self.assertEqual(r["of_all"], 1)
        self.assertEqual(r["rank_side_all"], 1)

    def test_a_sell_ranks_up_from_the_worst_move(self):
        st = state(["AAA", "BBB", "CCC"])
        st["audit_bars"] = {s: {BAR: {"close": px}} for s, px in
                            (("AAA", 90.0), ("BBB", 99.0), ("CCC", 95.0))}
        r = self.run_one(snapshot(losers=[("ZZZ", -2.5)]), alert("BBB", "SELL"), st)
        self.assertEqual(r["rank_side_all"], 3)                 # AAA -10%, CCC -5%, BBB -1%
        self.assertEqual(r["of_all"], 3)

    def test_a_stale_snapshot_is_reported_as_stale_not_silently_used(self):
        st = state(["AAA"])
        r = self.run_one(snapshot(losers=[("AAA", -2.0)], status="stale", age=62100),
                         alert("AAA", "SELL"), st)
        self.assertEqual(r["bucket_status"], "stale")
        self.assertEqual(r["age"], 62100)

    def test_no_snapshot_for_the_bucket_leaves_the_columns_empty(self):
        st = state(["AAA"])
        real = tape({})
        am._real_tape = real
        try:
            r = am.analyse(st, sweep([alert("AAA", "SELL")]))[0]
        finally:
            am.movers_tape = real
        self.assertIsNone(r["bucket"])
        self.assertIsNone(r["as_of"])
        self.assertFalse(r["on_list"])


class RecordedGate(unittest.TestCase):
    def setUp(self):
        self.real = am.movers_tape
        am.movers_tape = lambda session=am.SESSION: {}

    def tearDown(self):
        am.movers_tape = self.real

    def test_the_gate_verdict_is_taken_from_the_event_at_that_seed(self):
        st = state(["AAA"])
        st["events"] = [
            dict(symbol="AAA", seed="2026-12-24T09:30:00+05:30",
                 movers_gate={"action": "pass", "reason": ""}),
            dict(symbol="AAA", seed="2026-12-24T10:00:00+05:30",
                 movers={"source": "NSE", "as_of": "2026-12-24T10:02:00+05:30"},
                 movers_gate={"action": "block", "reason": "not on the losers list (NSE, 20 rows)"}),
        ]
        r = am.analyse(st, sweep([alert("AAA", "SELL")]))[0]
        self.assertTrue(r["emitted"])
        self.assertEqual(r["gate_action"], "block")
        self.assertEqual(r["event_seed"], "10:00")
        self.assertEqual(r["recorded_source"], "NSE")

    def test_a_seed_that_never_emitted_is_reported_as_never_asked(self):
        st = state(["AAA"])
        r = am.analyse(st, sweep([alert("AAA", "SELL")]))[0]
        self.assertFalse(r["emitted"])
        self.assertIsNone(r["gate_action"])


class WriteUp(unittest.TestCase):
    """The markdown must be a rendering of the rows, never a typed-in copy."""

    def setUp(self):
        self.real = am.movers_tape
        am.movers_tape = lambda session=am.SESSION: {
            "10:35": snapshot(losers=[("ZZZ", -2.5)], gainers=[("YYY", 2.5)]),
            "10:00": snapshot(losers=[("ZZZ", -2.0)]),
        }

    def tearDown(self):
        am.movers_tape = self.real

    def build(self):
        st = state(["AAA", "BBB"])
        st["audit_bars"]["AAA"][BAR] = {"close": 99.5}
        st["audit_bars"]["BBB"][BAR] = {"close": 98.0}
        rows = am.analyse(st, sweep([alert("AAA", "SELL"), alert("BBB", "BUY")]))
        return rows, am.md(rows)

    def test_every_alert_gets_a_row_in_both_tables(self):
        rows, text = self.build()
        self.assertEqual(len(rows), 2)
        self.assertEqual(text.count("<b>AAA</b>"), 2)     # one per table
        self.assertEqual(text.count("<b>BBB</b>"), 2)

    def test_the_counts_in_the_prose_match_the_rows(self):
        rows, text = self.build()
        on = sum(1 for r in rows if r["on_list"])
        self.assertIn(f"**{on} of the {len(rows)} were on the exchange's list", text)

    def test_the_cut_is_quoted_from_the_snapshot(self):
        rows, text = self.build()
        self.assertIn("ZZZ -2.50%", text)
        self.assertIn(f'{rows[0]["cut_symbol"]} {rows[0]["cut_pct"]:+.2f}%', text)

    def test_no_placeholder_survives_an_empty_column(self):
        rows, text = self.build()
        self.assertNotIn("None", text)
        self.assertNotIn("nan", text)


def _tape_at_import():
    """The tape as committed, captured while the module is imported.

    unittest imports every module before running the first test, so this copy
    predates any module's replay fixtures. CI runs the suite from a `git archive`
    (no `.git`), so this is the only source there — `git show HEAD:` is the
    fallback for a single-module run from an already-replayed worktree.
    """
    try:
        state = json.loads(am.STATE.read_text())
    except (OSError, ValueError):
        return None
    return state if state.get("date") == am.SESSION else None


_EARLY_TAPE = _tape_at_import()


def recorded_state():
    """The 2026-12-24 tape, whatever the rest of the suite replays into the file."""
    if _EARLY_TAPE is not None:
        return _EARLY_TAPE
    try:
        blob = subprocess.run(["git", "show", "HEAD:state16.json"], cwd=am.ROOT,
                              capture_output=True, text=True, check=True).stdout
        state = json.loads(blob)
    except (subprocess.CalledProcessError, OSError, json.JSONDecodeError) as exc:
        raise unittest.SkipTest(f"no {am.SESSION} tape available: {exc}")
    if state.get("date") != am.SESSION:
        raise unittest.SkipTest(f"the committed tape is {state.get('date')}, not {am.SESSION}")
    return state


class TheRecordedSession(unittest.TestCase):
    """Against the session actually recorded: seven alerts, none on the list."""

    @classmethod
    def setUpClass(cls):
        real = am.movers_tape

        def recorded(session=am.SESSION):
            return {r["t"]: r for r in am.T.load(session)}

        am.movers_tape = recorded
        try:
            cls.state = recorded_state()
            cls.sweep = json.loads(am.SWEEP.read_text())
            cls.rows = am.analyse(cls.state, cls.sweep)
        finally:
            am.movers_tape = real

    def test_the_book_is_the_seven_alerts(self):
        self.assertEqual(len(self.rows), 7)
        self.assertEqual([r["symbol"] for r in self.rows if r["side"] == "BUY"], ["SONACOMS"])

    def test_every_signal_bucket_has_a_snapshot_that_is_not_stale(self):
        for r in self.rows:
            self.assertIsNotNone(r["bucket"], r["symbol"])
            self.assertEqual(r["bucket_status"], "OK", r["symbol"])

    def test_none_of_the_seven_was_on_its_own_side_at_the_signal(self):
        self.assertEqual(sum(1 for r in self.rows if r["on_list"]), 0)
        for r in self.rows:
            self.assertEqual(r["list_rows"], 20, r["symbol"])

    def test_each_name_is_ranked_against_a_denominator_it_is_actually_in(self):
        for r in self.rows:
            self.assertIsNotNone(r["rank_side_all"], r["symbol"])
            self.assertIsNotNone(r["rank_side_fno"], r["symbol"])
            self.assertGreaterEqual(r["rank_side_all"], 1)
            self.assertLessEqual(r["rank_side_all"], r["of_all"])
            self.assertLessEqual(r["rank_side_fno"], r["of_fno"])


if __name__ == "__main__":
    unittest.main()
