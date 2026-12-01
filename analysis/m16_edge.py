"""Per-trade and edge analysis for one M16 session (or several).

Reads the EOD activity text (section 13 holds the complete saved state, so the
audit file is the only input needed), rebuilds every alert with the context that
was true at that candle, measures what the price did afterwards from the same
recorded bars, and prints tables that answer "which conditions paid?".

    python analysis/m16_edge.py analysis/data/2026-12-01/activity_M16_2026-12-01.txt

Two deliberate limits, stated on every page:

* The board's stock score is not archived for the morning candles (telemetry
  keeps the last ten), so the "own score" here is RECOMPUTED from the recorded
  bars with the same component logic, minus the day-strength term that needs the
  previous close. It is a like-for-like ranking, not the board's own number.
* Movers were unavailable for every alert of 2026-12-01. The exchange capture in
  `analysis/fixtures/` is stamped "hindsight" because it is later than the
  morning alerts: useful to see whether the crowd agreed, never a filter we
  could have applied at the time.
"""
from __future__ import annotations

import ast
import json
import math
import pathlib
import sys

import numpy as np
import pandas as pd

IST = "Asia/Kolkata"
HEADING = "13. COMPLETE SAVED AUDIT"

# Component weights of the recomputed score. Momentum/structure/volume mirror
# the board's own composite; the day-strength term is replaced by session strength
# because the previous close is not in the archive.
WEIGHTS = dict(mom15=0.20, mom30=0.10, vol_part=0.20, range_pos=0.15,
               vwap_dist=0.15, session_str=0.15)


# ------------------------------------------------------------------ loading
def load_state(activity_path):
    lines = pathlib.Path(activity_path).read_text(errors="replace").splitlines()
    for i, line in enumerate(lines):
        if line.startswith(("12. COMPLETE SAVED AUDIT", "13. COMPLETE SAVED AUDIT")):
            state = ast.literal_eval("\n".join(lines[i + 1:]))
            state["_source"] = str(activity_path)
            return state
    raise SystemExit(f"no '{HEADING}' section in {activity_path}")


def bar_frames(state):
    out = {}
    for sym, bars in (state.get("audit_bars") or {}).items():
        rows = []
        for ts, row in sorted(bars.items()):
            rows.append(dict(dt=pd.Timestamp(ts), open=row.get("open"), high=row.get("high"),
                             low=row.get("low"), close=row.get("close"),
                             volume=row.get("volume") or 0.0))
        if rows:
            frame = pd.DataFrame(rows).sort_values("dt").reset_index(drop=True)
            if frame["close"].notna().any():
                out[sym] = frame
    return out


# ------------------------------------------------------------------ own score
def symbol_metrics(frame):
    """Causal components of the recomputed score at every bar of one symbol."""
    close = frame["close"].to_numpy(dtype=float)
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    vol = np.nan_to_num(frame["volume"].to_numpy(dtype=float), nan=0.0, posinf=0.0)
    vol = np.clip(vol, 0.0, None)
    typical = (high + low + close) / 3.0
    rows = {}
    run_vwap_num = run_vwap_den = 0.0
    for i in range(len(close)):
        c = close[i]
        if not math.isfinite(c) or c <= 0:
            continue
        run_vwap_num += typical[i] * vol[i]
        run_vwap_den += vol[i]
        vwap = run_vwap_num / run_vwap_den if run_vwap_den > 0 else float(np.mean(typical[:i + 1]))
        back = min(3, max(1, i))
        base = float(np.mean(vol[:max(1, i - back)])) if i - back > 0 else 0.0
        span = float(np.max(high[:i + 1]) - np.min(low[:i + 1]))
        rows[frame["dt"].iloc[i]] = dict(
            mom15=(c / close[max(0, i - 3)] - 1) * 100 if i >= 3 else np.nan,
            mom30=(c / close[max(0, i - 6)] - 1) * 100 if i >= 6 else np.nan,
            vol_part=(float(np.mean(vol[max(0, i - back + 1):i + 1])) / base) if base > 0 else np.nan,
            range_pos=(c - float(np.min(low[:i + 1]))) / span if span > 0 else np.nan,
            vwap_dist=(c / vwap - 1) * 100 if vwap > 0 else np.nan,
            session_str=(c / close[0] - 1) * 100 if close[0] > 0 else np.nan,
            close=c, high=high[i], low=low[i], dt=frame["dt"].iloc[i])
    return rows


