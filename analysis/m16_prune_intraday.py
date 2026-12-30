"""Prune the scan-only universe of names that cannot be day-traded.

Intraday friendly means three things, all measured on the 5-minute history cache
(`data/history/<SYMBOL>.csv`, last 20 sessions):

  1. it has history at all - without a prior day it can never seed;
  2. it turns over at least Rs 10cr a day - below that a normal retail clip is a
     visible part of the tape and the fill is not the price the alert quotes;
  3. its average day range (high-low over close) is at least 2.5% - a name that
     cannot travel 2.5% in a session cannot clear the target plus the noise.

Only the scan-only (non-F&O) universe is pruned: F&O membership is the contract,
not a preference, so the 224 are never cut - measured on 30-Nov, 81 of the then-210
F&O names would have failed the range floor (ONGC 1.54%, LT 1.77%) and 9 traded
under Rs 100 by design. The dry run prints them.

Names in FLOOR_EXEMPTIONS are kept deliberately despite breaking a freeze
criterion; the dry run prints them as exempt so the exception stays visible
instead of looking like an oversight.

The universe is locked at 361 = 224 F&O + 137 extras; `analysis/m16_verify_universe.py`
re-checks that lock (counts, union, floors) and exits non-zero on any drift.

Usage:
    python3 analysis/m16_prune_intraday.py                    # dry run, prints the cuts
    python3 analysis/m16_prune_intraday.py --apply            # rewrite the two CSV files
    python3 analysis/m16_prune_intraday.py --min-range 1.5    # override the 2.5% floor
    python3 analysis/m16_prune_intraday.py --min-turnover 20  # override the Rs 10cr floor

Idempotent: a pruned name is simply gone, so a second run finds nothing to cut.
"""
from __future__ import annotations

import csv
import os
import statistics as st
import sys
from collections import defaultdict

MIN_TURNOVER_CR = 10.0
MIN_RANGE_PCT = 2.5
SESSIONS = 20
HIST = "data/history"
EXTRA = "m16_extra_universe.csv"
SECTOR_MAP = "fno_sector_map.csv"
FNO = "fno_universe.csv"

# Formal floor exemptions (owner instruction, 2026-12-30 universe update).
# INOXWIND left F&O effective 30-Dec-2026 and was moved into the non-F&O scan
# list like every other removed name. At ~Rs 49.50 (29-Dec) it breaks the
# extras' Rs 100 price criterion; it passes the codified floors on the last
# in-repo measurement (30-Nov volume report: Rs 92.6cr/day turnover, 4.27%
# day range). why_not() does not measure price, so this exemption is the
# record that keeps the name out of cut lists if a price floor is ever
# codified here - remove the entry, and the name, together.
FLOOR_EXEMPTIONS = {
    "INOXWIND": "kept in non-F&O scan per owner instruction 2026-12-30; "
                "~Rs 49.50 breaks the Rs 100 price criterion",
}


def rows_of(path):
    out = []
    for line in open(path):
        raw = line.split("#", 1)[0].strip()
        if not raw or raw.lower().startswith("symbol"):
            continue
        parts = [p.strip() for p in raw.split(",")]
        out.append(parts)
    return out


def stats(symbol, until=None):
    """20-session means for one symbol; `until` freezes the window at a past day.

    The floors are rolling means, so they move under a frozen list every session.
    `until="YYYY-MM-DD"` reproduces the measurement taken when the universe was
    frozen (used by the verifier's lock-date mode and by the test suite), while the
    default measures the live window for the prune decision.
    """
    path = os.path.join(HIST, symbol + ".csv")
    if not os.path.exists(path):
        return None
    high, low, close, vol = defaultdict(float), defaultdict(lambda: float("inf")), {}, defaultdict(float)
    with open(path) as fh:
        for row in csv.DictReader(fh):
            day = row["dt"][:10]
            if until and day > until:
                continue
            high[day] = max(high[day], float(row["high"]))
            low[day] = min(low[day], float(row["low"]))
            close[day] = float(row["close"])
            vol[day] += float(row["volume"])
    days = sorted(high)
    if not days:
        return None
    recent = days[-SESSIONS:]
    mean_vol = st.mean(vol[d] for d in recent)
    last_close = close[days[-1]]
    ranges = [(high[d] - low[d]) / close[d] * 100 for d in recent if close[d]]
    return dict(turnover=mean_vol * last_close / 1e7, mean_vol=mean_vol, close=last_close,
                range_pct=st.mean(ranges), sessions=len(days))


