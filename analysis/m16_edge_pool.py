"""Pool every archived M16 session into one trade table and test the filters.

    python analysis/m16_edge_pool.py analysis/data/2026-11-27 analysis/data/2026-11-30 ...

Each directory holds `activity_M16_<date>.txt`. Only alerts the outbox marked
`sent` count as trades; everything else is an observation the bot never sent.

The output answers two questions:

1. what separated the winners from the losers across sessions (not just today);
2. for each candidate rule, what would have been kept and what that did to the
   hit rate and the ±0.5% expectancy.

Every table prints the number of sessions behind it. A rule that only works on
one session is labelled as such rather than promoted.
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import m16_edge as E  # noqa: E402


def day_table(directory):
    directory = pathlib.Path(directory)
    date = directory.name
    activity = directory / f"activity_M16_{date}.txt"
    if not activity.exists():
        candidates = sorted(directory.glob("activity_M16_*.txt"))
        if not candidates:
            raise SystemExit(f"no activity file in {directory}")
        activity = candidates[0]
    state = E.load_state(activity)
    frames = E.bar_frames(state)
    scores = E.directional_scores(E.cross_section(frames))
    market = E.market_context(state)
    table = E.build_rows(state, scores, frames, None, market)
    table["date"] = state.get("date") or date
    table["session_chg"] = np.nan
    for i, row in table.iterrows():
        frame = frames.get(row["symbol"])
        if frame is None or not len(frame):
            continue
        upto = frame[frame["dt"] <= row["bar"]]
        if upto.empty:
            continue
        table.at[i, "session_chg"] = (float(upto["close"].iloc[-1]) / float(frame["close"].iloc[0]) - 1) * 100
    return table


def summarize(frame, title):
    usable = frame[frame["n"].fillna(0) > 0]
    if usable.empty:
        print(f"{title}: no priced alerts")
        return
    realized = np.where(usable["label"] == "WIN", 0.5,
                        np.where(usable["label"] == "LOSS", -0.5, usable["last"]))
    wins = int((usable["label"] == "WIN").sum())
    losses = int((usable["label"] == "LOSS").sum())
    chop = int((usable["label"] == "CHOP").sum())
    print(f"{title}: n={len(frame)} win={wins} loss={losses} chop={chop} "
          f"win%={100 * wins / max(1, wins + losses):.1f} expectancy={np.mean(realized):+.3f}% "
          f"mean_last={usable['last'].mean():+.2f}% MFE+0.3%={(usable['mfe'] >= 0.3).mean() * 100:.0f}% "
          f"MAE-0.5%={(usable['mae'] <= -0.5).mean() * 100:.0f}%")


def table(frame, column, bins=None, labels=None, minimum=5):
    tbl = E.bucket_report(frame, column, bins, labels, minimum=minimum)
    if tbl.empty:
        print(f"\n### {column}: too few rows")
        return tbl
    tbl["sessions"] = tbl["bucket"].map(
        lambda b: frame.assign(cut=pd.cut(frame[column], bins=bins, labels=labels, include_lowest=True)
                               if bins is not None else frame[column])
        .query("cut == @b")["date"].nunique() if bins is not None else
        frame[frame[column].astype(str) == str(b)]["date"].nunique())
    print(f"\n### by {column}")
    with pd.option_context("display.width", 200, "display.float_format", lambda v: f"{v:,.2f}"):
        print(tbl.to_string(index=False))
    return tbl


RULES = {
    "today's default": lambda d: d.index == d.index,
    "skip sector score > 70": lambda d: ~(d["sector_score"] > 70),
    "skip sector rank 1-3": lambda d: ~(d["sector_rank"] <= 3),
    "skip own score > 75": lambda d: ~(d["own_score"] > 75),
    "skip first 45 minutes": lambda d: d["bar"].dt.strftime("%H:%M") >= "10:00",
    "skip extension > 0.2%": lambda d: ~(d["ext_pct"] > 0.2),
    "only extension <= 0.2%": lambda d: d["ext_pct"] <= 0.2,
    "only side aligned to slope": lambda d: d["aligned"] == True,  # noqa: E712
    "skip side aligned to slope": lambda d: d["aligned"] != True,  # noqa: E712
    "skip hot tape (4+ boards)": lambda d: ~(d["boards70"] >= 4),
    "only SELL": lambda d: d["side"] == "SELL",
    "only BUY": lambda d: d["side"] == "BUY",
    "only CLOSE_FAILED fades": lambda d: d["kind"] == "CLOSE_FAILED",
    "skip CLOSE_FAILED": lambda d: d["kind"] != "CLOSE_FAILED",
    "skip RUNNING_BREAK": lambda d: d["kind"] != "RUNNING_BREAK",
    "skip late (>2 min)": lambda d: d["late_min"] <= 2,
    "score 30-70 and rank 4+": lambda d: (d["sector_score"].between(30, 70)) & (d["sector_rank"] > 3),
    "score 30-70, rank 4+, ext<=0.2": lambda d: (d["sector_score"].between(30, 70))
                                              & (d["sector_rank"] > 3) & (d["ext_pct"] <= 0.2),
}


def scalp_grid(frame, frames_by_date):
    rows = []
    for target in (0.25, 0.3, 0.5, 0.75):
        for stop in (0.25, 0.3, 0.5, 0.75):
            pnls, bars = [], []
            for _, row in frame.iterrows():
                frame_bars = frames_by_date[row["date"]].get(row["symbol"])
                result = E.scalp(frame_bars, row["bar"], row["price"], row["side"], target, stop)
                if result is None:
                    continue
                pnls.append(result["pnl"])
                bars.append(result["bars"])
            if not pnls:
                continue
            rows.append(dict(target=target, stop=stop, n=len(pnls),
                             expectancy=float(np.mean(pnls)),
                             hit_pct=100 * float(np.mean(np.array(pnls) == target)),
                             median_bars=float(np.median(bars))))
    return pd.DataFrame(rows)


def rule_table(frame):
    rows = []
    for name, rule in RULES.items():
        try:
            kept = frame[rule(frame)]
        except Exception as exc:  # noqa: BLE001
            rows.append(dict(rule=name, n=0, note=f"error {exc}"[:40]))
            continue
        usable = kept[kept["n"].fillna(0) > 0]
        if usable.empty:
            rows.append(dict(rule=name, n=0, note="nothing kept"))
            continue
        realized = np.where(usable["label"] == "WIN", 0.5,
                            np.where(usable["label"] == "LOSS", -0.5, usable["last"]))
        wins = int((usable["label"] == "WIN").sum())
        losses = int((usable["label"] == "LOSS").sum())
        rows.append(dict(rule=name, n=len(kept), kept_pct=100 * len(kept) / len(frame),
                         win_pct=100 * wins / max(1, wins + losses),
                         expct=float(np.mean(realized)), mfe=usable["mfe"].mean(),
                         mae=usable["mae"].mean(), sessions=usable["date"].nunique()))
    return pd.DataFrame(rows).sort_values("expct", ascending=False)


def main(dirs):
    frames = [day_table(d) for d in dirs]
    frames_by_date = {}
    for d in dirs:
        directory = pathlib.Path(d)
        date = directory.name
        activity = directory / f"activity_M16_{date}.txt"
        if not activity.exists():
            activity = sorted(directory.glob("activity_M16_*.txt"))[0]
        frames_by_date[date] = E.bar_frames(E.load_state(activity))
    pooled = pd.concat(frames, ignore_index=True)
    sent = pooled[pooled["status"] == "sent"].copy()
    entries = sent[sent["entry"]].copy()
    print(f"sessions: {sorted(sent['date'].unique())}")
    for date, group in sent.groupby("date"):
        summarize(group, f"  {date}")
    summarize(sent, "\nALL SENT, pooled")
    summarize(entries, "ENTRY ALERTS, pooled")

    for column, bins, labels in [
        ("sector_score", [-0.1, 30, 50, 70, 101], ["<30", "30-50", "50-70", ">70"]),
        ("sector_rank", [0, 3, 10, 100], ["1-3", "4-10", "11+"]),
        ("own_score", [0, 55, 65, 75, 101], ["<55", "55-65", "65-75", ">75"]),
        ("ext_pct", [-5, 0.2, 0.5, 5], ["<=0.2", "0.2-0.5", ">0.5"]),
        ("late_min", [-0.1, 0.1, 2, 30], ["on time", "<2m", ">2m"]),
        ("boards70", [-0.1, 0, 3, 40], ["0", "1-3", "4+"]),
        ("session_chg", [-50, 0, 2, 5, 100], ["down on day", "0-2% up", "2-5% up", ">5% up"]),
    ]:
        table(entries, column, bins, labels)
    entries["chase"] = np.where(entries["side"] == "BUY", entries["session_chg"], -entries["session_chg"])
    table(entries, "chase", [-50, -2, 0, 2, 50], ["fading >2%", "fading 0-2%", "chasing 0-2%", "chasing >2%"])
    table(entries, "gate_status")
    table(entries, "aligned")
    table(entries, "kind")
    table(entries, "side")

    print("\n### candidate rules, pooled sent alerts")
    out = rule_table(sent)
    with pd.option_context("display.width", 200, "display.float_format", lambda v: f"{v:,.2f}"):
        print(out.to_string(index=False))

    print("\n### the same rules, today only (2026-12-01)")
    today = sent[sent["date"] == sent["date"].max()]
    with pd.option_context("display.width", 200, "display.float_format", lambda v: f"{v:,.2f}"):
        print(rule_table(today).to_string(index=False))

    print("\n### the same rules, every other session pooled")
    others = sent[sent["date"] != sent["date"].max()]
    with pd.option_context("display.width", 200, "display.float_format", lambda v: f"{v:,.2f}"):
        print(rule_table(others).to_string(index=False))

    print("\n### fixed target/stop from the alert price (first touch, stop wins ties)")
    with pd.option_context("display.width", 200, "display.float_format", lambda v: f"{v:,.3f}"):
        print(scalp_grid(sent, frames_by_date).to_string(index=False))

    for label, subset in (("today", today), ("other sessions", others)):
        print(f"\n### target 0.3 / stop 0.3, {label}")
        grid = scalp_grid(subset, frames_by_date)
        with pd.option_context("display.width", 200, "display.float_format", lambda v: f"{v:,.3f}"):
            print(grid[(grid.target == 0.3) & (grid.stop == 0.3)].to_string(index=False))

    out_path = pathlib.Path("analysis/m16-edge-pooled-trades.csv")
    pooled.to_csv(out_path, index=False)
    print(f"\nwrote {out_path}")


if __name__ == "__main__":
    main(sys.argv[1:] or ["analysis/data/2026-11-27", "analysis/data/2026-11-30", "analysis/data/2026-12-01"])
