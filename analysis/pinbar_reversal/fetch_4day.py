#!/usr/bin/env python3
"""Download 5m OHLCV for 2026-12-28..2026-12-31 into analysis/pinbar_reversal/history_4d.

Uses the repo's canonical feeds.fetch_bars_yahoo() (cookie/crumb + host fallback).
Intended to run on a GitHub Actions runner, where Yahoo is reachable.

    python analysis/pinbar_reversal/fetch_4day.py --out analysis/pinbar_reversal/history_4d
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import feeds  # noqa: E402

FIRST = "2026-12-28"
LAST = "2026-12-31"


def symbols_from_csv(path: Path) -> list[str]:
    with path.open(newline="") as fh:
        return sorted({row["symbol"].strip().upper() for row in csv.DictReader(fh) if row.get("symbol")})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="analysis/pinbar_reversal/history_4d")
    ap.add_argument("--universe", default="fno_universe.csv")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--sleep", type=float, default=0.35)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    syms = symbols_from_csv(ROOT / a.universe)
    if a.limit:
        syms = syms[:a.limit]
    ok = 0
    for n, sym in enumerate(syms, 1):
        dest = out / f"{sym}.csv"
        try:
            df = feeds.fetch_bars_yahoo(sym, rng="5d", interval="5m", log=lambda *args: None)
            if df is None or df.empty:
                print(f"[{n}/{len(syms)}] {sym}: no data")
                continue
            df = df[(df["dt"].dt.strftime("%Y-%m-%d") >= FIRST)
                    & (df["dt"].dt.strftime("%Y-%m-%d") <= LAST)]
            if df.empty:
                print(f"[{n}/{len(syms)}] {sym}: no rows in window")
                continue
            df.to_csv(dest, index=False)
            ok += 1
            if n % 25 == 0 or n == len(syms):
                print(f"[{n}/{len(syms)}] ok={ok} last={sym} ({len(df)} bars)")
        except Exception as e:
            print(f"[{n}/{len(syms)}] {sym}: ERROR {type(e).__name__}: {e}")
        time.sleep(a.sleep)
    print(f"FETCH_4DAY_RESULT ok={ok}/{len(syms)} out={out}")


if __name__ == "__main__":
    main()
