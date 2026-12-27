"""End-of-day factor comparison for every alert that actually reached the bot.

One row per **delivered** alert, every factor the scheme records in its own
column, so factors can be compared side by side across a day and across days
without re-reading the activity text by hand.

Population is the delivery ledger, not ``live``
------------------------------------------------
``event['live']`` only means "not suppressed at emit". A message can be
delivered with ``live=False`` (a follow-up on a position already alerted), and
a delivered message can be ``CLOSE_FAILED`` (the candle closed back through
EMA9/10 after a running break). The only definition that matches what the bot
actually sent is the outbox record: ``status == 'sent'`` or a ``'sent'`` value
in ``deliveries``. Checked against 2026-12-11: nine messages delivered — the
nine the operator received — of which eight are distinct positions, because
NTPC sent a RUNNING_BREAK at 10:07 and its CLOSE_FAILED follow-up at 10:10.

Read-only by construction
-------------------------
Nothing here is imported by the alert path. ``rows_for_day()`` reads a state
dict and returns rows; ``write()`` writes two files. There is no mutation of
the state, no gate consultation and no send decision, so a bug in this module
cannot change what the scanner alerts.

Measured versus reconstructed
-----------------------------
``Rank``, ``Conv``, ``Combo``, the edge signals and ``SectorPersist`` are
attached to the event at alert time and read straight off it. Three things are
not in the archive and are rebuilt:

``Srank``
    the sector board's rank, taken from the recorded gate.
``MvSnap``
    how many **recorded exchange snapshots** the symbol was on. The movers
    tape only covers the last ten candles of the session, so a morning entry
    scores against that window, never the whole day.
``MvSnapAll``
    the same count rebuilt for the whole session from our own bars, top 20
    each side by change against the previous close. Measured against the real
    exchange tape on 2026-12-11 this agrees on top-20 membership **50%** of
    the time and exact rank **2%**, so it is context, not evidence. It is
    blank when no previous close is available rather than showing 0/75.
``MvChg%``
    the signed move from the first snap to the last, positive when the price
    kept moving in the trade's direction — the persistence payoff you are
    looking for. Taken from the exchange's own ``per_change`` when the symbol
    is on the tape, otherwise from our own bars.

``Vol`` is on the log-normalised sub-score scale introduced after the
2026-12-11 `Vol 0` fix. Values recorded before that change are not comparable
with values after it; the report header says so.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import m16_edge

COLUMNS = [
    # identity and timing
    ("time", "Time"), ("symbol", "Symbol"), ("side", "Side"), ("msg", "MsgType"),
    ("rank", "Rank"), ("entry", "Entry"), ("coverage", "Coverage"),
    # scoring
    ("conv", "Conv"), ("breakout", "Breakout"), ("combo", "Combo"),
    ("gates", "Gates"),
    # sector
    ("sector", "Sec"), ("srank", "Srank"), ("slope15", "Slope15"),
    ("above70", ">70"), ("persist", "SectorPersist"), ("sec_gate", "SecGate"),
    # edge
    ("oi_pct", "OI%"), ("oi", "OIscore"), ("vol", "Vol"), ("flow", "Flow"),
    ("struct", "Struct"),
    # movers
    ("mover", "Mover"), ("mv_pct", "Mv%"), ("own", "Own"),
    ("mv_snap", "MvSnap"), ("mv_snap_all", "MvSnapAll"), ("mv_chg", "MvChg%"),
    # chart
    ("rally_pct", "R%"), ("ext", "Ext%"), ("flags", "Flags"),
    ("trail_bar", "Ema9Trail"), ("exit", "Exit"), ("wl", "W/L"),
]

# Messages that open a position. Anything else is a follow-up on a position
# that was already alerted, and is labelled rather than mixed in silently.
ENTRY_KINDS = {"DIRECT_BOS_CONFIRMED", "CLOSE_CONFIRMED", "RUNNING_BREAK", "CLOSE_ONLY",
               "PULLBACK_EMA_RECLAIM", "PULLBACK_EMA_RECLAIM_3DIP_SECTOR"}

TAPE_NOTE = ("MvSnap counts only the recorded exchange tape (the last ten candles "
             "of the session), so a morning entry scores against that window. "
             "MvSnapAll rebuilds the top-20 membership for the whole session from "
             "our own bars; against the real tape on 2026-12-11 it agreed on 50% "
             "of top-20 membership and 2% of exact rank, so treat it as context. "
             "MvChg% is the signed move from the first snap to the last, positive "
             "when price kept moving in the trade's direction.")
VOL_NOTE = ("Vol is the log-normalised sub-score (0-100) in force from the "
            "2026-12-12 session. Values recorded before that fix are on a different "
            "scale and must not be compared with these.")
CONV_NOTE = ("Conv and Combo are the 0-1 scores: conviction averages sector "
             "persistence, mover rank, OI and breakout freshness; combo averages "
             "directional day change, persist_bull and OI. The stored *rank* is "
             "always '1 of N' because only the pending outbox is ever ranked, so "
             "the score is reported instead of a rank that carries no information. "
             "Only alerts that were pending at scoring time carry them; a blank "
             "means not scored, never zero.")


def _num(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and out not in (float("inf"), float("-inf")) else None


def _fmt(value, digits=2):
    v = _num(value)
    return "" if v is None else f"{v:.{digits}f}"


def delivered_items(st):
    """Outbox records that actually reached a destination, oldest first."""
    items = []
    for key, item in (st.get("outbox") or {}).items():
        event = item.get("event") or {}
        if not event:
            continue
        sent = (item.get("status") == "sent"
                or "sent" in (item.get("deliveries") or {}).values())
        if not sent:
            continue
        items.append((key, item, event))
    items.sort(key=lambda t: str(t[2].get("observed") or ""))
    return items


def message_type(event):
    kind = event.get("kind")
    if kind in ENTRY_KINDS:
        return "ENTRY"
    if kind == "CLOSE_FAILED":
        return "RISK-UPDATE"
    return str(kind or "?")


def entry_extension_pct(event):
    """Signed extension of the entry price beyond the BOS, as the alert text has it."""
    bos, price = _num(event.get("bos")), _num(event.get("price"))
    if bos is None or price is None or bos == 0:
        return None
    ext = (price / bos - 1.0) * 100.0
    return ext if event.get("side") == "BUY" else -ext


def flags(event):
    """The warnings the alert text carries, as short tokens."""
    out = []
    ext = entry_extension_pct(event)
    if ext is not None and ext > 0.2:
        out.append("EXTENDED")
    bar = str(event.get("bar") or "")
    if len(bar) >= 16 and "09:15" <= bar[11:16] < "10:15":
        out.append("EARLY")
    if event.get("ema_undercut"):
        out.append("UNDERCUT")
    if event.get("late"):
        out.append("LATE")
    if event.get("sector_gate_at_send"):
        out.append("SENT-GATE")
    if event.get("movers_blocked_at_emit"):
        out.append("MOVERS-BLOCKED")
    return ",".join(out)


def trail_outcome(bars, bar, price, side):
    """First close through EMA9 after the entry bar, and the outcome it implies.

    The continuation rule invalidates a seed on a close through either EMA9 or
    EMA10, so the trail exit is the first post-entry close that breaks EMA9 —
    the earlier of the two in practice. A bar with no EMA value cannot prove
    the trail held, so it is skipped rather than counted as a pass.

    Returns ``(trail_bar, exit_bar, pnl_pct, wl)``. ``wl`` is WIN when the
    trail exit finished positive against the entry, LOSS when negative, HOLD
    when no close broke the EMA before the recorded bars ended, and blank when
    the bars carry no EMA at all — unverifiable is not the same as held.
    """
    if not bars or price is None:
        return "", "", None, ""
    direction = 1.0 if side == "BUY" else -1.0
    after = [k for k in sorted(bars) if k > str(bar)]
    if not after:
        return "", "", None, ""
    checked = 0
    for key in after:
        row = bars[key] or {}
        close, ema = _num(row.get("close")), _num(row.get("ema9"))
        if close is None or ema is None:
            continue
        checked += 1
        if (side == "BUY" and close < ema) or (side == "SELL" and close > ema):
            pnl = (close / price - 1.0) * 100.0 * direction
            return key[11:16], key[11:16], pnl, ("WIN" if pnl > 0 else "LOSS")
    # No EMA anywhere means continuity could not be verified. That is not the
    # same as "the trail held", and the continuation rule fails closed on
    # missing EMA data, so the verdict is left blank rather than HOLD.
    return "", "", None, ("HOLD" if checked else "")


def previous_closes(movers_payload=None, stocks_payload=None):
    """{symbol: previous close} from whatever the day's reports recorded.

    The movers tape carries the exchange's own ``prev_close``; the stocks
    telemetry carries ``close`` and ``chg_pct`` for 171 symbols, from which the
    previous close follows exactly. The tape wins when both exist because it is
    the exchange's number, not a derivation.
    """
    out = {}
    for cat in ("F&O", "ALL", "NON-F&O"):
        for side in ("gainers", "losers"):
            block = ((movers_payload or {}).get("lists") or {}).get(cat, {}).get(side, {})
            for rows in (block or {}).values():
                for row in rows or []:
                    value = _num(row.get("prev_close"))
                    if row.get("symbol") and value:
                        out.setdefault(row["symbol"], value)
    for symbol, block in ((stocks_payload or {}).get("series") or {}).items():
        if symbol in out:
            continue
        for cell in (block.get("cells") or {}).values():
            close, chg = _num(cell.get("close")), _num(cell.get("chg_pct"))
            if close and chg is not None and chg != -100:
                out[symbol] = close / (1.0 + chg / 100.0)
                break
    return out


def tape_counts(movers_payload=None):
    """{symbol: candles_on_exchange_tape} — the longest list the symbol sat on."""
    out = {}
    for symbol, block in ((movers_payload or {}).get("series") or {}).items():
        for info in (block.get("lists") or {}).values():
            out[symbol] = max(out.get(symbol, 0), int(info.get("candles") or 0))
    return out


def tape_trajectory(movers_payload, symbol, side):
    """Signed move across the recorded snaps, in the trade's direction.

    Uses the exchange's own ``per_change`` at each snap, so the number is the
    published day change and needs no bar reconstruction. Returns ``None``
    when the symbol never appeared on a recorded list.
    """
    cells = (((movers_payload or {}).get("series") or {}).get(symbol) or {}).get("cells") or {}
    seen = []
    for stamp in sorted(cells):
        for list_name in sorted(cells[stamp] or {}):
            value = _num((cells[stamp][list_name] or {}).get("per_change"))
            if value is not None:
                seen.append(value)
                break
    if len(seen) < 2:
        return None, (seen[0] if seen else None), (seen[-1] if seen else None)
    direction = 1.0 if side == "BUY" else -1.0
    return (seen[-1] - seen[0]) * direction, seen[0], seen[-1]


def reconstruct(bars_map, prev_close):
    """Top-20 membership per candle rebuilt from our own bars, both sides.

    Returns ``({symbol: candles_on_list}, {symbol: {bar: rank}})``. Only symbols
    with a previous close and a bar take part, so a missing history shows as
    absence, never as a zero rank.
    """
    on_list, ranks = {}, {}
    up, down = {}, {}
    for symbol, bars in bars_map.items():
        base = _num((prev_close or {}).get(symbol))
        if not base:
            continue
        for stamp, row in (bars or {}).items():
            close = _num((row or {}).get("close"))
            if close is None:
                continue
            change = (close / base - 1.0) * 100.0
            up.setdefault(stamp, []).append((change, symbol))
            down.setdefault(stamp, []).append((change, symbol))
    for stamp in sorted(set(up) | set(down)):
        winners = sorted(up.get(stamp, []), reverse=True)[:20]
        losers = sorted(down.get(stamp, []))[:20]
        for rows, keep in ((winners, 1), (losers, -1)):
            for index, (change, symbol) in enumerate(rows, start=1):
                if (change > 0) != (keep > 0):
                    continue
                on_list[symbol] = on_list.get(symbol, 0) + 1
                ranks.setdefault(symbol, {})[stamp] = index
    return on_list, ranks


def reconstructed_trajectory(ranks, bars_map, symbol, side):
    """Signed move between the first and last candle a symbol made the top 20."""
    seen = sorted(((ranks or {}).get(symbol) or {}).items())
    if len(seen) < 2:
        return None
    bars = bars_map.get(symbol) or {}
    first = _num((bars.get(seen[0][0]) or {}).get("close"))
    last = _num((bars.get(seen[-1][0]) or {}).get("close"))
    if not first or not last:
        return None
    direction = 1.0 if side == "BUY" else -1.0
    return (last / first - 1.0) * 100.0 * direction


def _frames(bars_map):
    """{symbol: DataFrame} for ``rank_sector_stocks``; empty when pandas is absent."""
    import pandas as pd
    frames = {}
    for sym, bars in bars_map.items():
        rows = []
        for stamp, row in sorted((bars or {}).items()):
            row = row or {}
            rows.append(dict(dt=pd.Timestamp(stamp), open=row.get("open"),
                             high=row.get("high"), low=row.get("low"),
                             close=row.get("close"), volume=row.get("volume")))
        if rows:
            frames[sym] = pd.DataFrame(rows)
    return frames


def stock_rank(st, bars_map, prev_close, close_ts, symbol, side, _cache=None):
    """The stock's rank inside its own sector for this side, as the scanner scored it.

    Rebuilt with the same ``rank_sector_stocks`` the telemetry uses, against the
    sector snapshot in force **at that alert's own candle** — never the end of
    the day, which would leak the whole session's action into a 09:46 reading.

    Every recorded peer in the same sector is scored alongside the symbol, so
    the denominator is the sector's membership and not a single-stock list: a
    rank computed against one name would always read 1 of 1 and mean nothing.
    Returns ``None`` when the sector map, a previous close or the snapshot is
    missing; a blank Rank is honest, a fabricated one is not.
    """
    if not symbol or not bars_map.get(symbol) or not close_ts:
        return None
    cache_key = (symbol, side, str(close_ts))
    if _cache is not None and cache_key in _cache:
        return _cache[cache_key]
    result = None
    try:
        import m6_runner as S
        import pandas as pd
        sector_of = getattr(S, "SECTOR_OF", {})
        sector = sector_of.get(symbol)
        if sector:
            peers = {s: b for s, b in bars_map.items()
                     if sector_of.get(s) == sector and (prev_close or {}).get(s)}
            peers.setdefault(symbol, bars_map[symbol])
            frames = _frames(peers)
            if frames:
                board = type("Board", (), {})()
                board.sectors = {sector: dict(day_ret=0.0, persist_bull=None,
                                              persist_bear=None)}
                cache = {s: dict(prev_close=(prev_close or {}).get(s)) for s in peers}
                ranked = S.rank_sector_stocks(
                    board, {sector: ["BUY", "SELL"]}, frames, cache,
                    pd.Timestamp(close_ts))
                members = (ranked or {}).get((sector, side)) or {}
                row = members.get(symbol)
                if row:
                    result = (row.get("rank"), len(members))
    except Exception:
        result = None
    if _cache is not None:
        _cache[cache_key] = result
    return result


def _snapshot_close_ts(st, bar):
    """The sector snapshot stamp to score against: the last one at or before ``bar``.

    The scanner scores stocks against the board that closed on the alert candle.
    Falling back to the nearest snapshot either way keeps a first-candle alert
    scoreable, and the caller records the value it used.
    """
    stamps = sorted(str(s.get("close")) for s in (st.get("sector_snapshots") or [])
                    if s.get("close"))
    if not stamps:
        return None
    bar = str(bar or "")
    earlier = [s for s in stamps if s <= bar]
    return earlier[-1] if earlier else stamps[0]


def rows_for_day(st, movers_payload=None, stocks_payload=None):
    """One dict per delivered alert, in delivery order."""
    bars_map = st.get("audit_bars") or {}
    prev_close = previous_closes(movers_payload, stocks_payload)
    counts = tape_counts(movers_payload)
    rebuilt, rebuilt_ranks = reconstruct(bars_map, prev_close)
    rank_cache = {}

    rows = []
    for key, item, event in delivered_items(st):
        symbol, side = event.get("symbol"), event.get("side")
        gate = event.get("sector_gate_at_send") or event.get("sector_gate") or {}
        movers = event.get("movers") or {}
        mgate = event.get("movers_gate") or {}
        signals = event.get("edge_signals") or {}
        detail = event.get("edge_detail") or {}
        # OI% is the number NSE publishes. New events carry it raw; a day
        # recorded before 2026-12-12 does not, so it is rebuilt from the score
        # and the alignment that produced it. The rebuild is exact only while
        # the score is below the 15% cap; a saturated score means "15% or more"
        # and is reported as such rather than as a precise figure.
        oi_pct = _num(detail.get("oi_pct"))
        if oi_pct is None:
            oi_pct = m16_edge.oi_pct_from_score(signals.get("oi"),
                                                detail.get("oi_direction"), side)
        rally = event.get("rally") or {}
        price = _num(event.get("price"))
        bars = bars_map.get(symbol) or {}
        trail_bar, exit_bar, _pnl, wl = trail_outcome(bars, event.get("bar"), price, side)

        delta, first, _last = tape_trajectory(movers_payload, symbol, side)
        if delta is None:
            delta = reconstructed_trajectory(rebuilt_ranks, bars_map, symbol, side)
        close_ts = _snapshot_close_ts(st, event.get("bar"))
        rank = (stock_rank(st, bars_map, prev_close, close_ts, symbol, side, rank_cache)
                if close_ts else None)
        gates = []
        if gate.get("status"):
            gates.append(f"sector:{gate['status']}")
        if mgate.get("action"):
            gates.append(f"movers:{mgate['action']}")
        rows.append({
            "date": st.get("date"),
            "time": str(event.get("observed") or "")[11:16],
            "symbol": symbol, "side": side, "msg": message_type(event),
            "rank": (f"{rank[0]}/{rank[1]}" if rank and rank[0] else ""),
            "entry": _fmt(price),
            "coverage": (f"{len(bars)}" if bars else ""),
            "conv": _fmt(event.get("conviction_score"), 3),
            "breakout": str(event.get("kind") or ""),
            "combo": _fmt(event.get("best_combo_score"), 3),
            "gates": " ".join(gates),
            "sector": gate.get("sector") or "",
            "srank": (str(gate.get("known_rank")) if gate.get("known_rank") else ""),
            "slope15": _fmt(gate.get("slope15")),
            "above70": ("" if gate.get("boards_above70") is None
                        else str(gate.get("boards_above70"))),
            "persist": _fmt(gate.get("score")),
            "sec_gate": str(gate.get("status") or ""),
            "oi_pct": _fmt(oi_pct, 2),
            "oi": _fmt(signals.get("oi"), 1), "vol": _fmt(signals.get("volume"), 1),
            "flow": _fmt(signals.get("flow"), 1), "struct": _fmt(signals.get("structure"), 1),
            "mover": ("" if movers.get("rank") is None
                      else f"{movers.get('rank')}/{movers.get('of') or ''}"),
            "mv_pct": _fmt(movers.get("per_change")),
            "own": str(movers.get("source") or ""),
            "mv_snap": (f"{counts.get(symbol, 0)}/10" if counts else ""),
            # Blank, never 0/75, when no previous close was recorded: a zero
            # would read as "never on the list" when the truth is "not measured".
            "mv_snap_all": (f"{rebuilt[symbol]}/{len(bars)}"
                            if bars and symbol in rebuilt else ""),
            "mv_chg": _fmt(delta),
            "rally_pct": _fmt(rally.get("progress_pct"), 3),
            "ext": _fmt(entry_extension_pct(event)),
            "flags": flags(event),
            "trail_bar": trail_bar, "exit": exit_bar, "wl": wl,
        })
    return rows


def _md_table(rows, columns):
    head = "| " + " | ".join(label for _, label in columns) + " |"
    rule = "|" + "|".join("---" for _ in columns) + "|"
    body = ["| " + " | ".join(str(row.get(key, "")) for key, _ in columns) + " |"
            for row in rows]
    return "\n".join([head, rule] + body)


def summary(rows):
    """The one-line count block at the top of the sheet."""
    entries = [r for r in rows if r["msg"] == "ENTRY"]
    positions = {(r["symbol"], r["side"], r["time"]) for r in entries}
    line = (f"{len(rows)} alerts delivered · {len(entries)} entries · "
            f"{len(positions)} distinct entry positions · "
            f"{len(rows) - len(entries)} follow-up/risk updates.")
    oi = oi_line(rows)
    return line + (f"\n\n{oi}" if oi else "")


def oi_line(rows):
    """What the OI column says across the day, so a reader does not have to tally it.

    Only rows that carry a reading count. An entry with no OI feed is absent from
    the denominator, not a zero: 'no feed' and 'OI did not move' are different
    facts and the sheet must not blur them.
    """
    values = []
    for row in rows:
        try:
            if row.get("oi_pct") not in (None, ""):
                values.append(float(row["oi_pct"]))
        except (TypeError, ValueError):
            continue
    if not values:
        return "OI: no reading on any alert today."
    rises = sum(1 for v in values if v > 0)
    falls = sum(1 for v in values if v < 0)
    flat = len(values) - rises - falls
    biggest = max(values, key=abs)
    symbol = next(r["symbol"] for r in rows
                  if r.get("oi_pct") not in (None, "")
                  and abs(float(r["oi_pct"])) == abs(biggest))
    capped = sum(1 for v in values if abs(abs(v) - 15.0) < 0.005)
    return (f"OI: {len(values)} of {len(rows)} alerts carried a reading · "
            f"{rises} rising / {falls} falling" + (f" / {flat} flat" if flat else "")
            + f" · widest {symbol} {biggest:+.2f}%"
            + (f" · {capped} at the 15% cap (a rebuilt figure means '15% or more')"
               if capped else ""))


def render(rows, day):
    """The daily markdown sheet: that day's alerts, then the reading notes."""
    doc = [f"# M16 EOD factor comparison — {day}", "", summary(rows), ""]
    doc.append("Every factor the scheme records for each delivered alert, one row each, "
               "in delivery order. A row marked `RISK-UPDATE` is a follow-up on a "
               "position already alerted, not a new entry.")
    doc.append("")
    doc.append(_md_table(rows, COLUMNS))
    doc.append("")
    doc.append("## How to read the columns")
    doc.append("")
    doc.append("- **Rank** — the stock's rank inside its own sector for this side, as "
               "the scanner scored it at the alert. **Srank** — the sector board's own "
               "rank among all boards. They answer different questions and are not "
               "supposed to agree.")
    doc.append("- **A blank Rank is a fact, not a gap.** The scanner removes a stock "
               "from its own sector ranking when it gapped or moved more than "
               "`BIG_MOVE_PCT` (2%) without two follow-through closes, so a stock that "
               "entered on a 4% move genuinely had no rank that candle. GVT&D on "
               "2026-12-11 is the example: 8 SELL peers, it is not one of them.")
    doc.append(f"- **Conv / Combo** — {CONV_NOTE}")
    doc.append(f"- **MvSnap / MvSnapAll / MvChg%** — {TAPE_NOTE}")
    doc.append(f"- **Vol** — {VOL_NOTE}")
    doc.append("- **Ext%** — the entry price beyond the BOS, signed for the trade "
               "direction. Above +0.20% the alert text itself warns EXTENDED, which is "
               "the `EXTENDED` flag here.")
    doc.append("- **Ema9Trail / Exit / W/L** — the first close through EMA9 after the "
               "entry bar. WIN or LOSS is the sign of that exit against the entry price; "
               "HOLD means no close broke the EMA before the recorded bars ended. The "
               "exit is a close, not a fill, so treat it as the rule's verdict and not "
               "as a tradable P&L.")
    doc.append("- **OI% / OIscore** — `OI%` is the signed change in open interest "
               "since the previous close, the number NSE publishes, so it can be "
               "checked against the exchange's own table. It is a **point-in-time** "
               "reading at the alert's candle, not the close: PIIND read 2.06% at its "
               "10:40 alert and finished the session at +62.62%. Both are correct and "
               "they are not comparable. `OIscore` is the internal 0-100 sub-score "
               "(min(|OI%|,15)/15*100, cut to 30% when opposed) kept because it is an "
               "input to conviction — it is not a quantity to read. Days before "
               "2026-12-12 carry no raw figure, so `OI%` is rebuilt from the score "
               "under the rule that produced it; a rebuilt ±15.00 means '15% or more'.")
    doc.append("- **SectorPersist** — the board's persistence score for this direction "
               "(persist_bull for BUY, persist_bear for SELL) as recorded at alert time.")
    doc.append("- **Coverage** — recorded 5-minute bars for that symbol that day, so you "
               "can see whether the trail verdict rests on a full session or a stub.")
    doc.append("")
    return "\n".join(doc)


