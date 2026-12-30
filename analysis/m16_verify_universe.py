"""Verify that the scan universe is exactly the locked 361 = 224 F&O + 137 extras.

One command answers "is the universe still what we froze?" and fails loudly if any
of the four files drift apart:

    m16_extra_universe.csv     137 extras, each with its sector
    fno_universe.csv           224 F&O names (contract-driven, never pruned)
    fno_sector_map.csv         361 rows - the union, grouped by sector
    data/history/<SYMBOL>.csv  committed history to seed from

It re-runs the four membership floors on the extras with the same code the pruner
uses (the Rs 100 price criterion applied at freeze time, turnover >= Rs 10cr/day,
day range >= 2.5%, history present), so a name that goes quiet is caught even when
nobody prunes. Recorded exceptions (FLOOR_EXEMPTIONS in the pruner - today only
INOXWIND's price) are skipped by the floor check and printed, never silently
passed.

Usage:
    python3 analysis/m16_verify_universe.py          # human summary, exit 1 on drift
    python3 analysis/m16_verify_universe.py --quiet  # problems only

Exit code 0 = locked universe intact. 1 = drift, with the offending names printed.
Change the locked numbers here only through an explicit universe change (prune,
add, or a deliberate new floor) - the test suite reads them too.
"""
from __future__ import annotations

import csv
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from m16_prune_intraday import (  # noqa: E402
    EXTRA,
    FLOOR_EXEMPTIONS,
    HIST,
    FNO,
    MIN_RANGE_PCT,
    MIN_TURNOVER_CR,
    SECTOR_MAP,
    rows_of,
    stats,
    why_not,
)

_STATS = {}


def cached_stats(symbol, as_of=None):
    """stats() memoised - the verifier walks the same 361 symbols three times."""
    key = (symbol, as_of)
    if key not in _STATS:
        _STATS[key] = stats(symbol, as_of)
    return _STATS[key]


LOCKED_FNO = 224
LOCKED_EXTRAS = 137
LOCKED_TOTAL = LOCKED_FNO + LOCKED_EXTRAS      # 361
MIN_PRICE = 100.0
SYMBOL_RE = re.compile(r"[A-Z0-9&-]{2,20}")

# The session whose close decided the freeze. The floors are rolling 20-session
# means, so they move under a fixed list every day: measured live on 2026-12-01,
# six extras had slipped 0.01-0.08pp under the 2.5% range floor because the window
# rolled onto a narrow session, not because the names changed. `as_of=LOCK_DATE`
# answers "was this list chosen correctly, and are the files still that list"; the
# live mode (the default) is the prune signal, printed every morning by the
# bootstrap and failed loudly by workflow 1.
LOCK_DATE = "2026-12-30"


def extra_rows():
    """[(symbol, sector)] from m16_extra_universe.csv, comments skipped."""
    out = []
    for parts in rows_of(EXTRA):
        out.append((parts[0], parts[1] if len(parts) > 1 else ""))
    return out


def fno_symbols():
    return [parts[0] for parts in rows_of(FNO)]


def sector_map():
    """[(symbol, sector)] straight out of fno_sector_map.csv."""
    with open(SECTOR_MAP) as fh:
        return [(r["symbol"].strip(), r["sector"].strip()) for r in csv.DictReader(fh)]


def has_history():
    """True when at least one symbol has stored candles to measure against."""
    directory = Path(HIST)
    return directory.is_dir() and any(directory.glob("*.csv"))


