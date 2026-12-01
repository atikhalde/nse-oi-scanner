"""Does the exchange's gainers/losers list add an edge to an M16 entry?

    python analysis/m16_movers_combo.py

Three tests, in increasing order of how much we can trust them:

1. **Causal, three sessions.** At every alert candle, rebuild the top-20 gainers
   and losers *from the bars we recorded at the time* (session change since the
   09:15 open — the same construction as the runner's own-bars fallback, minus
   the overnight gap) and ask whether the alert's symbol was on its own side's
   list. This uses nothing that was not knowable at the alert.
2. **Streak.** How many candles in a row the name had already been on that list
   when the alert fired — the user's "consistently in the top gainers".
3. **The exchange's own list (today, hindsight).** The 11:28/11:38 capture and
   the afternoon telemetry: how the listed names actually behaved afterwards.

Also prints the structural bias of the exchange's list: it ranks by absolute
rupee change, so an expensive stock outranks a cheaper one with a bigger move.
"""
from __future__ import annotations

import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import m16_edge as E  # noqa: E402

DAYS = ["2026-11-27", "2026-11-30", "2026-12-01"]
TOP_N = 20


def own_lists(frames, top_n=TOP_N):
    """{bar: {side: {symbol: rank}}} of session change, rebuilt candle by candle."""
    by_time = {}
    for symbol, frame in frames.items():
        closes = frame["close"].to_numpy(dtype=float)
        if len(closes) < 2 or not closes[0]:
            continue
        for i in range(1, len(closes)):
            change = (closes[i] / closes[0] - 1) * 100
            by_time.setdefault(frame["dt"].iloc[i], {})[symbol] = change
    ranks = {}
    for ts, changes in by_time.items():
        ordered = sorted(changes, key=lambda s: -changes[s])
        gainers = {s: i + 1 for i, s in enumerate([s for s in ordered if changes[s] > 0][:top_n])}
        ordered_down = sorted(changes, key=lambda s: changes[s])
        losers = {s: i + 1 for i, s in enumerate([s for s in ordered_down if changes[s] < 0][:top_n])}
        ranks[ts] = dict(BUY=gainers, SELL=losers, n=len(changes))
    return ranks


def streak(ranks, symbol, side, bar, limit=8):
    """Consecutive candles, ending at `bar`, the symbol spent on its side's list."""
    frame = pd.DataFrame([(ts, (v[side] or {}).get(symbol)) for ts, v in sorted(ranks.items())],
                         columns=["ts", "rank"])
    frame = frame[frame["ts"] <= bar]
    run = 0
    for value in reversed(frame["rank"].tolist()):
        if value is None or (isinstance(value, float) and np.isnan(value)):
            break
        run += 1
        if run >= limit:
            break
    return run


