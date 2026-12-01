"""Should the level keep being watched after the label bar closes short of it?

`momentum_bos` is one-shot: it runs when the label candle is seeded and never
again. POWERINDIA (01-Dec) closed 5 points under its level at 09:45 and cleared
it at 10:05 — but nobody was looking, so the fallback pattern waited for a new
peak and pullback and alerted at 11:55. This measures the patient version of the
SAME rule: same level, same close test, same EMA filter, watched for K bars.

    python analysis/m16_near_miss_late.py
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
CUTOFF = "11:00:00"          # momentum_bos only fires before 11:00


def frame_with_dt(state, symbol):
    frame = E.bar_frames(state).get(symbol)
    if frame is None:
        return None
    frame = frame.copy()
    frame["dt"] = pd.to_datetime(frame["dt"], utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    return frame.sort_values("dt").reset_index(drop=True)


def stats(group, column="last"):
    if not len(group):
        return None
    last, mfe, mae = group[column], group["mfe"], group["mae"]
    stop = np.where(mae <= STOP, STOP, last)
    return dict(n=len(group), last=last.mean(), median=last.median(), mfe=mfe.mean(),
                mae=mae.mean(), stop=stop.mean(), up=100 * (last > 0).mean())


def show(label, group, width=54, column="last"):
    s = stats(group, column)
    if s:
        print(f"  {label:{width}s} {s['n']:3d} {s['last']:+7.2f} {s['median']:+7.2f} "
              f"{s['mfe']:+7.2f} {s['mae']:+7.2f} {s['stop']:+7.2f} {s['up']:5.0f}")


def measure(frame, bar, level, sign, horizon):
    """Outcome of entering at the first close beyond `level` within `horizon` bars."""
    after = frame[frame["dt"] > bar].head(horizon)
    entry = None
    for _, candle in after.iterrows():
        if candle["dt"].strftime("%H:%M") >= CUTOFF:
            break
        if (float(candle["close"]) / level - 1) * 100 * sign > 0:
            entry = candle
            break
    if entry is None:
        return None
    tail = frame[frame["dt"] > entry["dt"]]
    if tail.empty:
        return None
    close = float(entry["close"])
    moves = (tail["close"] / close - 1) * 100 * sign
    lag = int(((after["dt"] <= entry["dt"]).sum()))
    return dict(entry_time=entry["dt"].strftime("%H:%M"), lag_bars=lag,
                last=float(moves.iloc[-1]),
                mfe=float(((tail["high"] / close - 1) * 100 * sign).max()),
                mae=float(((tail["low"] / close - 1) * 100 * sign).min()))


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
            close = float(session.loc[session["dt"] == bar, "close"].iloc[0])
            gap = (close / level - 1) * 100 * sign
            row = dict(date=day, symbol=symbol, side="BUY" if sign > 0 else "SELL",
                       time=bar.strftime("%H:%M"), gap_pct=gap, level=level, strict=gap > 0)
            if gap > 0:
                tail = frame[frame["dt"] > bar]
                moves = (tail["close"] / close - 1) * 100 * sign
                row.update(late=False, last=float(moves.iloc[-1]),
                           mfe=float(((tail["high"] / close - 1) * 100 * sign).max()),
                           mae=float(((tail["low"] / close - 1) * 100 * sign).min()))
            else:
                late = measure(frame, bar, level, sign, horizon=12)
                row.update(late=late is not None, **(late or {}))
            rows.append(row)
    data = pd.DataFrame(rows)
    misses = data[~data["strict"]]
    late = misses[misses["late"] == True]  # noqa: E712
    never = misses[misses["late"] != True]  # noqa: E712
    print(f"labels {len(data)} · strict pass {len(data) - len(misses)} · missed {len(misses)}\n")
    print(f"  {'cohort':54s} {'n':>3s} {'last':>7s} {'med':>7s} {'MFE':>7s} {'MAE':>7s} {'stop':>7s} {'up%':>5s}")
    show("strict pass (alerts as today)", data[data["strict"]])
    show("missed, cleared within 12 bars -> would now alert", late)
    show("missed, never cleared within 12 bars", never)
    print("\n  by side, the newly-armed cohort:")
    for side, group in late.groupby("side"):
        show(f"{side}", group)
    print("\n  by how late the clearing close came:")
    for bucket, group in late.groupby(pd.cut(late["lag_bars"], [0, 1, 3, 6, 12], labels=["next bar", "2-3 bars", "4-6 bars", "7-12 bars"])):
        show(str(bucket), group)
    print(f"\n  lag to clearing close: median {late['lag_bars'].median() * 5:.0f} min, "
          f"p90 {late['lag_bars'].quantile(.9) * 5:.0f} min")
    print("\n  POWERINDIA 01-Dec (label 09:45, level 32,350):")
    print(late[late["symbol"] == "POWERINDIA"][
        ["time", "side", "gap_pct", "entry_time", "lag_bars", "last", "mfe", "mae"]].round(2).to_string(index=False))
    misses.to_csv("analysis/m16-near-miss-late.csv", index=False)
    print("\nwrote analysis/m16-near-miss-late.csv")


if __name__ == "__main__":
    main()
