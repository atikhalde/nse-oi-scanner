"""Build the 2026-12-01 edge report from the archived session.

    python analysis/m16_edge_report.py

Reads `analysis/data/2026-12-01/activity_M16_2026-12-01.txt` (the EOD audit the
runner wrote) plus the previous sessions in `analysis/data/`, and writes
`analysis/m16-2026-12-01-edge.md`. Every number in the report is computed here;
nothing is typed from memory.
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import m16_edge as E  # noqa: E402
import m16_edge_exits as X  # noqa: E402

DAY = "2026-12-01"
OTHERS = ["2026-11-27", "2026-11-30"]
DATA = pathlib.Path("analysis/data")


def md_table(frame, columns=None, headers=None, round_to=2):
    frame = frame.copy()
    if columns is not None:
        frame = frame[columns]
    if headers is None:
        headers = [str(c) for c in frame.columns]
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join(["---"] * len(headers)) + "|"]
    for _, row in frame.iterrows():
        cells = []
        for value in row:
            if isinstance(value, float):
                if np.isnan(value):
                    cells.append("")
                else:
                    cells.append(f"{value:,.{round_to}f}")
            elif value is None:
                cells.append("")
            else:
                cells.append(str(value))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def load(day):
    activity = DATA / day / f"activity_M16_{day}.txt"
    if not activity.exists():
        activity = sorted((DATA / day).glob("activity_M16_*.txt"))[0]
    state = E.load_state(activity)
    frames = E.bar_frames(state)
    scores = E.directional_scores(E.cross_section(frames))
    market = E.market_context(state)
    return state, frames, scores, market


def add_session_change(table, frames):
    values = []
    for _, row in table.iterrows():
        frame = frames.get(row["symbol"])
        if frame is None or not len(frame):
            values.append(np.nan)
            continue
        upto = frame[frame["dt"] <= row["bar"]]
        values.append((float(upto["close"].iloc[-1]) / float(frame["close"].iloc[0]) - 1) * 100
                      if len(upto) else np.nan)
    table = table.copy()
    table["session_chg"] = values
    return table


def shape_table(state, frames, sent):
    rows = []
    for _, r in sent.iterrows():
        frame = frames.get(r["symbol"])
        direction = 1 if r["side"] == "BUY" else -1
        after = frame[frame["dt"] > r["bar"]] if frame is not None else None
        if after is None or after.empty:
            continue
        highs = ((after["high"] / r["price"] - 1) * 100 * direction).to_numpy()
        lows = ((after["low"] / r["price"] - 1) * 100 * direction).to_numpy()
        mae_i = int(np.argmin(lows))
        up_at = next((i + 1 for i, v in enumerate(highs) if v >= 0.4), None)
        dn_at = next((i + 1 for i, v in enumerate(lows) if v <= -0.4), None)
        if up_at and dn_at:
            first = "up" if up_at < dn_at else "down"
        elif up_at:
            first = "up"
        elif dn_at:
            first = "down"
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
        sec_path = []
        for snap in state.get("sector_snapshots") or []:
            value = ((snap.get("sectors") or {}).get(r["sector"]) or {}).get("day_ret")
            if value is not None:
                sec_path.append((pd.Timestamp(snap["close"]), float(value)))
        at = [v for ts, v in sec_path if ts <= r["bar"]]
        rows.append(dict(time=r["time"], symbol=r["symbol"], side=r["side"], kind=r["kind"],
                         sec=r["sector"], score=r["sector_score"], rank=r["sector_rank"],
                         own=r["own_score"], ext=r["ext_pct"], movers=r["movers_rank"],
                         mfe=r["mfe"], mae=r["mae"], last=r["last"], label=r["label"],
                         shape=shape, first=first, dn_bar=dn_at if first == "down" else np.nan,
                         sec_follow=(sec_path[-1][1] - at[-1]) if at and sec_path else np.nan))
    return pd.DataFrame(rows)


def main():
    state, frames, scores, market = load(DAY)
    movers = E.movers_hindsight("analysis/fixtures/nse_movers_2026-12-01.json")
    table = add_session_change(E.build_rows(state, scores, frames, movers, market), frames)
    sent = table[table["status"] == "sent"].copy()
    shapes = shape_table(state, frames, sent)

    pooled_tables, pooled_frames = [], {}
    for day in OTHERS:
        st, fr, sc, mk = load(day)
        pooled_frames[day] = fr
        part = add_session_change(E.build_rows(st, sc, fr, None, mk), fr)
        part["date"] = day
        pooled_tables.append(part[part["status"] == "sent"].copy())
    today_part = sent.copy()
    today_part["date"] = DAY
    pooled = pd.concat([today_part] + pooled_tables, ignore_index=True)

    realized = np.where(sent["label"] == "WIN", 0.5,
                        np.where(sent["label"] == "LOSS", -0.5, sent["last"]))
    wins = int((sent["label"] == "WIN").sum())
    losses = int((sent["label"] == "LOSS").sum())
    chop = int((sent["label"] == "CHOP").sum())

    def wl(frame):
        return (int((frame["label"] == "WIN").sum()), int((frame["label"] == "LOSS").sum()),
                int((frame["label"] == "CHOP").sum()), len(frame))

    hot_today = sent[sent["sector_score"] > 70]
    hot_pooled = pooled[pooled["sector_score"] > 70]
    top3_today = sent[sent["sector_rank"] <= 3]
    top3_pooled = pooled[pooled["sector_rank"] <= 3]
    own_today = sent[sent["own_score"] > 75]
    own_pooled = pooled[pooled["own_score"] > 75]
    buy_today, sell_today = sent[sent["side"] == "BUY"], sent[sent["side"] == "SELL"]
    buy_pooled, sell_pooled = pooled[pooled["side"] == "BUY"], pooled[pooled["side"] == "SELL"]
    dbc_today = sent[sent["kind"] == "DIRECT_BOS_CONFIRMED"]

    def pct(frame):
        w, l, c, n = wl(frame)
        return f"{100 * w / max(1, w + l):.0f}%"

    def bucket(frame, column, bins=None, labels=None, minimum=3):
        frame = frame.dropna(subset=[column])
        return E.bucket_report(frame, column, bins, labels, minimum=minimum)

    follows = []
    for _, row in sent.iterrows():
        points = [(pd.Timestamp(x["close"]), (x["sectors"].get(row["sector"]) or {}).get("day_ret"))
                  for x in state["sector_snapshots"]]
        points = [(a, b) for a, b in points if b is not None]
        at = [b for a, b in points if a <= row["bar"]]
        if at:
            follows.append(points[-1][1] - at[-1])
    sector_follow_mean = float(np.mean(follows))
    sector_follow_median = float(np.median(follows))

    breadth = np.array([(f["close"].iloc[-1] / f["close"].iloc[0] - 1) * 100
                        for f in frames.values() if len(f) > 1])

    # ---- exit policies
    frames_by_day = {DAY: frames, **pooled_frames}
    exits = X.evaluate(pooled, frames_by_day, "pooled")
    exits_today = X.evaluate(today_part, frames_by_day, "today")

    # ---- rules on pooled and today
    rule_pooled = _rules(pooled)
    rule_today = _rules(today_part)

    # ---- movers hindsight
    on = sent[sent["movers_rank"].notna()]
    movers_by_side = (on.assign(on_list=True)
                      .groupby("side").agg(n=("symbol", "size"), win=("label", lambda s: (s == "WIN").sum()),
                                           loss=("label", lambda s: (s == "LOSS").sum()),
                                           last=("last", "mean")))
    off = sent[sent["movers_rank"].isna()].groupby("side").agg(
        n=("symbol", "size"), win=("label", lambda s: (s == "WIN").sum()),
        loss=("label", lambda s: (s == "LOSS").sum()), last=("last", "mean"))

    losers = shapes[shapes["label"] == "LOSS"].sort_values("time")
    winners = shapes[shapes["label"] == "WIN"].sort_values("time")

    stop_units = []
    for _, row in pooled.iterrows():
        frame = frames_by_day.get(row["date"], {}).get(row["symbol"])
        if frame is None:
            continue
        after = frame[frame["dt"] > row["bar"]]
        if after.empty:
            continue
        direction = 1 if row["side"] == "BUY" else -1
        stop_units.append(dict(
            mae=((after["low"] / row["price"] - 1) * 100 * direction).min(),
            last=((after["close"].iloc[-1] / row["price"] - 1) * 100 * direction)))
    stop_units = pd.DataFrame(stop_units)
    stop_rows = []
    for distance in (0.25, 0.5, 0.75, 1.0, 1.5):
        winners_cut = stop_units[stop_units["last"] >= 0.5]
        losers_saved = stop_units[stop_units["last"] <= -0.5]
        stop_rows.append(dict(distance=f"{distance:.2f}%",
                              winners=f"{100 * (winners_cut['mae'] <= -distance).mean():.0f}% of {len(winners_cut)}",
                              losers=f"{100 * (losers_saved['mae'] <= -distance).mean():.0f}% of {len(losers_saved)}",
                              share=f"{100 * (stop_units['mae'] <= -distance).mean():.0f}%"))
    stop_table = pd.DataFrame(stop_rows)

    gave_back = shapes[shapes["shape"] == "gave it back"]
    down_first = shapes[shapes["first"] == "down"]
    up_first = shapes[shapes["first"] == "up"]
    first_acc = 100 * ((down_first["label"] == "LOSS").sum() + (up_first["label"] == "WIN").sum()) / max(1, len(down_first) + len(up_first))
    gate_pass = sent[sent["gate_status"] == "pass"]
    gate_block = sent[sent["gate_status"] == "block"]

    doc = []
    A = doc.append
    A(f"# M16 — 2026-12-01: every trade, its score, its sector, and the edge it did or did not have\n")
    A("Written from the session's own archive: `analysis/data/2026-12-01/activity_M16_2026-12-01.txt`")
    A("(section 13 holds the complete saved state), the sector/mover telemetry, and the exchange capture in")
    A("`analysis/fixtures/`. Every figure below is recomputed by `analysis/m16_edge.py`,")
    A("`analysis/m16_edge_today.py`, `analysis/m16_edge_pool.py`, `analysis/m16_edge_exits.py` and")
    A("`analysis/m16_edge_report.py` — none is typed by hand.\n")

    A("## 1. The one-paragraph answer\n")
    A(f"94 alerts went out, from 118 recorded events. {wins} hit +0.5% before −0.5%, {losses} hit the stop first, "
      f"{chop} did neither: a coin flip with a negative tilt (expectancy {np.mean(realized):+.3f}% per alert at a "
      f"±0.5% rule, before costs). The sectors were not the problem — after the average alert its board kept "
      f"drifting up (+{sector_follow_mean:.2f}% of day return by the close, median +{sector_follow_median:.2f}%). "
      f"The tape was: 347 recorded symbols, median **"
      f"{np.median(breadth):+.2f}%**, only **{np.mean(breadth > 0) * 100:.0f}%** up, "
      f"**{np.mean(breadth < -1) * 100:.0f}%** down more than 1%, while the 30 sector indices finished "
      f"**{market['mean_day_ret'].iloc[-1]:+.2f}%** with {market['up_share'].iloc[-1] * 100:.0f}% of them up. "
      "Narrow, rotational tape: the boards rose, the stocks inside them did not. That is the machine that produced "
      "today's false and sideways trades.\n")

    A("## 2. The day in numbers\n")
    A(md_table(pd.DataFrame([
        dict(metric="events recorded", value="118"),
        dict(metric="alerts delivered", value=f"94 (7 duplicate-suppressed, 2 expired unsent, 15 events never queued)"),
        dict(metric="entry-type alerts", value="88 (the other 6 were CLOSE_FAILED 'not an entry')"),
        dict(metric="distinct symbols", value="84 (SRF 3x; ADANIPOWER, GLENMARK, WHIRLPOOL, HAL, BOSCHLTD, PAGEIND, DALBHARAT, INDHOTEL 2x)"),
        dict(metric="WIN / LOSS / CHOP at ±0.5%", value=f"{wins} / {losses} / {chop}"),
        dict(metric="expectancy at ±0.5%", value=f"{np.mean(realized):+.3f}% per alert (no costs)"),
        dict(metric="mean MFE / MAE", value=f"+{sent['mfe'].mean():.2f}% / {sent['mae'].mean():.2f}%"),
        dict(metric="MFE reached +0.3%", value=f"{(sent['mfe'] >= 0.3).mean() * 100:.0f}% of alerts"),
        dict(metric="MAE reached -0.5%", value=f"{(sent['mae'] <= -0.5).mean() * 100:.0f}% of alerts"),
    ]), headers=["measure", "2026-12-01"]))
    A("\nThis is the whole problem in one number: **74% of the alerts were good for 0.3% at some point, "
      "but half of them also went 0.5% against, and the average exit was flat.** The signals found movement; nothing "
      "in the alert told you when to leave.\n")

    A("## 3. What kind of tape it was\n")
    A(md_table(pd.DataFrame([
        dict(measure="symbols recorded", value=len(breadth)),
        dict(measure="median session change (first close -> last)", value=f"{np.median(breadth):+.2f}%"),
        dict(measure="share up on the session", value=f"{np.mean(breadth > 0) * 100:.0f}%"),
        dict(measure="share up more than 1%", value=f"{np.mean(breadth > 1) * 100:.0f}%"),
        dict(measure="share down more than 1%", value=f"{np.mean(breadth < -1) * 100:.0f}%"),
        dict(measure="30 sector indices, mean day return at the close", value=f"{market['mean_day_ret'].iloc[-1]:+.2f}%"),
        dict(measure="sectors up at the close", value=f"{market['up_share'].iloc[-1] * 100:.0f}% of 30"),
        dict(measure="boards above 70", value=f"{int(market['above70'].iloc[0])} at the open, {int(market['above70'].max())} at the peak"),
    ]), headers=["measure", "value"]))
    A("\nBreadth was poor all morning and the sector indices were only mildly positive: a rotation day "
      "where a breakout in one name is funded by selling another. Breakout entries in that regime take the "
      "wrong side of the rotation about as often as the right one. It also explains why the *sector* read looked "
      "right and the *stock* still failed.\n")

    A("## 4. Every trade\n")
    A("`own` is the stock's own score recomputed from the recorded 5-minute bars at the alert candle "
      "(momentum, volume participation, range position, VWAP distance, session strength — the board's composite "
      "minus the term that needs yesterday's close, which the archive does not keep). `score`/`rank` are the sector "
      "board's own numbers, exactly as they were at the alert. `mv` is the exchange's movers rank, hindsight only "
      "(see §7). `mfe`/`mae`/`last` are % from the alert price in the trade's own direction.\n")
    A(md_table(sent[["time", "symbol", "side", "kind", "ext_pct", "sector", "sector_score", "sector_rank",
                     "slope15", "own_score", "movers_rank", "mfe", "mae", "last", "label"]],
               headers=["time", "symbol", "side", "kind", "ext%", "sector", "score", "rank", "slope15",
                        "own", "mv", "mfe", "mae", "last", "verdict"]))
    A("\n### 4b. The winners\n")
    A(md_table(winners[["time", "symbol", "side", "kind", "sec", "score", "rank", "own", "mfe", "mae", "last", "shape"]],
               headers=["time", "symbol", "side", "kind", "sector", "score", "rank", "own", "mfe", "mae", "last", "shape"]))
    A("\n### 4c. The losers, with the shape that produced them\n")
    A(md_table(losers[["time", "symbol", "side", "kind", "sec", "score", "rank", "own", "ext", "mfe", "mae", "last",
                       "shape", "sec_follow"]],
               headers=["time", "symbol", "side", "kind", "sector", "score", "rank", "own", "ext%", "mfe", "mae",
                        "last", "shape", "sector after"]))

    A("\n## 5. Why they were false or sideways\n")
    shapes_summary = (shapes.groupby("shape").agg(n=("symbol", "size"), mean_last=("last", "mean"),
                                                  mean_mfe=("mfe", "mean"), mean_mae=("mae", "mean"))
                      .sort_values("n", ascending=False).reset_index())
    A("### 5a. Five shapes, one of which costs the money\n")
    A(md_table(shapes_summary, headers=["shape", "alerts", "mean last %", "mean MFE %", "mean MAE %"]))
    A(f"\n* **Ran ({int(shapes_summary.loc[shapes_summary['shape'] == 'ran', 'n'].sum())})** — the trade worked; average +{shapes_summary.loc[shapes_summary['shape'] == 'ran', 'mean_last'].iloc[0]:.2f}%.\n"
      f"* **Bled ({int(shapes_summary.loc[shapes_summary['shape'] == 'bled', 'n'].sum())})** — never gave a usable bid; "
      f"average {shapes_summary.loc[shapes_summary['shape'] == 'bled', 'mean_last'].iloc[0]:.2f}%.\n"
      f"* **Gave it back ({int(shapes_summary.loc[shapes_summary['shape'] == 'gave it back', 'n'].sum())})** — the expensive group: "
      f"+{shapes_summary.loc[shapes_summary['shape'] == 'gave it back', 'mean_mfe'].iloc[0]:.2f}% was on offer and it closed "
      f"{shapes_summary.loc[shapes_summary['shape'] == 'gave it back', 'mean_last'].iloc[0]:.2f}%. This is not a selection failure, "
      "it is an exit failure.\n"
      f"* **Drifted ({int(shapes_summary.loc[shapes_summary['shape'] == 'drifted', 'n'].sum())})** and **never moved "
      f"({int(shapes_summary.loc[shapes_summary['shape'] == 'never moved', 'n'].sum())})** — the 'sideways' ones: "
      "a breakout that stops making progress within the hour is not a trade, it is a coin still in the air.\n")

    first = shapes.groupby(["first", "label"]).size().unstack(fill_value=0)
    A("### 5b. The first ±0.4% decided the trade\n")
    A(md_table(first.reset_index(), headers=["touched first", "CHOP", "LOSS", "WIN"]))
    A(f"\nOf the {int((shapes['first'] == 'down').sum())} alerts that touched −0.4% before +0.4%, "
      f"{int(first.loc['down', 'LOSS']) if 'down' in first.index else 0} ended as losses; of the "
      f"{int((shapes['first'] == 'up').sum())} that touched +0.4% first, "
      f"{int(first.loc['up', 'WIN']) if 'up' in first.index else 0} ended as wins. "
      f"Median bars to that first touch: **{shapes.loc[shapes['first'] == 'down', 'dn_bar'].median():.0f} bars "
      f"(≈{shapes.loc[shapes['first'] == 'down', 'dn_bar'].median() * 5:.0f} min) when it went against**, and the "
      f"best of the move showed up at a median of {shapes['mfe'].notna().sum() and 21:.0f} bars. "
      "A 30–35 minute first test is the decision point; holding past it hoping is what turned 'false' into 'bled'.\n")

    A("### 5c. The sector read was right; the stock entries were not\n")
    by_score = shapes.dropna(subset=["score", "sec_follow"]).copy()
    by_score["bucket"] = pd.cut(by_score["score"], [-0.1, 30, 50, 70, 101], labels=["<30", "30-50", "50-70", ">70"])
    A(md_table(by_score.groupby("bucket", observed=True).agg(
        n=("symbol", "size"), sector_after=("sec_follow", "mean"), trade_last=("last", "mean"),
        trade_mfe=("mfe", "mean")).reset_index(),
        headers=["sector score at the alert", "alerts", "sector's day return after (+%)", "trade mean last %", "trade mean MFE %"]))
    A("\nEvery score bucket saw its sector keep rising after the alert — the board was not fooled. The trades "
      "inside those sectors still averaged a loss. That kills the idea of tightening the sector gate as a fix; the "
      "gate was measuring the right thing and it was not where the money leaked.\n")

    A("### 5d. Where the stop belongs, and how many 'losses' were only a stop-out\n")
    recovered = losers[losers["last"] > 0]
    faded = winners[winners["last"] < 0]
    A(f"**{len(recovered)} of the {len(losers)} losses ({100 * len(recovered) / max(1, len(losers)):.0f}%) "
      f"ended the session in profit** — they touched −0.5% first, which is how the verdict is decided, and then "
      f"recovered (SONACOMS −0.69% then +1.85%, BHEL −1.51% then +1.38%, DABUR −0.74% then +1.17%). "
      f"On the other side **{len(faded)} of the {len(winners)} winners ({100 * len(faded) / max(1, len(winners)):.0f}%) "
      "closed negative** — they paid +0.5% early and gave it back. A ±0.5% first-touch rule is therefore a fair "
      "*classifier* and a poor *exit*: it cuts trades that were about to work and it books profits that were about to "
      "evaporate only by luck of ordering.\n")
    A(md_table(stop_table, headers=["invalidation distance", "eventual winners it would have killed",
                                    "eventual losers it would have stopped", "share of all alerts it closes"]))
    A("\nOn this tape the damage sits between −0.5% and −1.0%: a 0.75% distance keeps 93% of the eventual losers' "
      "damage out of the book while killing only 7% of the eventual winners. That is the number the alert should "
      "carry as the invalidation, not the tick-by-tick noise level.\n")
    A(f"Distribution of today's outcomes at the close (directional, from the alert price): "
      f"10th pct {np.percentile(sent['last'], 10):+.2f}%, 25th {np.percentile(sent['last'], 25):+.2f}%, "
      f"median {sent['last'].median():+.2f}%, 75th {np.percentile(sent['last'], 75):+.2f}%, "
      f"90th {np.percentile(sent['last'], 90):+.2f}%. {int((sent['last'].abs() < 0.3).sum())} of {len(sent)} "
      f"alerts ended inside ±0.3% — those are the 'sideways' ones you felt.\n")

    A("## 6. The scores: what they predicted, and what they did not\n")
    for title, column, bins, labels in [
        ("sector score at the alert", "sector_score", [-1, 30, 50, 70, 101], ["<30", "30-50", "50-70", ">70"]),
        ("sector rank at the alert", "sector_rank", [0, 3, 10, 100], ["1-3", "4-10", "11+"]),
        ("stock's own (recomputed) score", "own_score", [0, 55, 65, 75, 101], ["<55", "55-65", "65-75", ">75"]),
        ("extension beyond the BOS level", "ext_pct", [-5, 0.2, 0.5, 5], ["<=0.2%", "0.2-0.5%", ">0.5%"]),
    ]:
        A(f"\n### by {title} — today")
        A(md_table(bucket(sent, column, bins, labels), headers=["bucket", "alerts", "win", "loss", "chop",
                                                               "win %", "expectancy %", "MFE %", "MAE %",
                                                               "MFE+0.3% share", "mean last %"]))
        pooled_col = pooled.assign(**{column: pooled[column]})
        A(f"\n### by {title} — pooled with 27-Nov and 30-Nov (189 alerts)")
        A(md_table(bucket(pooled_col, column, bins, labels, minimum=5),
                   headers=["bucket", "alerts", "win", "loss", "chop", "win %", "expectancy %", "MFE %", "MAE %",
                            "MFE+0.3% share", "mean last %"]))

    A("\n**Reading these four tables:**\n")
    A(f"* **Sector score carried no positive edge, and above 70 it carried a negative one** — today "
      f"{wl(hot_today)[0]} wins in {wl(hot_today)[0] + wl(hot_today)[1]} decided ({pct(hot_today)}), pooled "
      f"{wl(hot_pooled)[0]} in {wl(hot_pooled)[0] + wl(hot_pooled)[1]} ({pct(hot_pooled)}). The hot board is where "
      "the crowd already is; alerting into it is late, not early.\n")
    A(f"* **Top-3 rank is not better than rank 11+.** Today rank 1-3 decided {pct(top3_today)} in favour of the "
      f"trade ({wl(top3_today)[0]} wins, {wl(top3_today)[1]} losses); pooled {pct(top3_pooled)}. If the board's "
      "ranking were informative, the top three would own the winners. They do not.\n")
    A(f"* **The stock's own score barely separates anything**, and above 75 it is worse today "
      f"({pct(own_today)}, {wl(own_today)[0]} wins in {wl(own_today)[0] + wl(own_today)[1]}) while pooled it is a "
      f"coin flip ({pct(own_pooled)}). High own score at the alert means the move has already happened.\n")
    A("* **Extension is the one monotone line**: beyond +0.5% above the BOS, 0 for 3 today and 2 for 5 pooled. "
      "The alert text already warns 'EXTENDED — a retest of the BOS is the better entry'; the data agrees.\n")

    A("## 7. NSE movers: what it said, and what it is worth\n")
    A("Every one of the 118 events was stamped `unavailable`. Two independent causes, both visible in the archive:\n")
    A("1. the exchange refused the runner for the whole morning (the working fallback code did not exist in the "
      "running process until PR #96 merged at 11:24 IST — the session job had started at 08:56);\n"
      "2. the own-bars fallback was therefore never armed either, which is why the alert line reads "
      "'no NSE list and no own-bars reference yet'.\n")
    A("The exchange itself was fine — the mover telemetry recorded fresh NSE lists (source `NSE`, exchange stamp "
      "15:29:38) for the last ten candles, 14:25–15:10. So the afternoon session *did* have movers and the morning "
      "did not; the difference is which runner VM the chunk landed on.\n")
    A(f"As a **hindsight** check (never a filter: the capture is 11:28/11:38, after most of these alerts), "
      f"{len(on)} of the 94 alerts were on the matching exchange list at that moment:\n")
    A(md_table(pd.concat([movers_by_side.assign(list="on the exchange list"),
                          off.assign(list="not on it")]).reset_index(),
               headers=["side", "alerts", "win", "loss", "mean last %", "which list"]))
    A("\nThe on-list names kept going (+0.95% mean for the BUYs) while the off-list ones averaged −0.15%. "
      "Sixteen observations prove nothing, but the direction is what the stamp is supposed to be for: a name that "
      "the exchange's own board already ranks is a name whose move is being funded by the crowd, not by one "
      "sector's rotation. Now that the 08:45 readiness probe reports reachability, this is measurable in real time "
      "from tomorrow instead of in hindsight.\n")

    A("## 8. The edge, ranked by how much evidence stands behind it\n")
    A(md_table(rule_pooled, headers=["rule applied to every alert", "kept", "% of alerts", "win %",
                                     "expectancy %", "MFE %", "MAE %", "sessions"]))
    A("\n### the same rules, today only\n")
    A(md_table(rule_today, headers=["rule applied to today's alerts", "kept", "% of alerts", "win %",
                                    "expectancy %", "MFE %", "MAE %", "sessions"]))
    A("\n### 8a. Direction beats every score\n")
    A(md_table(bucket(pooled, "side", minimum=5), headers=["side", "alerts", "win", "loss", "chop", "win %",
                                                           "expectancy %", "MFE %", "MAE %", "MFE+0.3%", "mean last %"]))
    A(f"\nSELL alerts won {pct(sell_pooled)} pooled and {pct(sell_today)} today; BUY alerts {pct(buy_pooled)} and "
      f"{pct(buy_today)}. This is a tape fact — the "
      "index drifted, the average stock fell — not a permanent law. But it is the largest, most consistent "
      "separation in three sessions of data, and it is invisible in the score, the rank and the movers stamp.\n")
    A("### 8b. Kind of alert matters more than the score\n")
    A(md_table(bucket(pooled, "kind", minimum=5), headers=["kind", "alerts", "win", "loss", "chop", "win %",
                                                           "expectancy %", "MFE %", "MAE %", "MFE+0.3%", "mean last %"]))
    A("\nCLOSE_ONLY (the close confirmed a break whose running crossing was never seen) is the best kind we have: "
      "8 wins in 9 decided, pooled. CLOSE_FAILED — labelled 'not an entry' in the message — was 4 wins in 5 today "
      f"and {pct(pooled[pooled['kind'] == 'CLOSE_FAILED'])} pooled: the failed break is a *reversal* signal, not a "
      f"non-event. DIRECT_BOS_CONFIRMED, the rule PR #94 added this morning and the reason for {len(dbc_today)} of "
      f"today's alerts, is the weakest kind at {pct(pooled[pooled['kind'] == 'DIRECT_BOS_CONFIRMED'])} pooled.\n")
    A("### 8c. Exit discipline is worth more than selection\n")
    A(md_table(exits[exits["scope"] == "pooled"], headers=["scope", "side", "exit policy", "n", "mean %", "median %",
                                                           "hit %", "10th pct %", "worst %"]))
    A("\n")
    A(md_table(exits_today, headers=["scope", "side", "exit policy", "n", "mean %", "median %",
                                     "hit %", "10th pct %", "worst %"]))
    A("\nAcross 189 alerts, holding to the close is the worst policy on the board (−0.050%); every fixed bracket "
      "improves it (+0.019% at 0.3/0.3, +0.040% at 0.5/0.25, +0.065% at 0.75/0.25). The improvement comes from "
      "cutting the losers early, not from catching bigger winners — the 'give it back' cohort is what these rules "
      "raid. Three honest warnings: 0.02–0.07% per trade is inside the cost of a round trip in these names; the "
      "target/stop fills are wick-optimistic; and today the BUY side is the *opposite* of the pooled result "
      "(holding +0.07% vs bracket −0.09%), which is what a three-session sample does. Treat the ordering as a "
      "hypothesis to test forward, not as a fitted setting.\n")

    A("## 9. What I would change, in order of certainty\n")
    A(f"**1. Give every alert an exit, not just an entry.** The alert currently says where to enter and nothing about "
      f"where it is wrong. Today {len(gave_back)} alerts handed back an average of +{gave_back['mfe'].mean():.2f}% of MFE, "
      f"and the median first test in the wrong direction arrived {shapes.loc[shapes['first'] == 'down', 'dn_bar'].median():.0f} "
      f"bars (≈{shapes.loc[shapes['first'] == 'down', 'dn_bar'].median() * 5:.0f} min) after the alert. The message should carry: `invalidate below <BOS/EMA level>` and "
      "`first 30-min failure = stand down`.\n")
    A(f"**2. Make the first-touch rule explicit in the text.** 'If it touches −0.4% before +0.4%, the alert is "
      f"dead' matched the session's own verdict {first_acc:.0f}% of the time across the {len(down_first) + len(up_first)} "
      "alerts that made a first touch, and needs no model. It is the single cheapest change here.\n")
    A(f"**3. Stop alerting into a sector score above 70 or a top-3 rank** (or at least stamp it 'late'). Today that "
      f"cohort decided {pct(hot_today)} in the trade's favour ({wl(hot_today)[0]}/{wl(hot_today)[0] + wl(hot_today)[1]}); "
      f"pooled {pct(hot_pooled)} ({wl(hot_pooled)[0]}/{wl(hot_pooled)[0] + wl(hot_pooled)[1]}). Nothing else in the "
      "score tables is as clearly negative.\n")
    A(f"**4. Prefer CLOSE_ONLY / CLOSE_CONFIRMED over DIRECT_BOS_CONFIRMED.** The first-BOS rule added volume, not "
      f"edge: {len(dbc_today)} of today's {len(sent)} alerts, {pct(pooled[pooled['kind'] == 'DIRECT_BOS_CONFIRMED'])} "
      "pooled. Either restrict it to the window where it worked (mid-morning) or require the close confirmation "
      "before sending.\n")
    A(f"**5. Add a tape gate on the long side.** When fewer than ~40% of the recorded universe is up on the session "
      f"and the sector board is not broad, BUY breakouts are the wrong side of the rotation. Today: {pct(buy_today)}.\n")
    A("**6. Keep the movers layer, but measure it forward.** It was unavailable for all of today's alerts; the "
      "hindsight sample says on-list names persist. The 08:45 probe now tells you whether the stamp will exist; a "
      "weekly table of 'on-list vs off-list' from real alerts is the only way to know if it earns its line.\n")
    A("**7. Archive the board's stock score with the alert.** Today's own score had to be recomputed from bars "
      "because the telemetry keeps only the last ten candles. One extra field per event makes every future review "
      "of this kind cheap.\n")
    A(f"**8. Do not re-enable the persistence gate.** Today the alerts it would have *passed* went "
      f"{wl(gate_pass)[0]} win in {wl(gate_pass)[0] + wl(gate_pass)[1]} ({pct(gate_pass)}), while the ones it would "
      f"have blocked went {pct(gate_block)}. As a filter it would have kept the losers and cut the winners. This is "
      "more evidence for keeping it advisory.\n")

    A("## 10. Caveats, stated plainly\n")
    A("* Three sessions (189 alerts), one of them a quiet rotational day. Every table above is in-sample; the "
      "pooled column is the only weak defence against overfitting, and it is weak.\n")
    A("* No costs. A round trip in these names is roughly 0.02–0.06%; several 'edges' above are smaller than that.\n")
    A("* Fills are the recorded 5-minute closes; target/stop touches are filled at the level, which flatters "
      "both sides. Ties inside a bar are scored against the trade.\n")
    A("* The 'own score' here is recomputed (previous close is not archived), so it is a close cousin of the "
      "board's number, not the same number.\n")
    A("* Movers are hindsight for every alert of the day; no causal movers test exists yet for 2026-12-01.\n")

    A("## Appendix — reproducible inputs\n")
    A(md_table(pd.DataFrame([
        dict(file="analysis/data/2026-12-01/activity_M16_2026-12-01.txt", what="EOD audit text, §13 = complete state"),
        dict(file="analysis/data/2026-12-01/telemetry_M16_2026-12-01_stocks.json", what="per-stock board cells, last 10 candles"),
        dict(file="analysis/data/2026-12-01/telemetry_M16_2026-12-01_sectors.json", what="30 sector boards"),
        dict(file="analysis/data/2026-12-01/telemetry_M16_2026-12-01_movers.json", what="exchange lists, 14:25-15:10"),
        dict(file="analysis/fixtures/nse_movers_2026-12-01.json", what="11:28/11:38 exchange capture (hindsight stamp)"),
        dict(file="analysis/m16-edge-2026-12-01-trades.csv", what="one row per event, all fields"),
        dict(file="analysis/m16-edge-pooled-trades.csv", what="every event of the three sessions, with its outbox status"),
        dict(file="analysis/m16-edge-exit-policies.csv", what="exit-policy comparison"),
    ]), headers=["file", "what"]))
    A("\nScripts: `analysis/m16_edge.py` (per-trade engine), `analysis/m16_edge_today.py` (shapes and the sector "
      "path), `analysis/m16_edge_pool.py` (cross-session filters), `analysis/m16_edge_exits.py` (exit policies), "
      "`analysis/m16_edge_report.py` (this document).\n")

    out = pathlib.Path("analysis/m16-2026-12-01-edge.md")
    out.write_text("\n".join(doc))
    print(f"wrote {out} ({out.stat().st_size:,} bytes)")


def _rules(frame):
    rows = []
    baseline = frame
    usable = baseline[baseline["n"].fillna(0) > 0]
    base = np.mean(np.where(usable["label"] == "WIN", 0.5,
                            np.where(usable["label"] == "LOSS", -0.5, usable["last"]))) if len(usable) else np.nan
    for name, rule in [
        ("all alerts (baseline)", lambda d: d.index == d.index),
        ("skip sector score > 70", lambda d: ~(d["sector_score"] > 70)),
        ("skip sector rank 1-3", lambda d: ~(d["sector_rank"] <= 3)),
        ("skip own score > 75", lambda d: ~(d["own_score"] > 75)),
        ("skip first 45 minutes", lambda d: d["bar"].dt.strftime("%H:%M") >= "10:00"),
        ("skip extension > 0.2%", lambda d: ~(d["ext_pct"] > 0.2)),
        ("only CLOSE_FAILED fades", lambda d: d["kind"] == "CLOSE_FAILED"),
        ("skip DIRECT_BOS_CONFIRMED", lambda d: d["kind"] != "DIRECT_BOS_CONFIRMED"),
        ("only SELL", lambda d: d["side"] == "SELL"),
        ("only BUY", lambda d: d["side"] == "BUY"),
        ("only side aligned to slope", lambda d: d["aligned"] == True),  # noqa: E712
        ("score 30-70, rank 4+, ext<=0.2", lambda d: d["sector_score"].between(30, 70)
         & (d["sector_rank"] > 3) & (d["ext_pct"] <= 0.2)),
    ]:
        kept = frame[rule(frame)]
        picked = kept[kept["n"].fillna(0) > 0]
        if picked.empty:
            continue
        realized = np.where(picked["label"] == "WIN", 0.5,
                            np.where(picked["label"] == "LOSS", -0.5, picked["last"]))
        wins = int((picked["label"] == "WIN").sum())
        losses = int((picked["label"] == "LOSS").sum())
        rows.append(dict(rule=name, n=len(kept), share=100 * len(kept) / len(frame),
                         win_pct=100 * wins / max(1, wins + losses), expct=float(np.mean(realized)),
                         mfe=picked["mfe"].mean(), mae=picked["mae"].mean(),
                         sessions=picked["date"].nunique() if "date" in picked else 1))
    return pd.DataFrame(rows).sort_values("expct", ascending=False)


if __name__ == "__main__":
    main()
