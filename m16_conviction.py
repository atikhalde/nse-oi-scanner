"""Conviction ranking for M16 setup alerts.

Every setup alert is scored and ranked against the other active setups in the
outbox. The ranking is derived from the factors validated on 2026-12-07 (26
trades, 13W/13L) as the strongest discriminators between winners and losers:

    1. Sector persistence  (d=1.43)  — the sector board's persist_bull/bear
       score for the trade direction. The single strongest separator.
    2. Mover rank          (d=0.63)  — position on the F&O top-20 list.
    3. OI edge signal      (d=0.57)  — open-interest spurt confirmation.
    4. Breakout freshness  (d=0.28)  — how far the entry price sits beyond
       the BOS swing level (PDH/PDL proxy). Fresh breakouts win 62%, extended
       breakouts 42%.

Each factor is normalized to 0-1 and averaged — no composite weighted average
of the four edge signals (OI/Vol/Flow/Struct), which stay separate in the
alert text. This module only computes a *ranking* for prioritisation.

The conviction score never gates entry — it is context and prioritisation only.
"""
from __future__ import annotations

import math


# --- Normalization helpers ---------------------------------------------------

def _sector_persist_score(event):
    """The sector board's persistence score for the trade direction, 0-100 → 0-1.

    The sector gate ``score`` field is ``persist_bull`` for BUY and
    ``persist_bear`` for SELL. Returns 0 when no board is available.
    """
    gate = event.get("sector_gate_at_send") or event.get("sector_gate") or {}
    score = gate.get("score")
    if score is None:
        return 0.0
    try:
        v = float(score)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(v):
        return 0.0
    return max(0.0, min(1.0, v / 100.0))


def _oi_score(event):
    """The OI edge sub-score, 0-100 → 0-1. Returns 0 when no edge data."""
    signals = event.get("edge_signals") or {}
    v = signals.get("oi")
    if v is None:
        return 0.0
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(v):
        return 0.0
    return max(0.0, min(1.0, v / 100.0))


def _mover_rank_score(event):
    """Mover list position, normalized so rank 1 → 1.0, rank 20 → 0.05.

    Uses the ``movers`` context dict on the event. Symbols not on the list
    get 0.0 (they were not a top-20 mover).
    """
    movers = event.get("movers") or {}
    if not movers:
        return 0.0
    rank = movers.get("rank")
    if rank is None:
        return 0.0
    try:
        rank = int(rank)
    except (TypeError, ValueError):
        return 0.0
    if rank < 1:
        return 0.0
    # rank 1 → 1.0, rank 10 → 0.55, rank 20 → 0.05, rank > 20 → 0
    return max(0.0, (21 - rank) / 20.0)


def _breakout_freshness(event):
    """How fresh the breakout is, 0-1.

    Derived from the entry extension beyond the BOS swing level:
      - ext <= 0.10% → 1.0  (fresh: entry right at the PDH/PDL level)
      - ext <= 0.30% → 0.6  (confirmed: price established beyond the level)
      - ext >  0.30% → 0.0  (extended: price run well past the level)

    Returns 0.0 when the extension cannot be computed.
    """
    try:
        from m16_runner import entry_extension_pct
        ext = entry_extension_pct(event)
    except Exception:
        return 0.0
    if ext is None:
        return 0.0
    # ext is signed (positive for BUY, negative for SELL). Take absolute value.
    ext = abs(ext)
    if ext <= 0.10:
        return 1.0
    elif ext <= 0.30:
        return 0.6
    else:
        return 0.0


def _breakout_label(event):
    """Short label for the breakout freshness, for the alert text."""
    try:
        from m16_runner import entry_extension_pct
        ext = entry_extension_pct(event)
    except Exception:
        return "unknown breakout"
    if ext is None:
        return "unknown breakout"
    ext = abs(ext)
    if ext <= 0.10:
        return "fresh breakout"
    elif ext <= 0.30:
        return "confirmed breakout"
    else:
        return "extended breakout"


# --- Conviction score -------------------------------------------------------

def conviction_score(event):
    """0-1 conviction score for one setup alert.

    Four factors, each normalized to 0-1, averaged equally:
      1. Sector persistence  (strongest, d=1.43)
      2. Mover rank          (d=0.63)
      3. OI edge signal      (d=0.57)
      4. Breakout freshness  (d=0.28)

    Higher = stronger conviction. The four edge sub-signals (OI/Vol/Flow/
    Struct) are NOT composited here — only OI enters the ranking. The other
    three remain separate context lines in the alert text.
    """
    factors = [
        _sector_persist_score(event),
        _mover_rank_score(event),
        _oi_score(event),
        _breakout_freshness(event),
    ]
    return round(sum(factors) / len(factors), 3)


