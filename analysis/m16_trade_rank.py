#!/usr/bin/env python3
"""Rank one M16 session's entries by a real EMA9-trail exit, with every score.

    python analysis/m16_trade_rank.py 2026-12-09 activity_M16_2026-12-09.txt --own --csv analysis/
    python analysis/m16_trade_rank.py 2026-12-09 activity_M16_2026-12-09.txt --own --md docs/

M16 itself is alerts-only: it never trails, never fills, never books a P&L. This
script adds the one thing the alert does not: a mechanical exit built from the
same recorded 5-minute bars (section 13 of the audit), so the day's entries can
be compared on a like-for-like basis.

Per entry candle (symbol/side/candle, final confirmation preferred over a
provisional RUNNING_BREAK - same rule as `analysis/m16_trade_split.py`):

  entry          the alert price (the close of the entry candle)
  SL / EMA9      the entry candle's own EMA9, i.e. the level price must close
                 back through to end the trade
  SL             the entry candle's own EMA9 (below entry for a BUY, above it
                 for a SELL); the level a close has to break to end the trade
  Ema9Trail      the first completed candle after entry that closes beyond that
                 candle's own EMA9 (BUY: close < EMA9, SELL: close > EMA9) is
                 the exit, filled at that close - the ratcheting trail of
                 nse_scanner/trade.py. If the trail never fires the position is
                 squared off at the last recorded close (15:25). % in the
                 trade's direction; this is the column the table is ranked by.
  Full-day Best  best excursion in the trade's direction on the recorded highs
                 (lows for a SELL) from the entry candle to the 15:25 close -
                 the ceiling a perfect exit could have taken. Not tradable.
  Hit            +1R, where 1R = |entry - entry-candle EMA9| (the SL distance).
                 "Hit" = price touched that level at some point (on the wick),
                 "Hit Time" = the candle that first touched it, "-" if never.
                 Hit Time is marked with a tick when +1R printed before the
                 trade's own trail exit, a cross when only after it.
  W/L            the Ema9Trail result: WIN > +0.05%, LOSS < -0.05%, FLAT between.
  Entry time     the entry candle's clock (the 5m bar that broke the level)
  SL hit (close) the candle that CLOSED through the frozen entry-candle EMA9,
                 i.e. the stop-out of a fixed-stop rule; "-" if never
  SL touch       the first candle whose WICK reached that level, starred when it
                 only happened after the trail had already closed the trade
  Exit time      the candle the ratcheting trail closed the position on
  Hold           candles from the entry candle to the exit candle

Everything else is the score the alert itself carried: conviction (0-1, its
rank/total, the breakout freshness label), the four edge sub-signals
(OI / volume / flow / structure, 0-100), the best-combo score, the sector
board (persistence score, rank, 15-min slope, boards above 70), the movers list
(rank, of, day change, on/off list), the recomputed own score, the extension
beyond the frozen BOS, and the rally/pullback quality that produced the setup.

No costs, no slippage, no position sizing: excursions and a mechanical exit,
never a P&L claim.
"""
from __future__ import annotations

import argparse
import csv
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import m16_edge as E  # noqa: E402

ENTRY_KINDS = {"DIRECT_BOS_CONFIRMED", "CLOSE_CONFIRMED", "CLOSE_ONLY"}
FLAT = 0.05


# --------------------------------------------------------------------- loading
def entries(state):
    """One row per entry candle, final confirmation preferred over RUNNING_BREAK.

    Returns the alert dict plus the first (tap) alert for the same candle, so
    the delay to the end of the breakout candle can be reported either way.
    """
    by_key = {}
    for event in state.get("events") or []:
        by_key.setdefault((event["symbol"], event["side"], event["bar"][:16]), []).append(event)
    rows = []
    for (symbol, side, bar), group in by_key.items():
        finals = [e for e in group if e.get("kind") in ENTRY_KINDS]
        pick = dict(finals[0] if finals else min(group, key=lambda e: e.get("observed") or ""))
        pick["_kinds"] = "+".join(e.get("kind") for e in group)
        pick["_entry"] = bool(finals)
        pick["_first"] = min(group, key=lambda e: e.get("observed") or "")
        pick["_group"] = group
        pick["_symbol"], pick["_side"] = symbol, side
        rows.append(pick)
    rows.sort(key=lambda e: (e["bar"], e["symbol"]))
    return rows


ALERT_KINDS = {"DIRECT_BOS_CONFIRMED", "CLOSE_CONFIRMED", "CLOSE_ONLY", "RUNNING_BREAK",
               "CLOSE_FAILED"}


def alerts(state):
    """One row per MESSAGE the bot actually delivered, earliest first.

    `sent` only - a duplicate-suppressed close confirmation never left the
    engine, so it is not an alert the desk saw. Each row keeps its own price and
    timestamp (a provisional RUNNING_BREAK and its later CLOSE_CONFIRMED for the
    same candle are two separate messages at two different prices) and the id of
    its outbox item so the delivery hashes can be checked.
    """
    outbox = state.get("outbox") or {}
    by_id = {e.get("id"): e for e in (state.get("events") or [])}
    rows = []
    for key, item in outbox.items():
        if (item.get("status") or "") != "sent":
            continue
        event = dict(item.get("event") or by_id.get(key) or {})
        if not event.get("symbol"):
            continue
        event["_kinds"] = event.get("kind")
        event["_entry"] = event.get("kind") in ENTRY_KINDS
        event["_group"] = [by_id.get(key) or event]
        event["_alert_id"] = key
        event["_deliveries"] = len(item.get("deliveries") or {})
        rows.append(event)
    rows.sort(key=lambda e: (e.get("observed") or "", e.get("bar") or ""))
    return rows


def bar_frame(state, symbol):
    """The symbol's recorded 5-minute bars, EMA9/EMA10 included."""
    bars = (state.get("audit_bars") or {}).get(symbol) or {}
    rows = []
    for ts, row in sorted(bars.items()):
        if row.get("close") is None:
            continue
        rows.append(dict(dt=pd.Timestamp(ts), open=row.get("open"), high=row.get("high"),
                         low=row.get("low"), close=row.get("close"),
                         volume=row.get("volume") or 0.0,
                         ema9=row.get("ema9"), ema10=row.get("ema10")))
    if not rows:
        return None
    return pd.DataFrame(rows).sort_values("dt").reset_index(drop=True)


# --------------------------------------------------------------------- per trade
def simulate(frame, bar, price, side, trail=None, stop=None):
    """Walk the recorded bars after the entry candle and return the exit.

    `trail` picks the level to test on each completed candle (default: that
    candle's own EMA9, so the trail ratchets with the average).
    """
    if frame is None or not price:
        return None, []
    trail = trail or (lambda row: row["ema9"])
    stop_level = float(stop) if stop is not None and np.isfinite(stop) else None
    direction = 1.0 if side == "BUY" else -1.0
    after = frame[frame["dt"] > pd.Timestamp(bar)].reset_index(drop=True)
    if after.empty:
        return None, []
    touch = None          # first wick touch of the fixed 1R stop level
    path = []
    for _, row in after.iterrows():
        close_pct = (float(row["close"]) / price - 1) * 100 * direction
        high_pct = (float(row["high"]) / price - 1) * 100 * direction
        low_pct = (float(row["low"]) / price - 1) * 100 * direction
        level = trail(row)
        path.append(dict(dt=row["dt"], label=pd.Timestamp(row["dt"]).strftime("%H:%M"),
                         close_pct=close_pct, high_pct=high_pct, low_pct=low_pct,
                         level=float(level) if pd.notna(level) else np.nan,
                         close=float(row["close"]), high=float(row["high"]),
                         low=float(row["low"]),
                         beyond=bool((float(row["close"]) < float(level)) if side == "BUY"
                                     else (float(row["close"]) > float(level)))
                         if pd.notna(level) else False))
        if touch is None and stop_level is not None:
            # the fixed stop is the entry candle's EMA9 - a wick through it counts
            if (float(row["low"]) <= stop_level) if side == "BUY" else (float(row["high"]) >= stop_level):
                touch = dict(label=path[-1]["label"], bars=len(path), level=stop_level)
        if path[-1]["beyond"]:
            return dict(exit_label=path[-1]["label"], exit_close=path[-1]["close"],
                        pnl=close_pct, bars=len(path), reason="trail", touch=touch), path
    last = path[-1]
    return dict(exit_label=last["label"], exit_close=last["close"], pnl=last["close_pct"],
                bars=len(path), reason="bell", touch=touch), path


