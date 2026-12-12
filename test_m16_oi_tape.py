"""The five-minute change-in-OI tape and its section of the EOD report.

Everything here is offline: the OI rows are injected straight into
`oi_tape.sample()`, so no test touches NSE. The tape and the report write into a
temporary ROOT — nothing is left in the checkout.

The numbers used are the real published ones for 2026-12-11 (NSE's Change in
Open Interest, as on that day's close), so the tests assert against figures a
reader can check, not against constants invented to make the code pass.
"""
import gzip
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import m16_movers
import movers_report
import movers_tape
import oi_tape

#: NSE's own Change-in-Open-Interest table, 2026-12-11 (symbol, OI, previous OI).
PUBLISHED = [("PIIND", 130675, 80358), ("KARURVYSYA", 15038, 11671),
             ("COROMANDEL", 5095, 4781), ("GVT&D", 35208, 33109),
             ("MAHABANK", 16385, 15535), ("ADANIGREEN", 83262, 80022),
             ("GODREJCP", 900, 931)]

OK_META = dict(status="OK", source="https://www.nseindia.com (curl_cffi)")


def at(hhmm, day="2026-12-11"):
    hour, minute = (int(x) for x in hhmm.split(":"))
    return m16_movers.now_ist().replace(year=int(day[:4]), month=int(day[5:7]),
                                        day=int(day[8:10]), hour=hour, minute=minute,
                                        second=5, microsecond=0)


def oi_rows(scale=1.0, values=PUBLISHED):
    """A `gate.oi_sample()` dict, walked `scale` of the way to the closing OI."""
    out = {}
    for symbol, oi, prev in values:
        now = prev + (oi - prev) * scale
        out[symbol] = dict(oi=round(now), prev_oi=prev, change_oi=round(now - prev),
                           pct_oi=round((now - prev) / prev * 100, 2),
                           direction="rise" if now > prev else ("fall" if now < prev else "flat"))
    return out


class OiTapeTestCase(unittest.TestCase):
    day = "2026-12-11"

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        oi_tape._sampled.clear()
        # The tape derives its folder from the runner's STATE, so redirecting
        # STATE is what keeps a test out of the checkout - the same seam the
        # movers tape uses. Patching ROOT alone left `reports/M16/oi_tape_*.jsonl`
        # behind in the tree.
        import m16_runner
        self.patches = [patch.object(oi_tape, "ROOT", self.root),
                        patch.object(movers_report, "ROOT", self.root),
                        patch.object(movers_tape, "ROOT", self.root),
                        patch.object(m16_runner, "STATE", self.root / "state16.json")]
        for entry in self.patches:
            entry.start()
            self.addCleanup(entry.stop)

    def record(self, hhmm, scale=1.0, data=None, meta=OK_META, values=PUBLISHED,
               force=True):
        return oi_tape.sample(self.day, now=at(hhmm), force=force,
                              data=oi_rows(scale, values) if data is None else data,
                              meta=meta)


class BucketGridTests(OiTapeTestCase):
    """Same grid as the movers tape, because they are read together."""

    def test_the_grid_is_the_movers_grid(self):
        self.assertEqual(oi_tape.labels(), movers_tape.labels())
        self.assertEqual(oi_tape.FIRST, movers_tape.FIRST)
        self.assertEqual(oi_tape.LAST, movers_tape.LAST)
        self.assertEqual(len(oi_tape.labels()), 73)

    def test_a_moment_lands_in_its_bucket(self):
        self.assertEqual(oi_tape.bucket(at("09:17")), "09:15")
        self.assertEqual(oi_tape.bucket(at("15:14")), "15:10")
        self.assertEqual(oi_tape.bucket(at("15:15")), "15:15")

    def test_outside_the_window_nothing_is_written(self):
        self.assertIsNone(self.record("08:50"))
        self.assertIsNone(self.record("15:20"))
        self.assertEqual(oi_tape.load(self.day), [])

    def test_the_sampler_can_be_switched_off(self):
        with patch.dict("os.environ", {"M16_OI_TAPE": "0"}):
            self.assertIsNone(self.record("09:15"))
        self.assertEqual(oi_tape.load(self.day), [])

    def test_a_bucket_is_written_once(self):
        first = self.record("09:16")
        self.assertIsNotNone(first)
        oi_tape._sampled.clear()          # a fresh process, same bucket
        self.assertIsNone(self.record("09:18", force=False))
        self.assertEqual(len(oi_tape.load(self.day)), 1)


