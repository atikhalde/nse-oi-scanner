"""NSE movers: what the alert, the telemetry and the audit say about the list."""
import json
import os
import pathlib
import unittest
from datetime import datetime
from unittest.mock import patch

import m16_audit as A
import m16_movers as M
import m16_runner as R

TZ = M.IST


def ts(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)


def row(symbol, change, series="EQ"):
    return {"symbol": symbol, "series": series, "perChange": change, "ltp": 100.0}


def gainers(fno=None, allsec=None, when="30-Nov-2026 10:40:00"):
    return {"FOSec": {"data": fno or [], "timestamp": when},
            "allSec": {"data": allsec or [], "timestamp": when},
            "NIFTY": {"data": [], "timestamp": when}}


def extra_quotes(**changes):
    """Own-bar quotes for curated non-F&O names (m16_extra_universe.csv)."""
    return quotes(**changes)


def snapshot(at="2026-11-30 10:45", when="30-Nov-2026 10:40:00", fno_gainers=None,
             fno_losers=None, all_gainers=None, all_losers=None):
    payloads = {
        "gainers": gainers(fno_gainers if fno_gainers is not None else
                           [row("BOSCHLTD", 7.99), row("MOTHERSON", 7.08), row("PRESTIGE", 5.30)],
                           all_gainers if all_gainers is not None else
                           [row("PRAXIS-RE3", 50.0, series="BE"), row("URBANCO", 9.10)], when=when),
        "losers": gainers(fno_losers if fno_losers is not None else
                          [row("COFORGE", -4.75), row("TORNTPHARM", -4.66)],
                          all_losers if all_losers is not None else
                          [row("KARURVYSYA", -3.10)], when=when),
    }
    return M.parse(payloads, at=ts(at))


class ParseTests(unittest.TestCase):
    def test_ranks_are_the_published_positions(self):
        parsed = M.parse_side(gainers([row("BOSCHLTD", 7.99), row("MOTHERSON", 7.08)]), "gainers")
        self.assertEqual(parsed["F&O"]["ranks"], {"BOSCHLTD": 1, "MOTHERSON": 2})
        self.assertEqual(parsed["F&O"]["count"], 2)
        self.assertEqual(parsed["ALL"]["count"], 0)

    def test_non_eq_rows_are_listed_but_not_members(self):
        parsed = M.parse_side(gainers(allsec=[row("PRAXIS-RE3", 50.0, series="BE"),
                                              row("URBANCO", 9.1)]), "gainers")
        self.assertEqual(parsed["ALL"]["ranks"], {"URBANCO": 2})   # position kept
        self.assertEqual(parsed["ALL"]["non_eq"], ["PRAXIS-RE3"])
        self.assertEqual(parsed["ALL"]["published"], 2)

    def test_the_published_board_keeps_rows_that_do_not_count_as_members(self):
        parsed = M.parse_side(gainers([row("BOSCHLTD", 7.99), row("TECHM", -47.6),
                                       row("LASA", 4.99, series="BE")]), "gainers")
        self.assertEqual([r["symbol"] for r in parsed["F&O"]["rows"]],
                         ["BOSCHLTD", "TECHM", "LASA"])
        self.assertEqual([r["rank"] for r in parsed["F&O"]["rows"]], [1, 2, 3])
        self.assertEqual(parsed["F&O"]["ranks"], {"BOSCHLTD": 1})   # membership
        self.assertEqual(parsed["F&O"]["published"], 3)

    def test_wrong_way_change_is_a_corporate_action_artifact(self):
        # 30-Nov: TECHM sat in the F&O *gainers* list at -47.6% after a 1:1 bonus.
        parsed = M.parse_side(gainers([row("BOSCHLTD", 7.99), row("TECHM", -47.6)]), "gainers")
        self.assertNotIn("TECHM", parsed["F&O"]["ranks"])
        self.assertEqual(parsed["F&O"]["excluded"], ["TECHM"])
        self.assertEqual(parsed["F&O"]["ranks"]["BOSCHLTD"], 1)

    def test_losers_keep_only_falling_names(self):
        parsed = M.parse_side(gainers([row("COFORGE", -4.75), row("OIL", 2.69)]), "losers")
        self.assertEqual(parsed["F&O"]["ranks"], {"COFORGE": 1})

    def test_unparseable_payload_is_none(self):
        self.assertIsNone(M.parse({"gainers": None, "losers": None}))
        self.assertEqual(M.parse_side({}, "gainers")["F&O"]["count"], 0)