def cross_section(frames):
    """{bar: {symbol: components}} for the whole recorded universe."""
    by_time = {}
    for sym, frame in frames.items():
        for ts, row in symbol_metrics(frame).items():
            by_time.setdefault(ts, {})[sym] = row
    return by_time


def directional_scores(by_time):
    """Percentile-rank each component across the universe, per candle and side."""
    scores = {}
    for ts, members in by_time.items():
        if len(members) < 5:
            continue
        frame = pd.DataFrame.from_dict(members, orient="index")
        out = {}
        for side, direction in (("BUY", 1), ("SELL", -1)):
            comp = pd.DataFrame(index=frame.index)
            for key in WEIGHTS:
                values = frame[key].astype(float)
                if values.notna().sum() == 0:
                    comp[key] = 0.5
                    continue
                ranked = (direction * values).rank(method="average", pct=True)
                comp[key] = ranked.fillna(0.5)
            weight = pd.Series(WEIGHTS)
            total = comp.dot(weight) * 100.0
            out[side] = {sym: dict(score=round(float(total[sym]), 2),
                                   components={k: round(float(comp.loc[sym, k]), 3) for k in WEIGHTS})
                         for sym in total.index}
        scores[ts] = out
    return scores


# ------------------------------------------------------------------ outcomes
def outcome(frame, at, price, side, horizon_close="15:30"):
    """What the recorded bars say after the alert, entered at the alert price."""
    if frame is None or not price:
        return None
    direction = 1.0 if side == "BUY" else -1.0
    after = frame[frame["dt"] > pd.Timestamp(at)]
    if after.empty:
        return dict(n=0)
    move = (after["close"].to_numpy(dtype=float) / float(price) - 1) * 100 * direction
    high = (after["high"].to_numpy(dtype=float) / float(price) - 1) * 100 * direction
    low = (after["low"].to_numpy(dtype=float) / float(price) - 1) * 100 * direction
    first_win = first_loss = None
    for i, value in enumerate(move):
        if first_win is None and value >= 0.5:
            first_win = i
        if first_loss is None and value <= -0.5:
            first_loss = i
        if first_win is not None or first_loss is not None:
            if first_win is not None and (first_loss is None or first_win < first_loss):
                break
            if first_loss is not None and (first_win is None or first_loss < first_win):
                break
    if first_win is not None and (first_loss is None or first_win < first_loss):
        label = "WIN"
    elif first_loss is not None and (first_win is None or first_loss < first_win):
        label = "LOSS"
    else:
        label = "CHOP"
    return dict(n=len(move), mfe=float(np.max(high)), mae=float(np.min(low)),
                last=float(move[-1]), label=label,
                t_win=first_win, t_loss=first_loss,
                close_1130=_at_or_none(after, price, direction, "11:30"),
                close_1230=_at_or_none(after, price, direction, "12:30"),
                mfe_close=float(np.max(move)), mae_close=float(np.min(move)))


def _at_or_none(after, price, direction, hhmm):
    stamp = pd.Timestamp(f"{after['dt'].iloc[0].date()} {hhmm}", tz=IST)
    upto = after[after["dt"] <= stamp]
    if upto.empty:
        return None
    return float((upto["close"].iloc[-1] / float(price) - 1) * 100 * direction)