def conviction_detail(event):
    """The four raw sub-scores (0-1 each) for debugging / telemetry."""
    return dict(
        sector_persist=_sector_persist_score(event),
        mover_rank=_mover_rank_score(event),
        oi=_oi_score(event),
        breakout_freshness=_breakout_freshness(event),
    )


# --- Ranking across active setups -------------------------------------------

def rank_active_setups(outbox):
    """Rank every pending/failed outbox item by conviction score.

    Returns a dict mapping event id → (rank, score, total) where rank is
    1-based (1 = highest conviction). Items with no scoreable data still
    get a rank (they sort to the bottom).

    ``outbox`` is the ``st["outbox"]`` dict. Only items whose status is
    ``pending`` or ``failed`` (i.e. not yet sent) are ranked.
    """
    scored = []
    for item in outbox.values():
        if item.get("status") not in ("pending", "failed"):
            continue
        e = item.get("event") or {}
        eid = e.get("id") or item.get("id")
        score = conviction_score(e)
        scored.append((score, eid, e))
    # Sort by score descending; ties broken by symbol for deterministic order.
    scored.sort(key=lambda t: (-t[0], t[2].get("symbol", "")))
    total = len(scored)
    ranks = {}
    for i, (score, eid, e) in enumerate(scored):
        ranks[eid] = dict(rank=i + 1, score=score, total=total)
    return ranks


def attach_rank(st):
    """Compute conviction and best-combo ranks for all pending outbox items and attach them.

    Attaches ``conviction_rank``, ``conviction_score``, ``conviction_breakout``,
    and ``best_combo_rank``, ``best_combo_score``, ``best_combo_gates`` to
    each event in the outbox. Called from ``flush()`` before the send loop so
    every alert shows both rankings. Returns the number of items ranked.
    """
    conviction_ranks = rank_active_setups(st.get("outbox", {}))
    combo_ranks = rank_active_setups_best_combo(st.get("outbox", {}))
    ranked = 0
    for item in st.get("outbox", {}).values():
        if item.get("status") not in ("pending", "failed"):
            continue
        e = item.get("event") or {}
        eid = e.get("id") or item.get("id")
        # Conviction rank
        info = conviction_ranks.get(eid)
        if info:
            e["conviction_rank"] = info["rank"]
            e["conviction_score"] = info["score"]
            e["conviction_total"] = info["total"]
            e["conviction_breakout"] = _breakout_label(e)
        # Best combo rank
        cinfo = combo_ranks.get(eid)
        if cinfo:
            e["best_combo_rank"] = cinfo["rank"]
            e["best_combo_score"] = cinfo["score"]
            e["best_combo_total"] = cinfo["total"]
            e["best_combo_gates"] = best_combo_detail(e)["gates_passed"]
        # Also update the stored event copy in st["events"] for consistency.
        for saved in st.get("events", []):
            if saved.get("id") == eid:
                saved.update(e)
        ranked += 1
    return ranked


def conviction_line(event):
    """The conviction-rank line for the alert text.

    Returns a one-line string like:
        Conv #3/7 · 0.72 (fresh breakout)

    Returns '' when the event has no conviction data attached (e.g. risk
    updates that bypass the ranking).
    """
    rank = event.get("conviction_rank")
    score = event.get("conviction_score")
    if rank is None and score is None:
        return ""
    total = event.get("conviction_total")
    breakout = event.get("conviction_breakout") or _breakout_label(event)
    parts = []
    if rank is not None and total:
        parts.append(f"#{rank}/{total}")
    elif rank is not None:
        parts.append(f"#{rank}")
    if score is not None:
        parts.append(f"{float(score):.2f}")
    if breakout:
        # The qualifier reads as part of the score: "0.39 (confirmed breakout)".
        if parts:
            parts[-1] += f" ({breakout})"
        else:
            parts.append(f"({breakout})")
    return "Conv " + " · ".join(parts)


# --- Best combo score ------------------------------------------------------
#
# The best combo filter validated across 2026-12-07 and 2026-12-08 (41 trades,
# 8W/13L combined):
#
#     dir_day_chg > 2%  +  persist_bull > 30  +  OI > 30
#
# This gives 4W/1L (80% win, avg trail +1.40%) across both days. The three
# factors are the strongest separators found in the deep analysis:
#   - Directional day change (BUY: +day_chg, SELL: -day_chg) — d=2.46
#   - Sector persist_bull — d=0.64
#   - OI edge — d=0.57
#
# Each factor is normalized to 0-1 and averaged — a 0-1 best_combo_score
# that is ranked independently of the conviction score. Both rankings are
# shown in the alert text so they can be compared. Alerts-only — never
# affects the entry gate or delivery.


