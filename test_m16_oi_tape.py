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
import sys
import tempfile
import types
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

    def test_coverage_line_names_the_unavailable_buckets_with_their_reason(self):
        # 2026-12-18: the WAF answered 403 for 63 of 73 buckets; the caption
        # must say "unavailable (403)" instead of hiding behind "0 missing".
        self.record("09:15", scale=0.2)
        self.record("09:25", data={},
                    meta=dict(status="OFFLINE",
                              reason="https://www.nseindia.com/api/live-analysis-oi-spurts-underlyings?type=rise_in_oi: 403"))
        facts = oi_tape.summary(self.day)
        line = oi_tape.coverage_line(facts)
        self.assertIn("1 unavailable (403)", line)
        self.assertIn("1 OK", line)
        self.assertIn("71 missing", line)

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
    """The OI section lives in the movers PDF, so both tapes ship together.

    The section's flowables are asserted directly rather than by parsing the
    rendered PDF: `pypdf` is not a dependency of this repo, and the suite has
    never needed a PDF parser. A test that cannot run in the PR gate protects
    nothing - which is exactly what the first version of this file did.
    """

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

    @staticmethod
    def _styles():
        from reportlab.lib.styles import ParagraphStyle
        base = ParagraphStyle("t", fontName="Helvetica", fontSize=8, leading=11)
        return dict(normal=base, small=base,
                    heading=ParagraphStyle("h", parent=base, fontSize=11, leading=14),
                    title=ParagraphStyle("ti", parent=base, fontSize=16, leading=20))

    @classmethod
    def _text(cls, flowables):
        """Every string a flowable will draw, flattened."""
        from reportlab.platypus import Paragraph, Table
        out = []
        for flow in flowables:
            if isinstance(flow, Paragraph):
                out.append(flow.text)
            elif isinstance(flow, Table):
                for row in flow._cellvalues:
                    out.append(cls._text(row if isinstance(row, list) else [row]))
            elif isinstance(flow, (list, tuple)):
                out.append(cls._text(flow))
        return " | ".join(x for x in out if x)

    def test_the_section_carries_the_closing_reading_and_the_gap(self):
        self._publish()
        facts = oi_tape.summary(self.day)
        text = self._text(movers_report._oi_section(facts, "Helvetica", self._styles()))
        self.assertIn("Change in open interest", text)
        self.assertIn("OI snapshots captured", text)
        self.assertIn("Every five-minute OI bucket", text)
        self.assertIn("PIIND", text)
        self.assertIn("+62.62%", text)                  # the closing reading
        self.assertIn("403 from nseindia.com", text)     # the gap, with its reason
        self.assertIn("rise", text)
        self.assertIn("fall", text)

    def test_the_coverage_row_states_the_oi_tape(self):
        self._publish()
        rows = movers_report._coverage_rows(movers_tape.summary(self.day),
                                            oi_tape.summary(self.day), self.day, "m")
        row = dict(rows)["change in OI"]
        self.assertIn("3/73", row)          # two snapshots + one recorded gap
        self.assertIn("2 OK", row)
        self.assertNotIn("no OI section", row)

    def test_an_empty_oi_tape_says_gap_not_still(self):
        """No page is spent saying nothing, but the absence is still stated:
        an empty tape must never read as a quiet day."""
        self._publish()
        oi_tape.path(self.day).unlink(missing_ok=True)
        oi_tape.packed_path(self.day).unlink(missing_ok=True)
        facts = oi_tape.summary(self.day)
        self.assertEqual(movers_report._oi_section(facts, "Helvetica", self._styles()), [])
        row = dict(movers_report._coverage_rows(movers_tape.summary(self.day), facts,
                                               self.day, "m"))["change in OI"]
        self.assertIn("nothing was captured", row)

    def test_a_date_before_the_tape_says_so_rather_than_blaming_the_feed(self):
        """12-11 has an OI tape; 11-20 never did. The two empty states differ."""
        facts = oi_tape.summary("2026-11-20")
        row = dict(movers_report._coverage_rows(movers_tape.summary("2026-11-20"), facts,
                                               "2026-11-20", "m"))["change in OI"]
        self.assertIn("before the OI tape started", row)
        self.assertNotIn("nothing was captured", row)

    def test_the_report_still_renders_when_only_the_oi_tape_has_data(self):
        """A missing gainers list must not withhold a captured OI day."""
        self.record("15:15")
        path = movers_report.build(self.day, path=self.root / "r.pdf",
                                   facts=movers_tape.summary(self.day),
                                   oi=oi_tape.summary(self.day))
        self.assertGreater(path.stat().st_size, 5_000)

    def test_a_full_report_renders_with_both_tapes(self):
        self._publish()
        path = movers_report.build(self.day, path=self.root / "r.pdf",
                                   facts=movers_tape.summary(self.day),
                                   oi=oi_tape.summary(self.day))
        self.assertGreater(path.stat().st_size, 5_000)

    def test_the_via_tag_names_the_host_and_the_transport(self):
        self.assertEqual(movers_report._via_tag("https://www.nseindia.com (curl_cffi)"),
                         "nse/cffi")
        self.assertEqual(movers_report._via_tag("https://www.nseindia.in (requests)"),
                         "nse.in/http")
        self.assertEqual(movers_report._via_tag(""), "-")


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


