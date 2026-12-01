"""The exact swing level the model uses, and what happens to the bars that miss it.

`momentum_bos` builds its level from `tail(SWING_LOOKBACK + 1)` prior candles and
wants `sign * (close - level) > 0`. POWERINDIA on 01-Dec closed 5 points (0.015%)
short while its high traded 20 points through. This script reproduces the model's
level exactly and splits every 2026 final label by how it missed, adding the
detail the aggregate cohorts hide: where the bar closed inside its own range.

    python analysis/m16_near_miss_cohort.py
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import m16_edge as E  # noqa: E402
import m16_model as M  # noqa: E402

DAYS = ["2026-11-27", "2026-11-30", "2026-12-01"]
STOP = -0.75


def frame_with_dt(state, symbol):
    frame = E.bar_frames(state).get(symbol)
    if frame is None:
        return None
    frame = frame.copy()
    frame["dt"] = pd.to_datetime(frame["dt"], utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    return frame.sort_values("dt").reset_index(drop=True)


def stats(group):
    if not len(group):
        return None
    last, mfe, mae = group["last"], group["mfe"], group["mae"]
    stop = np.where(mae <= STOP, STOP, last)
    return dict(n=len(group), last=last.mean(), median=last.median(), mfe=mfe.mean(),
                mae=mae.mean(), stop=stop.mean(), up=100 * (last > 0).mean())


def show(label, group, width=52):
    s = stats(group)
    if s:
        print(f"  {label:{width}s} {s['n']:3d} {s['last']:+7.2f} {s['median']:+7.2f} "
              f"{s['mfe']:+7.2f} {s['mae']:+7.2f} {s['stop']:+7.2f} {s['up']:5.0f}")


def main():
    rows = []
    for day in DAYS:
        state = E.load_state(pathlib.Path("analysis/data") / day / f"activity_M16_{day}.txt")
        cache = {}
        for record in state.get("signal_audit") or []:
            if record.get("reason") != "tracked final label":
                continue
            symbol = record.get("symbol")
            if symbol not in cache:
                cache[symbol] = frame_with_dt(state, symbol)
            frame = cache[symbol]
            if frame is None:
                continue
            bar = pd.Timestamp(record["bar"]).tz_localize(None)
            sign = 1 if "BUY" in str(record.get("signal", "")).upper() else -1
            session = frame[frame["dt"].dt.normalize() == bar.normalize()]
            prior = session[session["dt"] < bar].tail(M.SWING_LOOKBACK)
            level, _ = M.swing_level(prior.reset_index(drop=True), sign)
            if level is None:
                continue
            candle = session[session["dt"] == bar].iloc[0]
            close, high, low = float(candle["close"]), float(candle["high"]), float(candle["low"])
            gap = (close / level - 1) * 100 * sign                  # >0 = strict pass
            pierce = (high / level - 1) * 100 * sign if sign > 0 else (low / level - 1) * 100 * sign
            span = high - low
            close_pos = (close - low) / span if span > 0 else 1.0
            close_pos = close_pos if sign > 0 else 1 - close_pos     # 1 = closed at the strong end
            tail = frame[frame["dt"] > bar]
            if tail.empty:
                continue
            moves = (tail["close"] / close - 1) * 100 * sign
            rows.append(dict(
                date=day, symbol=symbol, side="BUY" if sign > 0 else "SELL",
                time=bar.strftime("%H:%M"), gap_pct=gap, pierce_pct=pierce,
                close_pos=close_pos, level=level, close=close,
                last=float(moves.iloc[-1]),
                mfe=float(((tail["high"] / close - 1) * 100 * sign).max()),
                mae=float(((tail["low"] / close - 1) * 100 * sign).min()),
            ))
    data = pd.DataFrame(rows)
    strict = data[data["gap_pct"] > 0]
    short = data[data["gap_pct"] <= 0]
    pierced = short[short["pierce_pct"] > 0]
    untouched = short[short["pierce_pct"] <= 0]
    print(f"final labels: {len(data)}  strict pass {len(strict)}  short {len(short)} "
          f"(pierced {len(pierced)}, untouched {len(untouched)})\n")
    print(f"  {'cohort':52s} {'n':>3s} {'last':>7s} {'med':>7s} {'MFE':>7s} {'MAE':>7s} {'stop':>7s} {'up%':>5s}")
    show("all strict passes", strict)
    show("short, high never reached the level", untouched)
    show("short, high pierced the level", pierced)
    print()
    for threshold in (0.5, 0.6, 0.66, 0.75):
        strong = pierced[pierced["close_pos"] >= threshold]
        weak = pierced[pierced["close_pos"] < threshold]
        show(f"pierced, closed in top {100 * (1 - threshold):.0f}% of range", strong)
        show(f"pierced, closed weaker than that", weak)
    print()
    for side, group in pierced.groupby("side"):
        show(f"pierced · {side}", group)
        show(f"pierced · {side} · close_pos>=0.6", group[group["close_pos"] >= 0.6])
    print()
    for window, group in [("before 10:15", pierced[pierced["time"] < "10:15"]),
                          ("10:15 onwards", pierced[pierced["time"] >= "10:15"])]:
        show(f"pierced · {window}", group)
        show(f"pierced · {window} · close_pos>=0.6", group[group["close_pos"] >= 0.6])

    print("\nPOWERINDIA 01-Dec:")
    print(data[data["symbol"] == "POWERINDIA"][
        ["time", "side", "level", "close", "gap_pct", "pierce_pct", "close_pos", "last", "mfe", "mae"]
    ].round(3).to_string(index=False))
    data.to_csv("analysis/m16-near-miss-cohort.csv", index=False)
    print("\nwrote analysis/m16-near-miss-cohort.csv")


if __name__ == "__main__":
    main()