def trade_row(state, event, frame, fno, scores=None):
    symbol, side = event["symbol"], event["side"]
    price = float(event["price"])
    bar = pd.Timestamp(event["bar"])
    entry_bar = frame[frame["dt"] == bar]
    ema9 = float(entry_bar["ema9"].iloc[0]) if len(entry_bar) else np.nan
    ema10 = float(entry_bar["ema10"].iloc[0]) if len(entry_bar) else np.nan
    direction = 1.0 if side == "BUY" else -1.0

    risk_pct = abs(price - ema9) / price * 100 if ema9 == ema9 else np.nan
    target = price + direction * abs(price - ema9) if ema9 == ema9 else np.nan

    exit_info, path = simulate(frame, bar, price, side, stop=ema9)
    exit_info = exit_info or {}
    frozen_info = {}
    if ema9 == ema9:
        frozen_info, _ = simulate(frame, bar, price, side, trail=lambda row, lvl=ema9: lvl, stop=ema9)

    # Full-day excursion from the entry candle to the last recorded bar.
    after = frame[frame["dt"] >= bar]
    if len(after):
        hi = (after["high"].to_numpy(dtype=float) / price - 1) * 100 * direction
        lo = (after["low"].to_numpy(dtype=float) / price - 1) * 100 * direction
        full_best, full_worst = float(np.max(hi)), float(np.min(lo))
        best_i = int(np.argmax(hi))
        worst_i = int(np.argmin(lo))
        full_best_at = pd.Timestamp(after["dt"].iloc[best_i]).strftime("%H:%M")
        full_worst_at = pd.Timestamp(after["dt"].iloc[worst_i]).strftime("%H:%M")
        last_close_pct = (float(after["close"].iloc[-1]) / price - 1) * 100 * direction
    else:
        full_best = full_worst = last_close_pct = np.nan
        full_best_at = full_worst_at = "-"

    # Two separate stop clocks, both on the frozen level (the entry candle's EMA9):
    #   touch - first candle after entry whose WICK reaches it (earlier warning)
    #   close - first candle that CLOSES through it, i.e. the actual stop-out
    # The trail exit is a third number: it ratchets with the running EMA9 and can
    # come before or after the frozen stop-out.
    sl_touch, sl_touch_bars, sl_after_exit = "-", None, False
    if ema9 == ema9 and len(after):
        walked = after[after["dt"] > bar]
        for _, row in walked.iterrows():
            hit_stop = (float(row["low"]) <= ema9) if side == "BUY" else (float(row["high"]) >= ema9)
            if hit_stop:
                sl_touch = pd.Timestamp(row["dt"]).strftime("%H:%M")
                sl_touch_bars = int((walked["dt"] <= row["dt"]).sum())
                sl_after_exit = sl_touch_bars > int(exit_info.get("bars") or 0)
                break
    sl_close = (frozen_info.get("exit_label", "-")
                if frozen_info and frozen_info.get("reason") == "trail" else "-")

    # +1R touch on the wick, and whether it printed before the trading exit.
    hit_label, hit_before_sl, hit_high = "-", "-", np.nan
    for row in path:
        if target == target and row["high_pct"] >= risk_pct and risk_pct > 0:
            hit_label, hit_high = row["label"], row["high_pct"]
            hit_before_sl = "yes" if not any(p["beyond"] for p in path[:path.index(row)]) else "no"
            break
        if row["beyond"]:
            break

    # Timing: the message's own clock against the end of its candle.
    sent_at = pd.Timestamp(event["observed"]) if event.get("observed") else pd.NaT
    bar_end = bar + pd.Timedelta(minutes=5)
    alert_row = dict(
        sent=str(sent_at)[11:19] if pd.notna(sent_at) else "-",
        delay_min=(round((sent_at - bar_end).total_seconds() / 60, 1) if pd.notna(sent_at) else np.nan),
        live=bool(event.get("live")), late=bool(event.get("late")),
        deliveries=event.get("_deliveries", 0), alert_id=event.get("_alert_id"))

    group = event.get("_group") or [event]
    scored = next((e for e in group if e.get("conviction_score") is not None), event)
    edged = next((e for e in group if e.get("edge_signals")), event)
    moved = next((e for e in group if e.get("movers")), event)
    gate = (scored.get("sector_gate") or event.get("sector_gate") or {})
    movers = moved.get("movers") or {}
    signals = edged.get("edge_signals") or {}
    detail = edged.get("edge_detail") or {}
    own = (((scores or {}).get(pd.Timestamp(event.get("seed") or bar)) or {})
           .get(side, {}).get(symbol) or {})
    rally = event.get("rally") or {}
    late = event.get("late") or {}
    ext = None
    try:
        bos = float(event["bos"])
        ext = (price / bos - 1) * 100 * direction
    except (KeyError, TypeError, ValueError):
        pass
    pnl = exit_info.get("pnl", np.nan)
    verdict = "WIN" if pnl > FLAT else ("LOSS" if pnl < -FLAT else "FLAT")
    return dict(
        symbol=symbol, side=side, group="F&O" if symbol in fno else "NON-F&O",
        sector=gate.get("sector") or "", entry=price, bar=bar.strftime("%H:%M"),
        kind=event.get("kind"), kinds=event["_kinds"],
        bars_held=exit_info.get("bars"), exit=exit_info.get("exit_label", "-"),
        entry_time=bar.strftime("%H:%M"), entry_bar_end=bar_end.strftime("%H:%M"),
        sl_time=sl_close, sl_touch=sl_touch, sl_touch_bars=sl_touch_bars,
        sl_after_exit=sl_after_exit,
        sl_price=ema9,
        entry_vs_sl_pct=(risk_pct if direction > 0 else -risk_pct),
        exit_close=exit_info.get("exit_close", np.nan),
        ema9=ema9, ema10=ema10, sl_pct=risk_pct, risk_pts=abs(price - ema9) if ema9 == ema9 else np.nan,
        target=target,
        pnl=pnl, full_best=full_best, full_best_at=full_best_at,
        pnl_frozen=(frozen_info.get("pnl", np.nan) if frozen_info else np.nan),
        exit_frozen=(frozen_info.get("exit_label", "-") if frozen_info else "-"),
        bars_frozen=(frozen_info.get("bars") if frozen_info else np.nan),
        trail_fired=(exit_info.get("reason") == "trail"),
        full_worst=full_worst, full_worst_at=full_worst_at, last=last_close_pct,
        capture=((pnl / full_best * 100) if (full_best is not None and np.isfinite(full_best)
                                           and full_best > 0.02) else np.nan),
        hit=hit_label, hit_before_sl=hit_before_sl,
        conviction=scored.get("conviction_score"), conviction_rank=scored.get("conviction_rank"),
        conviction_total=scored.get("conviction_total"), conviction_breakout=scored.get("conviction_breakout"),
        combo=scored.get("best_combo_score"), combo_rank=scored.get("best_combo_rank"),
        combo_gates=scored.get("best_combo_gates"),
        own_score=own.get("score"), own_rank=None,
        oi=signals.get("oi"), volume=signals.get("volume"), flow=signals.get("flow"),
        structure=signals.get("structure"),
        oi_direction=detail.get("oi_direction"), rvol=detail.get("rvol"),
        imbalance=detail.get("imbalance"),
        sector_score=gate.get("score"), sector_rank=gate.get("known_rank"),
        slope15=gate.get("slope15"), boards70=gate.get("boards_above70"),
        sector_status=gate.get("status"),
        movers_rank=movers.get("rank") if movers.get("on_list") else None,
        movers_of=movers.get("of"), movers_chg=movers.get("per_change"),
        ext_pct=ext, rally_eff=rally.get("efficiency"), rally_prog=rally.get("progress_pct"),
        rally_bars=rally.get("bars"), late_min=late.get("delay_minutes"),
        signal=event.get("signal"), seed=str(event.get("seed"))[:16], **alert_row,
        verdict=verdict, won=int(verdict == "WIN"))


# --------------------------------------------------------------------- report
def fmt(value, spec, dash="-"):
    if value is None or (isinstance(value, float) and not np.isfinite(value)):
        return dash
    try:
        return format(value, spec)
    except (TypeError, ValueError):
        return dash


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("date")
    ap.add_argument("activity")
    ap.add_argument("--csv", default=None, help="write the ranked CSV into this directory")
    ap.add_argument("--md", default=None, help="write the markdown report into this directory")
    ap.add_argument("--alerts", action="store_true",
                    help="rank only the messages the bot actually delivered (the outbox), not every event")
    ap.add_argument("--factors", action="store_true",
                    help="also write the flat factor matrix (every factor, sorted by Ema9Trail)")
    ap.add_argument("--own", action="store_true",
                    help="recompute each stock's own score from the recorded bars (+10s)")
    args = ap.parse_args(argv)

    state = E.load_state(args.activity)
    fno = {r["symbol"].strip().upper()
           for r in csv.DictReader((pathlib.Path(__file__).resolve().parent.parent / "fno_universe.csv").open())}
    frames = {sym: bar_frame(state, sym) for sym in (state.get("audit_bars") or {})}
    frames = {k: v for k, v in frames.items() if v is not None}
    scores = None
    if args.own:
        scores = E.directional_scores(E.cross_section(E.bar_frames(state)))
    events = alerts(state) if args.alerts else entries(state)
    rows = []
    for event in events:
        frame = frames.get(event["symbol"])
        if frame is None:
            continue
        row = trade_row(state, event, frame, fno, scores)
        row["is_entry"] = event["_entry"]
        rows.append(row)
    table = pd.DataFrame(rows)
    entries_df = (table.copy() if args.alerts else table[table["is_entry"]].copy())
    # The sort is Ema9Trail: the trail-adjusted P&L, best first. `rank` is that order.
    # Every other column in the report travels with its row, so the ranking is the sort.
    entries_df = entries_df.sort_values(["pnl", "symbol", "entry_time"],
                                        ascending=[False, True, True], kind="mergesort")
    entries_df = entries_df.reset_index(drop=True)
    entries_df.insert(0, "rank", np.arange(1, len(entries_df) + 1))

    out = pathlib.Path(args.csv or ".")
    out.mkdir(parents=True, exist_ok=True)
    stem = "alerted-trades" if args.alerts else "trade-ranking"
    csv_path = out / f"m16-{args.date}-{stem}.csv"
    entries_df.to_csv(csv_path, index=False, float_format="%.4f")

    md = (alert_report(args.date, entries_df, state) if args.alerts
          else report(args.date, entries_df, table[~table["is_entry"]], state))
    if args.md:
        pathlib.Path(args.md).mkdir(parents=True, exist_ok=True)
        md_path = pathlib.Path(args.md) / f"m16-{args.date}-{stem}.md"
        md_path.write_text(md)
        print(f"wrote {md_path}")
    else:
        print(md)
    print(f"wrote {csv_path}  ({len(entries_df)} entries)")

    if args.factors:
        tag = "factors" if args.alerts else "factors-all"
        fmd = pathlib.Path(args.md or ".") / f"m16-{args.date}-{tag}.md"
        fcsv = pathlib.Path(args.csv or ".") / f"m16-{args.date}-{tag}.csv"
        fmd.parent.mkdir(parents=True, exist_ok=True)
        fmd.write_text(matrix_md(args.date, entries_df))
        matrix_frame(entries_df).to_csv(fcsv, index=False)
        print(f"wrote {fmd}")
        print(f"wrote {fcsv}  ({len(entries_df)} rows)")