def market_context(state):
    """Per candle: average sector day return and how many boards are above 70."""
    rows = []
    for snap in state.get("sector_snapshots") or []:
        sectors = snap.get("sectors") or {}
        day = [v.get("day_ret") for v in sectors.values() if isinstance(v.get("day_ret"), (int, float))]
        bull = [v.get("persist_bull") for v in sectors.values() if isinstance(v.get("persist_bull"), (int, float))]
        rows.append(dict(close=pd.Timestamp(snap.get("close")), mean_day_ret=float(np.mean(day)) if day else np.nan,
                         up_share=float(np.mean([d > 0 for d in day])) if day else np.nan,
                         above70=int(sum(1 for b in bull if b > 70)), sectors=len(sectors)))
    return pd.DataFrame(rows)


def movers_hindsight(fixture_path):
    """The exchange capture in the repo, as a hindsight stamp for the morning."""
    data = json.loads(pathlib.Path(fixture_path).read_text())
    stamp = {side: {} for side in ("gainers", "losers")}
    for side in ("gainers", "losers"):
        for cat, block in (data.get(side) or {}).items():
            rows = block.get("rows") or block.get("data") or []
            if isinstance(block, dict) and not rows:
                rows = []
            for position, row in enumerate(rows, 1):
                symbol = str(row.get("symbol") or "").upper()
                if not symbol:
                    continue
                stamp[side].setdefault(symbol, dict(rank=row.get("rank") or position, of=len(rows),
                                                   per_change=row.get("perChange"),
                                                   ts=block.get("timestamp") if isinstance(block, dict) else None,
                                                   cat=cat))
    return stamp


def scalp(frame, at, price, side, target=0.3, stop=0.3, timeout_bars=None):
    """First-touch simulation of a fixed target/stop from the alert price.

    Bars are walked forward; a bar that contains both levels is scored as the
    stop (conservative, because the order of a wick is unknowable from 5-minute
    candles). No timeout: the position rides to the last recorded close.
    """
    if frame is None or not price:
        return None
    after = frame[frame["dt"] > pd.Timestamp(at)]
    if after.empty:
        return None
    direction = 1.0 if side == "BUY" else -1.0
    prices = after[["high", "low", "close"]].to_numpy(dtype=float) / float(price)
    for i, (hi, lo, close) in enumerate(prices):
        up = (hi - 1) * 100 * direction
        down = (lo - 1) * 100 * direction
        if down <= -stop:
            return dict(result="stop", bars=i + 1, pnl=-stop)
        if up >= target:
            return dict(result="target", bars=i + 1, pnl=target)
    last = (prices[-1][2] - 1) * 100 * direction
    return dict(result="timeout", bars=len(prices), pnl=float(last))


# ------------------------------------------------------------------ table build
ENTRY_KINDS = {"DIRECT_BOS_CONFIRMED", "CLOSE_CONFIRMED", "RUNNING_BREAK", "CLOSE_ONLY"}


