#!/usr/bin/env python3
"""Repair zero-volume 09:15 bars in history_4d (28-30 Dec 2026) from 1m bars.

Yahoo's chart API returns Volume=0 for the first bar of every completed
session, so the 5m files fetched with rng="5d" are missing the opening
5 minutes of volume. That biases anchored VWAP (and drops the bar from
EMA seeding in backtest.py). The repo's canonical repair
(nse_scanner/data.py `patch_zero_volume`) copies the volume from
1m-aggregated 5m bars onto zero-volume 5m bars; this script applies the
same repair on disk for 2026-12-28..30 (31 Dec was fetched intraday and
already carries opening volume).

Intended to run on a GitHub Actions runner, where Yahoo is reachable:

    python analysis/pinbar_reversal/fetch_1m_repair.py \
        --universe fno_universe.csv --data analysis/pinbar_reversal/history_4d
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

REPAIR_DATES = {"2026-12-28", "2026-12-29", "2026-12-30"}
EXTRA_SYMBOLS = ["APLLTD"]


def symbols_from_csv(path: Path) -> list[str]:
    with path.open(newline="") as fh:
        syms = sorted({row["symbol"].strip().upper()
                       for row in csv.DictReader(fh) if row.get("symbol")})
    for s in EXTRA_SYMBOLS:
        if s not in syms:
            syms.append(s)
    return syms


def aggregate_1m_to_5m_volumes(df1):
    """Return {timestamp_str: volume} for 5m buckets built from 1m bars."""
    import pandas as pd

    df = df1.copy()
    df["dt"] = pd.to_datetime(df["dt"])
    if df["dt"].dt.tz is None:
        df["dt"] = df["dt"].dt.tz_localize("Asia/Kolkata")
    else:
        df["dt"] = df["dt"].dt.tz_convert("Asia/Kolkata")
    df = df[df["dt"].dt.strftime("%Y-%m-%d").isin(REPAIR_DATES)]
    if df.empty:
        return {}
    bucket = df["dt"].dt.floor("5min")
    vols = df.groupby(bucket)["volume"].sum()
    out = {}
    for ts, v in vols.items():
        key = ts.strftime("%Y-%m-%d %H:%M:%S+05:30")
        out[key] = float(v)
    return out


def patch_file(path: Path, vol_by_ts: dict[str, float]) -> int:
    if not path.exists() or not vol_by_ts:
        return 0
    with path.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
        fields = ["dt", "open", "high", "low", "close", "volume"]
    patched = 0
    for r in rows:
        if r["dt"][:10] not in REPAIR_DATES:
            continue
        try:
            if float(r["volume"]) != 0.0:
                continue
        except (TypeError, ValueError):
            continue
        v = vol_by_ts.get(r["dt"].strip())
        if v and v > 0:
            r["volume"] = str(int(v)) if float(v).is_integer() else str(v)
            patched += 1
    if patched:
        with path.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
    return patched


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="analysis/pinbar_reversal/history_4d")
    ap.add_argument("--universe", default="fno_universe.csv")
    ap.add_argument("--sleep", type=float, default=0.25)
    a = ap.parse_args()
    data_dir = ROOT / a.data
    syms = symbols_from_csv(ROOT / a.universe)
    total_patched = 0
    ok = 0
    for n, sym in enumerate(syms, 1):
        dest = data_dir / f"{sym}.csv"
        try:
            df1 = feeds.fetch_bars_yahoo(sym, rng="5d", interval="1m",
                                         log=lambda *args: None)
            if df1 is None or df1.empty:
                print(f"[{n}/{len(syms)}] {sym}: no 1m data", flush=True)
                continue
            vols = aggregate_1m_to_5m_volumes(df1)
            patched = patch_file(dest, vols)
            total_patched += patched
            ok += 1
            if n % 25 == 0 or n == len(syms):
                print(f"[{n}/{len(syms)}] ok={ok} patched_bars={total_patched} last={sym}",
                      flush=True)
        except Exception as e:
            print(f"[{n}/{len(syms)}] {sym}: ERROR {type(e).__name__}: {e}", flush=True)
        time.sleep(a.sleep)
    print(f"REPAIR_RESULT symbols_ok={ok}/{len(syms)} patched_bars={total_patched}")


if __name__ == "__main__":
    main()
