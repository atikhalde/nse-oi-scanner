"""Would waiting one to three bars for a confirmation have caught the near misses?

A final label whose bar closes just short of the session's six-bar swing high
(POWERINDIA, 01-Dec: 32,345 against 32,350) cannot use the immediate
direct-BOS path. The tracked-pattern path then waits for a new peak, a pullback
and a break — two hours, in that case. This script tests the cheap alternative:
enter at the first close that clears the level within the next three bars.

    python analysis/m16_near_miss_confirm.py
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
CONFIRM_BARS = 3


def frame_with_dt(state, symbol):
    frame = E.bar_frames(state).get(symbol)
    if frame is None:
        return None
    frame = frame.copy()
    frame["dt"] = pd.to_datetime(frame["dt"], utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    return frame.sort_values("dt").reset_index(drop=True)


def main():
    rows = []
    for day in DAYS:
        state = E.load_state(pathlib.Path("analysis/data") / day / f"activity_M16_{day}.txt")
        frames = {}
        for record in state.get("signal_audit") or []:
            if record.get("reason") != "tracked final label":
                continue
            symbol = record.get("symbol")
            if symbol not in frames:
                frames[symbol] = frame_with_dt(state, symbol)
            frame = frames[symbol]
            if frame is None:
                continue
            bar = pd.Timestamp(record["bar"]).tz_localize(None)
            sign = 1 if "BUY" in str(record.get("signal", "")).upper() else -1
            session = frame[frame["dt"].dt.normalize() == bar.normalize()]
            prior = session[session["dt"] < bar]
            if len(prior) < MIN_BARS:
                continue
            level = float(prior["high"].max()) if sign > 0 else float(prior["low"].min())
            close = float(session.loc[session["dt"] == bar, "close"].iloc[0])
            gap = (close / level - 1) * 100 * sign
            if gap > 0:
                continue                       # this one could alert at its own bar
            after_bar = frame[frame["dt"] > bar].head(CONFIRM_BARS)
            confirm = None
            for _, candle in after_bar.iterrows():
                if (float(candle["close"]) / level - 1) * 100 * sign > 0:
                    confirm = candle
                    break
            row = dict(date=day, symbol=symbol, side="BUY" if sign > 0 else "SELL",
                       time=bar.strftime("%H:%M"), gap_pct=gap, level=level, label_close=close)
            if confirm is None:
                row.update(confirmed=False)
                rows.append(row)
                continue
            entry = float(confirm["close"])
            tail = frame[frame["dt"] > confirm["dt"]]
            if tail.empty:
                row.update(confirmed=False)
                rows.append(row)
                continue
            moves = (tail["close"] / entry - 1) * 100 * sign
            row.update(confirmed=True, entry=entry,
                       confirm_time=confirm["dt"].strftime("%H:%M"),
                       bars_waited=int(((after_bar["dt"] <= confirm["dt"])) .sum()),
                       last=float(moves.iloc[-1]),
                       mfe=float(((tail["high"] / entry - 1) * 100 * sign).max()),
                       mae=float(((tail["low"] / entry - 1) * 100 * sign).min()),
                       label_entry_last=float(((tail["close"] / close - 1) * 100 * sign).iloc[-1]))
            rows.append(row)
    data = pd.DataFrame(rows)
    confirmed = data[data["confirmed"] == True]  # noqa: E712
    print(f"label bars that closed short of their swing level: {len(data)}")
    print(f"  of those, a close cleared the level within {CONFIRM_BARS} bars: {len(confirmed)} "
          f"({100 * len(confirmed) / max(1, len(data)):.0f}%)")
    if len(confirmed):
        print(f"  entering at that confirmation: mean {confirmed['last'].mean():+.2f}%  "
              f"median {confirmed['last'].median():+.2f}%  MFE {confirmed['mfe'].mean():+.2f}%  "
              f"MAE {confirmed['mae'].mean():+.2f}%  up {100 * (confirmed['last'] > 0).mean():.0f}%")
        print(f"  had we entered at the label close instead: mean {confirmed['label_entry_last'].mean():+.2f}%  "
              f"median {confirmed['label_entry_last'].median():+.2f}%")
        for side, group in confirmed.groupby("side"):
            print(f"    {side}: n={len(group)} confirmation {group['last'].mean():+.2f}% "
                  f"(label close {group['label_entry_last'].mean():+.2f}%), up {100 * (group['last'] > 0).mean():.0f}%")
        print("\n  by how many bars we waited:")
        for waited, group in confirmed.groupby("bars_waited"):
            print(f"    {waited} bar(s): n={len(group)} mean {group['last'].mean():+.2f}% "
                  f"up {100 * (group['last'] > 0).mean():.0f}%")
    misses = data[data["confirmed"] != True]  # noqa: E712
    print(f"\n  never confirmed (correctly left alone): {len(misses)}")
    print("\n  POWERINDIA today:")
    print(confirmed[confirmed["symbol"] == "POWERINDIA"][
        ["time", "gap_pct", "label_close", "level", "confirm_time", "entry", "bars_waited", "last", "mfe", "mae"]
    ].to_string(index=False))
    data.to_csv("analysis/m16-near-miss-confirm.csv", index=False)
    print("\nwrote analysis/m16-near-miss-confirm.csv")


if __name__ == "__main__":
    main()
