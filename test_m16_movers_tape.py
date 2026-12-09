"""The five-minute gainers/losers tape and its EOD PDF.

Everything here is offline: the exchange snapshot is injected with
`m16_movers.set_snapshot`, so no test touches NSE. The tape/report modules write
into a temporary ROOT - nothing is left in the checkout.
"""
import gzip
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import m16_movers
import movers_report
import movers_tape

IST = timezone(timedelta(hours=5, minutes=30))


def ist(day, hhmm, second=0):
    hour, minute = (int(x) for x in hhmm.split(":"))
    return datetime(*[int(part) for part in day.split("-")], hour, minute, second, tzinfo=IST)


def row(rank, symbol, change, ltp=100.0, prev=95.0):
    return dict(rank=rank, symbol=symbol, series="EQ", ltp=ltp, prev_close=prev,
                per_change=change, turnover=1.0, volume=1000)


def block(at="09:15:07", source="NSE", status="OK", nse_ts="01-Dec-2026 09:15:00"):
    """A four-list snapshot in the shape `m16_movers.block()` returns."""
    out = dict(status=status, at=at, source=source, nse_ts=nse_ts, age_seconds=2)
    if status == "OK":
        out["F&O"] = dict(gainers=[row(1, "POWERINDIA", 3.06), row(2, "SWIGGY", 2.4)],
                          losers=[row(1, "MCX", -3.13), row(2, "VMM", -2.85)])
        out["ALL"] = dict(gainers=[row(1, "MTARTECH", 20.0), row(2, "ENNATURE", 20.0),
                                   row(3, "HEGAM", 20.0)],
                          losers=[row(1, "SMLMAH-RE", -20.17), row(2, "SUVIDHAA", -18.6)])
    return out


class TapeTestCase(unittest.TestCase):
    day = "2026-12-02"

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        movers_tape._sampled.clear()
        # The tape and its report write into <root>/reports (see report.py), and
        # EOD delivery takes its directory from the runner's STATE file. Both are
        # redirected into the temp tree: a test must never leave a report in the
        # checkout (the tape tests used to rebuild a committed PDF).
        import m16_runner
        self.patches = [patch.object(movers_tape, "ROOT", self.root),
                        patch.object(movers_report, "ROOT", self.root),
                        patch.object(m16_runner, "STATE", self.root / "state16.json"),
                        patch.dict(os.environ, {"M16_MOVERS_TAPE": "1"})]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def sample(self, hhmm, **kwargs):
        return movers_tape.sample(self.day, ist(self.day, hhmm), block=kwargs.pop("block", block()),
                                  **kwargs)

    def tape(self):
        return movers_tape.load(self.day)


class WindowTests(unittest.TestCase):
    def test_every_bucket_from_0915_to_1515(self):
        labels = movers_tape.labels()
        self.assertEqual(len(labels), 73)
        self.assertEqual(labels[0], "09:15")
        self.assertEqual(labels[-1], "15:15")
        self.assertIn("12:00", labels)
        self.assertEqual(len(set(labels)), len(labels))

    def test_the_window_is_closed_outside_0915_1515(self):
        self.assertTrue(movers_tape.in_window("09:15"))
        self.assertTrue(movers_tape.in_window("15:15"))
        self.assertFalse(movers_tape.in_window("09:10"))
        self.assertFalse(movers_tape.in_window("15:20"))

    def test_bucket_floors_the_clock(self):
        day = "2026-12-02"
        self.assertEqual(movers_tape.bucket(ist(day, "09:17", 43)), "09:15")
        self.assertEqual(movers_tape.bucket(ist(day, "15:14")), "15:10")
        self.assertEqual(movers_tape.bucket(ist(day, "15:15")), "15:15")


