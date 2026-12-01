"""NSE movers: what the alert, the telemetry and the audit say about the list."""
import json
import os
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

    def test_non_fno_buy_uses_all_securities(self):
        value = M.verdict("URBANCO", "BUY", "NON-F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual(value["category"], "ALL")
        self.assertTrue(value["on_list"])
        self.assertEqual(value["rank"], 2)          # BE row above it still counted

    def test_sell_is_checked_against_the_losers_list(self):
        value = M.verdict("KARURVYSYA", "SELL", "NON-F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual((value["list"], value["on_list"], value["rank"]), ("losers", True, 1))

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
        self.assertEqual(M.line(value), "NSE movers: unchecked (NSE list unavailable)")

    def test_line_names_the_rank_and_the_move(self):
        value = M.verdict("MOTHERSON", "BUY", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual(M.line(value), "NSE movers: #2 of 3 F&O gainers at 10:45, day +7.08%")

    def test_telemetry_ranks_are_per_category_and_drop_empty_ones(self):
        ranks = M.ranks_for("MOTHERSON", "F&O", at=ts("2026-11-30 10:46"))
        self.assertEqual(ranks, {"nse_gain_rank": 2, "nse_gain_of": 3})
        self.assertEqual(M.ranks_for("BDL", "F&O", at=ts("2026-11-30 10:46")), {})

    def test_disabling_the_module_stamps_nothing(self):
        with patch.dict(os.environ, {"M16_MOVERS": "0"}):
            self.assertFalse(M.enabled())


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

    def test_alert_without_a_verdict_has_no_movers_line(self):
        self.assertNotIn("NSE movers", R.alert_text(self.event(movers=None)))

    def test_audit_states_the_verdict_and_the_counterfactual(self):
        event = self.event()
        state = dict(date="2026-11-30", events=[event], setups={}, diagnostics=[], feed_health={},
                     outbox={event["id"]: dict(event=event, status="sent",
                                               deliveries={"chat": "sent"})})
        sections = dict(A.sections(state))
        summary = "\n".join(sections["9. NSE movers at each alert"])
        self.assertIn("would have passed 1 of 1 checked entries", summary)
        self.assertIn("MOTHERSON BUY #2 of 3", summary)
        ledger = "\n".join(sections["10. Bot delivery and stale-send audit"])
        self.assertIn("NSE movers: #2 of 3 F&O gainers", ledger)

    def test_audit_says_so_when_nothing_was_recorded(self):
        state = dict(date="2026-11-30", events=[], setups={}, outbox={}, diagnostics=[])
        summary = "\n".join(dict(A.sections(state))["9. NSE movers at each alert"])
        self.assertIn("No NSE movers verdicts recorded", summary)

    def test_telemetry_audit_block_carries_the_feed_health(self):
        state = dict(date="2026-11-30", events=[self.event()], setups={}, diagnostics=[])
        block = R.telemetry_audit_block(state)
        self.assertEqual(block["movers"]["verdicts"]["OK"], 1)
        self.assertEqual(block["movers"]["on_list"], 1)
        self.assertTrue(block["movers"]["enabled"])
        json.dumps(block)          # must stay JSON-safe


class UniverseTests(unittest.TestCase):
    def test_group_split_matches_the_extra_universe_file(self):
        self.assertEqual(M.group_of("MOTHERSON"), "F&O")
        self.assertEqual(M.group_of("URBANCO"), "NON-F&O")
        self.assertEqual(M.category("NON-F&O"), "ALL")
        self.assertEqual(M.category("F&O"), "F&O")


if __name__ == "__main__":
    unittest.main()