def main():
    rows = []
    for day in DAYS:
        activity = pathlib.Path("analysis/data") / day / f"activity_M16_{day}.txt"
        state = E.load_state(activity)
        frames = E.bar_frames(state)
        scores = E.directional_scores(E.cross_section(frames))
        table = E.build_rows(state, scores, frames, None, E.market_context(state))
        table["date"] = day
        sent = table[table["status"] == "sent"].copy()
        ranks = own_lists(frames)
        for i, row in sent.iterrows():
            bar = pd.Timestamp(row["bar"])
            at = ranks.get(bar) or {}
            side_list = at.get(row["side"]) or {}
            sent.at[i, "on_list"] = row["symbol"] in side_list
            sent.at[i, "list_rank"] = side_list.get(row["symbol"])
            sent.at[i, "streak"] = streak(ranks, row["symbol"], row["side"], bar) if row["symbol"] in side_list else 0
            sent.at[i, "session_chg"] = ((frames[row["symbol"]]["close"].iloc[
                int((frames[row["symbol"]]["dt"] <= bar).sum()) - 1] / frames[row["symbol"]]["close"].iloc[0] - 1) * 100
                if row["symbol"] in frames else np.nan)
            sent.at[i, "price"] = row["price"]
        sent["on_list"] = sent["on_list"].fillna(False).astype(bool)
        rows.append(sent)
    allrows = pd.concat(rows, ignore_index=True)

    def report(frame, label):
        usable = frame[frame["n"].fillna(0) > 0]
        if usable.empty:
            print(f"{label}: none")
            return
        realized = np.where(usable["label"] == "WIN", 0.5,
                            np.where(usable["label"] == "LOSS", -0.5, usable["last"]))
        w = int((usable["label"] == "WIN").sum()); l = int((usable["label"] == "LOSS").sum())
        c = int((usable["label"] == "CHOP").sum())
        print(f"{label:34s} n={len(frame):3d}  win={w:3d} loss={l:3d} chop={c:3d}  "
              f"win%={100 * w / max(1, w + l):5.1f}  expect={np.mean(realized):+.3f}%  "
              f"last={usable['last'].mean():+.2f}%  MFE={usable['mfe'].mean():.2f}%  MAE={usable['mae'].mean():.2f}%")

    print("### 1. was the alerting stock on its own side's top-20 at the alert candle?")
    print("    (list rebuilt from the recorded bars at that moment: session change since 09:15)\n")
    for day in DAYS:
        part = allrows[allrows["date"] == day]
        report(part[part["on_list"]], f"{day} ON the list")
        report(part[part["on_list"] == False], f"{day} off it")  # noqa: E712
        print()
    report(allrows[allrows["on_list"]], "ALL DAYS ON the list")
    report(allrows[allrows["on_list"] == False], "ALL DAYS off it")  # noqa: E712

    print("\n### 1b. by side")
    for side in ("BUY", "SELL"):
        part = allrows[allrows["side"] == side]
        report(part[part["on_list"]], f"{side} ON the list")
        report(part[part["on_list"] == False], f"{side} off it")  # noqa: E712

    print("\n### 2. streak: consecutive candles already on the list when the alert fired")
    allrows["streak_bucket"] = pd.cut(allrows["streak"], [-1, 0, 1, 3, 99],
                                      labels=["never", "1 candle", "2-3 candles", "4+"])
    for name, group in allrows.groupby("streak_bucket", observed=True):
        report(group, str(name))

    print("\n### 2b. where on the list")
    allrows["list_rank"] = pd.to_numeric(allrows["list_rank"], errors="coerce")
    allrows["price"] = pd.to_numeric(allrows["price"], errors="coerce")
    allrows["rank_bucket"] = pd.cut(allrows["list_rank"], [0, 5, 10, 20], labels=["1-5", "6-10", "11-20"])
    for name, group in allrows.groupby("rank_bucket", observed=True):
        report(group, f"rank {name}")

    print("\n### 3. does price level explain it? (the exchange ranks by rupee change)")
    allrows["price_bucket"] = pd.cut(allrows["price"], [0, 250, 1000, 3000, 1e9],
                                     labels=["<250", "250-1000", "1000-3000", ">3000"])
    for name, group in allrows.groupby("price_bucket", observed=True):
        report(group, f"price {name}")
    print("\n    and the same, split by whether the name was on the list:")
    for name, group in allrows.groupby("price_bucket", observed=True):
        on = group[group["on_list"]]
        off = group[group["on_list"] == False]  # noqa: E712
        if len(on) and len(off):
            print(f"      price {name:10s} on-list n={len(on):2d} last={on['last'].mean():+.2f}%  "
                  f"| off-list n={len(off):3d} last={off['last'].mean():+.2f}%")

    print("\n### 3b. rupees traded before the alert (turnover proxy) and the expensive bucket's contents")
    turnover = []
    for day in DAYS:
        state = E.load_state(pathlib.Path("analysis/data") / day / f"activity_M16_{day}.txt")
        frames = E.bar_frames(state)
        part = allrows[allrows["date"] == day]
        for idx, row in part.iterrows():
            frame = frames.get(row["symbol"])
            if frame is None:
                continue
            upto = frame[frame["dt"] <= pd.Timestamp(row["bar"])]
            turnover.append((idx, float((upto["close"] * upto["volume"]).sum()) / 1e7))
    for idx, crores in turnover:
        allrows.at[idx, "turnover_cr"] = crores
    allrows["turnover_bucket"] = pd.cut(allrows["turnover_cr"], [0, 5, 25, 100, 1e9],
                                        labels=["<5 cr", "5-25 cr", "25-100 cr", ">100 cr"])
    for name, group in allrows.groupby("turnover_bucket", observed=True):
        report(group, f"turnover {name}")
    print("\n    the >3000 price bucket, trade by trade:")
    rich = allrows[allrows["price"] > 3000]
    print(rich[["date", "time", "symbol", "side", "price", "label", "last"]].to_string(index=False))

    print("\n### 4. the exchange's own list today (11:28 gainers / 11:38 losers) - hindsight")
    fixture = json.loads(pathlib.Path("analysis/fixtures/nse_movers_2026-12-01.json").read_text())
    today = allrows[allrows["date"] == "2026-12-01"].copy()
    stamps = {}
    for side, board in (("BUY", "gainers"), ("SELL", "losers")):
        for cat in ("FOSec", "allSec"):
            for i, row in enumerate((fixture[board][cat] or {}).get("data", []), 1):
                stamps.setdefault(row["symbol"], dict(rank=i, side=side, cat=cat,
                                                      change=row.get("perChange"),
                                                      net=row["ltp"] - row["prev_price"],
                                                      ltp=row["ltp"]))
    today["nse_hint"] = today["symbol"].map(lambda s: (stamps.get(s) or {}).get("rank"))
    today["nse_hint_change"] = today["symbol"].map(lambda s: (stamps.get(s) or {}).get("change"))
    today["nse_hint_net"] = today["symbol"].map(lambda s: (stamps.get(s) or {}).get("net"))
    hit = today[today["nse_hint"].notna()]
    print(f"    {len(hit)} of {len(today)} alerts had a name that was on the matching list at 11:28/11:38")
    report(hit, "    on the exchange list")
    report(today[today["nse_hint"].isna()], "    not on it")
    for side in ("BUY", "SELL"):
        sub = hit[hit["side"] == side]
        if len(sub):
            print(f"      {side}: n={len(sub)} mean last {sub['last'].mean():+.2f}%  ranks {sorted(sub['nse_hint'].tolist())}")

    print("\n### 4b. what the list itself is ranked by (FOSec gainers, 11:28)")
    board = fixture["gainers"]["FOSec"]["data"]
    frame = pd.DataFrame([dict(rank=i + 1, symbol=r["symbol"], pct=r["perChange"],
                               rupees=r["ltp"] - r["prev_price"], ltp=r["ltp"]) for i, r in enumerate(board)])
    print(frame.to_string(index=False))
    spearman = lambda a, b: a.rank().corr(b.rank())
    print(f"\n    correlation between rank and rupee change: {spearman(frame['rank'], frame['rupees']):+.2f}; "
          f"rank and per-cent change: {spearman(frame['rank'], frame['pct']):+.2f}  "
          "(−1 = the list is sorted purely by that number)")
    print(f"    median price on the list: {frame['ltp'].median():,.0f} | names above 3000: "
          f"{int((frame['ltp'] > 3000).sum())} of 20")

    print("\n### 5. persistence in the afternoon (14:25-15:10, real exchange lists)")
    tele = json.loads(pathlib.Path("analysis/data/2026-12-01/telemetry_M16_2026-12-01_movers.json").read_text())
    labels = tele["session"]["candle_labels"]
    gains = {}
    for candle in labels:
        for cat in ("F&O", "ALL"):
            for row in (tele["lists"].get(cat, {}).get("gainers", {}) or {}).get(candle, []):
                gains.setdefault(row["symbol"], []).append((candle, row["rank"]))
    universe = tele["coverage"]["symbols"]
    print(f"    distinct names on a gainers list during those ten candles: {len(gains)} "
          f"(tracked-series names: {universe})")
    long_stay = {s: v for s, v in gains.items() if len(v) >= 8}
    print(f"    names on a list for 8+ of 10 candles: {len(long_stay)} "
          f"({', '.join(sorted(long_stay)[:12])}{'...' if len(long_stay) > 12 else ''})")
    for symbol in ("GLENMARK", "PAGEIND", "POWERINDIA"):
        series = tele["series"].get(symbol) or {}
        for key, cell in series.get("lists", {}).items():
            print(f"    {symbol:11s} {key:14s} {cell['candles']} candles, rank {cell['rank_first']}->{cell['rank_last']}, "
                  f"day {cell['per_change_first']:+.2f}% -> {cell['per_change_last']:+.2f}%")

    print("\n### 6. persistence AFTER the alert: does staying on the list carry the rest of the move?")
    persist = []
    for day in DAYS:
        activity = pathlib.Path("analysis/data") / day / f"activity_M16_{day}.txt"
        state = E.load_state(activity)
        frames = E.bar_frames(state)
        ranks = own_lists(frames)
        part = allrows[(allrows["date"] == day) & (allrows["on_list"])]
        for _, row in part.iterrows():
            frame = frames.get(row["symbol"])
            if frame is None:
                continue
            bar = pd.Timestamp(row["bar"])
            direction = 1 if row["side"] == "BUY" else -1
            after = frame[frame["dt"] > bar]
            if after.empty:
                continue
            still = []
            for ts in after["dt"]:
                side_list = (ranks.get(pd.Timestamp(ts)) or {}).get(row["side"]) or {}
                still.append(row["symbol"] in side_list)
            exit_index = next((i for i, flag in enumerate(still) if not flag), None)
            close_at = ((after["close"].iloc[exit_index] / row["price"] - 1) * 100 * direction
                        if exit_index is not None else
                        (after["close"].iloc[-1] / row["price"] - 1) * 100 * direction)
            persist.append(dict(date=day, symbol=row["symbol"], side=row["side"],
                                on_candles=sum(still), total_candles=len(still),
                                stayed=bool(all(still)),
                                exit_on_drop=close_at,
                                hold=(after["close"].iloc[-1] / row["price"] - 1) * 100 * direction))
    persist = pd.DataFrame(persist)
    if len(persist):
        for name, group in persist.groupby(persist["stayed"]):
            label = "stayed on the list to the close" if name else "fell off the list"
            print(f"    {label:32s} n={len(group):3d}  exit-when-it-left {group['exit_on_drop'].mean():+.2f}%  "
                  f"hold-to-close {group['hold'].mean():+.2f}%  median candles on list {group['on_candles'].median():.0f}")
        print(f"    all listed alerts: exit-when-it-left {persist['exit_on_drop'].mean():+.3f}% vs "
              f"hold-to-close {persist['hold'].mean():+.3f}%")
        print("    the same, by side:")
        for side, group in persist.groupby("side"):
            print(f"      {side}: n={len(group):2d} exit-on-drop {group['exit_on_drop'].mean():+.3f}% "
                  f"vs hold {group['hold'].mean():+.3f}%   (share that stayed: {100 * group['stayed'].mean():.0f}%)")
        persist.to_csv("analysis/m16-movers-persistence.csv", index=False)

    out = pathlib.Path("analysis/m16-movers-combo-trades.csv")
    allrows.to_csv(out, index=False)
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