def build_rows(state, scores, frames, movers=None, market=None):
    outbox = state.get("outbox") or {}
    rows = []
    for event in state.get("events") or []:
        gate = event.get("sector_gate") or {}
        bar = pd.Timestamp(event["bar"])
        symbol = event["symbol"]
        side = event["side"]
        own = ((scores.get(pd.Timestamp(event.get("seed") or bar)) or {})
               .get(side, {}).get(symbol))
        result = outcome(frames.get(symbol), bar, event.get("price"), side) or {}
        ext = None
        try:
            bos = float(event["bos"])
            price = float(event["price"])
            ext = ((price / bos - 1) * 100) * (1 if side == "BUY" else -1)
        except (KeyError, TypeError, ValueError):
            ext = None
        item = outbox.get(event.get("id")) or {}
        status = {"sent": "sent", "duplicate_suppressed": "duplicate",
                  "expired_unsent": "expired"}.get(item.get("status"), "no outbox")
        ctx = {}
        if market is not None and not market.empty:
            before = market[market["close"] <= bar]
            if not before.empty:
                ctx = before.iloc[-1].to_dict()
        bullish = 1 if side == "BUY" else -1
        slope = gate.get("slope15")
        aligned = None
        if isinstance(slope, (int, float)):
            aligned = (slope > 0) if side == "BUY" else (slope < 0)
        rally = event.get("rally") or {}
        late = event.get("late") or {}
        hint = {}
        if movers:
            board = "gainers" if side == "BUY" else "losers"
            hint = (movers.get(board) or {}).get(symbol) or {}
        rows.append(dict(
            bar=bar, time=bar.strftime("%H:%M"), symbol=symbol, side=side,
            kind=event.get("kind"), status=status,
            entry=event.get("kind") in ENTRY_KINDS,
            price=float(event.get("price") or np.nan), bos=float(event.get("bos") or np.nan),
            ext_pct=ext, live=bool(event.get("live")),
            late_min=(late.get("delay_minutes") if late else 0.0) or 0.0,
            sector=gate.get("sector") or "n/a", sector_score=gate.get("score"),
            sector_rank=gate.get("known_rank"), aligned=aligned,
            mkt_ret=ctx.get("mean_day_ret"), mkt_up=ctx.get("up_share"),
            mkt_above70=ctx.get("above70"),
            slope15=gate.get("slope15"), boards70=gate.get("boards_above70"),
            gate_status=gate.get("status"),
            rally_ready=rally.get("ready"), rally_eff=rally.get("efficiency"),
            rally_prog=rally.get("progress_pct"),
            own_score=(own or {}).get("score"),
            movers_rank=hint.get("rank"), movers_of=hint.get("of"),
            movers_change=hint.get("per_change"), movers_ts=hint.get("ts"),
            n=result.get("n"), mfe=result.get("mfe"), mae=result.get("mae"),
            last=result.get("last"), label=result.get("label"),
            c1130=result.get("close_1130"), c1230=result.get("close_1230"),
            signal=event.get("signal"), seed=str(event.get("seed"))[:16],
            event_id=event.get("id")))
    return pd.DataFrame(rows).sort_values("bar").reset_index(drop=True)


# ------------------------------------------------------------------ summaries
def bucket_report(frame, column, bins=None, labels=None, minimum=1):
    if bins is not None:
        series = pd.cut(frame[column], bins=bins, labels=labels, include_lowest=True)
    else:
        series = frame[column]
    out = []
    for name, group in frame.groupby(series, observed=True, dropna=False):
        if len(group) < minimum:
            continue
        usable = group[group["n"].fillna(0) > 0].copy()
        if usable.empty:
            continue
        wins = int((usable["label"] == "WIN").sum())
        losses = int((usable["label"] == "LOSS").sum())
        chop = int((usable["label"] == "CHOP").sum())
        decided = wins + losses
        realized = np.where(usable["label"] == "WIN", 0.5,
                            np.where(usable["label"] == "LOSS", -0.5, usable["last"]))
        out.append(dict(bucket=str(name), n=len(group), win=wins, loss=losses, chop=chop,
                        win_pct=(100.0 * wins / decided) if decided else np.nan,
                        expct=float(np.mean(realized)) if len(realized) else np.nan,
                        mfe=usable["mfe"].mean(), mae=usable["mae"].mean(),
                        mfe30=(usable["mfe"] >= 0.3).mean() * 100,
                        last=usable["last"].mean()))
    return pd.DataFrame(out).sort_values("n", ascending=False) if out else pd.DataFrame()


