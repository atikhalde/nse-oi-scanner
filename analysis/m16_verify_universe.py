"""Verify that the scan universe is exactly the locked 349 = 210 F&O + 139 extras.

One command answers "is the universe still what we froze?" and fails loudly if any
of the four files drift apart:

    m16_extra_universe.csv     139 extras, each with its sector
    fno_universe.csv           210 F&O names (contract-driven, never pruned)
    fno_sector_map.csv         349 rows - the union, grouped by sector
    data/history/<SYMBOL>.csv  committed history to seed from

It re-runs the four membership floors on the extras with the same code the pruner
uses (price >= Rs 100, turnover >= Rs 10cr/day, day range >= 2.5%, history
present), so a name that goes quiet is caught even when nobody prunes.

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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from m16_prune_intraday import (  # noqa: E402
    EXTRA,
    FNO,
    MIN_RANGE_PCT,
    MIN_TURNOVER_CR,
    SECTOR_MAP,
    rows_of,
    stats,
    why_not,
)

_STATS = {}


def cached_stats(symbol):
    """stats() memoised - the verifier walks the same 349 symbols three times."""
    if symbol not in _STATS:
        _STATS[symbol] = stats(symbol)
    return _STATS[symbol]


LOCKED_FNO = 210
LOCKED_EXTRAS = 139
LOCKED_TOTAL = LOCKED_FNO + LOCKED_EXTRAS      # 349
MIN_PRICE = 100.0
SYMBOL_RE = re.compile(r"[A-Z0-9&-]{2,20}")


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


def check():
    """Return (problems, facts). `problems` empty means the universe is locked."""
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
    fails = [(s, why_not(s, MIN_TURNOVER_CR, MIN_RANGE_PCT)) for s in extra_names]
    fails = [(s, why) for s, why in fails if why]
    if fails:
        problems.append("extras that no longer clear the floors: "
                        + ", ".join(f"{s} ({why})" for s, why in fails))

    rng = [(s, cached_stats(s)["range_pct"]) for s in extra_names if cached_stats(s)]
    turn = [(s, cached_stats(s)["turnover"]) for s in extra_names if cached_stats(s)]
    fno_quiet = [s for s in fno if s not in set(extra_names)]
    fno_rng = [(s, cached_stats(s)["range_pct"]) for s in fno_quiet if cached_stats(s)]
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
                             if cached_stats(s) and cached_stats(s)["close"] < MIN_PRICE),
    }
    return problems, facts


def main(argv):
    quiet = "--quiet" in argv
    problems, facts = check()
    if not quiet:
        print(f"locked universe: {LOCKED_TOTAL} = {LOCKED_FNO} F&O + {LOCKED_EXTRAS} extras")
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
    if problems:
        print("\nDRIFT:")
        for p in problems:
            print(f"  - {p}")
        return 1
    if not quiet:
        print("\nOK - the universe is exactly the locked 349.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