class EverywhereTests(OiTapeTestCase):
    """OI% must read the same on every surface a person looks at.

    These are assembly-level checks: the alert text, the audit section, the
    compare sheet's column and summary, and the tape. Each was verified by hand
    once and had no test, which is how a surface drifts back to the 0-100 score
    without anything failing.
    """

    def _event(self, **over):
        event = dict(id="e1", symbol="PIIND", side="SELL", kind="DIRECT_BOS_CONFIRMED",
                     observed="2026-12-11T10:40:08+05:30", bar="2026-12-11T10:40:00+05:30",
                     price=1548.4, bos=1552.0,
                     edge_signals=dict(oi=100.0, volume=40.0),
                     edge_detail=dict(oi_direction="rise", oi_pct=62.62))
        event.update(over)
        return event

    # ------------------------------------------------------------- the alert
    def test_the_alert_shows_the_percentage_not_the_score(self):
        import m16_edge
        line, _risk = m16_edge.alert_edge_line(self._event())
        self.assertIn("OI +62.6%", line)
        self.assertNotIn("OI 100", line)

    def test_the_live_path_carries_oi_pct_into_the_alert_text(self):
        """`augment_stocks` -> edge_detail -> alert line, the real route."""
        import numpy as np
        import pandas as pd
        import m16_edge
        index = pd.date_range("2026-12-11 09:15", periods=20, freq="5min", tz="Asia/Kolkata")
        rng = np.random.default_rng(7)
        close = np.linspace(105, 100, 20) + rng.normal(0, .05, 20)
        bars = pd.DataFrame(dict(dt=index, open=close + .1, high=close + .25,
                                 low=close - .25, close=close,
                                 volume=rng.integers(900, 1100, 20)))
        stocks = {"PIIND": {}}
        m16_edge.augment_stocks(
            stocks, {"PIIND": bars}, {},
            {"PIIND": dict(change_oi=50317, prev_oi=80358, pct_oi=62.62, direction="rise")},
            index[-1] + pd.Timedelta(minutes=5))
        row = stocks["PIIND"]
        self.assertEqual(row["edge_detail"]["oi_pct"], 62.62)
        line, _ = m16_edge.alert_edge_line(dict(side="SELL", **row))
        self.assertIn("OI +62.6%", line)

    def test_an_oi_outage_is_announced_once_in_the_session_log(self):
        """A dead OI feed says so while it happens, not only in the EOD audit."""
        import contextlib
        import io
        import numpy as np
        import pandas as pd
        import gate
        import m16_runner
        index = pd.date_range("2026-12-18 09:15", periods=20, freq="5min",
                              tz="Asia/Kolkata")
        rng = np.random.default_rng(3)
        close = np.linspace(105, 100, 20)
        bars = pd.DataFrame(dict(dt=index, open=close + .1, high=close + .25,
                                low=close - .25, close=close,
                                volume=rng.integers(900, 1100, 20)))
        stocks = {"PIIND": {}}
        cache, st = {}, {}
        meta = {"status": "OFFLINE",
                "reason": "https://www.nseindia.com/api/live-analysis-oi-spurts-underlyings?type=rise_in_oi: 403"}
        close_ts = index[-1] + pd.Timedelta(minutes=5)
        buf = io.StringIO()
        with patch.object(gate, "nse_oi_data", return_value=({}, meta)) as fetch, \
                contextlib.redirect_stdout(buf):
            m16_runner.refresh_edge_scores(st, stocks, {"PIIND": bars}, cache,
                                           close_ts, index[-1].to_pydatetime())
            m16_runner.refresh_edge_scores(
                st, stocks, {"PIIND": bars}, cache, close_ts,
                (index[-1] + pd.Timedelta(minutes=1)).to_pydatetime())
        out = buf.getvalue()
        self.assertEqual(fetch.call_count, 2)   # one attempt per minute
        self.assertEqual(out.count("OI feed down"), 1)   # announced once
        self.assertIn("403", out)
        self.assertIn("OI n/a", out)

    # ------------------------------------------------------------- the audit
    def test_the_audit_has_an_oi_section_stating_the_percentage(self):
        import m16_audit
        state = dict(date=self.day, events=[self._event()], setups={}, outbox={},
                     diagnostics=[], transitions=[], audit_bars={},
                     sector_snapshots=[])
        lines = "\n".join(m16_audit.section(state, "Change in open interest"))
        self.assertIn("OI +62.62%", lines)
        self.assertIn("Five-minute OI tape", lines)
        self.assertNotIn("OI 100", lines)

    def test_the_audit_says_so_when_no_event_carried_oI(self):
        import m16_audit
        state = dict(date=self.day, events=[], setups={}, outbox={}, diagnostics=[],
                     transitions=[], audit_bars={}, sector_snapshots=[])
        lines = "\n".join(m16_audit.section(state, "Change in open interest"))
        self.assertIn("No OI readings", lines)

    def test_the_audit_rebuilds_a_legacy_reading_instead_of_showing_the_score(self):
        import m16_audit
        legacy = dict(id="e2", symbol="KARURVYSYA", side="SELL", kind="RUNNING_BREAK",
                      observed="2026-12-11T09:46:09+05:30",
                      edge_signals=dict(oi=14.4),
                      edge_detail=dict(oi_direction="rise"))
        state = dict(date=self.day, events=[legacy], setups={}, outbox={}, diagnostics=[],
                     transitions=[], audit_bars={}, sector_snapshots=[])
        lines = "\n".join(m16_audit.section(state, "Change in open interest"))
        self.assertIn("KARURVYSYA", lines)
        self.assertIn("rebuilt", lines)
        self.assertNotIn("OI 14", lines)

    def test_audit_section_numbers_stay_one_ascending_sequence(self):
        import m16_audit
        state = dict(date=self.day, events=[], setups={}, outbox={}, diagnostics=[],
                     transitions=[], audit_bars={}, sector_snapshots=[])
        numbers = [int(t.split(".", 1)[0]) for t, _ in m16_audit.sections(state)
                   if t.split(".", 1)[0].isdigit()]
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))

    # ----------------------------------------------------------- the compare
    def test_the_compare_sheet_documents_the_oi_columns(self):
        import m16_eod_compare as C
        text = C.render([dict(msg="ENTRY", symbol="PIIND", side="SELL",
                              time="10:40", oi_pct="2.06")], self.day)
        self.assertIn("OI%", text)
        self.assertIn("point-in-time", text)
        self.assertIn("OIscore", text)

    def test_the_compare_summary_tallies_the_oi_column(self):
        import m16_eod_compare as C
        rows = [dict(msg="ENTRY", symbol="PIIND", side="SELL", time="10:40", oi_pct="2.06"),
                dict(msg="ENTRY", symbol="KARUR", side="SELL", time="09:46", oi_pct="6.80"),
                dict(msg="ENTRY", symbol="GODREJCP", side="BUY", time="09:50", oi_pct="-3.34"),
                dict(msg="RISK-UPDATE", symbol="NTPC", side="BUY", time="10:10", oi_pct="")]
        text = C.summary(rows)
        self.assertIn("3 of 4 alerts carried a reading", text)
        self.assertIn("2 rising / 1 falling", text)
        self.assertIn("widest KARUR +6.80%", text)

    def test_the_compare_summary_does_not_invent_a_reading(self):
        import m16_eod_compare as C
        rows = [dict(msg="ENTRY", symbol="X", side="BUY", time="10:00", oi_pct="")]
        self.assertIn("no reading on any alert", C.summary(rows))

    # ------------------------------------------------------- the delivery
    def test_the_report_goes_out_with_both_tape_coverage_lines(self):
        import json
        import m16_runner
        from unittest.mock import patch
        self.record("15:15")
        state = dict(date=self.day)
        with patch.object(m16_runner, "credentials", return_value=("t", "c")), \
                patch.object(m16_runner.tg, "send_document_to", return_value=True) as sent:
            ok = m16_runner.deliver_movers_report(state)
        self.assertTrue(ok)
        self.assertEqual(sent.call_count, 1)
        health = state["telemetry_health"]["movers_report"]
        self.assertEqual(health["oi_snapshots"], 1)
        self.assertIn("PIIND +62.62%", health["oi_coverage"])
        self.assertTrue(sent.call_args.args[2].endswith(".pdf"))

    def test_an_empty_gainers_tape_still_sends_a_captured_oi_day(self):
        import m16_runner
        from unittest.mock import patch
        self.record("15:15")
        state = dict(date=self.day)
        with patch.object(m16_runner, "credentials", return_value=("t", "c")), \
                patch.object(m16_runner.tg, "send_document_to", return_value=True) as sent:
            ok = m16_runner.deliver_movers_report(state)
        self.assertTrue(ok)
        self.assertEqual(sent.call_count, 1)

    def test_nothing_captured_sends_nothing(self):
        import m16_runner
        from unittest.mock import patch
        state = dict(date=self.day)
        with patch.object(m16_runner, "credentials", return_value=("t", "c")), \
                patch.object(m16_runner.tg, "send_document_to", return_value=True) as sent:
            ok = m16_runner.deliver_movers_report(state)
        self.assertTrue(ok)                       # an empty day is not a failure
        self.assertEqual(sent.call_count, 0)

    # ---------------------------------------------------------- the plumbing
    def test_both_tapes_resolve_to_the_same_folder(self):
        """A reader comparing the two coverage lines must be reading one day."""
        import m16_runner
        self.assertEqual(oi_tape.reports_dir(), movers_tape.reports_dir())
        self.assertEqual(oi_tape.reports_dir(), m16_runner.reports_dir())

    def test_the_session_samples_the_oi_tape_on_every_poll(self):
        import inspect
        import m16_runner
        source = inspect.getsource(m16_runner.live_session)
        self.assertIn("sample_oi_tape(st, now)", source)

    def test_the_tape_can_be_off_but_defaults_on(self):
        import os
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("M16_OI_TAPE", None)
            self.assertTrue(oi_tape.enabled())
        with patch.dict(os.environ, {"M16_OI_TAPE": "0"}):
            self.assertFalse(oi_tape.enabled())


