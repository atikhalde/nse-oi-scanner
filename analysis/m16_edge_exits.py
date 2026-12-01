"""Exit-policy comparison on real recorded bars.

    python analysis/m16_edge_exits.py analysis/data/2026-12-01 ...

Every policy starts at the alert price and can only use bars after the alert.
Fills are the recorded close that triggers the rule, except a target/stop touch,
which is filled at the level (optimistic by the wick, so treat the differences
between policies as the signal, not the absolute numbers). No costs.

    hold          ride to the last recorded close
    fixed t/s     first touch of +t or -s (stop wins a same-bar tie)
    protect       take +t if touched; if the best so far >= 0.5 and the close
                  falls back under +0.25, exit there; else ride to the close
    time stop     exit after N bars unless the trade is already >= +0.25
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import m16_edge as E  # noqa: E402


def hold(after, price, direction):
    return (after["close"].iloc[-1] / price - 1) * 100 * direction


def fixed(after, price, direction, target, stop):
    for high, low in zip(after["high"], after["low"]):
        up = (high / price - 1) * 100 * direction
        down = (low / price - 1) * 100 * direction
        if down <= -stop:
            return -stop
        if up >= target:
            return target
    return hold(after, price, direction)


def protect(after, price, direction, target=0.5, trail=0.25):
    best = 0.0
    for _, row in after.iterrows():
        high = (row["high"] / price - 1) * 100 * direction
        low = (row["low"] / price - 1) * 100 * direction
        close = (row["close"] / price - 1) * 100 * direction
        if best >= 0.5 and low <= -0.25:
            return -0.25
        if high >= target:
            return target
        best = max(best, close)
        if best >= 0.5 and close <= trail:
            return close
    return hold(after, price, direction)


def time_stop(after, price, direction, bars=6, need=0.25):
    for i, row in enumerate(after.itertuples()):
        close = (row.close / price - 1) * 100 * direction
        if close >= need:
            return hold(after, price, direction)
        if i + 1 == bars:
            return close
    return hold(after, price, direction)


POLICIES = [
    ("hold to close", lambda a, p, d: hold(a, p, d)),
    ("0.3 / 0.3", lambda a, p, d: fixed(a, p, d, 0.3, 0.3)),
    ("0.5 / 0.3", lambda a, p, d: fixed(a, p, d, 0.5, 0.3)),
    ("0.5 / 0.25", lambda a, p, d: fixed(a, p, d, 0.5, 0.25)),
    ("0.75 / 0.25", lambda a, p, d: fixed(a, p, d, 0.75, 0.25)),
    ("protect +0.5 / back to 0.25", lambda a, p, d: protect(a, p, d)),
    ("time stop 30 min", lambda a, p, d: time_stop(a, p, d)),
]


def evaluate(table, frames, label, fallback=None):
    rows = []
    for name, policy in POLICIES:
        for side in ("ALL", "BUY", "SELL"):
            subset = table if side == "ALL" else table[table["side"] == side]
            pnls = []
            for _, row in subset.iterrows():
                day_frames = frames.get(row["date"]) or (fallback or {}).get(row["date"]) or {}
                frame = day_frames.get(row["symbol"])
                if frame is None:
                    continue
                after = frame[frame["dt"] > row["bar"]]
                if after.empty:
                    continue
                direction = 1.0 if row["side"] == "BUY" else -1.0
                pnls.append(policy(after, float(row["price"]), direction))
            if pnls:
                rows.append(dict(scope=label, side=side, policy=name, n=len(pnls),
                                 mean=float(np.mean(pnls)),
                                 median=float(np.median(pnls)),
                                 hit=100 * float(np.mean(np.array(pnls) > 0)),
                                 p10=float(np.percentile(pnls, 10)),
                                 worst=float(np.min(pnls))))
    return pd.DataFrame(rows)


def main(dirs):
    pooled, frames = [], {}
    for directory in dirs:
        directory = pathlib.Path(directory)
        date = directory.name
        activity = directory / f"activity_M16_{date}.txt"
        if not activity.exists():
            activity = sorted(directory.glob("activity_M16_*.txt"))[0]
        state = E.load_state(activity)
        frames[date] = E.bar_frames(state)
        scores = E.directional_scores(E.cross_section(frames[date]))
        table = E.build_rows(state, scores, frames[date], None, E.market_context(state))
        table["date"] = date
        pooled.append(table[table["status"] == "sent"].copy())
    all_days = pd.concat(pooled, ignore_index=True)
    today = all_days[all_days["date"] == all_days["date"].max()]
    others = all_days[all_days["date"] != all_days["date"].max()]
    out = pd.concat([evaluate(today, frames, "today"),
                     evaluate(others, frames, "other sessions"),
                     evaluate(all_days, frames, "pooled")], ignore_index=True)
    with pd.option_context("display.width", 200, "display.float_format", lambda v: f"{v:,.3f}"):
        print(out.to_string(index=False))
    out.to_csv("analysis/m16-edge-exit-policies.csv", index=False)
    print("\nwrote analysis/m16-edge-exit-policies.csv")


if __name__ == "__main__":
    main(sys.argv[1:] or ["analysis/data/2026-11-27", "analysis/data/2026-11-30", "analysis/data/2026-12-01"])
