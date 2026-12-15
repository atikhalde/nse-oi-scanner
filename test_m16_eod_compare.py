"""Tests for the EOD factor comparison sheet.

The sheet is read-only by design, so these tests guard three things: the row
population matches the delivery ledger (not ``live``), the derived numbers come
from recorded data rather than a guess, and nothing here can reach the alert
path.
"""
import json
import tempfile
import unittest
from pathlib import Path

import m16_eod_compare as C


def bars(start="10:00", count=4, base=100.0, ema=100.0):
    """A tiny bar map: closes step by 1 and EMA9 is held flat."""
    out = {}
    minute = int(start.split(":")[0]) * 60 + int(start.split(":")[1])
    for i in range(count):
        stamp = f"2026-12-11T{(minute + i * 5) // 60:02d}:{(minute + i * 5) % 60:02d}:00+05:30"
        out[stamp] = dict(open=base, high=base + 1, low=base - 1,
                          close=base + i, volume=1000, ema9=ema, ema10=ema)
    return out


def event(symbol="ACME", side="BUY", kind="DIRECT_BOS_CONFIRMED", **extra):
    row = dict(id=f"{symbol}:{side}", symbol=symbol, side=side, kind=kind,
               bar="2026-12-11T10:00:00+05:30",
               observed="2026-12-11T10:05:00+05:30",
               price=100.0, bos=99.5, live=True,
               sector_gate=dict(status="pass", sector="AUTO", score=75.0,
                                known_rank=2, slope15=1.5, boards_above70=4),
               movers=dict(rank=5, of=20, per_change=1.2, source="NSE"),
               movers_gate=dict(action="pass"))
    row.update(extra)
    return row


def state(items, **extra):
    outbox = {}
    for i, (row, status) in enumerate(items):
        outbox[f"k{i}"] = dict(event=row, status=status,
                               deliveries={"bot": "sent"} if status == "sent" else {})
    st = dict(date="2026-12-11", outbox=outbox, audit_bars={}, sector_snapshots=[])
    st.update(extra)
    return st


class PopulationTests(unittest.TestCase):
    def test_sent_status_is_the_population(self):
        st = state([(event(), "sent"), (event(symbol="BETA"), "expired_unsent")])
        rows = C.rows_for_day(st)
        self.assertEqual([r["symbol"] for r in rows], ["ACME"])

    def test_a_sent_delivery_counts_even_when_status_says_otherwise(self):
        # 2026-12-09 delivered sixteen messages whose outbox status was not
        # 'sent' but whose ledger recorded a successful delivery.
        st = state([(event(), "expired_unsent")])
        st["outbox"]["k0"]["deliveries"] = {"bot": "sent"}
        self.assertEqual(len(C.rows_for_day(st)), 1)

    def test_failed_delivery_is_not_a_row(self):
        st = state([(event(), "sent")])
        st["outbox"]["k0"]["deliveries"] = {"bot": "failed"}
        st["outbox"]["k0"]["status"] = "expired_unsent"
        self.assertEqual(C.rows_for_day(st), [])

    def test_close_failed_is_labelled_not_dropped(self):
        st = state([(event(kind="CLOSE_FAILED"), "sent")])
        rows = C.rows_for_day(st)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["msg"], "RISK-UPDATE")

    def test_entry_kinds_are_labelled_entry(self):
        for kind in ("DIRECT_BOS_CONFIRMED", "CLOSE_CONFIRMED", "RUNNING_BREAK", "CLOSE_ONLY"):
            self.assertEqual(C.message_type(dict(kind=kind)), "ENTRY")

    def test_rows_are_in_delivery_order(self):
        st = state([(event(symbol="LATE", observed="2026-12-11T11:00:00+05:30"), "sent"),
                    (event(symbol="EARLY", observed="2026-12-11T09:30:00+05:30"), "sent")])
        self.assertEqual([r["symbol"] for r in C.rows_for_day(st)], ["EARLY", "LATE"])

    def test_summary_counts_positions_not_messages(self):
        st = state([(event(symbol="NTPC"), "sent"),
                    (event(symbol="NTPC", kind="CLOSE_FAILED",
                           observed="2026-12-11T10:10:00+05:30"), "sent")])
        text = C.summary(C.rows_for_day(st))
        self.assertIn("2 alerts delivered", text)
        self.assertIn("1 distinct entry positions", text)


