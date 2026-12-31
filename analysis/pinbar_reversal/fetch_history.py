#!/usr/bin/env python3
"""Download 5-minute NSE session bars for pin-bar backtesting via the repo's Yahoo feed.

Writes one `<SYMBOL>.csv` (dt,open,high,low,close,volume) per symbol into --out.
Uses `feeds.fetch_bars_yahoo()` so the cookie/crumb handshake, 429 handling and
IST timezone conversion are identical to the live runners.

Usage:
  python analysis/pinbar_reversal/fetch_history.py --out data/history
  python analysis/pinbar_reversal/fetch_history.py --out ... --range 1mo --symbols RELIANCE,APLLTD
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

DEFAULT_SYMBOLS = [
    "APLLTD", "RELIANCE", "ICICIBANK", "HDFCBANK", "SBIN", "AXISBANK", "KOTAKBANK",
    "INDUSINDBK", "BANKBARODA", "PNB", "CANBK", "FEDERALBNK", "BANDHANBNK", "AUBANK",
    "TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "LTIM", "TATAELXSI", "PERSISTENT",
    "HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA", "DABUR", "GODREJCP", "COLPAL", "MARICO",
    "BHARTIARTL", "TATAMOTORS", "M&M", "MARUTI", "EICHERMOT", "HEROMOTOCO", "TITAN",
    "BAJFINANCE", "BAJAJFINSV", "BAJAJ-AUTO", "LT", "ULTRACEMCO", "GRASIM", "AMBUJACEM",
    "SUNPHARMA", "CIPLA", "DRREDDY", "ALKEM", "AUROPHARMA", "LUPIN", "ZYDUSLIFE", "APOLLOHOSP",
    "ADANIENT", "ADANIPORTS", "ASIANPAINT", "BERGEPAINT", "PIDILITIND", "UPL", "TATACHEM",
    "HINDALCO", "JSWSTEEL", "TATASTEEL", "NTPC", "POWERGRID", "ONGC", "BPCL", "GAIL",
    "COALINDIA", "VEDL", "BEL", "HAL", "VOLTAS", "CROMPTON", "DALBHARAT", "IRCTC",
]


def fetch_one(symbol: str, rng: str, out: Path, retries: int = 4) -> int:
    for attempt in range(retries):
        try:
            df = feeds.fetch_bars_yahoo(symbol, rng=rng, interval="5m", raise_errors=True)
        except Exception as e:
            wait = getattr(e, "retry_after", None) or min(2 ** attempt, 12)
            print(f"{symbol}: attempt {attempt + 1} failed ({e}); sleep {wait}s", flush=True)
            time.sleep(float(wait))
            continue
        if df is None or df.empty:
            print(f"{symbol}: empty response", flush=True)
            return 0
        df = df.dropna(subset=["open", "high", "low", "close"])
        df = df[df["volume"].fillna(0) > 0]
        if df.empty:
            return 0
        target = out / f"{symbol}.csv"
        with target.open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["dt", "open", "high", "low", "close", "volume"])
            for r in df.itertuples(index=False):
                w.writerow([r.dt.isoformat(), round(float(r.open), 2), round(float(r.high), 2),
                            round(float(r.low), 2), round(float(r.close), 2), int(r.volume)])
        days = len({str(x)[:10] for x in df["dt"]})
        print(f"{symbol}: {len(df)} bars over {days} sessions", flush=True)
        return days
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="analysis/pinbar_reversal/history")
    ap.add_argument("--range", default="2mo", help="Yahoo range (5m granularity supports up to 60d)")
    ap.add_argument("--symbols", default="", help="comma-separated override")
    ap.add_argument("--sleep", type=float, default=0.25)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    syms = [s.strip() for s in a.symbols.split(",") if s.strip()] or DEFAULT_SYMBOLS
    total = 0
    for s in syms:
        total += fetch_one(s, a.range, out)
        time.sleep(a.sleep)
    print(f"DONE: {len(syms)} symbols, {total} symbol-sessions -> {out}", flush=True)


if __name__ == "__main__":
    main()