class VerdictTests(unittest.TestCase):
    def setUp(self):
        self.snap = snapshot()
        M.set_snapshot(self.snap)
        self.addCleanup(M.set_snapshot, None)
        env = patch.dict(os.environ, {"M16_MOVERS": "1", "M16_MOVERS_MAX_AGE": "900"})
        env.start()
        self.addCleanup(env.stop)

    def test_fno_buy_uses_the_fno_gainers_list(self):
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((value["status"], value["on_list"], value["rank"], value["of"]),
                         ("OK", True, 2, 3))
        self.assertEqual(value["category"], "F&O")
        self.assertEqual(value["list"], "gainers")

    def test_non_fno_never_reads_the_market_wide_all_securities_board(self):
        # 2026-12-01: 0 of 139 curated extras ever appeared on allSec, while the
        # same names led their own universe. allSec must not decide this.
        M.set_derived(M.derive(extra_quotes(URBANCO=9.1, KARURVYSYA=-3.1),
                               at=ts("2026-11-30 10:45")))
        buy = M.verdict("URBANCO", "BUY", "NON-F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual(buy["category"], "NON-F&O")
        self.assertEqual(buy["source"], "own-bars")
        self.assertEqual((buy["on_list"], buy["rank"]), (True, 1))
        sell = M.verdict("KARURVYSYA", "SELL", "NON-F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((sell["list"], sell["on_list"], sell["rank"]), ("losers", True, 1))

    def test_all_securities_is_context_and_cannot_rescue_a_non_fno_miss(self):
        # URBANCO is on the exchange allSec board (rank 2), but there is no
        # like-for-like own-bars reference: the answer must stay unchecked.
        value = M.verdict("URBANCO", "BUY", "NON-F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((value["status"], value["on_list"]), ("unavailable", None))
        self.assertIsNone(value.get("all_sec"))
        M.set_derived(M.derive(extra_quotes(MOTHERSON=7.08), at=ts("2026-11-30 10:45")))
        missed = M.verdict("URBANCO", "BUY", "NON-F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((missed["status"], missed["on_list"]), ("OK", False))
        # The published allSec row is reported, and the line says it is context.
        self.assertEqual(missed["all_sec"]["rank"], 2)
        line = M.line(missed)
        self.assertIn("not on the non-F&O reference gainers top-20", line)
        self.assertIn("#2 on the all-securities gainers, context only", line)

    def test_non_fno_sell_is_checked_against_the_reference_losers_list(self):
        M.set_derived(M.derive(extra_quotes(URBANCO=9.1, KARURVYSYA=-3.1),
                               at=ts("2026-11-30 10:45")))
        value = M.verdict("KARURVYSYA", "SELL", "NON-F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((value["list"], value["on_list"], value["rank"]), ("losers", True, 1))
        self.assertEqual(M.line(value),
                         "Movers (own bars): #1 of 1 non-F&O reference losers at 10:45, day -3.10%")

    def test_a_gainer_is_not_a_loser(self):
        self.assertFalse(M.verdict("MOTHERSON", "SELL", "F&O", at=ts("2026-11-30 10:46"))["on_list"])

    def test_off_list_stock_reports_a_real_answer(self):
        value = M.verdict("BDL", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((value["status"], value["on_list"], value["rank"]), ("OK", False, None))
        self.assertIn("not on the F&O gainers top-3", M.line(value))

    def test_stale_list_is_unchecked_not_a_no(self):
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 11:20"))
        self.assertEqual((value["status"], value["on_list"]), ("stale", None))
        self.assertIn("unchecked", M.line(value))

    def test_previous_session_snapshot_never_counts_as_fresh(self):
        M.set_snapshot(snapshot(at="2026-11-27 16:05", when="27-Nov-2026 15:59:00"))
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 09:21"))
        self.assertEqual(value["status"], "stale")
        self.assertIsNone(value["on_list"])

    def test_missing_list_is_unavailable(self):
        M.set_snapshot(None)
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((value["status"], value["on_list"]), ("unavailable", None))
        self.assertEqual(M.line(value),
                         "Movers: unchecked (no NSE list and no own-bars reference yet)")

    def test_line_names_the_rank_and_the_move(self):
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual(M.line(value), "NSE movers: #2 of 3 F&O gainers at 10:45, day +7.08%")

    def test_telemetry_ranks_are_per_category_and_drop_empty_ones(self):
        ranks = M.ranks_for("MOTHERSON", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual(ranks, {"movers_gain_rank": 2, "movers_gain_of": 3,
                                 "movers_source": "NSE"})
        self.assertEqual(M.ranks_for("BDL", "F&O", at=ts("2026-11-30 10:46")), {})

    def test_disabling_the_module_stamps_nothing(self):
        with patch.dict(os.environ, {"M16_MOVERS": "0"}):
            self.assertFalse(M.enabled())


class GateTests(unittest.TestCase):
    """The blocking decision: is this entry allowed to be delivered?"""

    def setUp(self):
        M.set_snapshot(snapshot())
        self.addCleanup(M.set_snapshot, None)
        self.addCleanup(M.set_derived, None)
        env = patch.dict(os.environ, {"M16_MOVERS": "1", "M16_MOVERS_MAX_AGE": "900"})
        env.start()
        self.addCleanup(env.stop)

    def decide(self, symbol="MOTHERSON", side="BUY", at="2026-11-30 10:46", **env):
        with patch.dict(os.environ, env):
            return M.decision(symbol, side, at=ts(at))

    def test_a_listed_stock_passes_with_its_rank(self):
        value = self.decide()
        self.assertEqual((value["mode"], value["action"]), ("gate", "pass"))
        self.assertEqual((value["on_list"], value["rank"], value["of"]), (True, 2, 3))

    def test_an_unlisted_stock_is_blocked(self):
        value = self.decide("BDL")
        self.assertEqual(value["action"], "block")
        self.assertIn("not on the gainers list", value["reason"])

    def test_a_gainer_is_not_allowed_as_a_sell_entry(self):
        self.assertEqual(self.decide("MOTHERSON", "SELL")["action"], "block")
        M.set_derived(M.derive(extra_quotes(KARURVYSYA=-3.1, URBANCO=9.1),
                               at=ts("2026-11-30 10:45")))
        self.assertEqual(self.decide("KARURVYSYA", "SELL")["action"], "pass")

    def test_a_missing_list_blocks_by_default_and_says_so(self):
        M.set_snapshot(None)
        value = self.decide()
        self.assertEqual((value["action"], value["status"]), ("block_unchecked", "unavailable"))
        self.assertEqual(value["unavailable_policy"], "block")
        self.assertIn("policy block", value["reason"])

    def test_the_old_pass_policy_is_still_available_explicitly(self):
        M.set_snapshot(None)
        value = self.decide(M16_MOVERS_GATE_UNAVAILABLE="pass")
        self.assertEqual(value["action"], "pass_unchecked")
        self.assertIn("policy pass", value["reason"])

    def test_a_stale_list_is_unchecked_not_a_verdict(self):
        value = self.decide(at="2026-11-30 11:20")
        self.assertEqual((value["action"], value["status"]), ("block_unchecked", "stale"))

    def test_own_bars_can_answer_unless_the_gate_demands_the_exchange(self):
        M.set_snapshot(None)
        M.set_derived(M.derive(quotes(MOTHERSON=7.08, BOSCHLTD=7.99), at=ts("2026-11-30 10:45")))
        self.assertEqual(self.decide()["action"], "pass")
        self.assertEqual(self.decide()["source"], "own-bars")
        value = self.decide(M16_MOVERS_GATE_SOURCE="exchange")
        self.assertEqual((value["action"], value["status"]), ("block_unchecked", "OK"))
        self.assertIn("asks for the exchange list", value["reason"])

    def test_a_non_fno_entry_blocks_while_the_reference_is_missing(self):
        # The exchange is fresh for F&O, but there is no like-for-like board.
        self.assertEqual(self.decide("MOTHERSON")["action"], "pass")
        self.assertEqual(self.decide("URBANCO")["action"], "block_unchecked")

    def test_advisory_mode_never_blocks_and_off_mode_neither_blocks_nor_judges(self):
        value = self.decide("BDL", M16_MOVERS_GATE="advisory")
        self.assertEqual(value["action"], "advisory")
        self.assertFalse(value["on_list"])
        off = self.decide("BDL", M16_MOVERS_GATE="off")
        self.assertEqual((off["mode"], off["action"]), ("off", "off"))
        self.assertFalse(off["on_list"])           # still stamped, just never acted on

    def test_disabling_the_module_turns_the_gate_off(self):
        self.assertEqual(self.decide(M16_MOVERS="0")["action"], "off")

    def test_an_unknown_mode_setting_falls_back_to_the_gate(self):
        self.assertEqual(self.decide(M16_MOVERS_GATE="banana")["mode"], "gate")


class BlockTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"M16_MOVERS": "1", "M16_MOVERS_MAX_AGE": "900"})
        env.start()
        self.addCleanup(env.stop)

    def test_block_is_the_four_published_lists_without_nulls(self):
        M.set_snapshot(snapshot())
        block = M.block(at=ts("2026-11-30 10:46"))
        self.assertEqual(block["status"], "OK")
        self.assertEqual([r["symbol"] for r in block["F&O"]["gainers"]],
                         ["BOSCHLTD", "MOTHERSON", "PRESTIGE"])
        self.assertEqual([r["symbol"] for r in block["ALL"]["losers"]], ["KARURVYSYA"])
        for row in block["F&O"]["gainers"]:
            self.assertNotIn(None, row.values())
            self.assertTrue({"symbol", "rank", "per_change"} <= set(row))

    def test_stale_and_missing_lists_are_labelled_not_faked(self):
        M.set_snapshot(snapshot())
        stale = M.block(at=ts("2026-11-30 11:20"))
        self.assertEqual(stale["status"], "stale")
        self.assertNotIn("F&O", stale)
        M.set_snapshot(None)
        self.assertEqual(M.block()["status"], "unavailable")

    def test_lists_follow_the_exchange_order(self):
        M.set_snapshot(snapshot(fno_gainers=[row("PRESTIGE", 5.3), row("BOSCHLTD", 7.99)]))
        block = M.block(at=ts("2026-11-30 10:46"))
        self.assertEqual([(r["symbol"], r["rank"]) for r in block["F&O"]["gainers"]],
                         [("PRESTIGE", 1), ("BOSCHLTD", 2)])


class AlertAndAuditTests(unittest.TestCase):
    def setUp(self):
        M.set_snapshot(snapshot())
        self.addCleanup(M.set_snapshot, None)
        env = patch.dict(os.environ, {"M16_MOVERS": "1"})
        env.start()
        self.addCleanup(env.stop)

    def event(self, **extra):
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        base = dict(id="MOTHERSON:BUY", symbol="MOTHERSON", side="BUY", kind="CLOSE_CONFIRMED",
                    bar="2026-11-30T10:45:00+05:30", observed="2026-11-30T10:46:00+05:30",
                    price=163.60, bos=163.31, pullback=162.9, seed="2026-11-30T09:35:00+05:30",
                    signal="BUY ema9>ema10", live=True, movers=value,
                    sector_gate=dict(sector="AUTO", score=71.9, known_rank=4, status="pass"))
        base.update(extra)
        return base

    def test_alert_carries_one_movers_line_under_the_sector_line(self):
        text = R.alert_text(self.event(live=False))
        lines = text.splitlines()
        sector_at = next(i for i, line in enumerate(lines) if line.startswith("Sector "))
        self.assertEqual(lines[sector_at + 1], "NSE movers: #2 of 3 F&O gainers at 10:45, day +7.08%")

    def test_an_own_bars_alert_says_own_bars_and_never_unchecked(self):
        M.set_snapshot(None)
        M.set_derived(M.derive(quotes(MOTHERSON=7.08, BOSCHLTD=7.99),
                               at=ts("2026-11-30 10:45")))
        text = R.alert_text(self.event(live=False))
        self.assertIn("Movers (own bars): #2 of 2 F&O gainers at 10:45, day +7.08%", text)
        self.assertNotIn("unchecked", text)
        self.assertNotIn("NSE movers", text)

    def test_the_audit_splits_exchange_from_own_bars(self):
        M.set_snapshot(None)
        M.set_derived(M.derive(quotes(MOTHERSON=7.08, BOSCHLTD=7.99),
                               at=ts("2026-11-30 10:45")))
        event = self.event()
        self.addCleanup(M.set_snapshot, None)
        state = dict(date="2026-11-30", events=[event], setups={}, diagnostics=[], feed_health={},
                     outbox={}, telemetry_audit=dict(movers=dict(trace=[
                         dict(transport="curl_cffi", host="https://www.nseindia.com",
                              url="/api/live-analysis-variations?index=gainers",
                              error="SSLError: TLS reset")])))
        summary = "\n".join(dict(A.sections(state))["9. Movers at each alert (exchange list, else our own bars)"])
        self.assertIn("from the exchange: 0", summary)
        self.assertIn("from our own bars: 1 (1 on the list)", summary)
        self.assertIn("never reachable this session", summary)
        self.assertIn("TLS reset", summary)
        self.assertIn("(F&O gainers, own bars)", summary)

    def test_alert_without_a_verdict_has_no_movers_line(self):
        self.assertNotIn("NSE movers", R.alert_text(self.event(movers=None)))

    def test_audit_states_the_verdict_and_the_counterfactual(self):
        event = self.event()
        state = dict(date="2026-11-30", events=[event], setups={}, diagnostics=[], feed_health={},
                     outbox={event["id"]: dict(event=event, status="sent",
                                               deliveries={"chat": "sent"})})
        sections = dict(A.sections(state))
        summary = "\n".join(sections["9. Movers at each alert (exchange list, else our own bars)"])
        self.assertIn("would have passed 1 of 1 entries checked against the exchange", summary)
        self.assertIn("MOTHERSON BUY #2 of 3 (F&O gainers, exchange)", summary)
        ledger = "\n".join(sections["10. Bot delivery and stale-send audit"])
        self.assertIn("NSE movers: #2 of 3 F&O gainers", ledger)

    def test_audit_says_so_when_nothing_was_recorded(self):
        state = dict(date="2026-11-30", events=[], setups={}, outbox={}, diagnostics=[])
        summary = "\n".join(dict(A.sections(state))["9. Movers at each alert (exchange list, else our own bars)"])
        self.assertIn("No movers verdicts recorded", summary)

    def test_telemetry_audit_block_carries_the_feed_health(self):
        state = dict(date="2026-11-30", events=[self.event()], setups={}, diagnostics=[])
        block = R.telemetry_audit_block(state)
        self.assertEqual(block["movers"]["verdicts"]["OK"], 1)
        self.assertEqual(block["movers"]["on_list"], 1)
        self.assertTrue(block["movers"]["enabled"])
        json.dumps(block)          # must stay JSON-safe


class GateInTheAlertPathTests(unittest.TestCase):
    """The gate has to stop a real entry, and only an entry."""

    def setUp(self):
        M.set_snapshot(snapshot())
        self.addCleanup(M.set_snapshot, None)
        self.addCleanup(M.set_derived, None)
        env = patch.dict(os.environ, {"M16_MOVERS": "1", "M16_MOVERS_MAX_AGE": "900",
                                      "M16_SECTOR_MODE": "advisory"})
        env.start()
        self.addCleanup(env.stop)

    def state(self, symbol="MOTHERSON"):
        setup = dict(id=f"{symbol}:BUY", symbol=symbol, side="BUY", signal="BUY-EX",
                     signal_bar="2026-11-30T09:35:00+05:30", bos=163.31, pullback=162.9,
                     pullback_bar="2026-11-30T10:15:00+05:30", rally_evidence={})
        return dict(date="2026-11-30", events=[], outbox={}, setups={setup["id"]: setup},
                    diagnostics=[], sector_gate_required=False)

    def emit(self, st, symbol="MOTHERSON", kind="CLOSE_CONFIRMED"):
        import m16_model as Mdl
        setup = st["setups"][f"{symbol}:BUY"]
        Mdl.emit(st, setup, kind, ts("2026-11-30 10:45"), 163.60, ts("2026-11-30 10:46"), True)
        return st["events"][-1]

    def test_a_listed_stock_is_delivered_with_the_gate_stamped(self):
        st = self.state()
        event = self.emit(st)
        self.assertTrue(event["live"])
        self.assertEqual(event["movers_gate"]["action"], "pass")
        self.assertEqual(event["movers_gate"]["rank"], 2)
        self.assertEqual(len(st["outbox"]), 1)

    def test_an_unlisted_stock_is_recorded_but_never_queued(self):
        st = self.state("BDL")
        event = self.emit(st, "BDL")
        self.assertFalse(event["live"])
        self.assertEqual(event["movers_gate"]["action"], "block")
        self.assertEqual(st["outbox"], {})
        self.assertIn("BDL", [e["symbol"] for e in st["events"]])   # the audit keeps it

    def test_a_sell_must_be_on_the_losers_list(self):
        st = self.state("COFORGE")
        st["setups"]["COFORGE:BUY"]["side"] = "SELL"
        event = self.emit(st, "COFORGE")
        self.assertTrue(event["live"])
        self.assertEqual(event["movers_gate"]["list"], "losers")

    def test_a_risk_update_is_not_suppressed_by_the_gate(self):
        st = self.state("BDL")
        event = self.emit(st, "BDL", kind="CLOSE_FAILED")
        self.assertEqual(event["movers_gate"]["action"], "block")
        self.assertTrue(event["live"])
        self.assertEqual(len(st["outbox"]), 1)

    def test_no_list_at_all_blocks_the_entry_and_says_why(self):
        M.set_snapshot(None)
        st = self.state()
        event = self.emit(st)
        self.assertEqual(event["movers_gate"]["action"], "block_unchecked")
        self.assertFalse(event["live"])
        self.assertEqual(st["outbox"], {})
        self.assertIn("BDL" if False else "MOTHERSON", [e["symbol"] for e in st["events"]])
        text = R.alert_text(event)
        self.assertIn("Movers gate: would be blocked", text)

    def test_the_pass_policy_can_still_be_asked_for_explicitly(self):
        M.set_snapshot(None)
        with patch.dict(os.environ, {"M16_MOVERS_GATE_UNAVAILABLE": "pass"}):
            st = self.state()
            event = self.emit(st)
        self.assertTrue(event["live"])
        self.assertEqual(event["movers_gate"]["action"], "pass_unchecked")
        self.assertIn("Movers gate: passed unchecked", R.alert_text(event))

    def test_a_non_fno_fixture_blocks_until_the_reference_exists(self):
        # The exchange allSec board lists URBANCO, but the non-F&O gate needs
        # the like-for-like reference. Regression for the 2026-12-01 day where
        # 75 extra setups all blocked with on_list=False.
        st = self.state("URBANCO")
        event = self.emit(st, "URBANCO")
        self.assertFalse(event["live"])
        self.assertEqual(event["movers_gate"]["category"], "NON-F&O")
        M.set_derived(M.derive(extra_quotes(URBANCO=9.1, MOTHERSON=7.08),
                               at=ts("2026-11-30 10:45")))
        st = self.state("URBANCO")
        event = self.emit(st, "URBANCO")
        # The movers gate itself now passes (the reference exists), but the
        # non-F&O block still suppresses delivery from the next session onward:
        # only F&O stocks are alerted.
        self.assertEqual(event["movers_gate"]["action"], "pass")
        self.assertFalse(event["live"])
        self.assertEqual(len(st["outbox"]), 0)

    def test_advisory_mode_keeps_every_entry(self):
        with patch.dict(os.environ, {"M16_MOVERS_GATE": "advisory"}):
            st = self.state("BDL")
            event = self.emit(st, "BDL")
        self.assertTrue(event["live"])
        self.assertEqual(event["movers_gate"]["action"], "advisory")
        self.assertIn("Movers gate: advisory", R.alert_text(event))

    def test_the_audit_counts_what_the_gate_did(self):
        st = self.state()
        self.emit(st)
        blocked = dict(self.emit(self.state("BDL"), "BDL"))
        blocked["id"] = "blocked"
        st["events"].append(blocked)
        summary = "\n".join(A.movers_summary(st))
        self.assertIn("Movers gate: mode gate", summary)
        self.assertIn("1 pass", summary)
        self.assertIn("1 block", summary)
        self.assertIn("1 entry suppressed and never sent", summary)


class UniverseTests(unittest.TestCase):
    def test_group_split_matches_the_extra_universe_file(self):
        self.assertEqual(M.group_of("MOTHERSON"), "F&O")
        self.assertEqual(M.group_of("URBANCO"), "NON-F&O")
        self.assertEqual(M.category("NON-F&O"), "NON-F&O")
        self.assertEqual(M.category("F&O"), "F&O")
        self.assertEqual(M.CATS, ("F&O", "ALL", "NON-F&O"))




def quotes(**changes):
    """{symbol: (last, prev_close)} from percentage moves, for the own-bars path."""
    return {symbol: (round(100.0 * (1 + pct / 100), 2), 100.0) for symbol, pct in changes.items()}


class OwnBarsFallbackTests(unittest.TestCase):
    """NSE refuses a lot of cloud ranges outright. M2 never needed it: rank the
    universe from our own bars. That is the fallback, and it must never pretend
    to be the exchange."""

    def setUp(self):
        env = patch.dict(os.environ, {"M16_MOVERS": "1", "M16_MOVERS_MAX_AGE": "900"})
        env.start()
        self.addCleanup(env.stop)
        M.set_snapshot(None)

    def test_derive_ranks_both_sides_of_our_own_bars(self):
        snap = M.derive(quotes(MOTHERSON=7.08, BOSCHLTD=7.99, PRESTIGE=5.30, COFORGE=-4.75),
                        at=ts("2026-11-30 10:45"))
        self.assertEqual(snap["source"], "own-bars")
        self.assertTrue(snap["derived"])
        gainers = snap["lists"]["gainers"]["F&O"]
        self.assertEqual([row["symbol"] for row in gainers["rows"]],
                         ["BOSCHLTD", "MOTHERSON", "PRESTIGE"])
        self.assertEqual(gainers["ranks"], {"BOSCHLTD": 1, "MOTHERSON": 2, "PRESTIGE": 3})
        losers = snap["lists"]["losers"]["F&O"]
        self.assertEqual([(r["symbol"], r["rank"]) for r in losers["rows"]], [("COFORGE", 1)])

    def test_the_fno_view_keeps_only_fno_names(self):
        snap = M.derive(quotes(MOTHERSON=7.08, URBANCO=9.10), at=ts("2026-11-30 10:45"))
        self.assertEqual(set(snap["lists"]["gainers"]["F&O"]["ranks"]), {"MOTHERSON"})
        self.assertEqual(set(snap["lists"]["gainers"]["ALL"]["ranks"]), {"MOTHERSON", "URBANCO"})

    def test_verdict_reads_the_fallback_and_says_so(self):
        M.set_derived(M.derive(quotes(MOTHERSON=7.08, BOSCHLTD=7.99), at=ts("2026-11-30 10:45")))
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((value["status"], value["on_list"], value["rank"]), ("OK", True, 2))
        self.assertEqual(value["source"], "own-bars")
        self.assertEqual(M.line(value), "Movers (own bars): #2 of 2 F&O gainers at 10:45, day +7.08%")

    def test_an_off_list_name_gets_a_real_answer_not_unchecked(self):
        M.set_derived(M.derive(quotes(MOTHERSON=7.08, BOSCHLTD=7.99), at=ts("2026-11-30 10:45")))
        value = M.verdict("BDL", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        self.assertIn("not on the F&O gainers top-2", M.line(value))
        self.assertNotIn("unchecked", M.line(value))

    def test_a_fresh_exchange_list_wins_over_the_fallback(self):
        M.set_snapshot(snapshot())
        M.set_derived(M.derive(quotes(MOTHERSON=-3.0), at=ts("2026-11-30 10:45")))
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((value["source"], value["rank"]), ("NSE", 2))

    def test_a_stale_exchange_list_loses_to_a_fresh_fallback(self):
        M.set_snapshot(snapshot(at="2026-11-30 10:05", when="30-Nov-2026 10:00:00"))
        M.set_derived(M.derive(quotes(MOTHERSON=7.08), at=ts("2026-11-30 10:45")))
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((value["status"], value["source"]), ("OK", "own-bars"))

    def test_a_stale_fallback_is_still_unchecked(self):
        M.set_derived(M.derive(quotes(MOTHERSON=7.08), at=ts("2026-11-30 10:05")))
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 11:00"))
        self.assertEqual((value["status"], value["on_list"]), ("stale", None))
        self.assertIn("Movers (own bars): unchecked", M.line(value))

    def test_note_quotes_installs_it_and_the_flag_turns_it_off(self):
        M.note_quotes(quotes(MOTHERSON=7.08), at=ts("2026-11-30 10:45"))
        self.assertEqual(M.health(at=ts("2026-11-30 10:46"))["source"], "own-bars")
        with patch.dict(os.environ, {"M16_MOVERS_DERIVED": "0"}):
            self.assertIsNone(M.note_quotes(quotes(BOSCHLTD=3.0), at=ts("2026-11-30 10:46")))
            self.assertIsNone(M.health(at=ts("2026-11-30 10:46"))["source"])

    def test_exchange_snapshot_clears_the_fallback(self):
        M.set_derived(M.derive(quotes(MOTHERSON=7.08), at=ts("2026-11-30 10:45")))
        M.set_snapshot(None)
        self.assertEqual(M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 10:46"))["status"],
                         "unavailable")

    def test_half_an_exchange_snapshot_is_filled_by_the_fallback_per_side(self):
        # gainers arrived, losers did not (two separate NSE calls)
        M.set_snapshot(dict(as_of=ts("2026-11-30 10:45").isoformat(), source="NSE", nse_ts=None,
                            lists={"gainers": M.parse_side(gainers([row("BOSCHLTD", 7.99)]),
                                                           "gainers")}))
        M.set_derived(M.derive(quotes(MOTHERSON=7.08, COFORGE=-4.75), at=ts("2026-11-30 10:45")))
        buy = M.verdict("BOSCHLTD", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        sell = M.verdict("COFORGE", "SELL", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((buy["status"], buy["source"]), ("OK", "NSE"))
        self.assertEqual((sell["status"], sell["source"]), ("OK", "own-bars"))

    def test_the_candle_block_never_mixes_sources(self):
        M.set_snapshot(dict(as_of=ts("2026-11-30 10:45").isoformat(), source="NSE", nse_ts=None,
                            lists={"gainers": M.parse_side(gainers([row("BOSCHLTD", 7.99)]),
                                                           "gainers")}))
        M.set_derived(M.derive(quotes(MOTHERSON=7.08, COFORGE=-4.75), at=ts("2026-11-30 10:45")))
        block = M.block(at=ts("2026-11-30 10:46"))
        self.assertEqual((block["status"], block["source"]), ("OK", "own-bars"))
        self.assertEqual([r["symbol"] for r in block["F&O"]["gainers"]], ["MOTHERSON"])

    def test_block_records_which_source_it_came_from(self):
        M.set_derived(M.derive(quotes(MOTHERSON=7.08), at=ts("2026-11-30 10:45")))
        block = M.block(at=ts("2026-11-30 10:46"))
        self.assertEqual((block["status"], block["source"]), ("OK", "own-bars"))
        self.assertEqual(block["F&O"]["gainers"][0]["symbol"], "MOTHERSON")

    def test_telemetry_cells_label_a_derived_rank(self):
        M.set_derived(M.derive(quotes(MOTHERSON=7.08), at=ts("2026-11-30 10:45")))
        ranks = M.ranks_for("MOTHERSON", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual(ranks, {"movers_gain_rank": 1, "movers_gain_of": 1,
                                 "movers_source": "own-bars"})


class BoardWiringTests(unittest.TestCase):
    """The board refresh already holds every last price; that is where the
    own-bars fallback is fed from. Nothing extra is fetched."""

    def setUp(self):
        env = patch.dict(os.environ, {"M16_MOVERS": "1", "M16_MOVERS_DERIVED": "1"})
        env.start()
        self.addCleanup(env.stop)
        M.set_snapshot(None)

    def frames(self):
        import pandas as pd
        index = pd.DatetimeIndex(pd.to_datetime(["2026-11-30 09:15", "2026-11-30 09:20",
                                                 "2026-11-30 09:25"]), tz="Asia/Kolkata")
        return pd.DataFrame({"dt": index, "open": [100.0, 101, 102], "high": [101.0, 102, 107],
                             "low": [99.5, 100.5, 101.5], "close": [100.5, 101.5, 106.08],
                             "volume": [1000, 1200, 1500]})

    def test_the_board_hands_its_prices_to_the_fallback(self):
        import m16_sector as SEC

        class Stub:
            SEC_STOCKS = {"AUTO": ["MOTHERSON", "BOSCHLTD"]}
            SECTOR_OF = {"MOTHERSON": "AUTO", "BOSCHLTD": "AUTO"}

            @staticmethod
            def rank_sector_stocks(*_args, **_kw):
                return {}

        bars = {"MOTHERSON": self.frames(), "BOSCHLTD": self.frames()}
        history = {"MOTHERSON": {"prev_close": 100.0}, "BOSCHLTD": {"prev_close": 110.0}}
        stocks, _covered, quotes = SEC.stock_block(Stub, None, bars, history, seconds="2026-11-30 09:30")
        self.assertIn("MOTHERSON", stocks)
        self.assertEqual(quotes, {"MOTHERSON": (106.08, 100.0), "BOSCHLTD": (106.08, 110.0)})
        snap = M.derived_snapshot()
        self.assertIsNotNone(snap)
        self.assertEqual(snap["source"], "own-bars")
        self.assertEqual(snap["lists"]["gainers"]["F&O"]["rows"][0]["symbol"], "MOTHERSON")
        self.assertAlmostEqual(snap["lists"]["gainers"]["F&O"]["rows"][0]["per_change"], 6.08, places=2)


class OwnBarsReachTheParentProcessTests(unittest.TestCase):
    """The fallback has to land where the alerts are made, not in a worker.

    The board refresh runs in a worker process (ProcessPoolExecutor). Until
    2026-12-02 it called note_quotes() there, so the parent - which stamps every
    alert and decides the gate - never had an own-bars list at all. Every alert
    read "Movers: unchecked (no NSE list and no own-bars reference yet)" on a day
    the board itself was warm from 09:20.
    """

    def setUp(self):
        M.set_snapshot(None)
        M.set_derived(None)
        self.addCleanup(M.set_snapshot, None)
        self.addCleanup(M.set_derived, None)
        env = patch.dict(os.environ, {"M16_MOVERS": "1", "M16_MOVERS_MAX_AGE": "900"})
        env.start()
        self.addCleanup(env.stop)

    def snapshot_from_board(self):
        """What m16_sector.refresh now returns: the sector block + its prices."""
        return {"close": "2026-11-30T10:45:00+05:30", "sectors": {"AUTO": {}},
                "own_quotes": {"MOTHERSON": (163.60, 152.80), "BOSCHLTD": (39000.0, 36000.0)}}

    def test_the_board_hands_its_prices_to_this_process(self):
        self.assertIsNone(M.derived_snapshot())
        used = R.install_own_movers(self.snapshot_from_board())
        self.assertEqual(used, 2)
        snap = M.derived_snapshot()
        self.assertIsNotNone(snap)
        self.assertEqual(snap["source"], "own-bars")
        self.assertEqual(M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 10:46"))["status"], "OK")

    def test_the_gate_can_then_be_enforced_without_nse(self):
        R.install_own_movers(self.snapshot_from_board())
        self.assertEqual(M.decision("MOTHERSON", "BUY", at=ts("2026-11-30 10:46"))["action"], "pass")
        self.assertEqual(M.decision("BDL", "BUY", at=ts("2026-11-30 10:46"))["action"], "block")
        health = M.health(at=ts("2026-11-30 10:46"))
        self.assertTrue(health["gate"]["enforceable"])
        self.assertTrue(health["gate"]["own_bars_installed"])
        self.assertEqual(health["own_bars"]["symbols"], 2)

    def test_the_candle_trail_records_the_own_bars_lists(self):
        R.install_own_movers(self.snapshot_from_board())
        block = M.block(at=ts("2026-11-30 10:46"))
        self.assertEqual((block["status"], block["source"]), ("OK", "own-bars"))
        self.assertEqual(block["F&O"]["gainers"][0]["symbol"], "BOSCHLTD")

    def test_the_quotes_never_go_into_the_stored_snapshot(self):
        snapshot = self.snapshot_from_board()
        R.install_own_movers(snapshot)
        self.assertNotIn("own_quotes", snapshot)     # popped, so state/telemetry stay small

    def test_a_board_without_prices_is_harmless(self):
        self.assertEqual(R.install_own_movers({"close": "2026-11-30T10:45:00+05:30"}), 0)
        self.assertIsNone(M.derived_snapshot())
        self.assertEqual(M.decision("MOTHERSON", "BUY", at=ts("2026-11-30 10:46"))["action"],
                         "block_unchecked")

    def test_extra_universe_quotes_reach_the_non_fno_reference(self):
        # Regression: m16_sector.stock_block only emits M6 sector members, so
        # extras never reached own_quotes and every non-F&O entry blocked on a
        # missing reference even though its own bars existed.
        snapshot = dict(self.snapshot_from_board(),
                        own_quotes={"MOTHERSON": (163.60, 152.80), "URBANCO": (109.1, 100.0)})
        used = R.install_own_movers(snapshot)
        self.assertEqual(used, 2)
        self.assertEqual(M.decision("URBANCO", "BUY", at=ts("2026-11-30 10:46"))["action"], "pass")
        self.assertEqual(M.decision("URBANCO", "BUY", at=ts("2026-11-30 10:46"))["source"], "own-bars")
        block = M.block(at=ts("2026-11-30 10:46"))
        self.assertEqual(block["NON-F&O"]["gainers"][0]["symbol"], "URBANCO")
        self.assertEqual(block["non_fno_source"], "own-bars")


class GateVisibilityTests(unittest.TestCase):
    """If the gate cannot judge, the session must say so once - not stay silent."""

    def setUp(self):
        M.set_snapshot(None)
        M.set_derived(None)
        self.addCleanup(M.set_snapshot, None)
        self.addCleanup(M.set_derived, None)
        env = patch.dict(os.environ, {"M16_MOVERS": "1"})
        env.start()
        self.addCleanup(env.stop)

    def at(self, text):
        import pandas as pd
        return pd.Timestamp(f"2026-11-30 {text}", tz=M.IST)

    def test_no_list_by_0950_raises_exactly_one_notice(self):
        st = dict(diagnostics=[], date="2026-11-30")
        first = R.movers_gate_notice(st, self.at("09:50:00"))
        self.assertIn("entries block until a list is available", first)
        self.assertIn("policy block", first)
        self.assertIsNone(R.movers_gate_notice(st, self.at("10:30:00")))   # once per session
        self.assertEqual([d["reason"] for d in st["diagnostics"]], ["movers gate unchecked"])

    def test_nothing_is_said_before_0950_or_when_the_gate_is_off(self):
        st = dict(diagnostics=[], date="2026-11-30")
        self.assertIsNone(R.movers_gate_notice(st, self.at("09:30:00")))
        with patch.dict(os.environ, {"M16_MOVERS_GATE": "off"}):
            self.assertIsNone(R.movers_gate_notice(st, self.at("10:00:00")))

    def test_a_working_list_keeps_it_quiet(self):
        M.set_derived(M.derive(quotes(MOTHERSON=7.08, BOSCHLTD=7.99), at=ts("2026-11-30 09:45")))
        st = dict(diagnostics=[], date="2026-11-30")
        self.assertIsNone(R.movers_gate_notice(st, self.at("09:50:00")))
        self.assertEqual(st["diagnostics"], [])


class FetchLadderTests(unittest.TestCase):
    """The fetch ladder has to try the browser fingerprint, then plain requests,
    and it has to leave a trace of what was refused."""

    def setUp(self):
        M._sessions.clear()
        with M._lock:
            del M._trace[:]
        self.addCleanup(M._sessions.clear)

    def test_a_refused_transport_falls_through_to_the_next_one(self):
        class Refused:
            status_code = 403
            def get(self, url, **_kw):
                return self
        class Served:
            status_code = 200
            def get(self, url, **_kw):
                self.url = url
                return self
            def json(self):
                return gainers([row("BOSCHLTD", 7.99)])
        calls = []

        def session_for(transport, host):
            calls.append((transport, host))
            return Refused() if transport == "curl_cffi" else Served()
        with patch.object(M, "_session_for", session_for):
            payload, where = M.fetch("gainers")
        self.assertIsNotNone(payload)
        self.assertIn("requests", where)
        self.assertEqual({c[0] for c in calls}, {"curl_cffi", "requests"})
        self.assertTrue(any(item.get("status") == 403 for item in M.fetch_trace(40)))

    def test_a_200_with_html_is_not_a_success(self):
        class Html:
            status_code = 200
            def get(self, url, **_kw):
                return self
            def json(self):
                raise ValueError("Expecting value: line 1 column 1")
        with patch.object(M, "_session_for", lambda transport, host: Html()):
            payload, where = M.fetch("gainers", timeout=1)
        self.assertIsNone(payload)
        self.assertTrue(any(item.get("note") == "not JSON" for item in M.fetch_trace(40)))

    def test_the_trace_says_what_went_wrong(self):
        class Boom:
            status_code = 200
            def get(self, url, **_kw):
                raise OSError("TLS reset by peer")
        with patch.object(M, "_session_for", lambda transport, host: Boom()):
            M.fetch("losers", timeout=1)
        self.assertIn("TLS reset", M.trace_text(6))

    def test_the_offline_switch_never_touches_a_transport(self):
        """`M16_MOVERS_FETCH=0` is what keeps the regression suite offline.

        Without it the suite behaves differently on a network that can reach
        NSE: the snapshot fills mid-run and the gate blocks the synthetic
        fixtures. The switch has to stop at the transport boundary.
        """
        touched = []
        with patch.dict(os.environ, {"M16_MOVERS_FETCH": "0"}), patch.object(
                M, "_session_for", lambda transport, host: touched.append((transport, host))):
            self.assertEqual(M.fetch("gainers"), (None, None))
            self.assertEqual(M.fetch("losers"), (None, None))
            self.assertIsNone(M.start())
        self.assertEqual(touched, [])
        self.assertIn("M16_MOVERS_FETCH=0", M.trace_text(4))

    def test_fno_is_rebuilt_when_the_payload_has_no_fno_category(self):
        payload = {"allSec": {"data": [row("BOSCHLTD", 7.99), row("URBANCO", 9.10),
                                       row("MOTHERSON", 7.08)],
                              "timestamp": "30-Nov-2026 10:40:00"}}
        parsed = M.parse_side(payload, "gainers")
        self.assertEqual(parsed["F&O"]["ranks"], {"BOSCHLTD": 1, "MOTHERSON": 2})  # renumbered
        self.assertEqual(parsed["F&O"]["derived_from"], "allSec")
        self.assertEqual(parsed["ALL"]["ranks"], {"BOSCHLTD": 1, "URBANCO": 2, "MOTHERSON": 3})


FIXTURE = pathlib.Path(__file__).with_name("analysis") / "fixtures" / "nse_movers_2026-12-01.json"


class ProbeTests(unittest.TestCase):
    """The pre-session probe answers "can this machine reach NSE" in seconds."""

    def setUp(self):
        M._sessions.clear()
        with M._lock:
            del M._trace[:]
        self.addCleanup(M._sessions.clear)

    def test_a_serving_host_is_reported_with_its_rows_and_stamp(self):
        class Served:
            status_code = 200
            def get(self, url, **_kw):
                return self
            def json(self):
                return {"FOSec": {"data": [row("SWIGGY", 6.05)], "timestamp": "01-Dec-2026 11:28:05"},
                        "allSec": {"data": [row("MTARTECH", 20.0)], "timestamp": "01-Dec-2026 11:28:05"}}
        with patch.object(M, "_session_for", lambda transport, host, timeout=20: Served()):
            result = M.probe()
        self.assertTrue(result["ok"])
        self.assertEqual(result["rows"], {"FOSec": 1, "allSec": 1})
        self.assertEqual(result["nse_ts"], "01-Dec-2026 11:28:05")
        self.assertIn("NSE movers reachable", M.describe_probe(result))

    def test_a_refused_machine_says_so_and_points_at_the_fallback(self):
        class Refused:
            status_code = 200
            def get(self, url, **_kw):
                raise OSError("TLS closed")
        with patch.object(M, "_session_for", lambda transport, host, timeout=20: Refused()):
            result = M.probe()
        self.assertFalse(result["ok"])
        text = M.describe_probe(result)
        self.assertIn("NSE movers unreachable", text)
        self.assertIn("own bars", text)
        self.assertIn("TLS closed", text)

    def test_the_probe_is_bounded(self):
        import time as _time
        class Slow:
            status_code = 200
            def get(self, url, **_kw):
                _time.sleep(0.05)
                raise OSError("slow refusal")
        with patch.object(M, "_session_for", lambda transport, host, timeout=20: Slow()):
            started = _time.time()
            M.probe(timeout=0.05, deadline=0.2)
        self.assertLess(_time.time() - started, 5.0)

class RealCaptureTests(unittest.TestCase):
    """A real NSE capture (2026-12-01, 11:28 gainers / 11:38 losers), end to end.

    This is the feed the alert reads: the same payload, the same parser, the same
    line the chat message carries.
    """

    @classmethod
    def setUpClass(cls):
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.snap = M.parse({side: payload[side] for side in ("gainers", "losers")},
                           at=ts("2026-12-01 11:40"))

    def setUp(self):
        M.set_snapshot(self.snap)
        self.addCleanup(M.set_snapshot, None)

    def test_the_exchange_timestamp_is_kept(self):
        self.assertEqual(self.snap["nse_ts"], "01-Dec-2026 11:28:05")
        self.assertEqual(self.snap["source"], "NSE")

    def test_fno_gainers_are_the_published_order_and_changes(self):
        block = self.snap["lists"]["gainers"]["F&O"]
        self.assertEqual((block["count"], block["published"]), (20, 20))
        self.assertEqual(block["ranks"]["SWIGGY"], 1)
        self.assertEqual(block["ranks"]["POWERINDIA"], 20)
        self.assertAlmostEqual(block["changes"]["SWIGGY"], 6.05, places=2)
        # NSE orders by rupee change, not percent: NAVINFLUOR (+1.97) sits at 15
        # and BSE (+1.96) at 16, so the published position is what we report.
        self.assertEqual(block["rows"][14]["symbol"], "NAVINFLUOR")
        self.assertEqual(block["rows"][15]["symbol"], "BSE")

    def test_all_securities_losers_keep_the_board_but_drop_be_rows(self):
        block = self.snap["lists"]["losers"]["ALL"]
        self.assertEqual((block["count"], block["published"], len(block["non_eq"])), (14, 20, 6))
        self.assertEqual(block["rows"][0]["symbol"], "SMLMAH-RE")
        self.assertEqual(block["ranks"]["SUVIDHAA"], 2)      # position kept
        self.assertNotIn("SMLMAH-RE", block["ranks"])        # not a member

    def test_alert_lines_match_the_page(self):
        self.assertEqual(M.line(M.verdict("SWIGGY", "BUY", "F&O", at=ts("2026-12-01 11:40"))),
                         "NSE movers: #1 of 20 F&O gainers at 11:40, day +6.05%")
        self.assertEqual(M.line(M.verdict("MOTHERSON", "SELL", "F&O", at=ts("2026-12-01 11:40"))),
                         "NSE movers: #6 of 20 F&O losers at 11:40, day -3.37%")
        self.assertEqual(M.line(M.verdict("BDL", "BUY", "F&O", at=ts("2026-12-01 11:40"))),
                         "NSE movers: not on the F&O gainers top-20 at 11:40")

    def test_a_trade_for_trade_row_is_named_but_never_a_pass(self):
        # SMLMAH-RE is row 1 on the exchange's allSec losers list, but a BE/BZ
        # row is not a member and allSec cannot gate a non-F&O entry anyway.
        value = M.verdict("SMLMAH-RE", "SELL", "NON-F&O", at=ts("2026-12-01 11:40"))
        self.assertEqual((value["status"], value["on_list"]), ("unavailable", None))
        M.set_derived(M.derive(extra_quotes(URBANCO=9.1, KARURVYSYA=-3.1),
                               at=ts("2026-12-01 11:38")))
        value = M.verdict("SMLMAH-RE", "SELL", "NON-F&O", at=ts("2026-12-01 11:40"))
        self.assertEqual((value["status"], value["on_list"]), ("OK", False))
        line = M.line(value)
        self.assertIn("trade-for-trade", line)
        self.assertIn("context only", line)

    def test_a_name_outside_the_scan_is_reported_as_context_only(self):
        # MTARTECH is #1 on allSec gainers here, but a non-F&O entry is judged
        # on the like-for-like reference, so the line must not claim a pass.
        M.set_derived(M.derive(extra_quotes(URBANCO=9.1, KARURVYSYA=-3.1),
                               at=ts("2026-12-01 11:38")))
        value = M.verdict("MTARTECH", "BUY", "NON-F&O", at=ts("2026-12-01 11:40"))
        self.assertEqual((value["category"], value["on_list"]), ("NON-F&O", False))
        line = M.line(value)
        self.assertTrue(line.startswith("Movers (own bars): not on the non-F&O reference gainers"))
        self.assertIn("#1 on the all-securities gainers, context only", line)

    def test_staleness_runs_on_the_exchange_clock(self):
        value = M.verdict("SWIGGY", "BUY", "F&O", at=ts("2026-12-01 12:00"))
        self.assertEqual((value["status"], value["on_list"]), ("stale", None))
        self.assertEqual(M.line(value), "NSE movers: unchecked (list 32 min old)")

    def test_telemetry_cells_carry_the_exchange_rank_and_source(self):
        self.assertEqual(M.ranks_for("SWIGGY", "F&O", at=ts("2026-12-01 11:40")),
                         {"movers_gain_rank": 1, "movers_gain_of": 20, "movers_source": "NSE"})

    def test_a_non_fno_cell_reads_the_reference_and_keeps_allsec_as_context(self):
        M.set_derived(M.derive(extra_quotes(MTARTECH=20.0, URBANCO=9.1),
                               at=ts("2026-12-01 11:38")))
        self.assertEqual(M.ranks_for("MTARTECH", "NON-F&O", at=ts("2026-12-01 11:40")),
                         {"movers_gain_rank": 1, "movers_gain_of": 2,
                          "movers_source": "own-bars",
                          "movers_all_gain_rank": 1, "movers_all_gain_of": 20})


if __name__ == "__main__":
    unittest.main()