class SamplingTests(TapeTestCase):
    def test_one_line_per_bucket_however_often_the_loop_calls(self):
        self.assertIsNotNone(self.sample("09:16"))
        for _ in range(5):
            self.assertIsNone(self.sample("09:17"))
        self.assertIsNone(self.sample("09:19"))
        self.assertIsNotNone(self.sample("09:21"))
        self.assertEqual([record["t"] for record in self.tape()], ["09:15", "09:20"])

    def test_nothing_is_written_outside_the_window(self):
        self.assertIsNone(self.sample("09:10"))
        self.assertIsNone(self.sample("15:20"))
        self.assertFalse(movers_tape.path(self.day).exists())

    def test_force_records_the_bucket_again(self):
        self.sample("09:16")
        self.assertIsNotNone(movers_tape.sample(self.day, ist(self.day, "09:16"), force=True,
                                               block=block(at="09:16:40")))
        self.assertEqual(len(movers_tape.path(self.day).read_text().splitlines()), 2)
        self.assertEqual(len(self.tape()), 1)          # last line wins on read-back

    def test_the_four_lists_are_stored(self):
        record = self.sample("09:16")
        self.assertEqual(record["status"], "OK")
        self.assertEqual(record["source"], "NSE")
        self.assertEqual(record["nse_ts"], "01-Dec-2026 09:15:00")
        self.assertEqual(record["F&O"]["gainers"][0]["symbol"], "POWERINDIA")
        self.assertEqual(record["ALL"]["losers"][0]["symbol"], "SMLMAH-RE")
        self.assertEqual(sorted(record), sorted(["t", "at", "status", "source", "nse_ts",
                                                 "age_seconds", "F&O", "ALL"]))

    def test_an_unavailable_list_is_recorded_rather_than_skipped(self):
        record = self.sample("09:16", block=dict(status="unavailable", at="09:16:07"))
        self.assertEqual(record["status"], "unavailable")
        self.assertNotIn("F&O", record)
        self.assertEqual(len(self.tape()), 1)          # the gap is visible in the file

    def test_the_own_bars_fallback_is_never_dressed_up_as_the_exchange(self):
        record = self.sample("09:16", block=block(source="own-bars", nse_ts=None))
        self.assertEqual(record["source"], "own-bars")
        self.assertNotIn("nse_ts", record)
        self.assertEqual(movers_tape.summary(self.day)["sources"], {"own-bars": 1})

    def test_the_tape_can_be_switched_off(self):
        with patch.dict(os.environ, {"M16_MOVERS_TAPE": "0"}):
            self.assertIsNone(self.sample("09:16"))
        self.assertFalse(movers_tape.path(self.day).exists())


class StorageTests(TapeTestCase):
    def test_pack_writes_the_committed_twin_and_restore_unpacks_it(self):
        self.sample("09:16")
        self.sample("09:21")
        packed = movers_tape.pack(self.day)
        self.assertEqual(packed, movers_tape.packed_path(self.day))
        self.assertTrue(packed.exists())
        self.assertEqual(len(json.loads(gzip.open(packed, "rt").readline())["F&O"]["gainers"]), 2)
        movers_tape.path(self.day).unlink()             # a new runner with a fresh checkout
        movers_tape._sampled.clear()
        self.assertEqual(movers_tape.restore(self.day), 2)
        self.assertEqual([r["t"] for r in self.tape()], ["09:15", "09:20"])

    def test_restore_is_a_no_op_when_the_plain_file_is_present(self):
        self.sample("09:16")
        movers_tape.pack(self.day)
        self.assertEqual(movers_tape.restore(self.day), 0)
        self.assertEqual(len(self.tape()), 1)

    def test_the_plain_file_wins_for_a_duplicate_bucket(self):
        self.sample("09:16")
        movers_tape.pack(self.day)
        later = dict(movers_tape.load(self.day)[0], status="stale")
        movers_tape.path(self.day).write_text(json.dumps(later) + "\n")
        self.assertEqual(movers_tape.load(self.day)[0]["status"], "stale")

    def test_a_truncated_line_does_not_kill_the_tape(self):
        self.sample("09:16")
        with movers_tape.path(self.day).open("a") as handle:
            handle.write('{"t": "09:20", "status": "OK"')     # killed mid-write
        self.assertEqual(len(self.tape()), 1)

    def test_import_from_the_saved_telemetry_report(self):
        payload = dict(schema="m16-telemetry-1", kind="movers", date="2026-12-01",
                       lists={"F&O": {"gainers": {"14:25": [row(1, "SWIGGY", 8.52)]},
                                      "losers": {"14:25": [row(1, "MCX", -3.13)]}},
                              "ALL": {"gainers": {"14:25": [row(1, "MTARTECH", 20.0)]},
                                      "losers": {"14:25": [row(1, "SMLMAH-RE", -20.17)]}}})
        # The telemetry EOD report it imports from is a reports/ document.
        (self.root / "reports" / "M16").mkdir(parents=True, exist_ok=True)
        (self.root / "reports" / "M16" / "telemetry_M16_2026-12-01_movers.json").write_text(json.dumps(payload))
        self.assertEqual(movers_tape.from_telemetry("2026-12-01"), 1)
        record = movers_tape.load("2026-12-01")[0]
        self.assertEqual(record["t"], "14:25")
        self.assertEqual(record["F&O"]["gainers"][0]["symbol"], "SWIGGY")
        self.assertEqual(record["origin"], "telemetry")


class SummaryTests(TapeTestCase):
    def test_coverage_counts_what_is_missing(self):
        self.sample("09:16")
        self.sample("09:21", block=dict(status="stale", at="09:21:07"))
        facts = movers_tape.summary(self.day)
        self.assertEqual(facts["expected"], 73)
        self.assertEqual(facts["recorded"], 2)
        self.assertEqual(facts["sources"], {"NSE": 1})
        self.assertEqual(facts["statuses"], {"OK": 1, "stale": 1})
        self.assertEqual(len(facts["missing"]), 71)
        self.assertIn("2/73", movers_tape.coverage_line(facts))
        self.assertIn("71 missing", movers_tape.coverage_line(facts))

    def test_the_glance_keeps_the_exchange_rank_order(self):
        self.sample("09:16")
        facts = movers_tape.summary(self.day)
        self.assertEqual([r["symbol"] for r in facts["lists"]["ALL.gainers"]["top"]],
                         ["MTARTECH", "ENNATURE", "HEGAM"])
        self.assertEqual(facts["lists"]["F&O.losers"]["top"][0]["symbol"], "MCX")
        self.assertEqual(facts["lists"]["F&O.gainers"]["top_at"], "09:15")

    def test_persistence_accumulates_across_snapshots(self):
        self.sample("09:16")
        self.sample("09:21", block=block(at="09:21:06"))
        facts = movers_tape.summary(self.day)
        entry = facts["lists"]["F&O.gainers"]["symbols"]["POWERINDIA"]
        self.assertEqual(entry["snapshots"], 2)
        self.assertEqual(entry["first"], "09:15")
        self.assertEqual(entry["last"], "09:20")
        self.assertEqual(entry["best_rank"], 1)