class SamplingTests(OiTapeTestCase):
    def test_a_published_snapshot_keeps_the_numbers(self):
        record = self.record("15:15")
        self.assertEqual(record["status"], "OK")
        self.assertEqual(record["source"], "NSE")
        self.assertEqual(record["via"], OK_META["source"])
        rows = {row["symbol"]: row for row in record["rows"]}
        self.assertEqual(rows["PIIND"]["oi"], 130675)
        self.assertEqual(rows["PIIND"]["prev_oi"], 80358)
        self.assertEqual(rows["PIIND"]["pct_oi"], 62.62)
        self.assertEqual(rows["PIIND"]["direction"], "rise")
        self.assertEqual(rows["GODREJCP"]["direction"], "fall")

    def test_a_failed_fetch_is_a_gap_with_a_reason_not_a_dropped_bucket(self):
        """The whole point: a missing OI minute must not look like a quiet one."""
        record = self.record("09:25", data={},
                             meta=dict(status="OFFLINE", reason="403 from nseindia.com"))
        self.assertEqual(record["status"], "unavailable")
        self.assertEqual(record["reason"], "403 from nseindia.com")
        self.assertNotIn("rows", record)
        stored = oi_tape.load(self.day)[0]
        self.assertEqual(stored["status"], "unavailable")
        self.assertIn("403", stored["reason"])

    def test_a_failure_never_carries_an_invented_reading(self):
        record = self.record("09:30", data={}, meta=dict(status="OFFLINE", reason="timeout"))
        self.assertNotIn("rows", record)
        self.assertNotIn("pct_oi", json.dumps(record))

    def test_no_reading_is_invented_for_a_symbol_the_page_omits(self):
        """A symbol absent from NSE's page is absent, not 0%."""
        record = self.record("09:35", values=[("PIIND", 130675, 80358)])
        symbols = {row["symbol"] for row in record["rows"]}
        self.assertEqual(symbols, {"PIIND"})

    def test_the_gzip_twin_round_trips_a_handoff(self):
        self.record("09:15")
        self.record("15:15")
        target = oi_tape.pack(self.day)
        self.assertTrue(target.exists())
        oi_tape.path(self.day).unlink()          # a fresh checkout
        self.assertEqual(oi_tape.restore(self.day), 2)
        self.assertEqual(len(oi_tape.load(self.day)), 2)

    def test_the_twin_is_byte_stable(self):
        """Committed every segment: an unchanged tape must not churn the repo."""
        self.record("09:15")
        first = oi_tape.pack(self.day).read_bytes()
        second = oi_tape.pack(self.day).read_bytes()
        self.assertEqual(first, second)
        with gzip.open(oi_tape.packed_path(self.day), "rt", encoding="utf-8") as handle:
            self.assertEqual(json.loads(handle.readline())["t"], "09:15")