class DerivedFactorTests(unittest.TestCase):
    def test_extension_is_signed_for_the_trade_direction(self):
        buy = event(side="BUY", price=101.0, bos=100.0)
        sell = event(side="SELL", price=99.0, bos=100.0)
        self.assertAlmostEqual(C.entry_extension_pct(buy), 1.0)
        self.assertAlmostEqual(C.entry_extension_pct(sell), 1.0)

    def test_extension_needs_a_usable_bos(self):
        self.assertIsNone(C.entry_extension_pct(event(bos=None)))
        self.assertIsNone(C.entry_extension_pct(event(bos=0.0)))

    def test_extended_flag_matches_the_alert_text_threshold(self):
        self.assertIn("EXTENDED", C.flags(event(price=101.0, bos=100.0)))
        self.assertNotIn("EXTENDED", C.flags(event(price=100.1, bos=100.0)))

    def test_trail_exit_is_the_first_close_through_ema9(self):
        frame = bars(count=4, base=100.0, ema=104.0)  # every close is under EMA9
        trail, exit, pnl, wl = C.trail_outcome(frame, "2026-12-11T09:55:00+05:30", 100.0, "BUY")
        self.assertEqual(trail, "10:00")
        self.assertEqual(exit, "10:00")
        self.assertEqual(wl, "LOSS")
        self.assertAlmostEqual(pnl, 0.0)

    def test_a_held_trail_reports_hold_not_a_loss(self):
        frame = bars(count=3, base=100.0, ema=50.0)  # closes stay above EMA9
        trail, _exit, _pnl, wl = C.trail_outcome(frame, "2026-12-11T09:55:00+05:30", 100.0, "BUY")
        self.assertEqual(trail, "")
        self.assertEqual(wl, "HOLD")

    def test_a_bar_without_an_ema_cannot_prove_the_trail_held(self):
        frame = bars(count=3, base=100.0, ema=50.0)
        for row in frame.values():
            row["ema9"] = None
        self.assertEqual(C.trail_outcome(frame, "2026-12-11T09:55:00+05:30", 100.0, "BUY")[3], "")

    def test_tape_trajectory_signs_a_falling_sell_positive(self):
        payload = dict(series={"ACME": dict(lists={"F&O.losers": dict(candles=10)},
                                            cells={"14:25": {"F&O.losers": dict(per_change=-2.0)},
                                                   "14:30": {"F&O.losers": dict(per_change=-5.0)}})})
        delta, first, last = C.tape_trajectory(payload, "ACME", "SELL")
        self.assertAlmostEqual(delta, 3.0)
        self.assertEqual((first, last), (-2.0, -5.0))

    def test_tape_trajectory_is_none_when_never_on_a_list(self):
        self.assertEqual(C.tape_trajectory(dict(series={}), "ACME", "BUY"), (None, None, None))

    def test_reconstruction_needs_a_previous_close(self):
        on_list, ranks = C.reconstruct({"ACME": bars()}, {})
        self.assertEqual((on_list, ranks), ({}, {}))

    def test_reconstruction_ranks_against_the_previous_close(self):
        bars_map = {"UP": bars(base=110.0), "DOWN": bars(base=90.0)}
        on_list, ranks = C.reconstruct(bars_map, {"UP": 100.0, "DOWN": 100.0})
        self.assertGreater(on_list["UP"], 0)
        self.assertGreater(on_list["DOWN"], 0)
        self.assertIn("UP", ranks)

    def test_previous_close_derives_from_stocks_telemetry(self):
        payload = dict(series={"ACME": dict(cells={"14:25": dict(close=98.0, chg_pct=-2.0)})})
        self.assertAlmostEqual(C.previous_closes(None, payload)["ACME"], 100.0)

    def test_exchange_previous_close_wins_over_the_derived_one(self):
        movers = dict(lists={"F&O": {"gainers": {"14:25": [dict(symbol="ACME", prev_close=101.0)]}}})
        stocks = dict(series={"ACME": dict(cells={"14:25": dict(close=98.0, chg_pct=-2.0)})})
        self.assertAlmostEqual(C.previous_closes(movers, stocks)["ACME"], 101.0)

    def test_a_blank_conviction_is_blank_not_zero(self):
        rows = C.rows_for_day(state([(event(), "sent")]))
        self.assertEqual(rows[0]["conv"], "")

    def test_conviction_score_is_reported_when_present(self):
        rows = C.rows_for_day(state([(event(conviction_score=0.432,
                                              best_combo_score=0.256), "sent")]))
        self.assertEqual((rows[0]["conv"], rows[0]["combo"]), ("0.432", "0.256"))

    def test_unmeasured_persistence_is_blank_not_zero(self):
        # No previous close must never render as "0 of 75": that reads as
        # "never on the list", when the truth is "not measured".
        rows = C.rows_for_day(state([(event(), "sent")],
                                    audit_bars={"ACME": bars(count=3)}))
        self.assertEqual(rows[0]["mv_snap_all"], "")
        self.assertEqual(rows[0]["mv_chg"], "")

    def test_sRank_comes_from_the_recorded_gate(self):
        rows = C.rows_for_day(state([(event(), "sent")]))
        self.assertEqual(rows[0]["srank"], "2")
        self.assertEqual(rows[0]["sector"], "AUTO")


