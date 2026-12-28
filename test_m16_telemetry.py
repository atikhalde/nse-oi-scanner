"""Telemetry: every stock and every sector, every 5 minutes, and its EOD JSON."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import m16_runner as R
import m16_telemetry as T

DAY = "2026-12-01"

_MOVERS_TMP = None
_MOVERS_ROOTS = {}


def setUpModule():
    """The EOD tests here call `R.finish()`, which now also builds the movers tape
    PDF and repacks its gzip twin. Point both at a temp dir: a test must never
    rewrite the committed `movers_report_2026-12-01.pdf`."""
    global _MOVERS_TMP
    import movers_report
    import movers_tape
    _MOVERS_TMP = Path(tempfile.mkdtemp())
    for module in (movers_tape, movers_report):
        _MOVERS_ROOTS[module.__name__] = module.ROOT
        module.ROOT = _MOVERS_TMP


def tearDownModule():
    import shutil
    import movers_report
    import movers_tape
    for module in (movers_tape, movers_report):
        module.ROOT = _MOVERS_ROOTS.get(module.__name__, module.ROOT)
    if _MOVERS_TMP:
        shutil.rmtree(_MOVERS_TMP, ignore_errors=True)


def frame(bars, tz="Asia/Kolkata"):
    rows = [dict(dt=pd.Timestamp(f"{DAY} {t}").tz_localize(tz), open=o, high=h, low=l,
                 close=c, volume=v) for t, o, h, l, c, v in bars]
    return pd.DataFrame(rows)


def snapshot(bucket="2026-12-01T09:25:00+05:30", stocks=None, sectors=None):
    return dict(close=bucket, observed="2026-12-01T09:25:20+05:30", complete=True,
                missing_sectors=[], meta="official 17/17 · synth 13/13",
                sectors=sectors or {"AUTO": {"persist_bull": 71.5, "persist_bear": 22.0, "day_ret": 0.4},
                                    "DEF": {"persist_bull": 40.0, "persist_bear": 61.2, "day_ret": -0.2},
                                    "IT": {"persist_bull": 82.0, "persist_bear": 12.5, "day_ret": 0.9}},
                stocks=stocks or {"MOTHERSON": dict(sector="AUTO", score_buy=71.2, rank_buy=2, of_buy=22,
                                                    close=164.1, chg_pct=0.5),
                                  "BDL": dict(sector="DEF", score_buy=88.0, rank_buy=1, of_buy=16,
                                              close=1101.0, chg_pct=1.2)})


class CandleTests(unittest.TestCase):
    def test_every_five_minutes_from_0915_to_the_1515_close(self):
        labels = T.candles()
        self.assertEqual(len(labels), 72)
        self.assertEqual(labels[0], "09:15")
        self.assertEqual(labels[-1], "15:10")
        self.assertEqual(labels[1:4], ["09:20", "09:25", "09:30"])

    def test_board_bucket_maps_to_the_bar_that_closed(self):
        self.assertEqual(T.bar_label("2026-12-01T09:25:00+05:30"), "09:20")
        self.assertEqual(T.bar_label("2026-12-01T09:20:00+05:30"), "09:15")


class RecordTests(unittest.TestCase):
    def test_record_keeps_numbers_and_labels_the_candle(self):
        record = T.record(snapshot())
        self.assertEqual(record["t"], "09:20")
        self.assertEqual(record["sectors"]["AUTO"]["persist_bull"], 71.5)
        self.assertEqual(record["stocks"]["BDL"]["score_buy"], 88.0)
        self.assertTrue(record["complete"])

    def test_non_numeric_and_non_finite_sector_values_are_dropped(self):
        snap = snapshot(sectors={"AUTO": {"persist_bull": 71.5, "note": "x",
                                          "persist_bear": float("nan")}})
        record = T.record(snap)
        self.assertEqual(record["sectors"]["AUTO"], {"persist_bull": 71.5, "persist_bear": None})

    def test_state_snapshot_drops_the_stock_and_movers_blocks(self):
        stripped = T.strip(snapshot())
        self.assertNotIn("stocks", stripped)
        self.assertNotIn("movers", stripped)
        self.assertIn("sectors", stripped)

    def test_record_keeps_the_movers_lists_of_that_candle(self):
        movers = dict(status="OK", as_of="2026-12-01T09:25:00+05:30",
                      **{"F&O": {"gainers": [{"symbol": "BDL", "rank": 1, "per_change": 5.2}],
                                 "losers": []},
                         "ALL": {"gainers": [], "losers": [{"symbol": "KARURVYSYA", "rank": 2,
                                                            "per_change": -3.1}]}})
        record = T.record(snapshot(), movers=movers)
        self.assertEqual(record["movers"]["F&O"]["gainers"][0]["symbol"], "BDL")
        self.assertEqual(T.record(snapshot())["movers"], None)


class TrailTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "telemetry.jsonl"

    def test_append_and_load_sorted_with_last_line_winning(self):
        T.append(self.path, T.record(snapshot("2026-12-01T09:25:00+05:30")))
        T.append(self.path, T.record(snapshot("2026-12-01T09:20:00+05:30")))
        later = snapshot("2026-12-01T09:25:00+05:30",
                         sectors={"AUTO": {"persist_bull": 75.0, "persist_bear": 20.0}})
        T.append(self.path, T.record(later))
        records = T.load(self.path)
        self.assertEqual([r["t"] for r in records], ["09:15", "09:20"])
        self.assertEqual(records[-1]["sectors"]["AUTO"]["persist_bull"], 75.0)

    def test_missing_trail_is_empty_and_bad_lines_are_skipped(self):
        self.assertEqual(T.load(self.path), [])
        self.path.write_text('{"t": "09:15", "sectors": {}}\nnot json\n', encoding="utf-8")
        self.assertEqual(len(T.load(self.path)), 1)


class BuildTests(unittest.TestCase):
    def records(self):
        out = []
        for bucket, auto in (("09:25", 60.), ("09:30", 62.), ("09:35", 63.), ("09:40", 65.)):
            snap = snapshot(f"2026-12-01T{bucket}:00+05:30",
                            sectors={"AUTO": {"persist_bull": auto, "persist_bear": 20.0, "day_ret": 0.5},
                                     "DEF": {"persist_bull": 40.0, "persist_bear": 55.0, "day_ret": -0.3},
                                     "IT": {"persist_bull": 82.0, "persist_bear": 12.0, "day_ret": 1.1}})
            out.append(T.record(snap))
        return out

    def test_ranks_slopes_breadth_and_coverage(self):
        stocks, sectors = T.build(DAY, self.records(), {"BDL": "F&O", "MOTHERSON": "F&O"})
        auto = sectors["series"]["AUTO"]
        # IT 82.0 > AUTO 60-65 > DEF 40 on the bull side; reverse on the bear side.
        self.assertEqual(auto["09:20"]["rank_bull"], 2)
        self.assertEqual(auto["09:20"]["rank_bear"], 2)
        self.assertEqual(sectors["series"]["IT"]["09:20"]["rank_bull"], 1)
        self.assertEqual(sectors["series"]["IT"]["09:20"]["rank_bear"], 3)
        # 15-minute slope: 09:35 minus 09:20, three boards back.
        self.assertEqual(auto["09:35"]["slope_bull_15"], 5.0)
        self.assertNotIn("slope_bull_15", auto["09:20"])
        self.assertEqual(auto["09:20"]["breadth_bull"], 1)
        self.assertEqual(sectors["coverage"]["candles_expected"], 3 * 4)
        self.assertEqual(sectors["coverage"]["cells_recorded"], 12)
        self.assertEqual(stocks["series"]["BDL"]["sector"], "DEF")
        self.assertEqual(stocks["series"]["BDL"]["group"], "F&O")
        self.assertEqual(stocks["series"]["BDL"]["cells"]["09:20"]["sector_rank_bull"], 3)
        self.assertEqual(stocks["series"]["MOTHERSON"]["cells"]["09:20"]["persist_bull"], 60.0)

    def test_a_session_that_ended_early_says_so_in_the_file(self):
        """2026-12-28: the shift stopped at 14:27 and the JSON read as complete.

        `session.last_bar` is the scheme's closing bar and `coverage.pct` counts
        the cells that survived against the candles that were recorded, so four
        of a full day's seventy-two buckets came out as "100%". The file now
        carries the denominator that makes the gap visible.
        """
        stocks, sectors = T.build(DAY, self.records(), {"BDL": "F&O"})
        session = stocks["session"]
        full = len(T.session_labels())
        self.assertGreaterEqual(full, 70)                      # 09:15 -> 15:10
        self.assertEqual(session["buckets_expected"], full)
        self.assertEqual(session["buckets_recorded"], 4)
        self.assertEqual(session["buckets_missing"], full - 4)
        self.assertFalse(session["complete"])
        # `record()` labels a bucket by the bar that closed it, five minutes
        # before the snapshot: 09:25/09:30/09:35/09:40 -> 09:20 … 09:35.
        self.assertEqual(session["recorded_first_bar"], "09:20")
        self.assertEqual(session["recorded_last_bar"], "09:35")
        self.assertIn("09:15", session["missing_labels"])
        self.assertNotIn("09:20", session["missing_labels"])
        # The old percentage stays (it is the recorded-span figure) and the new
        # one is against the real session.
        self.assertEqual(stocks["coverage"]["pct"], 100.0)
        self.assertLess(stocks["coverage"]["pct_of_session"], 10.0)
        self.assertEqual(sectors["session"]["buckets_missing"], full - 4)

    def test_a_full_session_is_marked_complete(self):
        def later(label):
            hh, mm = (int(x) for x in label.split(":"))
            return f"{(hh * 60 + mm + 5) // 60:02d}:{(hh * 60 + mm + 5) % 60:02d}"
        # Snapshot one bucket after each label so the recorded labels are exactly
        # the session's own (see the shift note in the test above).
        records = [T.record(snapshot(f"2026-12-01T{later(b)}:00+05:30",
                                     sectors={"AUTO": {"persist_bull": 60.0, "persist_bear": 20.0}}))
                   for b in T.session_labels()]
        stocks, _ = T.build(DAY, records, {"BDL": "F&O"})
        self.assertTrue(stocks["session"]["complete"])
        self.assertEqual(stocks["session"]["buckets_missing"], 0)
        self.assertEqual(stocks["session"]["missing_labels"], [])
        self.assertEqual(stocks["coverage"]["pct_of_session"], 100.0)

    def test_replay_without_persistence_does_not_invent_ranks(self):
        records = [T.record(snapshot(f"2026-12-01T{b}:00+05:30",
                                     sectors={"AUTO": {"day_ret": 0.4}, "DEF": {"day_ret": -0.1}}))
                   for b in ("09:25", "09:30")]
        _, sectors = T.build(DAY, records, {})
        self.assertNotIn("rank_bull", sectors["series"]["AUTO"]["09:20"])
        self.assertIsNone(sectors["series"]["AUTO"]["09:20"]["breadth_bull"])

    def test_written_file_is_plain_json(self):
        stocks, sectors = T.build(DAY, self.records(), {"BDL": "F&O"})
        with tempfile.TemporaryDirectory() as root:
            path = T.write(stocks, Path(root) / "stocks.json")
            raw = path.read_text()
            payload = json.loads(raw)
        self.assertEqual(payload["schema"], T.SCHEMA)
        self.assertEqual(payload["kind"], "stocks")
        self.assertIn("BDL", payload["series"])
        self.assertNotIn("NaN", raw)


class MoversBuildTests(unittest.TestCase):
    def record_for(self, bucket, fno_gainers=(), fno_losers=(), all_gainers=(), all_losers=(),
                   status="OK", source="NSE"):
        if status != "OK":
            return dict(schema=T.SCHEMA, t=bucket, sectors={}, stocks={},
                        movers=dict(status=status))
        rows = lambda items: [dict(symbol=s, rank=i, per_change=c, ltp=100.0)
                              for i, (s, c) in enumerate(items, 1)]
        return dict(schema=T.SCHEMA, t=bucket, sectors={}, stocks={},
                    movers=dict(status="OK", source=source, nse_ts="30-Nov-2026 10:40:00",
                                **{"F&O": {"gainers": rows(fno_gainers), "losers": rows(fno_losers)},
                                   "ALL": {"gainers": rows(all_gainers), "losers": rows(all_losers)}}))

    def test_lists_are_kept_per_candle_and_side(self):
        records = [self.record_for("09:20", [("BOSCHLTD", 7.99), ("MOTHERSON", 7.08)]),
                   self.record_for("09:25", [("MOTHERSON", 7.4)])]
        payload = T.build_movers(DAY, records)
        self.assertEqual(payload["kind"], "movers")
        self.assertEqual([r["symbol"] for r in payload["lists"]["F&O"]["gainers"]["09:20"]],
                         ["BOSCHLTD", "MOTHERSON"])
        self.assertEqual(payload["lists"]["F&O"]["gainers"]["09:25"][0]["symbol"], "MOTHERSON")
        self.assertEqual(payload["coverage"]["candles_with_list"], 2)
        self.assertEqual(payload["coverage"]["cells"], 3)

    def test_a_symbol_carries_the_movement_of_its_stay(self):
        records = [self.record_for("09:20", [("BOSCHLTD", 7.99), ("MOTHERSON", 7.08)]),
                   self.record_for("09:25", [("MOTHERSON", 7.4), ("BOSCHLTD", 8.10)]),
                   self.record_for("09:30", [("MOTHERSON", 7.55)])]
        payload = T.build_movers(DAY, records)
        motor = payload["series"]["MOTHERSON"]["lists"]["F&O.gainers"]
        self.assertEqual((motor["candles"], motor["spells"]), (3, 1))
        self.assertEqual((motor["rank_first"], motor["rank_last"], motor["rank_best"]), (2, 1, 1))
        self.assertEqual((motor["per_change_first"], motor["per_change_last"]), (7.08, 7.55))
        bosch = payload["series"]["BOSCHLTD"]["lists"]["F&O.gainers"]
        self.assertEqual((bosch["candles"], bosch["rank_first"], bosch["rank_last"]), (2, 1, 2))
        self.assertEqual(payload["series"]["MOTHERSON"]["lists"]["F&O.gainers"]["last"], "09:30")

    def test_a_gap_in_the_list_starts_a_new_spell(self):
        records = [self.record_for("09:20", [("BDL", 3.0)]),
                   self.record_for("09:25", [("OIL", 2.5)]),
                   self.record_for("09:30", [("BDL", 3.2)])]
        payload = T.build_movers(DAY, records)
        self.assertEqual(payload["series"]["BDL"]["lists"]["F&O.gainers"]["spells"], 2)

    def test_candles_without_a_list_are_counted_not_invented(self):
        records = [self.record_for("09:20", [("BDL", 3.0)]),
                   self.record_for("09:25", status="stale"),
                   self.record_for("09:30", status="unavailable")]
        payload = T.build_movers(DAY, records)
        self.assertEqual(payload["coverage"]["candles_with_list"], 1)
        self.assertEqual(payload["coverage"]["list_status"], {"OK": 1, "stale": 1, "unavailable": 1})
        self.assertNotIn("09:25", payload["lists"]["F&O"]["gainers"])
        self.assertEqual(payload["coverage"]["pct"], 33.3)

    def test_own_bars_candles_are_counted_apart_from_the_exchange(self):
        records = [self.record_for("09:20", [("BDL", 3.0)]),
                   self.record_for("09:25", [("BDL", 3.4)], source="own-bars"),
                   self.record_for("09:30", status="stale")]
        payload = T.build_movers(DAY, records)
        cov = payload["coverage"]
        self.assertEqual((cov["candles_with_list"], cov["candles_derived"]), (1, 1))
        self.assertEqual(cov["sources"], {"NSE": 1, "own-bars": 1})
        self.assertEqual(cov["pct"], 33.3)          # exchange only
        self.assertEqual(cov["pct_any"], 66.7)      # exchange or own bars
        self.assertEqual(payload["lists"]["F&O"]["gainers"]["09:25"][0]["symbol"], "BDL")

    def test_the_non_fno_reference_is_a_third_board(self):
        # m16_movers now stamps F&O, ALL (exchange context) and NON-F&O (the
        # own-bars reference the non-F&O gate uses). Telemetry must carry all
        # three without merging the reference into the all-securities board.
        record = self.record_for("09:20", all_gainers=[("URBANCO", 9.1)])
        record["movers"]["NON-F&O"] = {"gainers": [dict(symbol="URBANCO", rank=1,
                                                        per_change=9.1, ltp=109.1)],
                                       "losers": []}
        record["movers"]["non_fno_source"] = "own-bars"
        payload = T.build_movers(DAY, [record])
        self.assertEqual(set(payload["lists"]), {"F&O", "ALL", "NON-F&O"})
        self.assertEqual(set(payload["series"]["URBANCO"]["lists"]),
                         {"ALL.gainers", "NON-F&O.gainers"})
        self.assertTrue(json.dumps(payload))       # stays JSON-safe

    def test_both_categories_and_sides_are_separate(self):
        records = [self.record_for("09:20", fno_losers=[("COFORGE", -4.75)],
                                   all_losers=[("KARURVYSYA", -3.1)])]
        payload = T.build_movers(DAY, records)
        self.assertEqual(set(payload["series"]["COFORGE"]["lists"]), {"F&O.losers"})
        self.assertEqual(set(payload["series"]["KARURVYSYA"]["lists"]), {"ALL.losers"})

    def test_written_movers_report_is_plain_json(self):
        payload = T.build_movers(DAY, [self.record_for("09:20", [("BDL", 3.0)])])
        with tempfile.TemporaryDirectory() as root:
            path = T.write(payload, Path(root) / "movers.json")
            raw = path.read_text()
        self.assertEqual(json.loads(raw)["kind"], "movers")
        self.assertNotIn("NaN", raw)


class StockMetricTests(unittest.TestCase):
    def bars(self):
        return frame([("09:15", 100, 101, 99.5, 100.5, 1000),
                      ("09:20", 100.5, 102, 100.4, 101.5, 2000),
                      ("09:25", 101.5, 103, 101.2, 102.8, 4000),
                      ("09:30", 102.8, 104, 102.5, 103.5, 5000)])

    def test_movement_fields(self):
        out = T.stock_metrics(self.bars(), 100.0, f"{DAY} 09:26")
        self.assertEqual(out["bars"], 2)          # 09:15 and 09:20 have closed by 09:26
        self.assertEqual(out["close"], 101.5)
        self.assertAlmostEqual(out["chg_pct"], 1.5, places=3)

    def test_never_reads_a_bar_before_it_closes(self):
        early = T.stock_metrics(self.bars(), 100.0, f"{DAY} 09:33")
        self.assertEqual(early["close"], 102.8)
        full = T.stock_metrics(self.bars(), 100.0, f"{DAY} 09:36")
        self.assertEqual(full["close"], 103.5)
        self.assertGreater(full["bars"], early["bars"])

    def test_missing_previous_close_fails_closed(self):
        self.assertIsNone(T.stock_metrics(self.bars(), None, f"{DAY} 09:36"))
        self.assertIsNone(T.stock_metrics(self.bars(), 0, f"{DAY} 09:36"))


class RunnerTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.state = Path(self.dir.name) / "state16.json"
        env = patch.dict(os.environ, {"M16_TELEMETRY": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.state_patch = patch.object(R, "STATE", self.state)
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)

    def test_record_telemetry_appends_and_keeps_state_small(self):
        state = dict(date=DAY)
        stripped = R.record_telemetry(state, snapshot())
        self.assertNotIn("stocks", stripped)
        self.assertEqual(state["telemetry_candles"], ["09:20"])
        self.assertEqual(state["telemetry_health"]["candles"], 1)
        trail = T.load(R.telemetry_path(DAY))
        self.assertEqual(len(trail), 1)
        # The same candle again replaces its line instead of duplicating it.
        R.record_telemetry(state, snapshot(stocks={"BDL": dict(sector="DEF", score_buy=1.0)}))
        self.assertEqual(len(T.load(R.telemetry_path(DAY))), 1)

    def test_a_candle_is_written_once_and_never_downgraded(self):
        state = dict(date=DAY)
        full = snapshot()
        full["sectors"] = {f"S{i}": {"persist_bull": 50.0, "persist_bear": 50.0} for i in range(30)}
        R.record_telemetry(state, full)
        self.assertEqual(len(T.load(R.telemetry_path(DAY))), 1)
        R.record_telemetry(state, full)                       # same board again: no new line
        self.assertEqual(len(T.load(R.telemetry_path(DAY))), 1)
        partial = snapshot()                                   # a retry that lost sectors
        partial["sectors"] = {"AUTO": {"persist_bull": 50.0, "persist_bear": 50.0}}
        R.record_telemetry(state, partial)
        self.assertEqual(len(T.load(R.telemetry_path(DAY))), 1)
        self.assertEqual(len(T.load(R.telemetry_path(DAY))[0]["sectors"]), 30)
        richer = snapshot()
        richer["sectors"] = {f"S{i}": {"persist_bull": 50.0, "persist_bear": 50.0} for i in range(33)}
        R.record_telemetry(state, richer)                      # more sectors: replace
        self.assertEqual(len(T.load(R.telemetry_path(DAY))[0]["sectors"]), 33)

    def test_a_failed_append_still_strips_the_state(self):
        state = dict(date=DAY)
        with patch.object(T, "append", side_effect=OSError("disk full")):
            stripped = R.record_telemetry(state, snapshot())
        self.assertNotIn("stocks", stripped)
        self.assertNotIn("movers", stripped)
        self.assertIn("disk full", state["telemetry_health"]["reason"])

    def test_window_extends_only_while_recording(self):
        # 15:20 leaves room for the 15:10 bar, which closes at the bell.
        self.assertEqual(R.telemetry_window_close(), "15:20:00")
        with patch.dict(os.environ, {"M16_TELEMETRY": "0"}):
            self.assertEqual(R.telemetry_window_close(), "12:35:00")

    def test_finish_sends_both_json_files_with_independent_ledgers(self):
        state = dict(date=DAY, events=[], setups={}, sector_snapshots=[], diagnostics=[],
                     sector_health={}, telemetry_candles=[])
        R.record_telemetry(state, snapshot())
        sent = []
        with patch.object(R, "deliver_targets",
                          side_effect=lambda st, ledger, sender, can_send=lambda: True, retry_pause=0: (
                              sent.append(sender("t", "c")) or True)), \
             patch.object(R.tg, "send_document_to", return_value=True) as document:
            ok = R.deliver_telemetry(state)
            files = [Path(call.args[2]).name for call in document.call_args_list]
        self.assertTrue(ok)
        self.assertEqual(sorted(files), [f"telemetry_M16_{DAY}_movers.json",
                                         f"telemetry_M16_{DAY}_sectors.json",
                                         f"telemetry_M16_{DAY}_stocks.json"])
        reports = self.state.parent / "reports" / "M16"
        self.assertTrue(all((reports / name).exists() for name in files))
        self.assertTrue((reports / f"telemetry_M16_{DAY}_movers.json.gz").exists())
        payload = json.loads((reports / f"telemetry_M16_{DAY}_stocks.json").read_text())
        self.assertEqual(payload["audit"]["date"], DAY)
        self.assertIn("eod_telemetry_stocks_deliveries", state)

    def test_a_telemetry_bug_never_takes_the_eod_review_down(self):
        state = dict(date=DAY, events=[], setups={}, diagnostics=[],
                     eod_deliveries={}, eod_pdf_deliveries={})
        with patch.object(R, "telegram_targets", return_value=[("token", "chat")]), \
             patch.object(R.tg, "send_document_to", return_value=True), \
             patch.object(R.tg, "send_message_to") as msg, \
             patch.object(R, "deliver_telemetry", side_effect=RuntimeError("boom")):
            R.finish(state)
        self.assertFalse(state["eod_done"])
        self.assertIn("telemetry delivery failed", state["diagnostics"][-1]["reason"])
        self.assertFalse(state["telemetry_health"]["ok"])
        # The day is open and the healthy destination was told about it.
        self.assertEqual(msg.call_count, 1)
        self.assertIn("M16 EOD delivery incomplete", msg.call_args.args[2])
        self.assertEqual(state["eod_failure_notice"], DAY)

    def test_no_trail_does_not_block_the_eod_review(self):
        state = dict(date=DAY, events=[], setups={}, diagnostics=[])
        self.assertTrue(R.deliver_telemetry(state))
        self.assertFalse(state["telemetry_health"]["ok"])


class VolumeSubScoreTests(unittest.TestCase):
    """Every alert showed `Vol 0` until 2026-12-12.

    The old scale was `(rvol - 1) / 1.5 * 100` clamped at 0, so any bar at or
    below the session's average volume scored exactly 0. Over the 2026-12-11
    tape (1226 symbol-candles, median rvol 0.87) that was 59.6% of every alert,
    while flow/structure/OI had a 0.0% exact-zero rate — so the zero read as a
    broken field rather than as a quiet bar.
    """

    @staticmethod
    def _frame(rvol, up=True):
        # n = min(3, len-1) = 3, so base is the single first bar.
        return pd.DataFrame(dict(
            open=[10.0] * 4, high=[12.0] * 4, low=[9.0] * 4,
            close=[11.0, 11.0, 11.0, 11.0 if up else 9.0],
            volume=[100.0, 100.0 * rvol, 100.0 * rvol, 100.0 * rvol]))

    def test_average_volume_is_the_midpoint_not_zero(self):
        import m16_edge as E
        score, rvol = E.volume_component(self._frame(1.0), "BUY")
        self.assertAlmostEqual(rvol, 1.0, places=2)
        self.assertAlmostEqual(score, 50.0, places=1)

    def test_quiet_bars_still_score(self):
        """rvol 0.87 was the median 2026-12-11 bar and used to score 0."""
        import m16_edge as E
        score, _ = E.volume_component(self._frame(0.87), "BUY")
        self.assertGreater(score, 35.0)
        self.assertLess(score, 50.0)

    def test_zero_is_reserved_for_a_dead_tape(self):
        import m16_edge as E
        score, rvol = E.volume_component(self._frame(0.0), "BUY")
        self.assertEqual(score, 0.0)
        self.assertEqual(rvol, 0.0)
        # Several tinier-than-dead scales must stay 0, not go negative.
        for r in (0.02, 0.05, 0.10):
            self.assertEqual(E.volume_component(self._frame(r), "BUY")[0], 0.0)

    def test_scale_is_monotonic_and_bounded(self):
        import m16_edge as E
        scores = [E.volume_component(self._frame(r), "BUY")[0]
                  for r in (0.25, 0.5, 0.87, 1.0, 1.5, 2.5, 4.5, 9.0)]
        self.assertEqual(scores, sorted(scores))
        self.assertTrue(all(0.0 <= s <= 100.0 for s in scores))
        self.assertGreaterEqual(scores[-1], 99.0)

    def test_opposed_candle_keeps_the_directional_penalty(self):
        """The rescale must not change the 30% penalty for a wrong-way bar."""
        import m16_edge as E
        aligned, _ = E.volume_component(self._frame(1.5, up=True), "BUY")
        opposed, _ = E.volume_component(self._frame(1.5, up=False), "BUY")
        self.assertAlmostEqual(opposed, aligned * 0.3, places=1)

    def test_alert_line_shows_rvol_and_stale_provenance(self):
        import m16_edge as E
        ev = dict(edge_signals=dict(oi=100.0, volume=48.55, flow=74.62, structure=55.48),
                  edge_detail=dict(oi_direction="rise", rvol=0.87))
        line = E.alert_edge_line(ev)[0]
        self.assertIn("rvol 0.87x", line)
        self.assertNotIn("reading from the", line)
        stale = dict(ev, edge_stale_minutes=10.0,
                     edge_bar="2026-12-11T09:35:00+05:30")
        self.assertIn("09:35 candle", E.alert_edge_line(stale)[0])
        self.assertIn("10 min before", E.alert_edge_line(stale)[0])


if __name__ == "__main__":
    unittest.main()


class HandoffTests(unittest.TestCase):
    """The plain trail is git-ignored; the committed gzip twin is the handoff.

    2026-12-15: no twin existed at all, so every fresh checkout (a shift spans
    several workflow runs) started from zero and the EOD stock/sector/movers
    and edge reports covered only the last segment's 10 of 72 candles — the
    same tail loss the movers tape had before its pack/restore pair.
    """

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)

    def trail(self):
        return T.path_for(DAY, ".jsonl", root=self.root)

    def append(self, label):
        """Append the candle whose bar starts at `label` (09:15 -> close 09:20)."""
        hour, minute = map(int, label.split(":"))
        minute += 5
        T.append(self.trail(), T.record(snapshot(f"{DAY}T{hour:02d}:{minute:02d}:00+05:30")))

    def test_the_gzip_twin_round_trips_a_handoff(self):
        self.append("09:15")
        self.append("15:10")
        target = T.pack(DAY, root=self.root)
        self.assertTrue(target.exists())
        self.trail().unlink()                     # a fresh checkout
        self.assertEqual(T.restore(DAY, root=self.root), 2)
        self.assertEqual([r["t"] for r in T.load(self.trail())], ["09:15", "15:10"])

    def test_packing_never_drops_the_committed_segments(self):
        """The 2026-12-15 regression: pack must merge, not overwrite."""
        self.append("09:15")
        self.append("09:20")
        T.pack(DAY, root=self.root)
        self.trail().unlink()                     # fresh checkout, next segment
        self.append("09:25")                      # this segment's only candle
        T.pack(DAY, root=self.root)
        self.assertEqual([r["t"] for r in T.load(self.trail())],
                         ["09:15", "09:20", "09:25"])

    def test_load_sees_the_whole_day_from_the_twin_alone(self):
        self.append("09:15")
        self.append("09:20")
        T.pack(DAY, root=self.root)
        self.trail().unlink()                     # EOD runs before any append
        self.assertEqual([r["t"] for r in T.load(self.trail())], ["09:15", "09:20"])

    def test_the_running_segment_wins_over_the_twin(self):
        self.append("09:15")
        T.pack(DAY, root=self.root)
        later = snapshot(f"{DAY}T09:20:00+05:30",
                         sectors={"AUTO": {"persist_bull": 88.0, "persist_bear": 10.0}})
        T.append(self.trail(), T.record(later))    # re-recorded in this segment
        rows = T.load(self.trail())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sectors"]["AUTO"]["persist_bull"], 88.0)

    def test_the_twin_is_byte_stable(self):
        """Committed every segment: an unchanged trail must not churn the repo."""
        self.append("09:15")
        first = T.pack(DAY, root=self.root).read_bytes()
        second = T.pack(DAY, root=self.root).read_bytes()
        self.assertEqual(first, second)

    def test_a_missing_trail_and_twin_pack_to_nothing(self):
        self.assertIsNone(T.pack(DAY, root=self.root))
        self.assertEqual(T.restore(DAY, root=self.root), 0)


class HandoffWiringTests(unittest.TestCase):
    """The workflow, the readiness check and the session start must all know
    about the third tape — the movers tape's wiring is the pattern."""

    workflow_text = (Path(__file__).resolve().parent /
                     ".github" / "workflows" / "16_live_m16.yml").read_text(encoding="utf-8")

    def test_the_workflow_packs_and_commits_the_trail_twin(self):
        self.assertIn("m16_telemetry.py --pack", self.workflow_text)
        self.assertIn("reports/M16/telemetry_M16_*.jsonl.gz", self.workflow_text)

    def test_the_readiness_check_watches_the_trail_handoff(self):
        import inspect
        source = inspect.getsource(R.readiness_check)
        self.assertIn("m16_telemetry.py --pack", source)
        self.assertIn("reports/M16/telemetry_M16_*.jsonl.gz", source)

    def test_the_session_restores_the_trail_before_appending(self):
        import inspect
        source = inspect.getsource(R.main)
        self.assertIn("m16_telemetry.restore", source)