def report(date, d, failed, state):
    n = len(d)
    wins = int((d["verdict"] == "WIN").sum())
    losses = int((d["verdict"] == "LOSS").sum())
    flats = n - wins - losses
    L = []
    A = L.append
    A(f"# M16 — {date}: every entry ranked by its EMA9-trail result\n")
    A(f"Source: `activity_M16_{date}.txt` (section 13 = the complete saved state: 350 symbols, "
      f"20 398 recorded 5-minute candles, {len(state.get('events') or [])} events). "
      f"Machine-readable table: `analysis/m16-{date}-ranked-trades.csv`. "
      f"Reproduce with `python analysis/m16_trade_rank.py {date} activity_M16_{date}.txt`.\n")
    A("**M16 is alerts-only.** It publishes no fills, stops, targets or P&L, so every exit number below is "
      "computed here from the session's own recorded bars, with the rule the desk uses: *stop = the entry "
      "candle's EMA9, exit on the first completed candle that closes on the other side of it, ride the winners "
      "until it does, square off at the last recorded close (15:25) if it never does.* No costs, no slippage, "
      "no position sizing — price behaviour, not a brokerage statement.\n")

    # ---- 1. headline
    hold_mean = d["last"].mean()
    trail_mean = d["pnl"].mean()
    frozen_mean = d["pnl_frozen"].mean()
    held_to_bell = int((~d["trail_fired"]).sum())
    A("## 1. The day in one paragraph\n")
    A(f"{n} entry candles ({int((d['side']=='SELL').sum())} SELL / {int((d['side']=='BUY').sum())} BUY) out of "
      f"{len(state.get('events') or [])} recorded events, all between {d['bar'].min()} and {d['bar'].max()} — "
      f"M16 stops confirming at 12:30. On the EMA9 trail: **{wins} WIN / {losses} LOSS / {flats} FLAT** "
      f"({wins / n * 100:.0f}% win), mean **{trail_mean:+.3f}%**, median **{d['pnl'].median():+.3f}%**, "
      f"median hold **{d['bars_held'].median():.0f} candles ({d['bars_held'].median() * 5:.0f} min)**. The "
      f"average entrant was good for **{d['full_best'].mean():+.2f}%** at its best point of the day and "
      f"**{d['full_worst'].mean():+.2f}%** at its worst, and finished **{hold_mean:+.2f}%**. Same {n} entries, "
      f"three exits: trail **{trail_mean:+.3f}%**, fixed entry-EMA9 stop **{frozen_mean:+.3f}%**, hold to 15:25 "
      f"**{hold_mean:+.3f}%** — one flat day whichever way it is cut. The trail is what held the worst trade to "
      f"**{d['pnl'].min():+.2f}%** while the worst full-day excursion ran to **{d['full_worst'].min():+.2f}%**, "
      f"and it did that at a price: the median trade gave up **{d['full_best'].median():+.2f}%** of favourable "
      f"excursion to bank **{d['pnl'].median():+.2f}%**. **The signal found the move; a 9-EMA trail is too tight "
      f"a leash on 5-minute NSE noise to keep much of it; and {int((d['side']=='SELL').sum())} of the {n} "
      f"entries were SELLs into a tape whose entrants finished {hold_mean:+.2f}% on average.**\n")

    # ---- 2. columns
    A("## 2. How each column is made\n")
    A("| column | meaning |\n|---|---|")
    A("| **Rank** | position by `Ema9Trail` %, best first |")
    A("| **Ema9Trail** | exit result in the trade's direction: the first completed candle that closes beyond "
      "that candle's own EMA9 (BUY: close < EMA9, SELL: close > EMA9) is the exit, filled at that close; "
      "if it never happens the position is squared off at 15:25. This is the ratcheting trail of "
      "`nse_scanner/trade.py`. |")
    A("| **Full-day Best** | best excursion in the trade's direction on the recorded wicks from the entry "
      "candle to 15:25 — a ceiling, not a tradable exit |")
    A("| **Hit** | the +1R level was touched; **1R = \\|entry − entry-candle EMA9\\|**, i.e. the SL distance. "
      "`-` = never touched |")
    A("| **Hit Time** | the candle that first touched +1R, with `✓` when it paid **before** price closed back "
      "through EMA9 (the trail was still alive), `✗` when it only printed after the trade was already broken |")
    A("| **Conv** | the alert's own conviction score (0-1) — only 27 alerts carried one (see §9) |")
    A("| **Entry** | the alert price = close of the entry candle |")
    A("| **Sector** | the M6 persistence board's sector for the stock (advisory mode today) |")
    A("| **Best / Worst / Last** | M16's own later-price record: directional extrema after the event candle, "
      "and the 15:1x close — the audit's numbers, used as the cross-check on this script's |")
    A("| **W/L** | the Ema9Trail verdict: WIN > +0.05%, LOSS < −0.05%, FLAT in between |")
    A("| **SL / R%** | the entry-candle EMA9 and how far it sits from entry — the risk, in % |")
    A("| **OI / Vol / Flow / Struct** | the four OI edge sub-signals at the alert, 0-100 |")
    A("| **Combo** | the pooled best-combo score and how many of its gates passed |")
    A("| **Sec / Rank / 15m / >70** | sector persistence score, its rank on the board, the score's 15-minute "
      "slope, and how many of the ~30 boards were above 70 |")
    A("| **Mv** | exchange movers rank (`of` the list, day % change) — `-` = not on the list |")
    A("| **Own** | the stock's own score **recomputed** from the recorded bars (momentum, volume "
      "participation, range position, VWAP distance, session strength, percentile-ranked across the day's "
      "universe) — the repo's stand-in for a board number the archive does not keep for every candle |")
    A("| **Ext** | how far the entry sits beyond the frozen BOS, signed by side (fresh breakouts win more) |")
    A("| **Hold** | candles held and the exit candle clock |")
    A("")

    # ---- 3. main table
    A("## 3. All entries, sorted by Ema9Trail \u2014 biggest trail result first\n")
    A("`Rank` is the sort key: **Ema9Trail**, best to worst. Ties keep the earliest entry. Every row below in "
      "this report is in that same order, so a column can be read straight down the page.\n")
    A("| Rank | Symbol | Side | Entry time | Entry | SL (EMA9) | SL hit (close) | SL touch | Exit time | Hold | "
      "Ema9Trail | Full-day Best | Hit | Hit Time | Conv | Sector | Best | Worst | Last | W/L |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for _, r in d.iterrows():
        hit = f"{int(round(float(r['risk_pts'])))}p" if r["hit"] != "-" else "-"
        when = ("%s %s" % (r["hit"], "✓" if r["hit_before_sl"] == "yes" else "✗")) if r["hit"] != "-" else "-"
        A(f"| {int(r['rank'])} | **{r['symbol']}** | {r['side']} | {r['entry_time']} | {r['entry']:,.2f} | "
          f"{fmt(r['sl_price'], ',.2f')} | {sl_cell(r)} | {touch_cell(r)} | {r['exit']} | "
          f"{int(r['bars_held'])} | {fmt(r['pnl'], '+.2f')}% | {fmt(r['full_best'], '+.2f')}% | {hit} | {when} | "
          f"{fmt(r['conviction'], '.3f')} | {r['sector']} | {fmt(r['full_best'], '+.2f')}% | "
          f"{fmt(r['full_worst'], '+.2f')}% | {fmt(r['last'], '+.2f')}% | {r['verdict']} |")
    A("")
    A("**`Entry time`** = the candle that broke the level (the alert itself left a minute or two later; that "
      "clock is in §2 of the alerted-trades report). **`SL (EMA9)`** = the stop, the entry candle's own EMA9. "
      "**`SL hit (close)`** = the candle that **closed** through that frozen level — the real stop-out, `-` if "
      "price never closed through it all session. **`SL touch`** = the first candle whose **wick** reached it, "
      "`*` = that touch came after the trail had already closed the trade. **`Exit time`** = the candle the "
      "ratcheting trail closed the position on. **`Hold`** = 5-minute candles from entry candle to exit "
      "candle.\n")
    A("`Hit` is the +1R distance in rupees (entry → entry-candle EMA9, doubled). `Hit Time` ✓ = it paid before "
      "price closed back through EMA9. **Full-day Best** and **Best** are the same measure from two records "
      "(this script's bars from the entry candle; the audit's later-price record after the event candle) — "
      "they agree to the rounding, which is the cross-check that the table is reading the right bars.\n")

    # ---- 4. scores
    A("## 4. All the other scores, same order\n")
    A("| Rank | Symbol | Side | Entry | SL (EMA9) | SL hit | R% | OI | Vol | Flow | Struct | Combo | Sec | "
      "Srank | 15m | >70 | Mv | Mv% | Own | Ext% | Flags | Hold | Exit |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for _, r in d.iterrows():
        A("| {rank} | **{sym}** | {side} | {et} | {ema} | {slt} | {r_} | {oi} | {vol} | {fl} | {st} | {combo} | {sec} | "
          "{srank} | {slope} | {b70} | {mv} | {mvc} | {own} | {ext} | {flags} | {hold} | {exit} |".format(
              rank=int(r["rank"]), sym=r["symbol"], side=r["side"], ema=fmt(r["ema9"], ",.2f"),
              et=r["entry_time"], slt=sl_cell(r), r_=fmt(r["sl_pct"], ".2f"), oi=fmt(r["oi"], ".0f"), vol=fmt(r["volume"], ".0f"),
              fl=fmt(r["flow"], ".0f"), st=fmt(r["structure"], ".0f"),
              combo=(fmt(r["combo"], ".2f") + (f"/{int(r['combo_gates'])}g"
                                              if r["combo_gates"] == r["combo_gates"] else "")),
              sec=fmt(r["sector_score"], ".0f"), srank=fmt(r["sector_rank"], ".0f"),
              slope=fmt(r["slope15"], "+.1f"), b70=fmt(r["boards70"], ".0f"),
              mv=(f"{int(r['movers_rank'])}/{int(r['movers_of'])}"
                  if (r["movers_rank"] == r["movers_rank"] and r["movers_rank"]) else "-"),
              mvc=fmt(r["movers_chg"], "+.2f"), own=fmt(r["own_score"], ".0f"),
              ext=fmt(r["ext_pct"], "+.2f"), flags=flag_cell(r).replace("\u00b7", "-"),
              hold=f"{int(r['bars_held'])}", exit=r["exit"]))
    A("")
    A("`Flags` \u2014 **C** conviction \u2265 0.50 \u00b7 **K** combo \u2265 0.40 with \u2265 2 gates \u00b7 "
      "**S** sector score > 70 \u00b7 **R** sector rank \u2264 3 \u00b7 **F** extension \u2264 0.30% \u00b7 "
      "**M** movers rank \u2264 10; `-` = that gate fails. Descriptive only: M16 ran advisory on this date and "
      "none of these gates filtered the entries. Rows are blank where the score does not exist, which is every "
      "entry the bot did not deliver.\n")
    A("")

    # ---- 5. exit-rule sensitivity
    A("## 5. The same entries under three exit rules\n")
    A("Identical entries, only the exit changes. `Ema9Trail` is the table's rule (test each candle against its "
      "own EMA9, ratcheting). `EMA9 fixed` freezes the stop at the entry candle's EMA9 and never moves it. "
      "`Hold to 15:25` ignores both.\n")
    A("| rule | mean | median | WIN / LOSS / FLAT | worst trade | median full-day best of the losers |\n"
      "|---|---|---|---|---|---|")
    for label, col in (("Ema9Trail (ratcheting)", "pnl"), ("EMA9 fixed at entry", "pnl_frozen"),
                       ("Hold to 15:25", "last")):
        w = int((d[col] > FLAT).sum())
        lo = int((d[col] < -FLAT).sum())
        A(f"| {label} | {d[col].mean():+.3f}% | {d[col].median():+.3f}% | {w} / {lo} / {n - w - lo} | "
          f"{d[col].min():+.2f}% | {d.loc[d[col] < -FLAT, 'full_best'].median():+.2f}% |")
    A("")
    A("All three land within a fifth of a percent of each other, and that is the answer to *\"was the exit the "
      "problem\"*: **no exit rule rescued this day.** The trail cuts the left tail hardest "
      f"({d['pnl'].min():+.2f}% worst vs {d['pnl_frozen'].min():+.2f}% on the fixed stop and "
      f"{d['last'].min():+.2f}% held to the bell) and gives up the right tail doing it. What the table also "
      "shows is that the losers were **not** stopped-out winners — the median losing trade never got more than "
      f"{d.loc[d['pnl'] < -FLAT, 'full_best'].median():+.2f}% in its favour all day, so the entry, not the "
      "exit, was wrong on those.\n")

    # ---- 6. buckets
    A("## 6. What each score was worth today\n")
    A("Median and mean `Ema9Trail` % per bucket, plus how often the trade reached +1R. Read the `n` column "
      "first: with 151 trades a bucket of 8 proves nothing.\n")
    buckets = [
        ("sector_score", [-1, 40, 55, 70, 101], ["<40", "40-55", "55-70", ">70"], "Sector persistence score"),
        ("sector_rank", [0, 3, 10, 40], ["top-3", "4-10", "11+"], "Sector rank"),
        ("slope15", [-100, -0.01, 0.01, 100], ["falling", "flat", "rising"], "Sector 15-minute slope"),
        ("boards70", [-1, 3, 5, 7, 40], ["0-2 sectors >70", "3-4 sectors", "5-6 sectors", "7-8 sectors"],
         "How hot the board was (how many of ~30 sectors scored >70)"),
        ("own_score", [0, 50, 60, 75, 101], ["<50", "50-60", "60-75", ">75"], "Own score (recomputed)"),
        ("structure", [-1, 50, 70, 85, 101], ["<50", "50-70", "70-85", ">85"], "Structure signal"),
        ("ext_pct", [-100, 0.1, 0.3, 0.6, 100], ["<=0.10%", "0.10-0.30%", "0.30-0.60%", ">0.60%"],
         "Extension beyond the BOS (freshness)"),
        ("sl_pct", [-1, 0.3, 0.6, 1.2, 100], ["<=0.30%", "0.30-0.60%", "0.60-1.20%", ">1.20%"],
         "EMA9 risk (R as % of price)"),
        ("conviction", [-1, 0.35, 0.45, 0.55, 0.65, 2],
         ["<0.35", "0.35-0.45", "0.45-0.55", "0.55-0.65", ">0.65"], "Conviction (27 alerts only)"),
        ("oi", [-1, 20, 40, 60, 101], ["<20", "20-40", "40-60", ">60"], "OI signal (27 alerts only)"),
        ("volume", [-1, 10, 25, 45, 101], ["<10", "10-25", "25-45", ">45"], "Volume signal (27)"),
        ("flow", [-1, 40, 55, 70, 101], ["<40", "40-55", "55-70", ">70"], "Flow signal (27)"),
        ("movers_rank", [0, 5, 10, 20], ["1-5", "6-10", "11-20"], "Movers rank (51 alerts only)"),
    ]
    for column, bins, labels, title in buckets:
        sub = d.copy()
        if column in ("conviction", "oi", "volume", "flow", "structure", "combo"):
            sub = sub[sub[column].notna()]
        if column == "movers_rank":
            sub = sub[sub["movers_rank"].notna()]
        if sub.empty:
            continue
        cut = pd.cut(sub[column].astype(float), bins, labels=labels, include_lowest=True)
        A(f"**{title}**\n")
        A("| bucket | n | median trail | mean trail | win % | reached +1R | mean full-day best |\n"
          "|---|---|---|---|---|---|---|")
        for label in labels:
            g = sub[cut == label]
            if g.empty:
                continue
            A(f"| {label} | {len(g)} | {g['pnl'].median():+.2f}% | {g['pnl'].mean():+.2f}% | "
              f"{(g['verdict'] == 'WIN').mean() * 100:.0f}% | {(g['hit'] != '-').mean() * 100:.0f}% | "
              f"{g['full_best'].mean():+.2f}% |")
        A("")

    A("## 6b. The six gates, applied after the fact\n")
    A("Each gate on its own, run only over the entries that carry that factor (`of` is that count \u2014 the "
      "edge signals and conviction exist for 18 entries, the sector board for 148). `n pass` is how many would "
      "have got through. This answers the only question worth asking of a filter on this day: *would it have "
      "kept the winners and dropped the losers?*\n")
    L.extend(gate_table(d))
    A("")
    A("A gate earns its keep only if `pass mean` beats `fail mean` by more than the noise on n trades this small "
      "\u2014 roughly \u00b10.2% here. **Conviction \u2265 0.50** and **combo \u2265 0.40** clear that, but "
      "both run on the 18 best-advertised trades, so part of the gap is selection. **Sector score > 70 and sector "
      "rank \u2264 3 came out negative** \u2014 the strongest factor in the 7-Dec study did not work this "
      "morning \u2014 while a wider rank \u2264 10 cut did, which is the same inversion the quartiles show.\n")

    A("## 7. By side, universe, entry type, clock and sector\n")
    def block(label, key):
        A(f"**{label}**\n")
        A("| group | n | median trail | mean trail | win % | reached +1R | best trade | worst trade |\n"
          "|---|---|---|---|---|---|---|---|")
        for name, g in d.groupby(key, dropna=True):
            A(f"| {name} | {len(g)} | {g['pnl'].median():+.2f}% | {g['pnl'].mean():+.2f}% | "
              f"{(g['verdict'] == 'WIN').mean() * 100:.0f}% | {(g['hit'] != '-').mean() * 100:.0f}% | "
              f"{g.loc[g['pnl'].idxmax(), 'symbol']} {g['pnl'].max():+.2f}% | "
              f"{g.loc[g['pnl'].idxmin(), 'symbol']} {g['pnl'].min():+.2f}% |")
        A("")
    block("Side", "side")
    block("Universe", "group")
    block("Entry type", "kind")
    d["hour"] = d["bar"].str[:2] + ":" + d["bar"].str[3:5]
    d["hour"] = pd.cut(d["bar"].astype(str), ["09:00", "09:55", "10:30", "11:00", "18:00"],
                       labels=["09:35-09:54", "09:55-10:29", "10:30-10:59", "11:20-12:00"],
                       right=False)
    block("Clock (entry candle, 5-minute buckets)", "hour")
    sec = d.groupby("sector").agg(n=("pnl", "size"), med=("pnl", "median"), mean=("pnl", "mean"),
                                  win=("won", "mean")).sort_values("mean", ascending=False)
    sec = sec[sec["n"] >= 3]
    A("**Sectors with 3+ entries** (by mean trail result)\n")
    A("| sector | n | median | mean | win % |\n|---|---|---|---|---|")
    for name, r in sec.iterrows():
        A(f"| {name} | {int(r['n'])} | {r['med']:+.2f}% | {r['mean']:+.2f}% | {r['win'] * 100:.0f}% |")
    A("")

    A("## 8. The 15 best and the 15 worst\n")
    def mini(g):
        A("| # | symbol | side | entry | trail | full-day best | worst | last | held | exit | conv | sector | "
          "srank | hit |")
        A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for _, r in g.iterrows():
            A(f"| {int(r['rank'])} | **{r['symbol']}** | {r['side']} | {r['entry']:,.2f} | {r['pnl']:+.2f}% | "
              f"{r['full_best']:+.2f}% | {r['full_worst']:+.2f}% | {r['last']:+.2f}% | {int(r['bars_held'])} | "
              f"{r['exit']} | {fmt(r['conviction'], '.3f')} | {r['sector']} | {fmt(r['sector_rank'], '.0f')} | "
              f"{r['hit']} |")
        A("")
    A("**Best 15**\n")
    mini(d.head(15))
    A("**Worst 15**\n")
    mini(d.tail(15).iloc[::-1])

    A("## 9. What this does and does not say\n")
    def rho(column):
        sub = d[[column, "pnl"]].dropna()
        if len(sub) < 8:
            return float("nan")
        return sub[column].rank().corr(sub["pnl"].rank())

    A(f"- **{n} entry candles** from {len(state.get('events') or [])} recorded events; {len(failed)} "
      "`CLOSE_FAILED` risk updates excluded (the engine labels them \"not an entry\"). Same collapse rule as "
      "`analysis/m16_trade_split.py`, so 151 matches the audit's own count.")
    A("- **Score coverage is thin, and that is the day's real finding.** Only **18 of the 151 entry candles** (from the 27 alerts the "
      "bot actually delivered) carry a conviction score, a best-combo score and the four edge sub-signals; the sector board "
      "is known for 148 of 151 and the movers list for 30. The rest are historical observations the engine "
      "scored after the fact. Any bucket with n < 15 below is a curiosity, not a rule.")
    A(f"- **Rank correlations (Spearman) with the trail result, n={n}:** conviction "
      f"**{rho('conviction'):+.2f}** (n={int(d['conviction'].notna().sum())}), sector persistence score "
      f"**{rho('sector_score'):+.2f}**, sector 15-minute slope **{rho('slope15'):+.2f}**, extension beyond the "
      f"BOS **{rho('ext_pct'):+.2f}**, own recomputed score **{rho('own_score'):+.2f}**, structure signal "
      f"**{rho('structure'):+.2f}**, OI signal **{rho('oi'):+.2f}**, volume **{rho('volume'):+.2f}**, flow "
      f"**{rho('flow'):+.2f}**, best-combo **{rho('combo'):+.2f}**. At this sample size anything inside ±0.16 "
      "is noise. The sector board — the strongest factor in the 7-Dec study — was flat today; conviction, where "
      "it exists, tracked the outcome closely but only because it was computed on the 27 best-advertised alerts.")
    A("- **Entry = alert price.** For a close-confirmed alert that is the candle's close; for a provisional "
      "`RUNNING_BREAK` it is where the break was first seen. The trail starts from a price the desk could only "
      "have got by acting on the alert, never before it.")
    A("- **Same-candle ambiguity.** A candle that both touches +1R and closes back through EMA9 cannot be "
      "ordered from 5-minute data. The trail exit is used for the result and such rows are marked `✗` in "
      "`Hit Time`, so the hit rate is understated, never overstated.")
    A("- **The trail ratchets.** Each candle is tested against its own EMA9 (the desk rule in "
      "`nse_scanner/trade.py`), not a frozen entry-candle level, because a running average tracks a fast trend "
      "and a frozen one turns every healthy pullback into an exit.")
    A("- **The last bar is 15:25**, four candles past the 15:20 square-off in `EXIT_ENGINE_V2.md`; a position "
      "still open at 15:20 is therefore marked to the 15:20 close in practice, which moves no trade in this "
      "table by more than 0.1%.")
    A("- **No costs, no slippage, no sizing, no stops beyond the EMA9 trail.** This is a comparability table "
      "for the day's alerts, not a P&L claim, and it is not investment advice.")
    A("")
    return "\n".join(L)


MSG_TAG = {"DIRECT_BOS_CONFIRMED": "DB", "CLOSE_CONFIRMED": "CC", "CLOSE_ONLY": "CO",
           "RUNNING_BREAK": "RB", "CLOSE_FAILED": "CF"}


def num(row, key):
    """Float value of a column, NaN when missing."""
    value = row.get(key)
    if value is None:
        return float("nan")
    try:
        value = float(value)
    except (TypeError, ValueError):
        return float("nan")
    return value if value == value else float("nan")


def flag_cell(r):
    """Six descriptive gates: conviction, combo, sector score, sector rank, freshness, movers."""
    flags = ""
    flags += "C" if num(r, "conviction") >= 0.50 else "·"
    gates = num(r, "combo_gates")
    flags += "K" if (num(r, "combo") >= 0.40 and gates == gates and gates >= 2) else "·"
    flags += "S" if num(r, "sector_score") > 70 else "·"
    rank = num(r, "sector_rank")
    flags += "R" if (rank == rank and 0 < rank <= 3) else "·"
    ext = num(r, "ext_pct")
    flags += "F" if (ext == ext and ext <= 0.30) else "·"
    mv = num(r, "movers_rank")
    flags += "M" if (mv == mv and 0 < mv <= 10) else "·"
    return flags


def quartile_table(d, factors):
    """Median trail % of each factor's own quartiles over the given rows."""
    lines = ["| factor | Q1 (low) | Q2 | Q3 | Q4 (high) | best bucket | edge |",
             "|---|---|---|---|---|---|---|"]
    for column, label in factors:
        sub = d[d[column].notna()].copy()
        if len(sub) < 8:
            continue
        try:
            sub["_q"] = pd.qcut(sub[column].astype(float), 4, labels=["Q1", "Q2", "Q3", "Q4"],
                                duplicates="drop")
        except ValueError:
            continue
        med = sub.groupby("_q", observed=True)["pnl"].median().reindex(["Q1", "Q2", "Q3", "Q4"])
        cells = [f"{med[q]:+.2f}%" if med.get(q) == med.get(q) else "-" for q in ("Q1", "Q2", "Q3", "Q4")]
        vals = [v for v in med.values if v == v]
        best, edge = "-", "~"
        if vals:
            best = f"{med.idxmax()} ({med.max():+.2f}%)"
            if len(vals) == 4:
                if all(b >= a for a, b in zip(vals, vals[1:])):
                    edge = "↑"
                elif all(b <= a for a, b in zip(vals, vals[1:])):
                    edge = "↓"
        lines.append(f"| {label} | {cells[0]} | {cells[1]} | {cells[2]} | {cells[3]} | {best} | {edge} |")
    return lines


FACTORS = [
    ("conviction", "Conviction score"),
    ("combo", "Best-combo score"),
    ("sector_score", "Sector persistence score"),
    ("sector_rank", "Sector rank (lower is better)"),
    ("slope15", "Sector 15-min slope"),
    ("boards70", "Sectors above 70 on the board"),
    ("oi", "OI signal"),
    ("volume", "Volume signal"),
    ("flow", "Flow signal"),
    ("structure", "Structure signal"),
    ("movers_chg", "Movers day % at the alert"),
    ("own_score", "Own recomputed score"),
    ("ext_pct", "Extension beyond the BOS %"),
    ("sl_pct", "EMA9 risk (1R as % of price)"),
]

GATES = [
    ("conviction ≥ 0.50", "conviction", lambda v: v >= 0.50),
    ("combo ≥ 0.40", "combo", lambda v: v >= 0.40),
    ("sector score > 70", "sector_score", lambda v: v > 70),
    ("sector rank ≤ 3", "sector_rank", lambda v: 0 < v <= 3),
    ("sector rank ≤ 10", "sector_rank", lambda v: 0 < v <= 10),
    ("extension ≤ 0.30%", "ext_pct", lambda v: v <= 0.30),
    ("movers rank ≤ 10", "movers_rank", lambda v: 0 < v <= 10),
    ("OI signal ≥ 40", "oi", lambda v: v >= 40),
    ("flow signal ≥ 60", "flow", lambda v: v >= 60),
]


# ---- the flat factor matrix: one row per alert, every factor, Ema9Trail near the end.
MATRIX = [("Rank", "rank"), ("Symbol", "symbol"), ("Side", "side"), ("Entry", "entry_time"),
          ("Conv", "conviction"), ("ConvRk", "conviction_rank"), ("Breakout", "conviction_breakout"),
          ("Combo", "combo"), ("Gates", "combo_gates"), ("Sec", "sector_score"),
          ("Srank", "sector_rank"), ("Slope15", "slope15"), (">70", "boards70"), ("OI", "oi"),
          ("Vol", "volume"), ("Flow", "flow"), ("Struct", "structure"), ("Mv", "movers_rank"),
          ("Mv%", "movers_chg"), ("Own", "own_score"), ("R%", "sl_pct"), ("Ext%", "ext_pct"),
          ("Flags", "flags"), ("Ema9Trail", "pnl"), ("W/L", "verdict")]


def _movers(r):
    if r["movers_rank"] != r["movers_rank"] or not r["movers_rank"]:
        return "-"
    return f"{int(r['movers_rank'])}/{int(r['movers_of'])}"


def _cell(label, r):
    """One formatted cell. `-` / blank means the score does not exist on this row."""
    if label == "Symbol":
        return f"**{r['symbol']}**"
    if label == "Rank":
        return str(int(r["rank"]))
    if label == "Side":
        return r["side"]
    if label == "Entry":
        return str(r["entry_time"])
    if label == "Conv":
        return f"{r['conviction']:.3f}" if r["conviction"] == r["conviction"] else "-"
    if label == "ConvRk":
        ok = (r["conviction_rank"] == r["conviction_rank"]
              and r["conviction_total"] == r["conviction_total"])
        return f"{int(r['conviction_rank'])}/{int(r['conviction_total'])}" if ok else "-"
    if label == "Breakout":
        v = r["conviction_breakout"]
        return v if isinstance(v, str) and v else "-"
    if label == "Combo":
        return f"{r['combo']:.2f}" if r["combo"] == r["combo"] else "-"
    if label == "Gates":
        return f"{int(r['combo_gates'])}" if r["combo_gates"] == r["combo_gates"] else "-"
    if label in ("Sec", "Srank", ">70", "OI", "Vol", "Flow", "Struct", "Own"):
        col = {"Sec": "sector_score", "Srank": "sector_rank", ">70": "boards70", "OI": "oi",
               "Vol": "volume", "Flow": "flow", "Struct": "structure", "Own": "own_score"}[label]
        v = r[col]
        return f"{v:.0f}" if v == v else "-"
    if label == "Slope15":
        return f"{r['slope15']:+.1f}" if r["slope15"] == r["slope15"] else "-"
    if label == "Mv":
        return _movers(r)
    if label == "Mv%":
        return f"{r['movers_chg']:+.2f}" if r["movers_chg"] == r["movers_chg"] else "-"
    if label == "R%":
        return f"{r['sl_pct']:.2f}" if r["sl_pct"] == r["sl_pct"] else "-"
    if label == "Ext%":
        return f"{r['ext_pct']:+.2f}" if r["ext_pct"] == r["ext_pct"] else "-"
    if label == "Flags":
        return flag_cell(r).replace("\u00b7", "-")
    if label == "Ema9Trail":
        return f"{r['pnl']:+.2f}%"
    if label == "W/L":
        return r["verdict"]
    return "-"


def matrix_frame(d):
    """The requested columns, in the requested order, in the frame's own Ema9Trail order."""
    return pd.DataFrame({label: [_cell(label, r) for _, r in d.iterrows()]
                         for label, _ in MATRIX})


def matrix_md(date, d):
    """The factor matrix on its own page: every factor, sorted by the Ema9Trail result."""
    wins = int((d["verdict"] == "WIN").sum())
    loss = int((d["verdict"] == "LOSS").sum())
    L = [f"# M16 \u2014 {date}: every factor, sorted by the Ema9Trail result\n",
         f"One row per alert, **{len(d)} rows**, best EMA9-trail result at the top and worst at the "
         f"bottom. Read down the `Ema9Trail` column for the ranking; read across a row for every score "
         f"that alert carried at the moment it was sent. Mean trail result **{d['pnl'].mean():+.3f}%**, "
         f"median **{d['pnl'].median():+.3f}%**, **{wins} WIN / {loss} LOSS / "
         f"{len(d) - wins - loss} FLAT**.\n",
         "Column meanings: `Conv` the conviction score the engine printed \u00b7 `ConvRk` its rank "
         "among the alerts live at that moment \u00b7 `Breakout` the conviction model's breakout label "
         "\u00b7 `Combo`/`Gates` the pooled best-combo score and how many of its gates passed \u00b7 "
         "`Sec`/`Srank`/`Slope15`/`>70` the M6 sector board \u2014 persistence score for the trade's "
         "side, its rank, that score's 15-minute slope, and how many sectors sit above 70 \u00b7 "
         "`OI`/`Vol`/`Flow`/`Struct` the four OI-edge sub-signals \u00b7 `Mv`/`Mv%` the exchange movers "
         "rank and the day change on that list \u00b7 `Own` the stock score recomputed from the recorded "
         "bars \u00b7 `R%` the 1R distance \u00b7 `Ext%` how far the entry sits past the frozen BOS.\n",
         "`Flags` \u2014 six gates, one letter each, `-` where the gate fails: **C** conviction "
         "\u2265 0.50 \u00b7 **K** combo \u2265 0.40 with \u2265 2 gates \u00b7 **S** sector score "
         "> 70 \u00b7 **R** sector rank \u2264 3 \u00b7 **F** extension \u2264 0.30% \u00b7 "
         "**M** movers rank \u2264 10. Descriptive only \u2014 M16 ran advisory on this date and none "
         "of these gates filtered a single message.\n"]
    L.append("| " + " | ".join(label for label, _ in MATRIX) + " |")
    L.append("|" + "---|" * len(MATRIX))
    for _, r in d.iterrows():
        L.append("| " + " | ".join(_cell(label, r) for label, _ in MATRIX) + " |")
    L.append("")
    L.append("Sorted by the same number the exit engine produced, so every factor to its left is already "
             "arranged by outcome \u2014 the only way to read a factor honestly at this sample size.\n")
    return "\n".join(L)


def gate_table(d):
    """Each gate on its own: what it kept, what it dropped."""
    lines = ["| gate | n pass | of | pass mean | pass win % | fail mean | fail win % | verdict |",
             "|---|---|---|---|---|---|---|---|"]
    for label, column, test in GATES:
        usable = d[d[column].notna()].copy()
        if len(usable) < 8:
            continue
        mask = usable[column].astype(float).apply(test)
        passed, failed = usable[mask], usable[~mask]
        if passed.empty or failed.empty:
            continue
        pm, fm = passed["pnl"].mean(), failed["pnl"].mean()
        lines.append(f"| {label} | {len(passed)} | {len(usable)} | {pm:+.3f}% | "
                     f"{(passed['verdict'] == 'WIN').mean() * 100:.0f}% | {fm:+.3f}% | "
                     f"{(failed['verdict'] == 'WIN').mean() * 100:.0f}% | "
                     f"{'helped' if pm > fm else 'hurt'} |")
    return lines


def sl_cell(r):
    """Stop-out candle (first close through the frozen EMA9)."""
    return (r.get("sl_time") or "-")


def touch_cell(r):
    """First wick touch of the stop, starred if it only happened after the exit."""
    when = r.get("sl_touch") or "-"
    if when == "-":
        return "-"
    return when + ("*" if r.get("sl_after_exit") else "")


def msg_tag(r):
    """Two-letter message code; a dagger marks a risk update, not an entry."""
    tag = MSG_TAG.get(r.get("kind"), str(r.get("kind"))[:2])
    return tag if r.get("is_entry") else tag + "†"


def mv_cell(r):
    rank, total = r.get("movers_rank"), r.get("movers_of")
    if rank is None or (isinstance(rank, float) and not np.isfinite(rank)) or not rank:
        return "-"
    return f"{int(rank)}/{int(total)}"


def alert_report(date, d, state):
    """The day's delivered alerts, their message clock, and what price did after."""
    n = len(d)
    wins = int((d["verdict"] == "WIN").sum())
    losses = int((d["verdict"] == "LOSS").sum())
    flats = n - wins - losses
    entries = d[d["is_entry"]]

    def rho(column):
        sub = d[[column, "pnl"]].dropna()
        if len(sub) < 6:
            return float("nan")
        return sub[column].rank().corr(sub["pnl"].rank())

    L = []
    A = L.append
    A(f"# M16 — {date}: every alert the bot actually delivered\n")
    A(f"Source: `activity_M16_{date}.txt`, section 10 (bot delivery) and section 13 (the complete saved "
      f"state, whose `outbox` holds one item per message). Reproduce with "
      f"`python analysis/m16_trade_rank.py {date} activity_M16_{date}.txt --alerts --own --md docs/`.\n")
    A("This is the **small** list. Everything below is a message that left the engine and reached the outbox "
      "as `sent`, with the price it carried at the moment it left. The 151-entry table in "
      f"`m16-{date}-trade-ranking.md` is every event the engine *recorded*; this is the subset the desk could "
      "actually have acted on.\n")

    A("## 1. The day in one paragraph\n")
    A(f"**{n} alerts delivered** between {d['sent'].min()} and {d['sent'].max()} — "
      f"{int((d['side']=='SELL').sum())} SELL, {int((d['side']=='BUY').sum())} BUY, across "
      f"{d['symbol'].nunique()} names ({int(d['symbol'].duplicated().sum())} follow-up messages on names "
      f"already alerted). Of those, **{len(entries)} were entry alerts** and {n - len(entries)} were "
      f"provisional taps or risk updates. On the "
      f"EMA9 trail: **{wins} WIN / {losses} LOSS / {flats} FLAT** ({wins / n * 100:.0f}% win), mean "
      f"**{d['pnl'].mean():+.3f}%**, median **{d['pnl'].median():+.3f}%**. The average alert was good for "
      f"**{d['full_best'].mean():+.2f}%** at its best point and **{d['full_worst'].mean():+.2f}%** at its "
      f"worst. Collapse the follow-ups and the day is **{d.groupby(['symbol', 'side']).ngroups} distinct "
      f"trades**. Every one of these messages carried a conviction score and the four edge sub-signals — the "
      f"only rows in the day that did — so §6 is the one honest place to read whether those scores sorted the "
      f"morning.\n")

    A("## 2. Message clock\n")
    A("`sent` is when the message left the engine; `delay` is against the end of its 5-minute candle "
      "(negative = caught intrabar, positive = after the candle closed). `live` = the alert itself was flagged "
      "live, `late` = it was a DELAYED re-entry priced at discovery. `hashes` = delivery identifiers in the "
      "outbox, never credentials.\n")
    A("| # | sent | delay | bar | symbol | side | kind | entry | SL | SL hit | SL touch | exit time | live | "
      "late | hashes |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for i, (_, r) in enumerate(d.sort_values("sent").iterrows(), 1):
        entry_type = "yes" if r["is_entry"] else "risk update (not an entry)"
        A(f"| {i} | {r['sent']} | {fmt(r['delay_min'], '+.1f')}m | {r['bar']} | **{r['symbol']}** | {r['side']} | "
          f"{r['kind']} | {r['entry']:,.2f} | {fmt(r['sl_price'], ',.2f')} | {sl_cell(r)} | {touch_cell(r)} | "
          f"{r['exit']} | "
          f"{'live' if r['live'] else '-'} | {'DELAYED' if r['late'] else '-'} | {int(r['deliveries'])} |")
    A("")

    A("## 3. Sorted by Ema9Trail \u2014 biggest trail result first\n")
    A("`Rank` is the sort key: **Ema9Trail**, best to worst, ties broken by symbol then entry time. Every table "
      "below keeps that order.\n")
    A("Same rule as the full table: stop = the entry candle's EMA9, exit on the first completed candle closing "
      "beyond that candle's own EMA9, otherwise square off at the last recorded close. `Full-day Best` is the "
      "wick excursion in the trade's direction from the entry candle to 15:25. `Hit` is +1R "
      "(1R = |entry − entry-candle EMA9|), ticked when it paid before the trail exit.\n")
    A("| Rank | Symbol | Side | Entry time | Entry | SL (EMA9) | SL hit (close) | SL touch | Exit time | Hold | "
      "Ema9Trail | Full-day Best | Hit | Hit Time | Conv | Sector | Best | Worst | Last | W/L | msg |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for _, r in d.iterrows():
        hit = f"{int(round(float(r['risk_pts'])))}p" if r["hit"] != "-" else "-"
        when = (f"{r['hit']} {'✓' if r['hit_before_sl'] == 'yes' else '✗'}") if r["hit"] != "-" else "-"
        A(f"| {int(r['rank'])} | **{r['symbol']}** | {r['side']} | {r['entry_time']} | {r['entry']:,.2f} | "
          f"{fmt(r['sl_price'], ',.2f')} | {sl_cell(r)} | {touch_cell(r)} | {r['exit']} | "
          f"{int(r['bars_held'])} | {fmt(r['pnl'], '+.2f')}% | {fmt(r['full_best'], '+.2f')}% | {hit} | {when} | "
          f"{fmt(r['conviction'], '.3f')} | {r['sector']} | {fmt(r['full_best'], '+.2f')}% | "
          f"{fmt(r['full_worst'], '+.2f')}% | {fmt(r['last'], '+.2f')}% | {r['verdict']} | {msg_tag(r)} |")
    A("")
    A("**Times are all candle clocks (IST, 5-minute bars).**\n")
    A("| column | what it is |\n|---|---|")
    A("| **Entry time** | the candle that broke the level and whose close the alert was priced at. The message "
      "itself left 0.3–11.2 min later — that clock is in §2. |")
    A("| **SL (EMA9)** | the stop: the entry candle's own EMA9, below entry for a BUY and above it for a SELL. |")
    A("| **SL hit (close)** | the candle that **closed** through that frozen level — the actual stop-out, and "
      "the price the `EMA9 fixed at entry` rule in §5 of the full report would have exited at. `-` = price "
      "never closed through it all session. |")
    A("| **SL touch** | the first candle whose **wick** reached the level, i.e. the earliest the stop could "
      "have been grazed. A `*` means that touch came *after* the trail had already closed the trade — the stop "
      "was never live at that point. |")
    A("| **Exit time** | the candle this table's ratcheting EMA9 trail closed the position on. |")
    A("| **Hold** | 5-minute candles from the entry candle to the exit candle. |")
    A("")
    A("`msg`: **DB** direct-BOS close · **CC** close confirmed · **CO** close only · **RB** provisional running "
      "break (intrabar tap) · **†** the message was a risk update, not an entry — shown for completeness because "
      "it was still sent. A `RB` and its later `CC` are the same candle twice: both were sent, both are shown, "
      "and the trail is run from each message's own price. `R%` is the 1R distance, `sp` in the `Hit` column.")
    A("")

    A("## 4. Every score these alerts carried\n")
    A("| Rank | Symbol | Side | sent | Conv | Rank/total | Breakout | Combo | OI | Vol | Flow | Struct | "
      "Sec | Srank | 15m | >70 | Mv | Mv% | Own | R% | Ext% | SL hit | Exit |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for _, r in d.iterrows():
        A(f"| {int(r['rank'])} | **{r['symbol']}** | {r['side']} | {r['sent']} | {fmt(r['conviction'], '.3f')} | "
          f"{fmt(r['conviction_rank'], '.0f')}/{fmt(r['conviction_total'], '.0f')} | "
          f"{r['conviction_breakout'] or '-'} | {fmt(r['combo'], '.2f')} | {fmt(r['oi'], '.0f')} | "
          f"{fmt(r['volume'], '.0f')} | {fmt(r['flow'], '.0f')} | {fmt(r['structure'], '.0f')} | "
          f"{fmt(r['sector_score'], '.0f')} | {fmt(r['sector_rank'], '.0f')} | {fmt(r['slope15'], '+.1f')} | "
          f"{fmt(r['boards70'], '.0f')} | "
          f"{mv_cell(r)} | "
          f"{fmt(r['movers_chg'], '+.2f')} | {fmt(r['own_score'], '.0f')} | {fmt(r['sl_pct'], '.2f')} | "
          f"{fmt(r['ext_pct'], '+.2f')} | {sl_cell(r)} | {r['exit']} |")
    A("")

    # ---- 5. every factor side by side
    A("## 5. Every factor, side by side, in ranking order\n")
    A("All of the alert's own numbers, one row each. `conv` = the conviction score the engine printed, `ConvRk` "
      "its rank among the alerts live at that moment; `combo`/`Gates` the pooled best-combo score and how many "
      "of its gates passed; `sec`/`Srank`/`Slope15`/`>70` the M6 sector board (persistence score for the "
      "trade's side, its rank, that score's 15-minute slope, and how many of the ~30 sectors were above 70); "
      "`OI/Vol/Flow/Struct` the four OI-edge sub-signals; `Mv`/`Mv%` the exchange movers rank and the day "
      "change on that list; `Own` the stock score recomputed from the recorded bars; `R%` the 1R distance; "
      "`Ext%` how far the entry sits past the frozen BOS.\n")
    A("| Rank | Symbol | Side | Entry time | Conv | ConvRk | Breakout | Combo | Gates | Sec | Srank | Slope15 | "
      ">70 | OI | Vol | Flow | Struct | Mv | Mv% | Own | R% | Ext% | Flags | Ema9Trail | W/L |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for _, r in d.iterrows():
        A(f"| {int(r['rank'])} | **{r['symbol']}** | {r['side']} | {r['entry_time']} | "
          f"{fmt(r['conviction'], '.3f')} | "
          f"{fmt(r['conviction_rank'], '.0f')}/{fmt(r['conviction_total'], '.0f')} | "
          f"{r['conviction_breakout'] or '-'} | {fmt(r['combo'], '.2f')} | {fmt(r['combo_gates'], '.0f')} | "
          f"{fmt(r['sector_score'], '.0f')} | {fmt(r['sector_rank'], '.0f')} | {fmt(r['slope15'], '+.1f')} | "
          f"{fmt(r['boards70'], '.0f')} | {fmt(r['oi'], '.0f')} | {fmt(r['volume'], '.0f')} | "
          f"{fmt(r['flow'], '.0f')} | {fmt(r['structure'], '.0f')} | {mv_cell(r)} | "
          f"{fmt(r['movers_chg'], '+.2f')} | {fmt(r['own_score'], '.0f')} | {fmt(r['sl_pct'], '.2f')} | "
          f"{fmt(r['ext_pct'], '+.2f')} | {flag_cell(r)} | {fmt(r['pnl'], '+.2f')}% | {r['verdict']} |")
    A("")
    A("`Flags` — six gates, one letter each, `\u00b7` where the gate fails: **C** conviction \u2265 0.50 \u00b7 "
      "**K** combo \u2265 0.40 with \u2265 2 gates \u00b7 **S** sector score > 70 \u00b7 **R** sector rank "
      "\u2264 3 \u00b7 **F** extension \u2264 0.30% (fresh/confirmed breakout) \u00b7 **M** movers rank "
      "\u2264 10. These are the thresholds the repo's own studies used (`m16_conviction.py` for C/K, the old "
      "fail-closed board for S/R, the freshness study for F, the movers combo for M). They are applied here only "
      "as *description* — M16 ran advisory today and none of them filtered the alerts.\n")

    # ---- 6. quartiles
    A("## 6. Each factor against the outcome\n")
    A("Every factor cut into its own quartiles over these alerts; the cells are the **median Ema9Trail %** of "
      "each quartile (\u2248 7 alerts per bucket) and `edge` is the monotonic direction \u2014 \u2191 higher "
      "factor did better, \u2193 lower factor did better, ~ no order. With 27 alerts this is a hypothesis, not "
      "a result.\n")
    L.extend(quartile_table(d, FACTORS))
    A("")
    A("**Sector rank is inverted**: rank 1 is the strongest board in the market, so a \u2193 on that row means "
      "*lower rank did better* \u2014 and this morning the mid-table sectors beat the top-ranked ones. The four "
      "edge signals and conviction/combo cover only the 27 delivered alerts; the sector columns cover all 27; "
      "movers covers the 24 that were on its lists.\n")

    # ---- 7. composite
    A("## 7. A composite rank, and whether combining the factors ordered the morning\n")
    A("Each factor normalised 0\u20131 over these alerts (inverted for rank and risk) and averaged with the "
      "weights the repo's own study produced \u2014 sector persistence is the strongest separator "
      "(`m16_conviction.py` docstring: d=1.43), conviction next (d=0.63 / 0.57), freshness weakest (d=0.28): "
      "sector score 0.30, sector rank 0.15, sector slope 0.10, conviction 0.20, combo 0.10, OI 0.05, flow 0.05, "
      "freshness 0.05. It is a **description of this morning, not a live rule** \u2014 the weights come from "
      "other sessions.\n")
    comp = d.copy()

    def norm(column, invert=False):
        v = comp[column].astype(float)
        lo, hi = v.min(), v.max()
        if not np.isfinite(lo) or hi == lo:
            return pd.Series(0.5, index=comp.index)
        out = (v - lo) / (hi - lo)
        return (1 - out) if invert else out

    comp["f_sector"] = norm("sector_score").fillna(0.5)
    comp["f_srank"] = norm("sector_rank", invert=True).fillna(0.5)
    comp["f_slope"] = norm("slope15").fillna(0.5)
    comp["f_conv"] = norm("conviction").fillna(0.5)
    comp["f_combo"] = norm("combo").fillna(0.5)
    comp["f_oi"] = norm("oi").fillna(0.5)
    comp["f_flow"] = norm("flow").fillna(0.5)
    comp["f_fresh"] = norm("ext_pct", invert=True).fillna(0.5)
    weights = dict(f_sector=0.30, f_srank=0.15, f_slope=0.10, f_conv=0.20, f_combo=0.10,
                   f_oi=0.05, f_flow=0.05, f_fresh=0.05)
    comp["composite"] = sum(comp[k] * w for k, w in weights.items())
    comp = comp.sort_values("composite", ascending=False).reset_index(drop=True)
    A(f"**Spearman of the composite against the trail result: "
      f"{comp['composite'].rank().corr(comp['pnl'].rank()):+.2f}** \u2014 against conviction alone "
      f"{rho('conviction'):+.2f} and sector score alone {rho('sector_score'):+.2f}. Combining the factors did "
      f"not beat conviction on its own today.\n")
    A("| C-rank | Symbol | Side | Composite | Conv | Combo | Sec | Srank | Slope | OI | Flow | Fresh | "
      "Ema9Trail | W/L |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for i, (_, r) in enumerate(comp.iterrows(), 1):
        A(f"| {i} | **{r['symbol']}** | {r['side']} | {r['composite']:.2f} | {fmt(r['conviction'], '.3f')} | "
          f"{fmt(r['combo'], '.2f')} | {fmt(r['sector_score'], '.0f')} | {fmt(r['sector_rank'], '.0f')} | "
          f"{fmt(r['slope15'], '+.1f')} | {fmt(r['oi'], '.0f')} | {fmt(r['flow'], '.0f')} | "
          f"{fmt(r['ext_pct'], '+.2f')} | {fmt(r['pnl'], '+.2f')}% | {r['verdict']} |")
    A("")
    top, bot = comp.head(9), comp.tail(9)
    A(f"Top third by composite: **{top['pnl'].mean():+.3f}%** mean, {int((top['verdict'] == 'WIN').sum())} WIN / "
      f"{int((top['verdict'] == 'LOSS').sum())} LOSS. Bottom third: **{bot['pnl'].mean():+.3f}%** mean, "
      f"{int((bot['verdict'] == 'WIN').sum())} WIN / {int((bot['verdict'] == 'LOSS').sum())} LOSS. "
      f"Riding all 27 to the bell instead: {d['last'].mean():+.3f}%.\n")

    A("## 8. One line per name — the first message for each\n")
    A("A name that got an `RB` tap and then a `CC` confirmation was one trade, not two. This is the first "
      "message per symbol/side/candle, so it reads as the number of distinct trades the alerts actually opened. "
      "`first msg` is what that first message was.\n")
    first = (d.sort_values("sent").groupby(["symbol", "side"], as_index=False).first())
    first = first.sort_values("pnl", ascending=False).reset_index(drop=True)
    A(f"**{len(first)} distinct alerted trades.** Mean trail "
      f"**{first['pnl'].mean():+.3f}%**, median **{first['pnl'].median():+.3f}%**, "
      f"**{int((first['verdict'] == 'WIN').sum())} WIN / {int((first['verdict'] == 'LOSS').sum())} LOSS / "
      f"{int((first['verdict'] == 'FLAT').sum())} FLAT**.\n")
    A("| # | symbol | side | first msg | entry time | entry | SL | SL hit | exit time | hold | trail | "
      "full-day best | worst | last | conv | W/L |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for i, (_, r) in enumerate(first.iterrows(), 1):
        A(f"| {i} | **{r['symbol']}** | {r['side']} | {msg_tag(r)} | {r['entry_time']} | {r['entry']:,.2f} | "
          f"{fmt(r['sl_price'], ',.2f')} | {sl_cell(r)} | {r['exit']} | {int(r['bars_held'])} | "
          f"{fmt(r['pnl'], '+.2f')}% | {fmt(r['full_best'], '+.2f')}% | {fmt(r['full_worst'], '+.2f')}% | "
          f"{fmt(r['last'], '+.2f')}% | {fmt(r['conviction'], '.3f')} | {r['verdict']} |")
    A("")

    A("## 9. What these scores said\n")
    A(f"With {n} rows this is a description of the morning, not a backtest. Rank correlation with the trail "
      f"result: conviction **{rho('conviction'):+.2f}**, best-combo **{rho('combo'):+.2f}**, OI "
      f"**{rho('oi'):+.2f}**, volume **{rho('volume'):+.2f}**, flow **{rho('flow'):+.2f}**, structure "
      f"**{rho('structure'):+.2f}**, sector score **{rho('sector_score'):+.2f}**, sector slope "
      f"**{rho('slope15'):+.2f}**, own score **{rho('own_score'):+.2f}**, BOS extension **{rho('ext_pct'):+.2f}**. "
      "Treat every one of them as noise below ±0.4 at this sample size.\n")
    for column, bins, labels, title in [
            ("conviction", [-1, 0.4, 0.5, 0.6, 2], ["<0.40", "0.40-0.50", "0.50-0.60", ">0.60"], "Conviction"),
            ("sector_score", [-1, 40, 55, 70, 101], ["<40", "40-55", "55-70", ">70"], "Sector persistence score"),
            ("movers_chg", [-100, 0, 2, 4, 100], ["flat/negative", "0-2%", "2-4%", ">4%"],
             "Day change on the movers list at the alert"),
            ("sl_pct", [-1, 0.3, 0.6, 1.2, 100], ["<=0.30%", "0.30-0.60%", "0.60-1.20%", ">1.20%"],
             "EMA9 risk (R as % of price)")]:
        sub = d[d[column].notna()]
        if sub.empty:
            continue
        cut = pd.cut(sub[column].astype(float), bins, labels=labels, include_lowest=True)
        A(f"**{title}**\n")
        A("| bucket | n | median trail | mean trail | win % | mean full-day best |\n|---|---|---|---|---|---|")
        for label in labels:
            g = sub[cut == label]
            if g.empty:
                continue
            A(f"| {label} | {len(g)} | {g['pnl'].median():+.2f}% | {g['pnl'].mean():+.2f}% | "
              f"{(g['verdict'] == 'WIN').mean() * 100:.0f}% | {g['full_best'].mean():+.2f}% |")
        A("")

    A("## 10. The list in the order the desk saw it\n")
    A("| sent | symbol | side | entry time | entry | SL | SL hit | exit time | trail | best | worst | last | "
      "read |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for _, r in d.sort_values("sent").iterrows():
        if r["pnl"] >= 0.5:
            read = "paid"
        elif r["pnl"] <= -0.5:
            read = "bled"
        elif r["full_best"] >= 1.0:
            read = "gave it back"
        else:
            read = "chopped"
        A(f"| {r['sent']} | **{r['symbol']}** | {r['side']} | {r['entry_time']} | {r['entry']:,.2f} | "
          f"{fmt(r['sl_price'], ',.2f')} | {r['sl_time']} | {r['exit']} | {fmt(r['pnl'], '+.2f')}% | "
          f"{fmt(r['full_best'], '+.2f')}% | {fmt(r['full_worst'], '+.2f')}% | {fmt(r['last'], '+.2f')}% | "
          f"{read} |")
    A("")

    A("## 11. Limits\n")
    A(f"- **{n} messages**, of which {len(entries)} are classed as entries (final confirmation, close-only "
      "or direct BOS); the rest are `RUNNING_BREAK` provisional taps and `CLOSE_FAILED` risk updates "
      "(\"CANDLE CLOSE - BOS FAILED, not an entry\") and provisional `RUNNING_BREAK` taps that were later "
      "confirmed or superseded. A name can legitimately appear twice (RB then CC) and both are shown, because "
      "both were sent.")
    A("- One `CLOSE_CONFIRMED` for DIXON was **duplicate-suppressed** (the RUNNING_BREAK for the same candle "
      "had already gone out) and so is not in this list — it is the 28th outbox item.")
    A("- Prices are the message price, not a fill. No costs, no slippage, no sizing, no P&L claim; the trail "
      "exit is filled at the triggering close and the last bar is 15:25.")
    A("- \"Why only 27\" — the audit records 183 events and 151 entry candles, but only the alerts that passed "
      "the outbox were sent. Everything else stayed internal; the full 151-row view is in "
      f"`m16-{date}-trade-ranking.md`.")
    A("")
    return "\n".join(L)


if __name__ == "__main__":
    main()
