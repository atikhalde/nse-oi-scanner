#!/usr/bin/env python3
"""Fetch pre-28-Dec 5m bars (EMA warmup) into analysis/pinbar_reversal/history_warmup.

The pin-bar backtest originally reset EMA9/EMA15 at 09:15 each session, but
TradingView-style chart EMAs run continuously across days. To reproduce the
chart's EMA values on 28 Dec, the engine needs the prior session's closes as
warmup (EMA15 seed influence decays to ~0 after one 75-bar session).

This script downloads rng="5d" 5m bars per symbol and keeps only rows dated
before 2026-12-28 (the 24 Dec session; 25 Dec is a holiday, 26-27 weekend).
VWAP is unaffected (it always resets per session and the 28-30 Dec opening
volumes were already repaired by fetch_1m_repair.py).

Intended to run on a GitHub Actions runner, where Yahoo is reachable:

    python analysis/pinbar_reversal/fetch_warmup.py \
        --universe fno_universe.csv --out analysis/pinbar_reversal/history_warmup
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import feeds  # noqa: E402

CUTOFF = "2026-12-28"
EXTRA_SYMBOLS = ["APLLTD"]


def symbols_from_csv(path: Path) -> list[str]:
    with path.open(newline="") as fh:
        syms = sorted({row["symbol"].strip().upper()
                       for row in csv.DictReader(fh) if row.get("symbol")})
    for s in EXTRA_SYMBOLS:
        if s not in syms:
            syms.append(s)
    return syms


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="analysis/pinbar_reversal/history_warmup")
    ap.add_argument("--universe", default="fno_universe.csv")
    ap.add_argument("--sleep", type=float, default=0.3)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    syms = symbols_from_csv(ROOT / a.universe)
    ok = 0
    day_counts: Counter = Counter()
    for n, sym in enumerate(syms, 1):
        try:
            df = feeds.fetch_bars_yahoo(sym, rng="5d", interval="5m",
                                        log=lambda *args: None)
            if df is None or df.empty:
                print(f"[{n}/{len(syms)}] {sym}: no data", flush=True)
                continue
            dates = df["dt"].dt.strftime("%Y-%m-%d")
            df = df[(dates < CUTOFF) & (dates >= "2026-12-20")]
            if df.empty:
                print(f"[{n}/{len(syms)}] {sym}: no pre-28 rows", flush=True)
                continue
            df.to_csv(out / f"{sym}.csv", index=False)
            ok += 1
            day_counts.update(df["dt"].dt.strftime("%Y-%m-%d").tolist())
            if n % 25 == 0 or n == len(syms):
                print(f"[{n}/{len(syms)}] ok={ok} last={sym} ({len(df)} warmup bars) "
                      f"days={dict(sorted(day_counts.items()))}", flush=True)
        except Exception as e:
            print(f"[{n}/{len(syms)}] {sym}: ERROR {type(e).__name__}: {e}", flush=True)
        time.sleep(a.sleep)
    print(f"WARMUP_RESULT ok={ok}/{len(syms)} days={dict(sorted(day_counts.items()))}")


if __name__ == "__main__":
    main()
