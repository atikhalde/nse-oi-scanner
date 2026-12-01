"""Why a 09:45 label can miss, and what a near-miss tolerance would have done.

    python analysis/m16_near_miss.py

`momentum_bos` alerts a final label's own bar only when its CLOSE is beyond the
prior swing high (BUY) / low (SELL) inside the session. POWERINDIA on 01-Dec
closed 32,345 against a prior six-bar high of 32,350 — five points short — and
then had to wait for a new peak, a pullback and a break at 11:55.

This script takes every final label of the archived sessions, measures how far
its close was from that swing level, and follows what happened afterwards. The
question it answers: are the bars that just miss worth alerting, or is the strict
close-beyond-the-level rule filtering noise?
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import m16_edge as E  # noqa: E402

DAYS = ["2026-11-27", "2026-11-30", "2026-12-01"]
MIN_BARS = 6


def label_rows(state, frames):
    rows = []
    for row in state.get("signal_audit") or []:
        if row.get("reason") != "tracked final label":
            continue
        symbol = row.get("symbol")
        frame = frames.get(symbol)
        if frame is None:
            continue
        bar = pd.Timestamp(row["bar"])
        session = frame[frame["dt"].dt.date == bar.date()]
        upto = session[session["dt"] <= bar]
        prior = upto[upto["dt"] < bar]
        if len(prior) < MIN_BARS or upto.empty:
            continue
        sign = 1 if str(row.get("signal", "")).upper().startswith("BUY") else -1
        level = float(prior["high"].max()) if sign > 0 else float(prior["low"].min())
        close = float(upto["close"].iloc[-1])
        gap = (close / level - 1) * 100 * sign
        high_low_side = float(upto["high"].iloc[-1]) if sign > 0 else float(upto["low"].iloc[-1])
        touched = ((high_low_side / level - 1) * 100 * sign) > 0
        after = frame[frame["dt"] > bar]
        if after.empty:
            continue
        moves = ((after["close"] / close - 1) * 100 * sign).to_numpy()
        high = ((after["high"] / close - 1) * 100 * sign).to_numpy()
        low = ((after["low"] / close - 1) * 100 * sign).to_numpy()
        stop = next((i for i, v in enumerate(low) if v <= -0.75), None)
        pnl_stop = -0.75 if stop is not None else float(moves[-1])
        rows.append(dict(date=str(bar.date()), bar=bar, time=bar.strftime("%H:%M"), symbol=symbol,
                         side="BUY" if sign > 0 else "SELL", signal=row.get("signal"),
                         bars_elapsed=len(upto), level=level, close=close, gap_pct=gap,
                         touched=touched, mfe=float(np.max(high)), mae=float(np.min(low)),
                         last=float(moves[-1]), pnl_stop=pnl_stop))
    return pd.DataFrame(rows)


def summarise(frame, label):
    if frame.empty:
        print(f"  {label}: none")
        return
    print(f"  {label:34s} n={len(frame):3d}  mean last {frame['last'].mean():+.2f}%  "
          f"median {frame['last'].median():+.2f}%  mean MFE {frame['mfe'].mean():+.2f}%  "
          f"mean MAE {frame['mae'].mean():+.2f}%  with -0.75% stop {frame['pnl_stop'].mean():+.2f}%  "
          f"up {100 * (frame['last'] > 0).mean():.0f}%")


def main():
    allrows = []
    for day in DAYS:
        state = E.load_state(pathlib.Path("analysis/data") / day / f"activity_M16_{day}.txt")
        frames = E.bar_frames(state)
        part = label_rows(state, frames)
        part["session"] = day
        allrows.append(part)
    rows = pd.concat(allrows, ignore_index=True)
    print(f"final labels examined: {len(rows)} across {len(DAYS)} sessions\n")

    bins = [-99, -1.0, -0.3, -0.1, 0, 99]
    labels = ["missed by >1%", "missed 0.3-1%", "missed 0.1-0.3%", "missed <0.1%", "closed beyond it"]
    rows["bucket"] = pd.cut(rows["gap_pct"], bins, labels=labels)
    print("### how far the label bar's close was from the swing level")
    for name, group in rows.groupby("bucket", observed=True):
        summarise(group, str(name))

    print("\n### the near misses (closed short but traded through the level intrabar)")
    near = rows[(rows["gap_pct"] <= 0) & (rows["gap_pct"] > -0.1)]
    summarise(near, "closed within 0.1% below")
    print(f"    touched the level with the wick: {int(near['touched'].sum())} of {len(near)}")
    summarise(near[near["touched"]], "  ...and traded through it")
    summarise(near[~near["touched"]], "  ...but never traded through")

    print("\n### would the earlier entry have been better? POWERINDIA today, side by side")
    power = rows[(rows["symbol"] == "POWERINDIA") & (rows["date"] == "2026-12-01")]
    if len(power):
        r = power.iloc[0]
        print(f"    label 09:45 close {r['close']:,.0f} vs prior six-bar high {r['level']:,.0f} "
              f"-> gap {r['gap_pct']:+.3f}% (bar high traded {-r['gap_pct']:+.3f}% through it)")
        print(f"    label entry 09:45: MFE {r['mfe']:+.2f}%  MAE {r['mae']:+.2f}%  close {r['last']:+.2f}%")
        print(f"    actual alert 11:55 at 32,665: close +2.20%  (the label entry is "
              f"{r['last'] - 2.20:+.2f}% better)")

    print("\n### the same test for the SELL side")
    for side in ("BUY", "SELL"):
        sub = rows[(rows["side"] == side) & (rows["gap_pct"] <= 0) & (rows["gap_pct"] > -0.1)]
        summarise(sub, f"{side} near misses")

    print("\n### by session")
    for session, group in rows.groupby("session"):
        summarise(group[group["gap_pct"] <= 0], f"{session} misses")
        summarise(group[group["gap_pct"] > 0], f"{session} fired")

    rows.to_csv("analysis/m16-near-miss-labels.csv", index=False)
    print("\nwrote analysis/m16-near-miss-labels.csv")


if __name__ == "__main__":
    main()
