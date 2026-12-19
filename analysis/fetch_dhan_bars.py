#!/usr/bin/env python3
"""Fetch authoritative Dhan 5-min bars for given sessions (read-only probe).

#167 root cause #1: Yahoo's intraday aggregation diverges from the broker the
charts use. Sessions recorded before #167 (e.g. 2026-12-17) carry Yahoo bars
that flip structures the chart never drew — BAJAJHLDNG 12-17 14:20: Yahoo
high 11687 vs the broker chart's 11694, a 6-point miss that locks the
internal resistance at ~1169x and steals the 10:15 CHoCH+ breakout.

This prints what the broker printed and writes
analysis/data/dhan/dhan_bars_<date>.json ({symbol: [{dt,open,high,low,
close,volume}, ...]}, dt = IST ISO matching the audit bar keys) so the
offline backtest can overlay broker bars over the recorded Yahoo ones.

Read-only: no state writes, no bot messages, no trades. DHAN_TOKEN and
dhan_security_ids.csv must be present (GitHub Actions provides both).

Run:
  python analysis/fetch_dhan_bars.py                     # default 5 sessions
  python analysis/fetch_dhan_bars.py --dates 2026-12-17 --symbols BAJAJHLDNG
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import dhan_ids          # noqa: E402
import feeds             # noqa: E402

DAYS = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
OUT_DIR = ROOT / "analysis" / "data" / "dhan"
WORKERS = 4
RETRIES = 3


def fno_symbols():
    """F&O universe from the tracked csv (no live_runner import side effects)."""
    fp = ROOT / "fno_universe.csv"
    out = []
    with fp.open(encoding="utf-8") as fh:
        header = fh.readline()
        col = 0 if "symbol" not in header.lower() else header.lower().split(",").index("symbol")
        for line in fh:
            parts = line.strip().split(",")
            if parts and parts[col]:
                out.append(parts[col])
    return out


def fetch_one(sid, sym, date):
    frm, to = f"{date} 09:15:00", f"{date} 15:30:00"
    last = None
    for attempt in range(RETRIES):
        try:
            df = feeds.fetch_bars_dhan(sid, frm, to, "5")
            if df is None or getattr(df, "empty", True):
                last = "empty response"
            else:
                rows = []
                for _, r in df.iterrows():
                    rows.append(dict(
                        dt=r["dt"].isoformat(),
                        open=float(r["open"]), high=float(r["high"]),
                        low=float(r["low"]), close=float(r["close"]),
                        volume=float(r.get("volume", 0) or 0)))
                return sym, rows, None
        except Exception as exc:
            last = f"{type(exc).__name__}: {exc}"
        time.sleep(1.0 + attempt)
    return sym, None, last


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dates", nargs="+", default=list(DAYS))
    ap.add_argument("--symbols", nargs="*", default=None,
                    help="default: F&O universe ∩ Dhan id map")
    args = ap.parse_args()

    if not feeds.dhan_ok():
        print("::error title=Dhan fetch::DHAN_TOKEN not set — cannot reach the "
              "broker feed (repo secret missing or not passed to this job)")
        print("FATAL: DHAN_TOKEN not set — cannot reach the broker feed")
        return 2
    sids = dhan_ids.load(str(ROOT / dhan_ids.MAP_FILE))
    wanted = args.symbols or fno_symbols()
    symbols = [s for s in wanted if s in sids]
    missing_sid = sorted(set(wanted) - set(symbols))
    print(f"DHAN_TOKEN present ({len(os.environ['DHAN_TOKEN'])} chars) · "
          f"dates={args.dates} · symbols={len(symbols)} with ids"
          + (f" · no id: {missing_sid[:10]}{'...' if len(missing_sid) > 10 else ''}"
             if missing_sid else ""))

    jobs = [(sids[s], s, d) for d in args.dates for s in symbols]
    results = {d: {} for d in args.dates}
    failed = []
    done = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(fetch_one, sid, s, d): (s, d)
                for sid, s, d in jobs}
        for fut in as_completed(futs):
            sym, rows, err = fut.result()
            _s, d = futs[fut]
            done += 1
            if err is None:
                results[d][sym] = rows
            else:
                failed.append((d, sym, err))
            if done % 50 == 0:
                print(f"  {done}/{len(jobs)} fetched", flush=True)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for d in args.dates:
        fp = OUT_DIR / f"dhan_bars_{d}.json"
        fp.write_text(json.dumps(results[d]), encoding="utf-8")
        print(f"{d}: {len(results[d])} symbols -> {fp.relative_to(ROOT)}")
    if failed:
        print(f"FAILED {len(failed)}:")
        for d, s, e in failed[:25]:
            print(f"  {d} {s}: {e}")
        got = sum(len(v) for v in results.values())
        if got == 0:
            print(f"::error title=Dhan fetch::every call failed "
                  f"({len(failed)} jobs); first: {failed[0][2]}")
        else:
            print(f"::warning title=Dhan fetch::{len(failed)} of {len(jobs)} "
                  f"jobs failed; partial overlay only ({got} symbol-sessions kept)")
    stats = feeds.feed_stats()
    print(f"feed stats: {stats}")

    # verification line for the known divergence (BAJAJHLDNG 12-17 14:20)
    for d in args.dates:
        bars = results[d].get("BAJAJHLDNG")
        if bars:
            for r in bars:
                if r["dt"][11:16] in {"14:05", "14:10", "14:15", "14:20",
                                      "14:25", "14:30"} and r["dt"][:10] == d:
                    print(f"  BAJAJHLDNG {r['dt']}: H{r['high']:.2f} "
                          f"L{r['low']:.2f} C{r['close']:.2f}")
    return 1 if failed and not any(results.values()) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # never fail silently: CI logs are hard to reach
        print(f"::error title=Dhan fetch::{type(exc).__name__}: {exc}")
        raise
