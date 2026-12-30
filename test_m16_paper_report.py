"""Offline tests for the report-only M16 + M6 paper-trade renderer."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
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


def deliver_m6(m6, *ledger_keys):
    """Add explicit per-destination evidence; an alerts registry is not enough."""
    m6["outbox"] = {
        f"M6:{key}:ENTRY": {"deliveries": {"choch": "sent"}}
        for key in ledger_keys
    }
    return m6


class PaperReportSourceTests(unittest.TestCase):
    def test_combines_m6_choch_and_tags_the_same_candle_without_merging_books(self):
        state = make_state()
        m6 = deliver_m6(m6_state([choch()]), "M6-0")
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"})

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
        self.assertEqual(funnel["unique_entries"], 1)
        self.assertEqual(funnel["shared_entries"], 1)
        self.assertTrue(choch_rows[0]["sent"])
        self.assertTrue(choch_rows[0]["outbox_present"])

    def test_missing_entry_bar_is_recorded_without_plans_or_pnl(self):
        state = make_state(event_count=1)
        m6 = deliver_m6(m6_state([choch(), choch("MISSING", "11:10", 200.0)]),
                        "M6-0", "M6-1")
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST", "MISSING"})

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
        m6 = deliver_m6(m6_state([choch(price=100.45)]), "M6-0")
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"})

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

    def test_report_book_excludes_unsent_blocked_and_non_fno_rows(self):
        state = make_state(event_count=6)
        second = state["events"][1]
        state["outbox"][second["id"]] = {
            "event": second, "deliveries": {"primary": "failed"}}
        blocked = state["events"][2]
        blocked["movers_blocked_at_emit"] = True
        cash = state["events"][3]
        cash["symbol"] = "CASH"
        cash["id"] = "CASH-SENT"
        state["audit_bars"]["CASH"] = state["audit_bars"]["TEST"]
        state["outbox"][cash["id"]] = {
            "event": cash, "deliveries": {"primary": "sent"}}

        trades, funnel, recorded = report.build_report_trades(
            state, fno_symbols={"TEST"})

        self.assertEqual([t["symbol"] for t in trades], ["TEST"])
        self.assertEqual(funnel["m16_eligible"], 1)
        self.assertEqual(funnel["excluded:non_fno"], 1)
        self.assertEqual(funnel["excluded:movers_blocked"], 1)
        self.assertGreaterEqual(funnel["excluded:not_alerted"], 3)
        self.assertTrue(all(t["sent"] and t["outbox_present"] for t in trades))
        self.assertEqual(recorded, [])

    def test_m6_entry_marker_is_not_delivery_evidence(self):
        state = make_state(event_count=1)
        state["events"] = []
        state["outbox"] = {}
        m6 = m6_state([choch()])
        m6["alerts"] = ["M6-0:ENTRY"]

        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"})
        self.assertEqual(trades, [])
        self.assertEqual(funnel["m6_simulated"], 0)
        self.assertEqual(funnel["m6_delivery_unknown"], 1)
        self.assertEqual(len(recorded), 1)
        self.assertNotIn("plans", recorded[0])
        self.assertIn("unknown", recorded[0]["reason"])

        deliver_m6(m6, "M6-0")
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"})
        self.assertEqual(len(trades), 1)
        self.assertTrue(trades[0]["sent"])
        self.assertTrue(trades[0]["outbox_present"])
        self.assertTrue(trades[0]["delivery_known"])
        self.assertEqual(recorded, [])

        m6["outbox"]["M6:M6-0:ENTRY"]["deliveries"]["choch"] = "failed"
        trades, _, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"})
        self.assertEqual(trades, [])
        self.assertEqual(len(recorded), 1)
        self.assertIn("no per-destination sent", recorded[0]["reason"])
        self.assertNotIn("plans", recorded[0])

        m6["outbox"]["M6:M6-0:ENTRY"]["deliveries"]["choch"] = "sent"
        trades, _, recorded = report.build_report_trades(
            state, m6, fno_symbols=set())
        self.assertEqual(trades, [])
        self.assertEqual(len(recorded), 1)
        self.assertIn("not in fno_universe", recorded[0]["reason"])
        self.assertNotIn("plans", recorded[0])

    def test_m6_pending_delivery_is_unknown_but_explicit_failure_is_not(self):
        state = make_state(event_count=1)
        state["events"] = []
        state["outbox"] = {}
        m6 = m6_state([choch()])
        m6["alerts"] = ["M6-0:ENTRY"]
        key = "M6:M6-0:ENTRY"
        m6["outbox"] = {key: {"status": "pending", "deliveries": {"choch": "pending"}}}

        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"})
        self.assertEqual(trades, [])
        self.assertEqual(funnel["m6_delivery_unknown"], 1)
        self.assertEqual(funnel["m6_not_delivered"], 0)
        self.assertEqual(funnel["m6_alert_markers"], 1)
        self.assertTrue(recorded[0]["alert_recorded"])
        self.assertFalse(recorded[0]["delivery_known"])
        self.assertIn("unknown", recorded[0]["reason"])

        m6["outbox"][key]["deliveries"]["choch"] = "failed"
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"})
        self.assertEqual(trades, [])
        self.assertEqual(funnel["m6_delivery_unknown"], 0)
        self.assertEqual(funnel["m6_not_delivered"], 1)
        self.assertTrue(recorded[0]["delivery_known"])
        self.assertIn("no per-destination sent", recorded[0]["reason"])

        m6["outbox"][key]["deliveries"]["choch"] = {"status": "sent"}
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"})
        self.assertEqual(len(trades), 1)
        self.assertTrue(trades[0]["sent"])
        self.assertEqual(recorded, [])

    def test_recorded_mode_preserves_delivery_provenance(self):
        state = make_state(event_count=1)
        state["events"] = []
        state["outbox"] = {}
        m6 = m6_state([choch()])
        m6["alerts"] = ["M6-0:ENTRY"]
        key = "M6:M6-0:ENTRY"

        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"}, include_recorded=True)
        self.assertEqual(len(trades), 1)
        row = trades[0]
        self.assertEqual(row["source"], "M6")
        self.assertEqual(row["entry_source"], "M6 ledger")
        self.assertIsNone(row["sent"])
        self.assertFalse(row["delivery_known"])
        self.assertFalse(row["outbox_present"])
        self.assertEqual(funnel["m6_recorded_performance"], 1)
        self.assertEqual(funnel["m6_confirmed_sent"], 0)
        self.assertEqual(recorded, [])
        delivered, _, _, _ = report.build_delivery_roster(trades, state)
        self.assertEqual(delivered, [])
        self.assertEqual(len(report.recorded_choch_roster(trades)), 1)

        # Pending is still unknown, not an inferred failure or send.
        m6["outbox"] = {key: {"status": "pending",
                              "deliveries": {"choch": "pending"}}}
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"}, include_recorded=True)
        self.assertEqual(len(trades), 1)
        self.assertIsNone(trades[0]["sent"])
        self.assertFalse(trades[0]["delivery_known"])
        self.assertEqual(funnel["m6_delivery_unknown"], 1)
        self.assertEqual(recorded, [])

        # Recorded performance may include an explicit failure, but the row
        # must remain labelled failed and stay out of the sent roster.
        m6["outbox"][key]["deliveries"]["choch"] = "failed"
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"}, include_recorded=True)
        self.assertEqual(len(trades), 1)
        self.assertIs(trades[0]["sent"], False)
        self.assertTrue(trades[0]["delivery_known"])
        self.assertEqual(funnel["m6_not_delivered"], 1)
        self.assertEqual(recorded, [])
        delivered, _, _, _ = report.build_delivery_roster(trades, state)
        self.assertEqual(delivered, [])
        self.assertEqual(len(report.recorded_choch_roster(trades)), 1)

        m6["outbox"][key]["deliveries"]["choch"] = "sent"
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"}, include_recorded=True)
        self.assertEqual(len(trades), 1)
        self.assertIs(trades[0]["sent"], True)
        self.assertEqual(funnel["m6_confirmed_sent"], 1)
        self.assertEqual(funnel["m6_recorded_performance"], 0)
        self.assertEqual(recorded, [])
        delivered, _, _, _ = report.build_delivery_roster(trades, state)
        self.assertEqual(len(delivered), 1)
        self.assertEqual(report.recorded_choch_roster(trades), [])

    def test_recorded_mode_keeps_simulation_and_fno_guards(self):
        state = make_state(event_count=1)
        state["events"] = []
        state["outbox"] = {}
        for symbol in ("BLOCKED", "CASH"):
            state["audit_bars"][symbol] = state["audit_bars"]["TEST"]
        blocked = choch("BLOCKED", "09:50", 100.4)
        blocked["movers_blocked_at_emit"] = True
        m6 = m6_state([
            choch(),
            choch("MISSING", "11:10", 200.0),
            blocked,
            choch("CASH", "09:55", 100.5),
        ])
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST", "MISSING", "BLOCKED"},
            include_recorded=True)

        self.assertEqual([t["symbol"] for t in trades], ["TEST"])
        self.assertEqual({r["symbol"] for r in recorded},
                         {"MISSING", "BLOCKED", "CASH"})
        self.assertTrue(all("plans" not in r and "pnl" not in r for r in recorded))
        reasons = {r["symbol"]: r["reason"] for r in recorded}
        self.assertIn("absent", reasons["MISSING"])
        self.assertIn("movers gate blocked", reasons["BLOCKED"])
        self.assertIn("not in fno_universe", reasons["CASH"])
        self.assertEqual(funnel["m6_excluded:no_bars"], 1)
        self.assertEqual(funnel["m6_excluded:movers_blocked"], 1)
        self.assertEqual(funnel["m6_non_fno"], 1)

    def test_recorded_mode_keeps_overlap_ownership(self):
        state = make_state(event_count=1)
        m6 = m6_state([choch()])  # same 09:45 TEST candle as the M16 event
        trades, funnel, recorded = report.build_report_trades(
            state, m6, fno_symbols={"TEST"}, include_recorded=True)

        self.assertEqual(len(trades), 2)
        self.assertEqual(recorded, [])
        self.assertEqual(funnel["unique_entries"], 1)
        self.assertEqual(funnel["shared_entries"], 1)
        bos = next(t for t in trades if t["stream"] == "BOS")
        choch_row = next(t for t in trades if t["stream"] == "CHoCH")
        self.assertTrue(bos["owner"])
        self.assertFalse(choch_row["owner"])
        self.assertEqual(choch_row["also"], ["BOS"])
        self.assertIsNone(choch_row["sent"])

    def test_pb_opt_exemption_does_not_bypass_an_emit_time_block(self):
        state = make_state(event_count=1)
        event = state["events"][0]
        event["kind"] = "PULLBACK_OPT_RECLAIM"
        event["movers_gate"] = {"action": "block"}
        event["movers_exempt_reversal"] = True

        trades, _, _ = report.build_report_trades(state, fno_symbols={"TEST"})
        self.assertEqual(len(trades), 1)
        self.assertTrue(trades[0]["movers_exempt"])

        event["movers_blocked_at_emit"] = True
        trades, funnel, _ = report.build_report_trades(state, fno_symbols={"TEST"})
        self.assertEqual(trades, [])
        self.assertEqual(funnel["excluded:movers_blocked"], 1)

    def test_delivery_roster_does_not_match_duplicate_by_symbol_and_time(self):
        state = make_state(event_count=1)
        original = state["events"][0]
        duplicate = dict(original)
        duplicate["id"] = "duplicate-event"
        duplicate["duplicate_of"] = original["id"]
        duplicate["live"] = False
        state["events"].append(duplicate)
        state["outbox"][duplicate["id"]] = {
            "event": duplicate, "deliveries": {"primary": "sent"}}
        trades, _, _ = report.build_report_trades(state, fno_symbols={"TEST"})

        delivered, not_traded, _, alerts = report.build_delivery_roster(trades, state)

        self.assertEqual(alerts, 2)
        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0]["tr"]["event_id"], original["id"])
        self.assertEqual([row["why"] for row in not_traded], ["duplicate"])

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
        m6 = deliver_m6(m6_state([choch()]), "M6-0")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "state16.json"
            m6_path = root / "state6.json"
            fno_path = root / "fno_universe.csv"
            out_path = root / "report.pdf"
            state_path.write_text(json.dumps(state))
            m6_path.write_text(json.dumps(m6))
            fno_path.write_text("symbol,securityId\nTEST,1\n")
            report.main(["paper_report_sample.py", str(state_path), str(out_path),
                         "--m6-state", str(m6_path), "--fno-universe", str(fno_path)])
            self.assertTrue(out_path.exists())
            self.assertGreater(out_path.stat().st_size, 1000)

    def test_cli_recorded_flag_enables_historical_choch_mode(self):
        state = make_state(event_count=1)
        state["events"] = []
        state["outbox"] = {}
        m6 = m6_state([choch()])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "state16.json"
            m6_path = root / "state6.json"
            fno_path = root / "fno_universe.csv"
            out_path = root / "recorded.pdf"
            state_path.write_text(json.dumps(state))
            m6_path.write_text(json.dumps(m6))
            fno_path.write_text("symbol,securityId\nTEST,1\n")
            output = io.StringIO()
            with redirect_stdout(output):
                report.main(["paper_report_sample.py", str(state_path), str(out_path),
                             "--m6-state", str(m6_path), "--fno-universe", str(fno_path),
                             "--include-recorded"])
            self.assertTrue(out_path.exists())
            self.assertIn("1 eligible rows", output.getvalue())
            self.assertIn("m6_include_recorded': True", output.getvalue())
            self.assertIn("m6_simulated': 1", output.getvalue())


if __name__ == "__main__":
    unittest.main()