class FallbackTests(unittest.TestCase):
    """The score must never reach a reader, in any branch.

    A bare 0-100 number told nobody whether open interest rose or fell, or by
    how much - so every path that could print one now says a percentage, a
    direction word, "flat", or "n/a". The alert and the audit must agree word
    for word, or a reader comparing them sees two different readings.
    """

    def _pair(self, event):
        import m16_audit
        import m16_edge
        line, _ = m16_edge.alert_edge_line(dict(event))
        return line, m16_audit.oi_text(dict(event))

    def test_a_flat_reading_is_a_reading(self):
        event = dict(edge_signals=dict(oi=0.0), edge_detail=dict(oi_direction="flat"))
        line, audit = self._pair(event)
        self.assertIn("OI flat", line)
        self.assertEqual(audit, "OI flat")
        self.assertNotIn("n/a", line)

    def test_a_score_without_a_direction_says_n_a_not_a_number(self):
        event = dict(edge_signals=dict(oi=30.0), edge_detail=dict())
        line, audit = self._pair(event)
        self.assertIn("OI n/a", line)
        self.assertNotIn("OI 30", line)
        self.assertEqual(audit, "OI n/a")

    def test_an_unknown_direction_says_n_a(self):
        event = dict(edge_signals=dict(oi=30.0), edge_detail=dict(oi_direction="sideways"))
        line, audit = self._pair(event)
        self.assertNotIn("OI 30", line)
        self.assertEqual(audit, "OI n/a")

    def test_a_saturated_legacy_score_rebuilds_to_the_cap(self):
        event = dict(side="SELL", edge_signals=dict(oi=100.0),
                     edge_detail=dict(oi_direction="rise"))
        line, audit = self._pair(event)
        self.assertIn("OI +15.0%", line)
        self.assertEqual(audit, "OI +15.00% (capped)")

    def test_every_branch_renders_the_same_reading(self):
        """The two surfaces must not drift: same input, same words."""
        cases = [dict(side="SELL", edge_signals=dict(oi=100.0),
                      edge_detail=dict(oi_pct=62.62, oi_direction="rise")),
                 dict(side="SELL", edge_signals=dict(oi=14.4),
                      edge_detail=dict(oi_direction="rise")),
                 dict(edge_signals=dict(oi=0.0), edge_detail=dict(oi_direction="flat")),
                 dict(edge_signals=dict(oi=30.0), edge_detail=dict()),
                 dict(edge_signals=dict(oi=30.0), edge_detail=dict(oi_direction="sideways"))]
        for event in cases:
            line, audit = self._pair(event)
            # Both name the same direction of statement: a %, flat, or n/a.
            for word in ("%", "flat", "n/a"):
                self.assertEqual(word in line, word in audit,
                                 f"{event} -> alert {line!r} vs audit {audit!r}")

    def test_a_flat_direction_rebuilds_to_zero_not_none(self):
        import m16_edge
        self.assertEqual(m16_edge.oi_pct_from_score(0.0, "flat", "BUY"), 0.0)
        self.assertIsNone(m16_edge.oi_pct_from_score(30.0, "sideways", "BUY"))
        self.assertIsNone(m16_edge.oi_pct_from_score(None, "rise", "BUY"))


