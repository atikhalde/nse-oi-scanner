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

    def test_state_snapshot_drops_the_stock_block(self):
        stripped = T.strip(snapshot())
        self.assertNotIn("stocks", stripped)
        self.assertIn("sectors", stripped)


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
                          side_effect=lambda st, ledger, sender, can_send=lambda: True: (
                              sent.append(sender("t", "c")) or True)), \
             patch.object(R.tg, "send_document_to", return_value=True) as document:
            ok = R.deliver_telemetry(state)
            files = [Path(call.args[2]).name for call in document.call_args_list]
        self.assertTrue(ok)
        self.assertEqual(sorted(files), [f"telemetry_M16_{DAY}_sectors.json",
                                         f"telemetry_M16_{DAY}_stocks.json"])
        self.assertTrue(all((self.state.parent / name).exists() for name in files))
        payload = json.loads((self.state.parent / f"telemetry_M16_{DAY}_stocks.json").read_text())
        self.assertEqual(payload["audit"]["date"], DAY)
        self.assertIn("eod_telemetry_stocks_deliveries", state)

    def test_no_trail_does_not_block_the_eod_review(self):
        state = dict(date=DAY, events=[], setups={}, diagnostics=[])
        self.assertTrue(R.deliver_telemetry(state))
        self.assertFalse(state["telemetry_health"]["ok"])


if __name__ == "__main__":
    unittest.main()
