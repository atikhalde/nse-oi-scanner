"""Offline tests for the report-only M16 + M6 paper-trade renderer."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from analysis import paper_report_sample as report


DAY = "2026-12-29"


def stamp(hm):
    return f"{DAY}T{hm}:00+05:30"


def make_state(event_count=6):
    """A small, deterministic tape with enough bars for every stop plan."""
    times = [f"09:{minute:02d}" for minute in range(30, 60, 5)]
    times += [f"10:{minute:02d}" for minute in range(0, 30, 5)]
    bars = {}
    for i, hm in enumerate(times):
        close = round(100 + i * 0.1, 2)
        bars[stamp(hm)] = {
            "open": close - 0.1, "high": close + 0.8, "low": close - 0.8,
            "close": close, "ema9": close,
        }
    events = []
    for i in range(event_count):
        hm = times[3 + i]
        bar = stamp(hm)
        events.append({
            "id": f"M16-{hm}", "symbol": "TEST", "side": "BUY", "bar": bar,
            "observed": bar, "seed": stamp(times[2 + i]), "price": bars[bar]["close"],
            "kind": "DIRECT_BOS_CONFIRMED", "direct_kind": "SWING_BOS",
            "signal": "BUY-EX", "sector_gate": {"sector": "TEST"},
            "movers_gate": {}, "movers_blocked_at_emit": False,
            "coincident_original_signals": [], "duplicate_of": None,
        })
    first = events[0]
    state = {
        "date": DAY, "events": events, "audit_bars": {"TEST": bars},
        "outbox": {first["id"]: {
            "event": first, "status": "expired_unsent",
            "deliveries": {"primary": "sent", "mirror": "failed"},
        }},
    }
    return state


def choch(symbol="TEST", hm="09:45", price=100.3):
    return {
        "symbol": symbol, "side": "BUY", "time": hm, "entry": price,
        "signal": "BUY-EX", "path": "choch", "sector": "TEST",
        "exit_text": "native exit is provenance only",
    }


def m6_state(trades):
    # Keys are ledger IDs, not symbols: RBLBANK can have two entries in a day.
    return {"date": DAY, "trades": {f"M6-{i}": trade for i, trade in enumerate(trades)}}


class PaperReportSourceTests(unittest.TestCase):
    def test_combines_m6_choch_and_tags_the_same_candle_without_merging_books(self):
        state = make_state()
        trades, funnel, recorded = report.build_report_trades(
            state, m6_state([choch()]))

        self.assertEqual(funnel["m6_entries"], 1)
        self.assertEqual(funnel["m6_simulated"], 1)
        self.assertEqual(funnel["m6_recorded_only"], 0)
        self.assertEqual(recorded, [])
        bos = [t for t in trades if t["stream"] == "BOS" and t["time"] == "09:45"]
        choch_rows = [t for t in trades if t["stream"] == "CHoCH"]
        self.assertEqual(len(bos), 1)
        self.assertEqual(len(choch_rows), 1)
        self.assertEqual(choch_rows[0]["also"], ["BOS"])
        self.assertTrue(choch_rows[0]["shared"])
        self.assertFalse(choch_rows[0]["owner"])
        self.assertTrue(bos[0]["owner"])
        self.assertEqual(funnel["unique_entries"], 6)
        self.assertEqual(funnel["shared_entries"], 1)
        self.assertIsNone(choch_rows[0]["sent"])

    def test_missing_entry_bar_is_recorded_without_plans_or_pnl(self):
        state = make_state(event_count=1)
        trades, funnel, recorded = report.build_report_trades(
            state, m6_state([choch(), choch("MISSING", "11:10", 200.0)]))

        self.assertEqual(funnel["m6_entries"], 2)
        self.assertEqual(funnel["m6_simulated"], 1)
        self.assertEqual(funnel["m6_recorded_only"], 1)
        self.assertEqual(len(recorded), 1)
        row = recorded[0]
        self.assertEqual(row["symbol"], "MISSING")
        self.assertEqual(row["px"], 200.0)
        self.assertNotIn("plans", row)
        self.assertNotIn("pnl", row)
        self.assertIn("absent", row["reason"])
        self.assertEqual(funnel["m6_excluded:no_bars"], 1)

    def test_m6_price_is_preserved_and_discrepancy_is_flagged(self):
        state = make_state(event_count=1)
        state["events"] = []
        state["outbox"] = {}
        trades, funnel, recorded = report.build_report_trades(
            state, m6_state([choch(price=100.45)]))

        self.assertEqual(len(trades), 1)
        row = trades[0]
        self.assertEqual(row["px"], 100.45)
        self.assertEqual(row["bar_close"], 100.3)
        self.assertTrue(row["price_mismatch"])
        self.assertEqual(funnel["m6_price_mismatch"], 1)
        self.assertEqual(recorded, [])

    def test_delivery_uses_destination_evidence_not_outbox_status(self):
        state = make_state(event_count=1)
        event_id = state["events"][0]["id"]
        state["outbox"][event_id]["deliveries"] = {"primary": "failed"}
        trades, _, _ = report.build_trades(state)
        self.assertTrue(trades[0]["outbox_present"])
        self.assertFalse(trades[0]["sent"])

        state["outbox"][event_id]["deliveries"]["primary"] = "sent"
        trades, _, _ = report.build_trades(state)
        self.assertTrue(trades[0]["outbox_present"])
        self.assertTrue(trades[0]["sent"])

    def test_wins_use_net_rupees_after_friction_not_positive_r(self):
        trade = {
            "side": "BUY", "qty": 1, "px": 100.0,
            "plans": {"A": {"EMA9": {"px": 100.01, "r": 1.0}}},
        }
        self.assertGreater(trade["plans"]["A"]["EMA9"]["r"], 0)
        self.assertEqual(report.net_wins([trade], "A"), 0)
        self.assertEqual(report.win_rate([trade], "A"), 0.0)

    def test_cli_accepts_optional_m6_source_and_writes_pdf(self):
        state = make_state()
        m6 = m6_state([choch()])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "state16.json"
            m6_path = root / "state6.json"
            out_path = root / "report.pdf"
            state_path.write_text(json.dumps(state))
            m6_path.write_text(json.dumps(m6))
            report.main(["paper_report_sample.py", str(state_path), str(out_path),
                         "--m6-state", str(m6_path)])
            self.assertTrue(out_path.exists())
            self.assertGreater(out_path.stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
