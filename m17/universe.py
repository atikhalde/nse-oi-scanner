"""Fail-closed full active NSE EQ universe from official exchange CSVs only.

There is deliberately no config/symbols.txt, F&O, M16-extra, third-party, or
cached-subset fallback.  A small, malformed, duplicate, or unreachable response
aborts M17 preparation.  Tests inject HTTP responses; production uses only the
two official NSE URLs below.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from urllib.parse import urlparse

import requests

OFFICIAL_UNIVERSE_URLS = (
    "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv",
    "https://archives.nseindia.com/content/equities/EQUITY_L.csv",
)
OFFICIAL_HOSTS = frozenset({"nsearchives.nseindia.com", "archives.nseindia.com"})
ABSOLUTE_MINIMUM_EQ = 2000
MAXIMUM_EQ = 10000
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9&_-]*$")


class UniverseError(RuntimeError):
    """The official full-universe response is unavailable or unsafe to use."""


@dataclass(frozen=True)
class Universe:
    symbols: tuple[str, ...]
    source: str
    sha256: str
    eq_rows: int
    retrieved_at: str

    def audit_dict(self) -> dict:
        return {
            "source": self.source,
            "sha256": self.sha256,
            "eq_rows": self.eq_rows,
            "symbol_count": len(self.symbols),
            "retrieved_at": self.retrieved_at,
            "symbols": list(self.symbols),
        }


def parse_nse_equity_csv(
    content: bytes | str,
    *,
    source: str,
    min_symbols: int = ABSOLUTE_MINIMUM_EQ,
) -> Universe:
    """Validate an official EQUITY_L.csv payload and return active EQ symbols."""

    host = (urlparse(source).hostname or "").lower()
    if host not in OFFICIAL_HOSTS:
        raise UniverseError(f"refusing non-official universe source: {source}")
    raw = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    if not raw or len(raw) > MAX_RESPONSE_BYTES:
        raise UniverseError(f"empty or oversized universe response ({len(raw)} bytes)")
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UniverseError("universe response is not UTF-8 CSV") from exc
    if "<html" in text[:500].lower() or "<!doctype" in text[:500].lower():
        raise UniverseError("universe endpoint returned HTML instead of CSV")

    try:
        reader = csv.DictReader(io.StringIO(text))
        fields = {str(x or "").strip().upper(): x for x in reader.fieldnames or []}
        if "SYMBOL" not in fields or "SERIES" not in fields:
            raise UniverseError(f"missing SYMBOL/SERIES columns: {reader.fieldnames}")
        symbol_col, series_col = fields["SYMBOL"], fields["SERIES"]
        rows = list(reader)
    except UniverseError:
        raise
    except Exception as exc:
        raise UniverseError(f"invalid universe CSV: {exc}") from exc

    symbols: list[str] = []
    seen: set[str] = set()
    duplicates: set[str] = set()
    for row in rows:
        if None in row:
            raise UniverseError("malformed universe row has more fields than the CSV header")
        series = str(row.get(series_col) or "").strip().upper()
        raw_symbol = str(row.get(symbol_col) or "").strip()
        if not series and not raw_symbol:
            continue  # a wholly blank line, not a partially missing EQ record
        if not series:
            raise UniverseError(f"universe row has a symbol but no SERIES: {raw_symbol!r}")
        if series != "EQ":
            continue
        symbol = raw_symbol.upper()
        if not symbol:
            raise UniverseError("EQ universe row has a blank SYMBOL")
        if not _SYMBOL.fullmatch(symbol):
            raise UniverseError(f"invalid NSE EQ symbol in official response: {symbol!r}")
        if symbol in seen:
            duplicates.add(symbol)
        seen.add(symbol)
        symbols.append(symbol)
    if duplicates:
        raise UniverseError(f"duplicate NSE EQ symbols: {sorted(duplicates)[:10]}")

    minimum = max(ABSOLUTE_MINIMUM_EQ, int(min_symbols))
    if len(symbols) < minimum or len(symbols) > MAXIMUM_EQ:
        raise UniverseError(
            f"implausible full-NSE EQ count {len(symbols)}; expected {minimum}..{MAXIMUM_EQ}; no fallback allowed"
        )
    ordered = tuple(sorted(symbols))
    return Universe(
        symbols=ordered,
        source=source,
        sha256=hashlib.sha256(raw).hexdigest(),
        eq_rows=len(symbols),
        retrieved_at=datetime.now(timezone.utc).isoformat(),
    )


def _validated_response(response, url: str) -> Universe:
    final_host = (urlparse(getattr(response, "url", url) or url).hostname or "").lower()
    if final_host not in OFFICIAL_HOSTS:
        raise UniverseError(f"refusing redirected non-official universe host: {final_host}")
    status = getattr(response, "status_code", 0)
    if status != 200:
        raise UniverseError(f"HTTP {status} from {url}")
    return parse_nse_equity_csv(getattr(response, "content", b""), source=url)


def load_universe(session=None, *, timeout=(5, 20), min_symbols: int | None = None) -> Universe:
    """Download and validate the full official list, or raise ``UniverseError``.

    ``min_symbols`` may raise the production safety floor but can never lower
    it.  No local path or third-party URL is accepted as an alternative.
    """

    configured = int(os.getenv("M17_MIN_UNIVERSE", str(ABSOLUTE_MINIMUM_EQ)) if min_symbols is None else min_symbols)
    minimum = max(ABSOLUTE_MINIMUM_EQ, configured)
    client = session or requests.Session()
    if hasattr(client, "headers"):
        client.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
                ),
                "Accept": "text/csv,text/plain,*/*",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": "https://www.nseindia.com/",
            }
        )
    errors: list[str] = []
    for url in OFFICIAL_UNIVERSE_URLS:
        try:
            response = client.get(url, timeout=timeout)
            universe = _validated_response(response, url)
            if len(universe.symbols) < minimum:
                raise UniverseError(f"EQ count {len(universe.symbols)} below configured floor {minimum}")
            return universe
        except Exception as exc:
            errors.append(f"{url}: {type(exc).__name__}: {exc}")
    raise UniverseError("official full-NSE EQ universe unavailable; M17 will not scan a subset | " + " | ".join(errors))
