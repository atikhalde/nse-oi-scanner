"""Today-only deep dive: the shape of each trade, and whether the sector read held.

    python analysis/m16_edge_today.py 2026-12-01

Complements m16_edge.py (per-trade table) and m16_edge_pool.py (cross-session
filters) with two questions the tables cannot answer on their own:

* how did each trade fail - straight reversal, give-back, or never moved;
* was the sector score wrong, or only the entry timing inside a right sector.
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import m16_edge as E  # noqa: E402


def sector_path(state, sector, until):
    """The sector's day return at the alert and at the last snapshot."""
    points = []
    for snap in state.get("sector_snapshots") or []:
        value = ((snap.get("sectors") or {}).get(sector) or {}).get("day_ret")
        if value is None:
            continue
        points.append((pd.Timestamp(snap["close"]), float(value)))
    if not points:
        return None, None
    at = [v for ts, v in points if ts <= until]
    return (at[-1] if at else None), points[-1][1]


def main(date="2026-12-01"):
    root = pathlib.Path("analysis/data") / date
    activity = root / f"activity_M16_{date}.txt"
    if not activity.exists():
        activity = sorted(root.glob("activity_M16_*.txt"))[0]
    state = E.load_state(activity)
    frames = E.bar_frames(state)
    scores = E.directional_scores(E.cross_section(frames))
    market = E.market_context(state)
    movers = E.movers_hindsight("analysis/fixtures/nse_movers_2026-12-01.json")
    table = E.build_rows(state, scores, frames, movers, market)
    sent = table[table["status"] == "sent"].copy()

    rows = []
    for _, r in sent.iterrows():
        frame = frames.get(r["symbol"])
        d = 1 if r["side"] == "BUY" else -1
        after = frame[frame["dt"] > r["bar"]] if frame is not None else frame
        if after is None or after.empty:
            continue
        closes = ((after["close"] / r["price"] - 1) * 100 * d).to_numpy()
        highs = ((after["high"] / r["price"] - 1) * 100 * d).to_numpy()
        lows = ((after["low"] / r["price"] - 1) * 100 * d).to_numpy()
        mfe_i = int(np.argmax(highs))
        mae_i = int(np.argmin(lows))
        sec_at, sec_close = sector_path(state, r["sector"], r["bar"])
        follow = (sec_close - sec_at) if (sec_at is not None and sec_close is not None) else np.nan
        first3 = closes[:3].mean() if len(closes) >= 1 else np.nan
        up_at = next((i + 1 for i, v in enumerate(highs) if v >= 0.4), None)
        dn_at = next((i + 1 for i, v in enumerate(lows) if v <= -0.4), None)
        if up_at and dn_at:
            first = "up first" if up_at < dn_at else ("down first" if dn_at < up_at else "same bar")
        elif up_at:
            first = "up first"
        elif dn_at:
            first = "down first"
        else:
            first = "neither"
        if r["mfe"] >= 0.5 and r["last"] < 0.2:
            shape = "gave it back"
        elif r["mae"] <= -0.5 and mae_i <= 2:
            shape = "reversed at once"
        elif r["mfe"] < 0.3 and abs(r["last"]) < 0.3:
            shape = "never moved"
        elif r["last"] >= 0.5:
            shape = "ran"
        elif r["last"] <= -0.5:
            shape = "bled"
        else:
            shape = "drifted"
        rows.append(dict(time=r["time"], symbol=r["symbol"], side=r["side"], kind=r["kind"],
                         sec=r["sector"], sec_score=r["sector_score"], rank=r["sector_rank"],
                         own=r["own_score"], ext=r["ext_pct"], movers=r["movers_rank"],
                         mfe=r["mfe"], mae=r["mae"], last=r["last"], label=r["label"],
                         mfe_bar=mfe_i + 1, mae_bar=mae_i + 1, first3=first3,
                         sec_follow=follow, shape=shape, first_move=first,
                         up_at=up_at, dn_at=dn_at))
    shape = pd.DataFrame(rows)

    print(f"# {date}: {len(shape)} sent alerts")
    print("\n### shape of the tape after the alert")
    counts = shape.groupby("shape").agg(n=("symbol", "size"), mean_last=("last", "mean"),
                                        mean_mfe=("mfe", "mean"), mean_mae=("mae", "mean")).sort_values("n", ascending=False)
    print(counts.round(2).to_string())

    print("\n### which level was touched first: +0.4% or -0.4%")
    print(shape.groupby(["first_move", "label"]).size().unstack(fill_value=0).to_string())
    print(shape.groupby("first_move").agg(n=("symbol", "size"), up_bars=("up_at", "median"),
                                          down_bars=("dn_at", "median")).round(1).to_string())

    print("\n### the tape itself: every recorded symbol, 09:15 open -> last close")
    chg = []
    for sym, frame in frames.items():
        if len(frame) < 2:
            continue
        chg.append((frame["close"].iloc[-1] / frame["close"].iloc[0] - 1) * 100)
    chg = np.array(chg)
    print(f"symbols {len(chg)} | median {np.median(chg):+.2f}% | up {np.mean(chg > 0) * 100:.0f}% "
          f"| up >1% {np.mean(chg > 1) * 100:.0f}% | down <-1% {np.mean(chg < -1) * 100:.0f}%")
    if not market.empty:
        print(f"sector day returns at the last snapshot: mean {market['mean_day_ret'].iloc[-1]:+.2f}% "
              f"| sectors up {market['up_share'].iloc[-1] * 100:.0f}%")

    print("\n### how fast the best/worst of the move showed up (bars, 5 min each)")
    print(shape[["mfe_bar", "mae_bar"]].describe().loc[["25%", "50%", "75%"]].round(1).to_string())

    print("\n### did the sector read hold? (sector day return, alert -> close)")
    by_score = shape.dropna(subset=["sec_score", "sec_follow"]).copy()
    by_score["bucket"] = pd.cut(by_score["sec_score"], [-0.1, 30, 50, 70, 101],
                                labels=["<30", "30-50", "50-70", ">70"])
    print(by_score.groupby("bucket", observed=True).agg(
        n=("symbol", "size"), sector_follow=("sec_follow", "mean"),
        trade_last=("last", "mean"), trade_mfe=("mfe", "mean")).round(2).to_string())

    print("\n### losers, with the shape that produced them")
    bad = shape[shape["label"] == "LOSS"].sort_values(["shape", "time"])
    print(bad[["time", "symbol", "side", "kind", "sec", "sec_score", "rank", "own", "ext",
               "mfe", "mae", "last", "shape", "sec_follow"]].round(2).to_string(index=False))

    print("\n### movers, hindsight (the exchange capture at 11:28 gainers / 11:38 losers)")
    on = shape[shape["movers"].notna()]
    print(f"alerts whose symbol was on the matching exchange list: {len(on)} of {len(shape)}")
    if len(on):
        print(on[["time", "symbol", "side", "movers", "label", "last"]].to_string(index=False))
    print("\nby side: on-list vs not")
    shape["on_list"] = shape["movers"].notna()
    print(shape.groupby(["side", "on_list"]).agg(n=("symbol", "size"), last=("last", "mean"),
                                                 mfe=("mfe", "mean")).round(2).to_string())

    out = pathlib.Path(f"analysis/m16-edge-{date}-shapes.csv")
    shape.to_csv(out, index=False)
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "2026-12-01")