def why_not(symbol, min_turnover=None, min_range=None, until=None):
    min_turnover = MIN_TURNOVER_CR if min_turnover is None else min_turnover
    min_range = MIN_RANGE_PCT if min_range is None else min_range
    s = stats(symbol, until)
    if s is None:
        return "no history"
    if s["turnover"] < min_turnover:
        return f"Rs {s['turnover']:.2f}cr/day < Rs {min_turnover:.0f}cr"
    if s["range_pct"] < min_range:
        return f"day range {s['range_pct']:.2f}% < {min_range:.1f}%"
    return None


def flag(argv, name, default):
    for i, arg in enumerate(argv):
        if arg == name and i + 1 < len(argv):
            return float(argv[i + 1])
        if arg.startswith(name + "="):
            return float(arg.split("=", 1)[1])
    return default


def text(argv, name, default=None):
    for i, arg in enumerate(argv):
        if arg == name and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith(name + "="):
            return arg.split("=", 1)[1]
    return default


def main(argv):
    apply = "--apply" in argv
    min_turnover = flag(argv, "--min-turnover", MIN_TURNOVER_CR)
    min_range = flag(argv, "--min-range", MIN_RANGE_PCT)
    as_of = text(argv, "--as-of")
    extras = rows_of(EXTRA)
    cuts = [(r[0], r[1] if len(r) > 1 else "", why_not(r[0], min_turnover, min_range, as_of))
            for r in extras]
    cuts = [c for c in cuts if c[2] and c[0] not in FLOOR_EXEMPTIONS]

    fno_fail = [s for s, *_ in rows_of(FNO) if why_not(s, min_turnover, min_range, as_of)]
    print(f"floors: Rs {min_turnover:g}cr/day turnover, {min_range:g}% day range"
          + (f", measured to {as_of}" if as_of else ""))
    print(f"extra universe: {len(extras)} names, {len(cuts)} not intraday friendly")
    print(f"F&O universe: {len(rows_of(FNO))} names, {len(fno_fail)} fail the same test "
          "(left alone - F&O membership is the contract)" + (f": {', '.join(fno_fail[:12])}"
                                                             f"{' ...' if len(fno_fail) > 12 else ''}" if fno_fail else ""))
    for sym, sec, why in sorted(cuts, key=lambda c: c[0]):
        print(f"  drop {sym:<12} {sec:<12} {why}")
    for r in extras:
        if r[0] in FLOOR_EXEMPTIONS:
            print(f"  exempt {r[0]:<12} {(r[1] if len(r) > 1 else ''):<12} kept - {FLOOR_EXEMPTIONS[r[0]]}")

    if not cuts:
        print("nothing to prune")
        return 0
    if not apply:
        print("\ndry run - re-run with --apply to rewrite", EXTRA, "and", SECTOR_MAP)
        return 0

    gone = {c[0] for c in cuts}
    keep_lines = []
    for line in open(EXTRA).read().splitlines():
        raw = line.split("#", 1)[0].strip()
        if raw and not raw.lower().startswith("symbol") and raw.split(",")[0].strip() in gone:
            continue
        keep_lines.append(line)
    open(EXTRA, "w").write("\n".join(keep_lines) + "\n")

    map_lines = open(SECTOR_MAP).read().splitlines()
    kept = [map_lines[0]] + [l for l in map_lines[1:] if l.strip() and l.split(",")[0].strip() not in gone]
    open(SECTOR_MAP, "w").write("\n".join(kept) + "\n")
    print(f"removed {len(gone)} names: extra universe {len(rows_of(EXTRA))}, "
          f"sector map {len(kept) - 1}, scan universe {len(rows_of(FNO)) + len(rows_of(EXTRA))}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
