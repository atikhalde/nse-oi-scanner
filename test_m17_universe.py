#!/usr/bin/env python3
"""Offline fail-closed tests for M17's official full-NSE-EQ provider."""
from __future__ import annotations

import csv
import io
import os
import unittest
from unittest import mock

import requests

from m17.universe import (
    ABSOLUTE_MINIMUM_EQ,
    OFFICIAL_UNIVERSE_URLS,
    UniverseError,
    load_universe,
    parse_nse_equity_csv,
)

URL = OFFICIAL_UNIVERSE_URLS[0]


def payload(count=ABSOLUTE_MINIMUM_EQ, duplicate=False, invalid=False):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["SYMBOL", "NAME OF COMPANY", "SERIES", "ISIN NUMBER"])
    for index in range(count):
        symbol = f"S{index:04d}"
        if duplicate and index == 1:
            symbol = "S0000"
        if invalid and index == 0:
            symbol = "BAD SYMBOL"
        writer.writerow([symbol, f"Company {index}", "EQ", f"INE{index:09d}"])
    writer.writerow(["NOTEQ", "Other series", "BE", "INE000000000"])
    return out.getvalue().encode()


class Response:
    def __init__(self, content=b"", status=200, url=URL):
        self.content = content
        self.status_code = status
        self.url = url


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.headers = {}
        self.calls = []

    def get(self, url, timeout):
        self.calls.append((url, timeout))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class UniverseTests(unittest.TestCase):
    def test_official_csv_filters_only_eq_and_hashes_payload(self):
        raw = payload(2000)
        universe = parse_nse_equity_csv(raw, source=URL)
        self.assertEqual(len(universe.symbols), 2000)
        self.assertNotIn("NOTEQ", universe.symbols)
        self.assertEqual(universe.symbols, tuple(sorted(universe.symbols)))
        self.assertEqual(universe.eq_rows, 2000)
        self.assertEqual(len(universe.sha256), 64)

    def test_small_target_style_fallback_is_rejected_even_if_env_tries_to_lower_floor(self):
        with mock.patch.dict(os.environ, {"M17_MIN_UNIVERSE": "1"}):
            with self.assertRaises(UniverseError):
                parse_nse_equity_csv(payload(214), source=URL)
            session = Session([Response(payload(214))])
            with self.assertRaises(UniverseError):
                load_universe(session=session)

    def test_malformed_html_duplicates_invalid_symbols_and_wrong_host_fail(self):
        cases = [
            (b"<html>blocked</html>", URL),
            (payload(2000, duplicate=True), URL),
            (payload(2000, invalid=True), URL),
            (payload(2000).replace(b"S0000,Company 0,EQ", b",Company 0,EQ", 1), URL),
            (payload(2000).replace(b"S0000,Company 0,EQ", b"S0000,Company 0,", 1), URL),
            (payload(2000).replace(b"S0000,Company 0,EQ,INE000000000", b"S0000,Company 0,EQ,INE000000000,EXTRA", 1), URL),
            (payload(2000), "https://example.com/EQUITY_L.csv"),
        ]
        for raw, source in cases:
            with self.subTest(source=source, raw=raw[:30]):
                with self.assertRaises(UniverseError):
                    parse_nse_equity_csv(raw, source=source)

    def test_second_official_mirror_can_succeed_but_no_local_fallback_exists(self):
        session = Session([requests.ConnectionError("offline"), Response(payload(2000), url=OFFICIAL_UNIVERSE_URLS[1])])
        universe = load_universe(session=session)
        self.assertEqual(len(universe.symbols), 2000)
        self.assertEqual(universe.source, OFFICIAL_UNIVERSE_URLS[1])
        self.assertEqual([call[0] for call in session.calls], list(OFFICIAL_UNIVERSE_URLS))

    def test_all_official_failures_abort(self):
        session = Session([Response(status=503), Response(status=403)])
        with self.assertRaisesRegex(UniverseError, "will not scan a subset"):
            load_universe(session=session)
        self.assertEqual(len(session.calls), 2)

    def test_redirect_to_non_official_host_is_rejected(self):
        session = Session([
            Response(payload(2000), url="https://example.com/stolen"),
            Response(payload(2000), url="https://example.com/stolen"),
        ])
        with self.assertRaises(UniverseError):
            load_universe(session=session)


if __name__ == "__main__":
    unittest.main(verbosity=2)