class SummaryTests(OiTapeTestCase):
    def test_coverage_counts_ok_gaps_and_missing_separately(self):
        self.record("09:15", scale=0.2)
        self.record("09:25", data={}, meta=dict(status="OFFLINE", reason="403"))
        facts = oi_tape.summary(self.day)
        self.assertEqual(facts["recorded"], 2)
        self.assertEqual(facts["reported"], 1)          # one usable bucket
        self.assertEqual(facts["sources"], {"NSE": 1})
        self.assertEqual(facts["statuses"], {"OK": 1, "unavailable": 1})
        self.assertEqual(len(facts["missing"]), 71)
        line = oi_tape.coverage_line(facts)
        self.assertIn("2/73", line)
        self.assertIn("1 OK", line)
        self.assertIn("71 missing", line)
        self.assertIn("PIIND +12.52%", line)            # widest seen, signed

    def test_the_closing_snapshot_reproduces_the_published_table(self):
        """The last snapshot is the number a reader checks against NSE."""
        for hhmm, scale in (("09:15", 0.2), ("10:40", 0.7), ("15:15", 1.0)):
            self.record(hhmm, scale=scale)
        facts = oi_tape.summary(self.day)
        self.assertEqual(facts["last_at"], "15:15")
        closing = {item["symbol"]: item["pct_oi"] for item in facts["closing"]}
        self.assertEqual(closing["PIIND"], 62.62)
        self.assertEqual(closing["KARURVYSYA"], 28.85)
        self.assertEqual(closing["GVT&D"], 6.34)
        self.assertEqual(closing["COROMANDEL"], 6.57)
        self.assertEqual(closing["MAHABANK"], 5.47)
        self.assertEqual(closing["ADANIGREEN"], 4.05)
        self.assertEqual(closing["GODREJCP"], -3.33)

    def test_the_closing_table_is_ordered_by_the_size_of_the_move(self):
        for hhmm, scale in (("09:15", 0.2), ("15:15", 1.0)):
            self.record(hhmm, scale=scale)
        facts = oi_tape.summary(self.day)
        order = [item["symbol"] for item in facts["closing"]]
        self.assertEqual(order[0], "PIIND")
        self.assertEqual(order[-1], "GODREJCP")
        sizes = [abs(item["pct_oi"]) for item in facts["closing"]]
        self.assertEqual(sizes, sorted(sizes, reverse=True))

    def test_persistence_keeps_first_last_and_the_widest_reading(self):
        self.record("09:15", scale=0.2)      # PIIND +12.52
        self.record("10:40", scale=0.7)      # PIIND +43.83
        self.record("15:15", scale=1.0)      # PIIND +62.62
        facts = oi_tape.summary(self.day)
        piind = next(s for s in facts["symbols"] if s["symbol"] == "PIIND")
        self.assertEqual(piind["snapshots"], 3)
        self.assertEqual(piind["first"], "09:15")
        self.assertEqual(piind["last"], "15:15")
        self.assertEqual(piind["first_pct"], 12.52)
        self.assertEqual(piind["last_pct"], 62.62)
        self.assertEqual(piind["extreme"], 62.62)
        self.assertEqual(piind["extreme_t"], "15:15")
        self.assertEqual(piind["falls"], 0)

    def test_an_empty_day_says_so_and_counts_nothing_ok(self):
        facts = oi_tape.summary(self.day)
        self.assertEqual(facts["recorded"], 0)
        self.assertEqual(facts["symbols"], [])
        self.assertIn("0/73", oi_tape.coverage_line(facts))


