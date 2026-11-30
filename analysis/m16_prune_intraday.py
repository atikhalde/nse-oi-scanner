"""Prune the scan-only universe of names that cannot be day-traded.

Intraday friendly means three things, all measured on the 5-minute history cache
(`data/history/<SYMBOL>.csv`, last 20 sessions):

  1. it has history at all - without a prior day it can never seed;
  2. it turns over at least Rs 10cr a day - below that a normal retail clip is a
     visible part of the tape and the fill is not the price the alert quotes;
  3. its average day range (high-low over close) is at least 1.0% - a name that
     only travels 0.6% a day cannot reach the 1% target before the stop.

Only the scan-only (non-F&O) universe is pruned: F&O membership is the contract,
not a preference, and all 210 already clear both floors (checked, printed).

Usage:
    python3 analysis/m16_prune_intraday.py            # dry run, prints the cuts
    python3 analysis/m16_prune_intraday.py --apply    # rewrite the two CSV files

Idempotent: a pruned name is simply gone, so a second run finds nothing to cut.
"""
from __future__ import annotations

import csv
import os
import statistics as st
import sys
from collections import defaultdict

MIN_TURNOVER_CR = 10.0
MIN_RANGE_PCT = 1.0
SESSIONS = 20
HIST = "data/history"
EXTRA = "m16_extra_universe.csv"
SECTOR_MAP = "fno_sector_map.csv"
FNO = "fno_universe.csv"


def rows_of(path):
    out = []
    for line in open(path):
        raw = line.split("#", 1)[0].strip()
        if not raw or raw.lower().startswith("symbol"):
            continue
        parts = [p.strip() for p in raw.split(",")]
        out.append(parts)
    return out


def stats(symbol):
    path = os.path.join(HIST, symbol + ".csv")
    if not os.path.exists(path):
        return None
    high, low, close, vol = defaultdict(float), defaultdict(lambda: float("inf")), {}, defaultdict(float)
    with open(path) as fh:
        for row in csv.DictReader(fh):
            day = row["dt"][:10]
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


def why_not(symbol):
    s = stats(symbol)
    if s is None:
        return "no history"
    if s["turnover"] < MIN_TURNOVER_CR:
        return f"Rs {s['turnover']:.2f}cr/day < Rs {MIN_TURNOVER_CR:.0f}cr"
    if s["range_pct"] < MIN_RANGE_PCT:
        return f"day range {s['range_pct']:.2f}% < {MIN_RANGE_PCT:.1f}%"
    return None


def main(argv):
    apply = "--apply" in argv
    extras = rows_of(EXTRA)
    cuts = [(r[0], r[1] if len(r) > 1 else "", why_not(r[0])) for r in extras]
    cuts = [c for c in cuts if c[2]]

    fno_fail = [s for s, *_ in rows_of(FNO) if why_not(s)]
    print(f"extra universe: {len(extras)} names, {len(cuts)} not intraday friendly")
    print(f"F&O universe: {len(rows_of(FNO))} names, {len(fno_fail)} would fail the same test"
          + (f": {fno_fail}" if fno_fail else " (all clear it)"))
    for sym, sec, why in sorted(cuts, key=lambda c: c[0]):
        print(f"  drop {sym:<12} {sec:<12} {why}")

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