class _FakeResp:
    status_code = 200
    ok = True

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, payload):
        self._payload = payload
        self.headers = {}

    def get(self, *args, **kwargs):
        return _FakeResp(self._payload)


class GateSampleTests(unittest.TestCase):
    """`gate.oi_sample()` is the tape's fetch; its contract is "Never raises".

    2026-12-15: the default whole-page request passed `None` instead of the
    `OI_ALL` sentinel into `_oi_rows`, the first published row hit
    `sym not in None`, the TypeError escaped, and all 73 five-minute buckets
    of the day recorded `unavailable TypeError` — while the alert path stayed
    healthy because `nse_oi_data` always builds a real set.
    """

    PAYLOAD = {"data": [
        {"symbol": "TCS", "pChangeinOI": 12.5, "changeInOI": 25000, "prevOI": 200000},
        {"symbol": "INFY", "pct": -3.25, "changeInOI": -100, "prevOI": 5000},
    ]}

    def sample(self, **kwargs):
        """Run `oi_sample` against a fake NSE page; no transport reaches the network."""
        import gate
        stub = types.ModuleType("curl_cffi")
        fake_requests = types.SimpleNamespace(Session=lambda: _FakeSession(self.PAYLOAD))
        with patch.dict(sys.modules, {"curl_cffi": stub}), \
                patch.object(gate, "_curlcffi_session", return_value=_FakeSession(self.PAYLOAD)), \
                patch.object(gate, "requests", fake_requests):
            return gate.oi_sample(**kwargs)

    def test_the_alert_path_fetches_through_the_tapes_ladder(self):
        """`nse_oi_data` delegates to `oi_sample` — one ladder, both hosts."""
        import gate
        rows = {"TCS": dict(change_oi=25000, prev_oi=200000, pct_oi=12.5,
                            direction="rise")}
        with patch.object(gate, "oi_sample",
                          return_value=(rows, {"status": "OK", "count": 1})) as sample:
            data, meta = gate.nse_oi_data(["TCS"])
        sample.assert_called_once_with(universe={"TCS"})
        self.assertEqual(data, rows)
        self.assertEqual(meta["status"], "OK")

    def test_the_default_universe_keeps_the_whole_published_page(self):
        rows, meta = self.sample()
        self.assertEqual(meta["status"], "OK")
        self.assertEqual(set(rows), {"TCS", "INFY"})
        self.assertEqual(rows["TCS"]["pct_oi"], 12.5)
        self.assertEqual(rows["TCS"]["direction"], "rise")
        self.assertEqual(rows["INFY"]["direction"], "fall")

    def test_a_collection_filters_the_page_for_the_alert_path(self):
        rows, meta = self.sample(universe=["TCS"])
        self.assertEqual(meta["status"], "OK")
        self.assertEqual(set(rows), {"TCS"})

    def test_a_row_the_parser_cannot_walk_is_a_reason_not_an_escape(self):
        import gate
        with patch.object(gate, "_oi_rows",
                          side_effect=TypeError("argument of type 'NoneType' is not iterable")):
            rows, meta = self.sample()
        self.assertEqual(rows, {})
        self.assertEqual(meta["status"], "OFFLINE")
        self.assertIn("TypeError", meta["reason"])