class ReportTests(OiTapeTestCase):
    """The OI section lives in the movers PDF, so both tapes ship together."""

    def _publish(self):
        for hhmm, scale in (("09:15", 0.2), ("15:15", 1.0)):
            self.record(hhmm, scale=scale)
        self.record("09:25", data={}, meta=dict(status="OFFLINE", reason="403 from nseindia.com"))
        block = dict(status="OK", at="09:15:07", source="NSE", nse_ts="11-Dec-2026 09:15:00",
                     age_seconds=2,
                     **{"F&O": dict(gainers=[dict(rank=1, symbol="SWIGGY", ltp=100.0,
                                                  per_change=2.4)],
                                    losers=[dict(rank=1, symbol="MCX", ltp=100.0,
                                                 per_change=-3.13)]),
                        "ALL": dict(gainers=[], losers=[])})
        movers_tape.sample(self.day, now=at("09:15"), force=True, block=block)

    def test_the_report_carries_the_oi_section(self):
        self._publish()
        path = movers_report.build(self.day, path=self.root / "r.pdf",
                                   facts=movers_tape.summary(self.day),
                                   oi=oi_tape.summary(self.day))
        text = self._text(path)
        self.assertIn("Change in open interest", text)
        self.assertIn("OI snapshots captured", text)
        self.assertIn("Every five-minute OI bucket", text)
        self.assertIn("+62.62%", text)                 # the closing reading
        self.assertIn("403 from nseindia.com", text)   # the gap, with its reason
        self.assertIn("rise", text)
        self.assertIn("fall", text)

    def test_the_report_defaults_its_oi_section_from_the_tape(self):
        """The EOD path passes `oi=`, but a manual build must not lose it."""
        self._publish()
        path = movers_report.build(self.day, path=self.root / "r.pdf")
        self.assertIn("Change in open interest", self._text(path))

    def test_a_date_before_the_tape_says_so_rather_than_blaming_the_feed(self):
        """12-11 has an OI tape; 11-20 never did. The two empty states differ,
        and neither spends a page on saying nothing."""
        self.assertIn("no OI section below: nothing was captured", self._empty_text())
        self.assertIn("before the OI tape started", self._empty_text(day="2026-11-20"))
        self.assertNotIn("Change in open interest", self._empty_text())

    def _empty_text(self, day=None):
        day = day or self.day
        path = movers_report.build(day, path=self.root / f"e-{day}.pdf",
                                   facts=movers_tape.summary(day),
                                   oi=oi_tape.summary(day))
        return self._text(path)

    def test_an_empty_oi_tape_says_gap_not_still(self):
        """No page is spent saying nothing, but the absence is still stated:
        an empty tape must never read as a quiet day."""
        self._publish()
        oi_tape.path(self.day).unlink()
        text = self._empty_text()
        self.assertIn("no OI section below: nothing was captured", text)
        self.assertNotIn("Change in open interest", text)

    def test_the_report_is_still_built_when_only_the_oi_tape_has_data(self):
        """A missing gainers list must not withhold a captured OI day."""
        self.record("15:15")
        path = movers_report.build(self.day, path=self.root / "r.pdf",
                                   facts=movers_tape.summary(self.day),
                                   oi=oi_tape.summary(self.day))
        text = self._text(path)
        self.assertIn("The tape is empty for this date", text)
        self.assertIn("+62.62%", text)

    def test_the_via_tag_names_the_host_and_the_transport(self):
        self.assertEqual(movers_report._via_tag("https://www.nseindia.com (curl_cffi)"),
                         "nse/cffi")
        self.assertEqual(movers_report._via_tag("https://www.nseindia.in (requests)"),
                         "nse.in/http")
        self.assertEqual(movers_report._via_tag(""), "-")

    @staticmethod
    def _text(path):
        from pypdf import PdfReader
        return "".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


class RunnerWiringTests(OiTapeTestCase):
    """The tape is only useful if the session samples it and the EOD sends it."""

    def test_the_session_samples_the_tape_every_poll(self):
        import inspect
        import m16_runner
        source = inspect.getsource(m16_runner)
        poll = source[source.index("sample_movers_tape(st, now)"):]
        self.assertIn("sample_oi_tape(st, now)", poll[:400])

    def test_the_candle_close_records_a_bucket(self):
        import inspect
        import m16_runner
        source = inspect.getsource(m16_runner)
        edge = source.index("refresh_edge_scores(st, result[\"stocks\"], edge_bars")
        self.assertIn("sample_oi_tape(st, now)", source[edge:edge + 900])

    def test_the_ledger_names_the_oi_coverage(self):
        import inspect
        import m16_runner
        source = inspect.getsource(m16_runner.deliver_movers_report)
        self.assertIn("oi_tape.restore", source)
        self.assertIn("oi_tape.pack", source)
        self.assertIn("oi_coverage", source)
        self.assertIn("oi=oi_facts", source)

    def test_the_readiness_check_catches_an_unpacked_oi_tape(self):
        import inspect
        import m16_runner
        source = inspect.getsource(m16_runner.readiness_check)
        self.assertIn("oi_tape.py --pack", source)
        self.assertIn("reports/M16/oi_tape_*.jsonl.gz", source)


if __name__ == "__main__":
    unittest.main()