def show(title, table, note=""):
    print(f"\n### {title}")
    if note:
        print(note)
    if table is None or table.empty:
        print("  (no rows)")
        return
    with pd.option_context("display.width", 220, "display.max_columns", 40,
                           "display.float_format", lambda v: f"{v:,.2f}"):
        print(table.to_string(index=False))


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    activity = argv[0]
    fixture = "analysis/fixtures/nse_movers_2026-12-01.json"
    outdir = pathlib.Path("analysis")
    state = load_state(activity)
    frames = bar_frames(state)
    scores = directional_scores(cross_section(frames))
    movers = movers_hindsight(fixture) if pathlib.Path(fixture).exists() else None
    market = market_context(state)
    table = build_rows(state, scores, frames, movers, market)

    print(f"# {pathlib.Path(activity).name}")
    print(f"state date {state.get('date')} | events {len(table)} | symbols with bars {len(frames)}")
    print(f"kinds {dict(table['kind'].value_counts())} | sides {dict(table['side'].value_counts())}")
    print(f"outbox status {dict(table['status'].value_counts())}")
    if not market.empty:
        print(f"market: mean sector day return {market['mean_day_ret'].mean():+.2f}% | "
              f"tape up {market['up_share'].mean() * 100:.0f}% of snapshots | "
              f"boards above 70 at the open {int(market['above70'].iloc[0])}, peak {int(market['above70'].max())}")

    sent = table[table["status"] == "sent"].copy()
    entries = sent[sent["entry"]].copy()
    for name, frame in (("ALL SENT", sent), ("ENTRY ALERTS", entries)):
        usable = frame[frame["n"].fillna(0) > 0]
        realized = np.where(usable["label"] == "WIN", 0.5,
                            np.where(usable["label"] == "LOSS", -0.5, usable["last"]))
        print(f"\n{name}: {len(frame)} | WIN {int((usable['label']=='WIN').sum())} "
              f"LOSS {int((usable['label']=='LOSS').sum())} CHOP {int((usable['label']=='CHOP').sum())} "
              f"| mean last {usable['last'].mean():+.2f}% | expectancy at ±0.5% {np.mean(realized):+.3f}% "
              f"| MFE>=0.3% on {(usable['mfe']>=0.3).mean()*100:.0f}% | MFE>=0.5% {(usable['mfe']>=0.5).mean()*100:.0f}% "
              f"| MAE<=-0.5% {(usable['mae']<=-0.5).mean()*100:.0f}%")

    show("every sent alert", sent[["time", "symbol", "side", "kind", "ext_pct", "sector", "sector_score",
                                   "sector_rank", "slope15", "aligned", "own_score", "movers_rank",
                                   "mfe", "mae", "last", "label"]])

    show("ENTRY alerts only", entries[["time", "symbol", "side", "kind", "ext_pct", "sector", "sector_score",
                                       "sector_rank", "slope15", "aligned", "own_score", "movers_rank",
                                       "mfe", "mae", "last", "label"]])

    for column, bins, labels, title in [
        ("sector_score", [-0.1, 30, 50, 70, 101], ["<30", "30-50", "50-70", ">70"], "by sector score"),
        ("sector_rank", [0, 3, 10, 100], ["1-3", "4-10", "11+"], "by sector rank"),
        ("aligned", None, None, "side aligned with the sector's 15-min slope?"),
        ("gate_status", None, None, "by what the persistence board would have said"),
        ("own_score", [0, 55, 65, 75, 101], ["<55", "55-65", "65-75", ">75"], "by own (recomputed) score"),
        ("ext_pct", [-5, 0.2, 0.5, 5], ["<=0.2", "0.2-0.5", ">0.5"], "by extension beyond BOS"),
        ("late_min", [-0.1, 0.1, 2, 30], ["on time", "<2m late", ">2m late"], "by discovery delay"),
        ("boards70", [-0.1, 0, 3, 40], ["0 boards >70", "1-3 boards >70", "4+ >70"], "by how hot the tape was"),
        ("mkt_up", [-0.01, 0.25, 0.6, 1.01], ["<25% up", "25-60% up", ">60% up"], "by breadth at the alert"),
    ]:
        show(title, bucket_report(entries, column, bins, labels))

    show("by kind", bucket_report(sent, "kind"))
    show("by sector (3+ alerts)", bucket_report(entries, "sector", minimum=3))
    show("by hour", bucket_report(entries.assign(hour=entries["bar"].dt.strftime("%H:00")), "hour", minimum=3))
    show("by side", bucket_report(entries, "side"))

    outdir.mkdir(exist_ok=True)
    csv = outdir / f"m16-edge-{state.get('date')}-trades.csv"
    table.to_csv(csv, index=False)
    print(f"\nwrote {csv}")
    return table


if __name__ == "__main__":
    main(sys.argv[1:])