def _dir_day_change(event):
    """The day's price change in the trade's favorable direction, as a percent.

    For BUY: +day_chg (gainers are good).
    For SELL: -day_chg (losers are good, so a negative day_chg is favorable).

    Sourced from the movers context dict's ``per_change`` field. Returns 0.0
    when the day change is unavailable.
    """
    movers = event.get("movers") or {}
    per_change = movers.get("per_change")
    if per_change is None:
        return 0.0
    try:
        v = float(per_change)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(v):
        return 0.0
    side = event.get("side", "BUY")
    return v if side == "BUY" else -v


def _persist_bull_score(event):
    """The sector persist_bull score, 0-100 → 0-1. Same as conviction's
    sector_persist_score but always uses persist_bull (not the directional
    persist_bear for SELL), matching the best combo filter."""
    return _sector_persist_score(event)


def _oi_score_best_combo(event):
    """The OI edge sub-score, 0-100 → 0-1. Same as conviction's oi_score."""
    return _oi_score(event)


def best_combo_score(event):
    """0-1 best combo score for one setup alert.

    Three factors, each normalized to 0-1, averaged equally:
      1. Directional day change  — dir_day_chg / 5.0 (2% threshold → 0.4,
         5% → 1.0)
      2. Sector persist_bull     — persist_bull / 100 (30 threshold → 0.3)
      3. OI edge signal          — OI / 100 (30 threshold → 0.3)

    Higher = stronger combo. This is a *separate* ranking from conviction;
    both are shown in the alert text so they can be compared. Never gates
    entry — alerts-only context and prioritisation.
    """
    dir_dc = _dir_day_change(event)
    dir_dc_score = max(0.0, min(1.0, dir_dc / 5.0))
    pers_score = _persist_bull_score(event)
    oi_score = _oi_score_best_combo(event)
    return round((dir_dc_score + pers_score + oi_score) / 3, 3)


def best_combo_detail(event):
    """The three raw sub-scores (0-1 each) plus gate pass flags for debugging."""
    dir_dc = _dir_day_change(event)
    dir_dc_score = max(0.0, min(1.0, dir_dc / 5.0))
    pers_score = _persist_bull_score(event)
    oi_score = _oi_score_best_combo(event)
    return dict(
        dir_day_change=dir_dc,
        dir_dc_score=dir_dc_score,
        persist_bull=pers_score,
        oi=oi_score,
        gates_passed=sum([
            dir_dc > 2.0,
            pers_score * 100 > 30,
            oi_score * 100 > 30,
        ]),
    )


def rank_active_setups_best_combo(outbox):
    """Rank every pending/failed outbox item by best_combo_score.

    Returns a dict mapping event id → (rank, score, total) where rank is
    1-based (1 = highest best combo). Independent of the conviction ranking.
    """
    scored = []
    for item in outbox.values():
        if item.get("status") not in ("pending", "failed"):
            continue
        e = item.get("event") or {}
        eid = e.get("id") or item.get("id")
        score = best_combo_score(e)
        scored.append((score, eid, e))
    scored.sort(key=lambda t: (-t[0], t[2].get("symbol", "")))
    total = len(scored)
    ranks = {}
    for i, (score, eid, e) in enumerate(scored):
        ranks[eid] = dict(rank=i + 1, score=score, total=total)
    return ranks


def best_combo_line(event):
    """The best-combo-rank line for the alert text.

    Returns a one-line string like:
        Combo #1/7 · 0.73 (3/3 gates)

    Returns '' when the event has no best combo data attached.
    """
    rank = event.get("best_combo_rank")
    score = event.get("best_combo_score")
    if rank is None and score is None:
        return ""
    total = event.get("best_combo_total")
    gates = event.get("best_combo_gates")
    parts = []
    if rank is not None and total:
        parts.append(f"#{rank}/{total}")
    elif rank is not None:
        parts.append(f"#{rank}")
    if score is not None:
        parts.append(f"{float(score):.2f}")
    if gates is not None:
        # The gates read as part of the score: "0.17 (0/3 gates)".
        if parts:
            parts[-1] += f" ({gates}/3 gates)"
        else:
            parts.append(f"({gates}/3 gates)")
    return "Combo " + " · ".join(parts)