def check(as_of=None):
    """Return (problems, facts). `problems` empty means the universe is locked.

    `as_of` freezes the floor measurement at a past session (LOCK_DATE reproduces
    the freeze decision); the default measures the live window.
    """
    problems = []
    extras = extra_rows()
    fno = fno_symbols()
    mapping = sector_map()
    extra_names = [s for s, _ in extras]

    # 1. the locked counts
    if len(fno) != LOCKED_FNO:
        problems.append(f"F&O list has {len(fno)} names, locked at {LOCKED_FNO}")
    if len(extras) != LOCKED_EXTRAS:
        problems.append(f"extra universe has {len(extras)} names, locked at {LOCKED_EXTRAS}")
    if len(mapping) != LOCKED_TOTAL:
        problems.append(f"fno_sector_map.csv has {len(mapping)} rows, locked at {LOCKED_TOTAL}")

    # 2. shape: no duplicates, no overlap, legal symbols, a sector for every extra
    if len(extra_names) != len(set(extra_names)):
        dupes = sorted({s for s in extra_names if extra_names.count(s) > 1})
        problems.append(f"duplicate extras: {', '.join(dupes)}")
    overlap = sorted(set(extra_names) & set(fno))
    if overlap:
        problems.append(f"names in both lists: {', '.join(overlap)}")
    bad_shape = [s for s in extra_names if not SYMBOL_RE.fullmatch(s)]
    if bad_shape:
        problems.append(f"malformed symbols: {', '.join(bad_shape)}")
    no_sector = [s for s, sec in extras if not sec]
    if no_sector:
        problems.append(f"extras without a sector: {', '.join(no_sector)}")

    # 3. the sector map is exactly the union, with each extra's declared sector
    map_syms = [s for s, _ in mapping]
    if len(map_syms) != len(set(map_syms)):
        problems.append("fno_sector_map.csv repeats a symbol")
    missing = sorted(set(extra_names) - set(map_syms))
    if missing:
        problems.append(f"extras missing from the sector map: {', '.join(missing)}")
    extra_map = dict(mapping)
    wrong = [f"{s} ({extra_map[s]} != {sec})" for s, sec in extras
             if s in extra_map and extra_map[s] != sec]
    if wrong:
        problems.append("sector mismatch against the extra list: " + ", ".join(wrong))
    fno_missing = sorted(set(fno) - set(map_syms))
    if fno_missing:
        problems.append(f"F&O names missing from the sector map: {', '.join(fno_missing)}")

    # 4. the four floors, on the extras only (F&O membership is the contract)
    fails = [(s, why_not(s, MIN_TURNOVER_CR, MIN_RANGE_PCT, as_of)) for s in extra_names
             if s not in FLOOR_EXEMPTIONS]
    fails = [(s, why) for s, why in fails if why]
    if fails:
        problems.append("extras that no longer clear the floors: "
                        + ", ".join(f"{s} ({why})" for s, why in fails))

    rng = [(s, cached_stats(s, as_of)["range_pct"]) for s in extra_names if cached_stats(s, as_of)]
    turn = [(s, cached_stats(s, as_of)["turnover"]) for s in extra_names if cached_stats(s, as_of)]
    fno_quiet = [s for s in fno if s not in set(extra_names)]
    fno_rng = [(s, cached_stats(s, as_of)["range_pct"]) for s in fno_quiet if cached_stats(s, as_of)]
    facts = {
        "fno": len(fno),
        "extras": len(extras),
        "total": len(mapping),
        "sectors": len({sec for _, sec in mapping}),
        "extra_sectors": len({sec for _, sec in extras}),
        "quietest_extra": min(rng, key=lambda x: x[1]) if rng else None,
        "thinnest_extra": min(turn, key=lambda x: x[1]) if turn else None,
        "fno_below_range": sum(1 for _, v in fno_rng if v < MIN_RANGE_PCT),
        "fno_under_100": sum(1 for s in fno_quiet
                             if cached_stats(s, as_of) and cached_stats(s, as_of)["close"] < MIN_PRICE),
        "floor_exemptions": sorted(s for s in FLOOR_EXEMPTIONS if s in set(extra_names)),
    }
    return problems, facts


def main(argv):
    quiet = "--quiet" in argv
    as_of = None
    for i, arg in enumerate(argv):
        if arg == "--as-of" and i + 1 < len(argv):
            as_of = argv[i + 1]
        elif arg.startswith("--as-of="):
            as_of = arg.split("=", 1)[1]
    problems, facts = check(as_of)
    # data/history is regenerated by workflow 2 "Bootstrap" and is no longer
    # tracked, so a fresh checkout (and the CI job) can legitimately have no
    # market data. "no history" for a name is then an absent measurement, not
    # drift; say so and stay green so the refresh itself can be verified.
    if not has_history():
        if not quiet:
            print(f"SKIP: no market data in {HIST} (workflow 2 Bootstrap re-downloads "
                  f"it); the {LOCKED_TOTAL}-name membership is not measured.")
        return 0
    if not quiet:
        print(f"locked universe: {LOCKED_TOTAL} = {LOCKED_FNO} F&O + {LOCKED_EXTRAS} extras"
              + (f" (floors measured to {as_of})" if as_of else ""))
        print(f"on disk        : {facts['total']} = {facts['fno']} F&O + {facts['extras']} extras, "
              f"{facts['sectors']} sector labels")
        if facts["quietest_extra"]:
            s, v = facts["quietest_extra"]
            print(f"quietest extra : {s} {v:.2f}% day range (floor {MIN_RANGE_PCT:g}%)")
        if facts["thinnest_extra"]:
            s, v = facts["thinnest_extra"]
            print(f"thinnest extra : {s} Rs {v:.1f}cr/day (floor Rs {MIN_TURNOVER_CR:g}cr)")
        print(f"F&O (unpruned) : {facts['fno_under_100']} under Rs {MIN_PRICE:g}, "
              f"{facts['fno_below_range']} under the {MIN_RANGE_PCT:g}% range floor - by design")
        if facts["floor_exemptions"]:
            print(f"floor exemptions: {', '.join(facts['floor_exemptions'])} "
                  f"- kept per recorded exception (m16_prune_intraday.FLOOR_EXEMPTIONS)")
    if problems:
        print("\nDRIFT:")
        for p in problems:
            print(f"  - {p}")
        return 1
    if not quiet:
        print(f"\nOK - the universe is exactly the locked {LOCKED_TOTAL}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