class ReportTests(TapeTestCase):
    def test_the_pdf_carries_the_day(self):
        for hhmm in ("09:16", "09:21", "09:26"):
            self.sample(hhmm)
        path = movers_report.build(self.day)
        self.assertTrue(path.exists())
        raw = path.read_bytes()
        self.assertGreater(len(raw), 8000)
        self.assertGreaterEqual(raw.count(b"/Type /Page") - 1, 4)   # glance, persistence, coverage, snapshots

    def test_an_empty_tape_still_produces_a_document(self):
        path = movers_report.build(self.day)
        self.assertTrue(path.exists())
        self.assertGreaterEqual(path.read_bytes().count(b"/Type /Page") - 1, 2)

    def test_a_snapshot_with_no_list_is_printed_as_a_gap(self):
        self.sample("09:16", block=dict(status="unavailable", at="09:16:07"))
        path = movers_report.build(self.day, full=True)
        self.assertTrue(path.exists())
        self.assertGreaterEqual(len(path.read_bytes()), 5000)

    def test_no_full_skips_the_per_snapshot_pages(self):
        for hhmm in ("09:16", "09:21"):
            self.sample(hhmm)
        short = movers_report.build(self.day, path=self.root / "short.pdf", full=False)
        full = movers_report.build(self.day, path=self.root / "full.pdf", full=True)
        self.assertLess(short.read_bytes().count(b"/Type /Page"),
                        full.read_bytes().count(b"/Type /Page"))


class DeliveryTests(TapeTestCase):
    def test_an_empty_tape_is_not_a_failure_and_sends_nothing(self):
        import m16_runner
        st = dict(date=self.day, diagnostics=[])
        sent = []
        with patch.object(m16_runner, "deliver_targets", lambda *a, **k: sent.append(a) or True):
            self.assertTrue(m16_runner.deliver_movers_report(st))
        self.assertEqual(sent, [])
        self.assertTrue(st["telemetry_health"]["movers_report"]["ok"])

    def test_a_built_tape_is_delivered_through_the_ledger(self):
        import m16_runner
        self.sample("09:16")
        st = dict(date=self.day, diagnostics=[])
        seen = dict(targets=[], calls=0)

        def fake(token, chat, path, caption=""):
            seen["calls"] += 1
            seen["targets"].append((token, chat, Path(path).name, caption))
            return True

        env = {"M16_BOT_TOKEN": "t1", "M16_CHAT_ID": "c1"}
        # `save` is patched: the delivery ledger lives in state16.json, and a test
        # must never write the live file (it did, once - hence this note).
        with patch.dict(os.environ, env, clear=False), \
             patch.object(m16_runner, "save"), \
             patch("m16_runner.tg.send_document_to", fake):
            self.assertTrue(m16_runner.deliver_movers_report(st))
        self.assertEqual(seen["calls"], 1)
        self.assertIn("movers_report_2026-12-02.pdf", seen["targets"][0][2])
        self.assertIn("gainers/losers tape", seen["targets"][0][3])
        self.assertEqual(set(st["eod_movers_pdf_deliveries"].values()), {"sent"})
        self.assertTrue(st["telemetry_health"]["movers_report"]["ok"])


class RunnerHookTests(TapeTestCase):
    def test_sampling_updates_the_tape_health_it_reports_at_eod(self):
        import m16_runner
        st = dict(date=self.day, diagnostics=[], telemetry_health={})
        with patch.object(m16_movers, "block", lambda at=None: block()):
            record = m16_runner.sample_movers_tape(st, ist(self.day, "09:16"))
        self.assertEqual(record["t"], "09:15")
        health = st["telemetry_health"]["movers_tape"]
        self.assertEqual((health["last"], health["source"], health["captured"]), ("09:15", "NSE", 1))

    def test_a_broken_tape_is_a_diagnostic_not_a_crash(self):
        import m16_runner
        st = dict(date=self.day, diagnostics=[], telemetry_health={})
        with patch.object(movers_tape, "sample", side_effect=RuntimeError("disk full")):
            self.assertIsNone(m16_runner.sample_movers_tape(st, ist(self.day, "09:16")))
        self.assertIn("movers tape: RuntimeError: disk full", st["diagnostics"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