def compare_filename(day):
    return f"eod_compare_M16_{day}"


def write(st, out_dir, movers_payload=None, stocks_payload=None):
    """Write the daily CSV and markdown. Returns ``(rows, csv_path, md_path)``."""
    day = st.get("date") or "unknown"
    rows = rows_for_day(st, movers_payload, stocks_payload)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"{compare_filename(day)}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date"] + [label for _, label in COLUMNS])
        for row in rows:
            writer.writerow([row.get("date")] + [row.get(key, "") for key, _ in COLUMNS])
    md_path = out_dir / f"{compare_filename(day)}.md"
    md_path.write_text(render(rows, day), encoding="utf-8")
    return rows, csv_path, md_path


def main(argv=None):
    """Run the sheet by hand for one day: ``python m16_eod_compare.py <day>``.

    Reads the saved state and the day's telemetry trail and writes the two
    files beside the other EOD reports. Nothing is sent and nothing is saved
    back to the state — this is the same read-only path the EOD run uses.
    """
    import argparse
    import sys
    import m16_telemetry

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("day", help="session date, e.g. 2026-12-11")
    parser.add_argument("--state", default="state16.json",
                        help="state file holding the delivery ledger")
    parser.add_argument("--out", default=None,
                        help="output directory (default: beside the state file)")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    state_path = Path(args.state)
    if not state_path.exists():
        print(f"no state file at {state_path}", file=sys.stderr)
        return 2
    st = json.loads(state_path.read_text(encoding="utf-8"))
    if st.get("date") != args.day:
        print(f"state holds {st.get('date')}, asked for {args.day}; "
              "the delivery ledger is per session", file=sys.stderr)
        return 2
    root = state_path.resolve().parent
    out_dir = Path(args.out) if args.out else root / "reports" / "M16"

    movers_payload = stocks_payload = None
    # The candle trail itself (plain or its committed gzip twin). The old
    # suffix "stocks" asked for `telemetry_M16_<day>stocks` — a file nothing
    # writes — so `records` was always empty and this rebuild never ran.
    records = m16_telemetry.load(m16_telemetry.existing_path(args.day, ".jsonl", root=root))
    if records:
        stocks_payload, _sectors = m16_telemetry.build(args.day, records)
        movers_payload = m16_telemetry.build_movers(args.day, records)

    rows, csv_path, md_path = write(st, out_dir, movers_payload=movers_payload,
                                    stocks_payload=stocks_payload)
    if not args.quiet:
        print(summary(rows))
        print(f"  {csv_path}")
        print(f"  {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