class OutputTests(unittest.TestCase):
    def test_write_produces_a_csv_and_a_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows, csv_path, md_path = C.write(state([(event(), "sent")]), tmp)
            self.assertEqual(len(rows), 1)
            self.assertTrue(csv_path.exists() and md_path.exists())
            self.assertEqual(csv_path.name, "eod_compare_M16_2026-12-11.csv")
            header = csv_path.read_text().splitlines()[0]
            for _key, label in C.COLUMNS:
                self.assertIn(label, header)

    def test_header_states_the_tape_and_volume_caveats(self):
        with tempfile.TemporaryDirectory() as tmp:
            _rows, _csv_path, md_path = C.write(state([(event(), "sent")]), tmp)
            text = md_path.read_text()
            self.assertIn("MvSnapAll", text)
            self.assertIn("50%", text)
            self.assertIn("2026-12-12", text)

    def test_sheet_header_reports_the_delivery_count(self):
        st = state([(event(symbol="A"), "sent"), (event(symbol="B"), "sent")])
        with tempfile.TemporaryDirectory() as tmp:
            _rows, _csv_path, md_path = C.write(st, tmp)
            self.assertIn("2 alerts delivered", md_path.read_text())

    def test_empty_day_writes_a_header_only_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows, csv_path, md_path = C.write(state([]), tmp)
            self.assertEqual(rows, [])
            self.assertTrue(csv_path.exists())
            self.assertIn("0 alerts delivered", md_path.read_text())


class IsolationTests(unittest.TestCase):
    def test_the_signal_path_never_imports_this_module(self):
        # The gate, the emit, the sector board, the movers verdict and the
        # edge/conviction scoring are the alert path. None of them may depend
        # on a report module: a report bug must not be able to suppress an alert.
        root = Path(__file__).resolve().parent
        for name in ("m16_model.py", "m16_sector.py", "m16_movers.py",
                     "m16_edge.py", "m16_conviction.py"):
            path = root / name
            if not path.exists():
                continue
            self.assertNotIn("m16_eod_compare", path.read_text(),
                             f"{name} must not import the report module")

    def test_the_runner_imports_it_only_inside_the_delivery_hook(self):
        # m16_runner owns finish(), which runs after every alert is sent. The
        # import has to sit inside deliver_eod_compare(), not at module level,
        # so importing the runner for a live session cannot pull the report in.
        source = (Path(__file__).resolve().parent / "m16_runner.py").read_text()
        self.assertNotIn("\nimport m16_eod_compare", source)
        lines = source.splitlines()
        inside = False
        for line in lines:
            if line.startswith("def deliver_eod_compare("):
                inside = True
            elif inside and line.startswith("def "):
                inside = False
            if "m16_eod_compare" in line:
                self.assertTrue(inside, f"reference outside the hook: {line.strip()}")

    def test_the_hook_runs_after_the_alerts_are_sent(self):
        # finish() is the only caller, and eod_done is gated on it, so the
        # comparison can never run before delivery or run twice in a day.
        source = (Path(__file__).resolve().parent / "m16_runner.py").read_text()
        finish = source[source.index("def finish(st, dry_run=False):"):]
        finish = finish[:finish.index("def cycle(")]
        self.assertIn("deliver_eod_compare(st)", finish)
        self.assertIn("compare_ok", finish[finish.index('eod_done"] ='):])

    def test_rows_for_day_does_not_mutate_the_state(self):
        st = state([(event(), "sent")])
        before = json.dumps(st, sort_keys=True, default=str)
        C.rows_for_day(st)
        self.assertEqual(before, json.dumps(st, sort_keys=True, default=str))

    def test_the_cli_reads_the_candle_trail(self):
        # The standalone sheet must rebuild from the JSONL trail (or its
        # committed gzip twin). It asked `existing_path` for suffix "stocks" —
        # `telemetry_M16_<day>stocks`, a file nothing writes — so the rebuild
        # was dead code and the CLI always ran without telemetry context.
        import inspect
        source = inspect.getsource(C.main)
        self.assertIn('existing_path(args.day, ".jsonl"', source)
        self.assertNotIn('existing_path(args.day, "stocks"', source)


if __name__ == "__main__":
    unittest.main()
