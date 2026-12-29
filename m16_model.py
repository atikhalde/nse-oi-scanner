"""M16 causal five-minute pullback/BOS state machine. Persistence-gated alerts; no orders."""
from __future__ import annotations
import os
import pandas as pd
import m16_movers
import m16_sector

IST = "Asia/Kolkata"
TERMINAL = {"confirmed", "failed", "invalid", "expired"}

# Option B: the freshness tolerance for real-time candle arrival. The feed
# delivers candles a few seconds to a couple of minutes after the bar timestamp
# closes, so the old 30s MAX_LAG made alerts "found late" purely from feed
# latency. 120s accommodates normal feed latency while still rejecting
# genuinely backfilled/historical data (which arrives much later).
FRESH_TOLERANCE_SECONDS = 120


def stamp(value):
    t = pd.Timestamp(value)
    return t.tz_localize(IST) if t.tzinfo is None else t.tz_convert(IST)


def before(t, cutoff):
    return stamp(t).strftime("%H:%M:%S") < cutoff


def live_ok(setup, fresh):
    """The BOS delivery policy: timely, and the session is allowed to alert.

    Mirrors what `emit` does for the original entries. An offline replay must
    never produce a deliverable alert, and `M16_LATE_ALERTS=0` turns late
    discovery into an audit-only record.
    """
    if os.getenv("M16_LATE_ALERTS", "1") == "0":
        return False
    return bool(fresh)


def fresh_state(day):
    return dict(date=day, cursors={}, setups={}, events=[], outbox={}, diagnostics=[], eod_done=False)


# --------------------------------------------------------------- alert policy
def sector_mode():
    """`advisory` (default) or `gate`.

    advisory: the M6 sector board is CONTEXT on every alert. It never suppresses
    a fresh signal. On 2026-11-27 the strict gate passed ten of the day's worst
    breakouts and blocked ten of the best (BAJAJ-AUTO +2.04%, ANGELONE +0.57%,
    ABCAPITAL +0.39%, GODFRYPHLP +1.12%, ETERNAL +1.00%, GAIL +1.02%,
    AXISBANK +0.73%, BAJAJFINSV +0.70%, LICI +0.80%, SBIN +0.54%). The board
    scores a sector from its own recent returns and the alerting stock is inside
    that average, so a hard gate mostly selects whichever candle already ran.

    gate: the previous fail-closed behaviour (score > 70, top-3 rank, wait for
    the board to publish), kept as an explicit, testable option.
    """
    mode = str(os.getenv("M16_SECTOR_MODE", "advisory")).strip().lower()
    return mode if mode in {"advisory", "gate"} else "advisory"


def advisory():
    return sector_mode() == "advisory"


def suppress_duplicates():
    """One alert per symbol/side/candle; a running alert already covers its close."""
    return str(os.getenv("M16_SUPPRESS_DUPLICATES", "1")).strip().lower() not in {"0", "false", "no", "off"}


# Codes with clearly positive outcomes across 2026-11-23/25/26/27 (BUY-EX17 9/10,
# SELL-EX1 11/16, NORMAL SELL 8/12 at a +/-0.5% barrier) against the bare BUY-EX
# base exception (15/38). Informational only: tier B is still delivered.
TIER_A_SIGNALS = {"BUY-EX17", "SELL-EX1", "NORMAL SELL"}
# The BOS confirmation entry — the plain "price broke structure" alert. It has a
# name of its own because an operator can route it to its own Telegram bot
# (M16_BOS_BOT_TOKEN / M16_BOS_CHAT_ID) without touching the other destinations.
BOS_ENTRY_KIND = "DIRECT_BOS_CONFIRMED"
ENTRY_KINDS = {"RUNNING_BREAK", "CLOSE_CONFIRMED", "CLOSE_ONLY", BOS_ENTRY_KIND}

# The pullback-reclaim entry is a SECOND, independent entry alert. It is not a
# BOS confirmation: it fires when a dip after an original entry is reclaimed.
PULLBACK_RECLAIM_KIND = "PULLBACK_EMA_RECLAIM"

# A SECOND, stricter re-entry (m16_opt_pullback): the same dip/reclaim geometry
# plus the filters the 2026-12-24 audit showed to carry positive expectancy
# (10:30-11:35 window, >=30 min leg, R:R >= 1, natural stop <= the 0.75% floor,
# reclaim on the candle right after the dip) and its own execution (0.75% stop
# floor, 1R target). It is an ADDITIONAL alert: PULLBACK_RECLAIM_KIND is
# untouched and still fires. On by default; M16_OPT_PULLBACK=0 silences it.
OPT_PULLBACK_KIND = "PULLBACK_OPT_RECLAIM"

# A separate, additive pullback entry for one to three consecutive dip closes.
# It has its own p3_* state in m16_pullback_3dip.py and its own sector contract;
# neither PULLBACK_RECLAIM_KIND nor OPT_PULLBACK_KIND shares that state.
PULLBACK_3DIP_SECTOR_KIND = "PULLBACK_EMA_RECLAIM_3DIP_SECTOR"
PULLBACK_ALERT_KINDS = {
    PULLBACK_RECLAIM_KIND, OPT_PULLBACK_KIND, PULLBACK_3DIP_SECTOR_KIND,
}
ALL_ENTRY_KINDS = ENTRY_KINDS | PULLBACK_ALERT_KINDS

# Everything the BOS engine itself can alert: the running break, the three close
# outcomes, the failure notices that end a BOS setup, and the direct BOS
# confirmation. A "BOS bot" is expected to follow the whole BOS story, so it is
# scoped to this set rather than to the entry kinds alone.
BOS_ALERT_KINDS = ENTRY_KINDS | {"CLOSE_FAILED", "CLOSE_UNAVAILABLE"}
# The kinds whose delivery consults an additional, kind-scoped destination.
SCOPED_ALERT_KINDS = BOS_ALERT_KINDS | PULLBACK_ALERT_KINDS


def signal_tier(name):
    return "A" if str(name or "").strip() in TIER_A_SIGNALS else "B"


# Objective starting definition of a rally (mirrored for SELL).
RALLY_MIN_BARS = 3
RALLY_MIN_RETURN_PCT = 0.3
RALLY_MIN_EFFICIENCY = 0.65
RALLY_WINDOW = 6


def ema_tolerance_pct():
    """Allowed close-through during tracking, in percent of price (0 disables).

    The strict rule killed 358 seeds across 2026-11-23/25/26/27 - three times the
    number of alerts that were sent - and 95% of those kills were closes within
    0.30% of the EMA, i.e. ordinary pullback noise. BDL on 2026-11-27 closed
    0.16% under EMA9 at 11:15 and was dropped for the rest of the session.
    The entry candle itself still has to hold the EMAs strictly.
    """
    try:
        return max(0., float(os.getenv("M16_EMA_TOLERANCE_PCT", "0.30")))
    except ValueError:
        return 0.30


def ema_undercut_pct(bar, sign):
    """How far a close sits beyond the nearest EMA, in percent (0 when inside)."""
    c, e9, e10 = (float(bar[k]) for k in ("close", "ema9", "ema10"))
    edge = max(e9, e10) if sign > 0 else min(e9, e10)
    return max(0., sign*(edge-c)/c*100.)


def ema_holds(bar, sign, tolerance_pct=0.0):
    """Equality/touch is allowed; a close through the EMAs invalidates.

    `tolerance_pct` allows a shallow close-through during the tracked pullback
    (never for the seed or the entry candle, which call this with the default).
    """
    import math
    values = [bar.get(k) for k in ("close", "ema9", "ema10")]
    if any(v is None or not math.isfinite(float(v)) for v in values):
        return False
    c, e9, e10 = map(float, values)
    tol = max(0., float(tolerance_pct or 0.))/100.
    if sign > 0:
        return c >= max(e9, e10)*(1-tol) - 1e-10
    return c <= min(e9, e10)*(1+tol) + 1e-10


def structure_tag_mode():
    """`M16_STRUCTURE_TAGS`: "break" (default) accepts BOS and CHoCH; "bos" is
    the pre-2026-12-29 policy (a CHoCH-only candle blocks the entry)."""
    return (os.getenv("M16_STRUCTURE_TAGS") or "break").strip().lower() or "break"


def structure_dirs(bar):
    """The same-direction structure breaks annotated on `bar`, or None.

    `None` means the bar carries no annotation at all (a pure model caller, a
    replay fixture without a structure frame, or an engine the runner could not
    run): the gate stays open. An empty tuple means the bar IS annotated and
    the structure engine printed no break on that candle: the gate blocks
    (2026-12-22 — reading `smc_bos=None` as "unannotated" made the gate inert).
    """
    try:
        if "smc_break" in bar:
            entry = bar.get("smc_break") if hasattr(bar, "get") else None
            if entry is None:
                return ()
            if hasattr(entry, "get"):
                if structure_tag_mode() == "bos":
                    return tuple(entry.get("bos") or ())
                return tuple(entry.get("dirs") or ())
            return tuple(entry or ())
        if "smc_bos" not in bar:
            return None
        value = bar.get("smc_bos") if hasattr(bar, "get") else None
    except TypeError:
        return None
    if value is None:
        return ()
    if isinstance(value, (int, float)):
        return (int(value),)
    try:
        return tuple(value)
    except TypeError:
        return ()


def structure_bos_ok(bar, sign):
    """True unless the bar is annotated and lacks a same-direction break.

    Until 2026-12-29 this gate demanded the literal tag **BOS**, and a CHoCH
    was treated as "not a BOS alert" (2026-12-21 ruling). BEL 2026-12-29 shows
    why that cannot work: the 10:00 candle closed 406.50 through the 09:25 low
    of 406.55 — the exact bearish BOS line the reference chart draws — and the
    live frame labelled that identical break CHoCH (bias is carried in from
    history), so the gate refused the chart's own signal and the alert came
    only at 11:20 on the leg extreme (401.65), 1.4% worse and a loser.

    BOS vs CHoCH is a function of the carried bias, which on the reference app
    depends on how many bars it has loaded: the tag is not a stable fact. The
    break itself — close through a registered pivot, in the trade direction —
    is. So the gate now accepts a break in the same direction whichever tag the
    engine printed, and the runner records which flavour it was on the bar
    (`smc_break`). A bar with no break at all still blocks, and an unannotated
    bar still keeps the previous behaviour (open).
    """
    dirs = structure_dirs(bar)
    if dirs is None:
        return True
    try:
        return int(sign) in {int(d) for d in dirs}
    except (TypeError, ValueError):
        return False


def rally_metrics(trail, sign):
    """Directional progress + efficiency + both EMA slopes, no future bars."""
    if len(trail) < RALLY_MIN_BARS:
        return dict(ready=False, reason="not enough rally candles")
    closes = [p["close"] for p in trail]
    moves = [b-a for a,b in zip(closes, closes[1:])]
    net = sign*(closes[-1]-closes[0])
    travel = sum(abs(m) for m in moves)
    progress = net / closes[0] * 100
    efficiency = net/travel if travel else 0.
    directional_steps = sum(sign*m > 0 for m in moves)
    slopes = all(sign*(trail[-1][f"ema{n}"]-trail[0][f"ema{n}"]) > 0 for n in (9,10))
    ready = (progress >= RALLY_MIN_RETURN_PCT and efficiency >= RALLY_MIN_EFFICIENCY
             and directional_steps >= 2 and slopes)
    return dict(ready=ready, bars=len(trail), progress_pct=progress,
                efficiency=efficiency, directional_steps=directional_steps, ema_slopes_ok=slopes)


def seed(st, symbol, code, name, bar, context):
    """All final chart codes, EX toggles enabled by runner. Five-bar causal anchor."""
    t = stamp(bar["dt"])
    if code in (90, 290) or not (code in {80, 280} or 101 <= code <= 112 or 201 <= code <= 220):
        return None
    if t.strftime("%Y-%m-%d") != st["date"] or not before(t + pd.Timedelta(minutes=5), "11:00:00"):
        return None
    key = f"{symbol}:{t.isoformat()}:{code}"
    if key in st["setups"]:
        return key
    buy = code < 200
    side = "BUY" if buy else "SELL"
    context = context.copy()
    if "dt" in context.columns:
        context["dt"] = context["dt"].map(stamp)
        context = context[(context["dt"] <= t) & (context["dt"].dt.date == t.date())]
        context = context.sort_values("dt").drop_duplicates("dt")
    if context.empty:
        context = pd.DataFrame([bar])
    tail = context.tail(5)
    anchor = float(tail["low"].min() if buy else tail["high"].max())
    peak = float(bar["high"] if buy else bar["low"])
    st["setups"][key] = dict(id=key, symbol=symbol, side=side, signal=name,
                              signal_bar=t.isoformat(), signal_price=float(bar["close"]),
                              anchor=anchor, peak=peak, peak_bar=t.isoformat(), phase="rally",
                              rally_evidence=dict(ready=False), rally_trail=[], last_checked_bar=t.isoformat())
    setup = st["setups"][key]
    if not ema_holds(bar, 1 if buy else -1):
        setup.update(phase="invalid", invalid_reason="original signal close violates EMA9/EMA10 or EMA data missing")
    else:
        # Historical context proves an existing rally; it never arms a
        # pre-signal pullback or bypasses EMA continuity after tracking begins.
        prior = context.copy()
        if {"dt", "close", "ema9", "ema10"}.issubset(prior.columns):
            prior["dt"] = prior["dt"].map(stamp)
            prior = prior[(prior["dt"] <= t) & (prior["dt"].dt.date == t.date())]
            prior = prior.sort_values("dt").drop_duplicates("dt").tail(RALLY_WINDOW)
            # Only a contiguous suffix ending at the signal can prove its rally.
            if len(prior):
                groups = prior["dt"].diff().ne(pd.Timedelta(minutes=5)).cumsum()
                prior = prior[groups == groups.iloc[-1]]
                if prior.iloc[-1]["dt"] != t:
                    prior = prior.iloc[:0]
            setup["rally_trail"] = [{k: float(row[k]) for k in ("close", "ema9", "ema10")}
                                    for _, row in prior.iterrows()]
        if not setup["rally_trail"]:
            setup["rally_trail"] = [{k: float(bar[k]) for k in ("close", "ema9", "ema10")}]
        setup["rally_evidence"] = rally_metrics(setup["rally_trail"], 1 if buy else -1)
        setup["rally_context_start"] = prior.iloc[0]["dt"].isoformat() if "prior" in locals() and len(prior) and "dt" in prior.columns else t.isoformat()
    return key


def emit(st, setup, kind, bar_time, price, now, live):
    # Several original labels may lead to the same continuation pattern.
    # Track every seed, but notify only once per symbol/side/BOS/kind/bar.
    bar_iso = stamp(bar_time).isoformat()
    same = next((e for e in st["events"]
                 if e["symbol"] == setup["symbol"] and e["side"] == setup["side"]
                 and e.get("bos") == setup.get("bos") and e["kind"] == kind
                 and e["bar"] == bar_iso), None)
    if same is not None:
        if setup["signal_bar"] != same.get("seed") or setup["signal"] != same.get("signal"):
            extra = dict(setup=setup["id"], signal=setup["signal"], seed=setup["signal_bar"])
            coincident = same.setdefault("coincident_original_signals", [])
            if extra not in coincident:
                coincident.append(extra)
                if same["id"] in st["outbox"]:
                    st["outbox"][same["id"]]["event"] = same
        return
    key = (f"{setup['symbol']}:{setup['side']}:{setup.get('pullback_bar')}:"
           f"{setup.get('bos')}:{kind}:{bar_iso}")
    timely = bool(live)
    # Option B: offline replay and disabled late alerts must never emit
    # timely alerts. With the wider freshness tolerance, these would
    # otherwise bypass the delayed-path guard in late_entry_candidate.
    if st.get("mode") == "offline_replay" or os.getenv("M16_LATE_ALERTS", "1") == "0":
        live = False
    new_sector_entry = kind == PULLBACK_3DIP_SECTOR_KIND
    if new_sector_entry:
        # This entry has a mandatory, independent sector filter.  Do not let
        # the legacy advisory mode (or its top-3/>70 gate) decide it.
        # Re-evaluate at emission rather than trusting a saved gate: a saved
        # pass must never bypass a board that has since become stale or failed.
        gate = m16_sector.pullback_entry_decision(st, setup['symbol'], setup['side'], now)
        setup['p3_sector_gate'] = gate
    else:
        gate = m16_sector.decision(st, setup['symbol'], setup['side'], now)
    # Failure notices are risk updates, not new entries.
    risk_update = kind in {'CLOSE_FAILED', 'CLOSE_UNAVAILABLE'}
    prior_eligible_running = any(e['symbol'] == setup['symbol'] and e['side'] == setup['side']
                                 and e['bar'] == stamp(bar_time).isoformat()
                                 and e['kind'] == 'RUNNING_BREAK' and e.get('live')
                                 for e in st['events'])
    if new_sector_entry:
        live = bool(live and gate.get('status') == 'pass')
    elif st.get('sector_gate_required') and risk_update:
        live = live and prior_eligible_running
    elif advisory():
        # Advisory: a fresh signal is always delivered. The board annotates the
        # message (score, slope, rank) but never suppresses it: on 2026-11-27
        # the strict gate passed ten of the day's worst breakouts and blocked
        # ten of the best. Nothing is lost from the audit either way.
        live = bool(live)
    else:
        live = live and gate['status'] in {'pass', 'disabled'}
    # The movers gate: an entry is delivered only for a stock that is on the
    # gainers list (BUY) or the losers list (SELL) at this moment. Risk updates
    # about an alert already sent are never suppressed by it.
    movers_gate = (m16_movers.decision(setup["symbol"], setup["side"], at=now)
                   if m16_movers.enabled() else dict(mode="off", action="off", reason="movers disabled"))
    # Reversal labels bypass ONLY this movers gate (user spec 2026-12-17):
    # BUY-REVERSAL*/SELL-REVERSAL* entries must alert even when the stock sits
    # outside the gainers/losers top-20. Freshness, the sector board, the
    # non-F&O block, the cutoff and every other gate are untouched.
    reversal_label = "REVERSAL" in str(setup.get("signal") or "").upper()
    # The optimized re-entry is exempt from the movers gate on evidence: in the
    # 2026-12-24 audit the entries the gate BLOCKED outperformed the ones it
    # passed (+0.059R vs -0.147R), so for that alert the gate is recorded, never
    # used to suppress. Toggle with M16_OPT_MOVERS_EXEMPT=0.
    opt_movers_exempt = (kind == OPT_PULLBACK_KIND
                         and os.getenv("M16_OPT_MOVERS_EXEMPT", "1").strip().lower()
                         not in {"0", "false", "no", "off"})
    # The 3-dip sector entry replaces movers membership with its directional
    # sector test.  It is exempt from movers at both detection and send time;
    # the verdict is still recorded as context for the audit.
    sector_movers_exempt = new_sector_entry
    if (not risk_update and not reversal_label and not opt_movers_exempt
            and not sector_movers_exempt
            and movers_gate["action"] in {"block", "block_unchecked"}):
        # The movers gate blocked this entry: the stock is not on the
        # gainers/losers list at the moment the BOS signal fires. Block the
        # alert permanently — no delayed re-queue later. The event is still
        # recorded in st["events"] for the audit trail, but never enters the
        # outbox. The movers_blocked_at_emit flag prevents queue_late_entries
        # from re-queueing it when the list becomes available minutes later.
        live = False
        movers_blocked_at_emit = True
    else:
        movers_blocked_at_emit = False
    # Non-F&O stock alerts are blocked from the next session onward: only F&O
    # names are alerted. Risk updates about an alert already sent are never
    # suppressed by it. Toggle with M16_BLOCK_NON_FNO (default on).
    if (not risk_update
            and os.getenv("M16_BLOCK_NON_FNO", "1").strip().lower() not in {"0", "false", "no", "off"}
            and m16_movers.group_of(setup["symbol"]) == "NON-F&O"):
        live = False
    event = dict(id=key, symbol=setup["symbol"], side=setup["side"], kind=kind,
                 bar=stamp(bar_time).isoformat(), observed=stamp(now).isoformat(), price=float(price),
                 bos=setup.get("bos"), pullback=setup.get("pullback"), seed=setup["signal_bar"],
                 signal=setup["signal"], rally=setup.get("rally_evidence", {}), live=bool(live),
                 direct_kind=setup.get("direct_kind"),
                 movers=m16_movers.verdict(setup["symbol"], setup["side"],
                                           m16_movers.group_of(setup["symbol"]), at=now)
                 if m16_movers.enabled() else None,
                 movers_gate=movers_gate,
                 sector_gate=gate,
                 sector_mode=('gate' if new_sector_entry else
                              'advisory' if advisory() else 'gate'),
                 movers_blocked_at_emit=movers_blocked_at_emit,
                 movers_exempt_reversal=reversal_label)
    if new_sector_entry:
        event["sector_gate_rule"] = "PULLBACK_EMA_RECLAIM_3DIP_SECTOR"
        event["movers_exempt_3dip_sector"] = True
    if setup.get("ema_undercut"):
        event["ema_undercut"] = setup["ema_undercut"]
    if kind in {PULLBACK_RECLAIM_KIND, PULLBACK_3DIP_SECTOR_KIND}:
        # Carry the dip that set this up, so the alert can state it and the
        # audit can re-derive the trigger without replaying the whole tape.
        #
        # Also carry what the ORIGINAL entry looked like, because the re-entry
        # alert is asked to stand on its own with the same detail a BOS alert
        # has: the level it broke, its fib band, its entry price, and when it
        # was sent. For a direct-BOS entry those live on the setup straight
        # away; for a tracked one they are read back from the delivered event
        # (the same "original" the trader was actually given). This is context
        # for the message only: nothing here is used to decide the re-entry.
        original = latest_entry_event(st, setup["symbol"], setup["side"],
                                      before=bar_time)
        event["pullback_reclaim"] = dict(
            dip=(setup.get("p3_dip_summary") if new_sector_entry
                 else setup.get("pb_dip")),
            ema9=(setup.get("p3_reclaim_ema9") if new_sector_entry
                  else setup.get("pb_reclaim_ema9")),
            ema15=(setup.get("p3_reclaim_ema15") if new_sector_entry
                   else setup.get("pb_reclaim_ema15")),
            vwap=(setup.get("p3_reclaim_vwap") if new_sector_entry
                  else setup.get("pb_reclaim_vwap")),
            reclaim_ext=(setup.get("p3_reclaim_ext") if new_sector_entry
                         else setup.get("pb_reclaim_ext")),
            anchor_bar=(setup.get("p3_anchor_bar") if new_sector_entry
                        else setup.get("pb_anchor_bar")),
            seed_bar=setup["signal_bar"],
            original=dict(
                kind=(original or {}).get("kind") or setup.get("direct_kind"),
                bar=(original or {}).get("bar") or setup["signal_bar"],
                price=(original or {}).get("price"),
                observed=(original or {}).get("observed"),
                bos=(setup.get("bos") if setup.get("bos") is not None
                     else (original or {}).get("bos")),
                pullback=setup.get("pullback") or (original or {}).get("pullback"),
                seed=setup["signal_bar"],
                signal=setup["signal"],
                seed_price=setup.get("signal_price"),
            ))
        if new_sector_entry:
            gate = event.get("sector_gate") or {}
            event["pullback_reclaim"].update(
                dip_count=setup.get("p3_dip_count"),
                dip_start=setup.get("p3_dip_start"),
                dip_candles=setup.get("p3_dip_candles") or [],
                sector=dict(
                    rank=gate.get("known_rank"), worst_rank=gate.get("worst_rank"),
                    score=gate.get("score"), board_close=gate.get("close"),
                    board_observed=gate.get("observed"),
                    missing_sectors=gate.get("missing_sectors") or [],
                ),
            )
    if kind == OPT_PULLBACK_KIND:
        # The optimized re-entry carries its own evidence block: the dip it was
        # measured from, its leg/age, the swing R:R the filter used, the natural
        # stop against the 0.75% floor, and the execution levels the alert is
        # for. The alert is defined by these numbers, so they travel with it.
        hit = setup.get("po_hit") or {}
        original = latest_entry_event(st, setup["symbol"], setup["side"],
                                      before=bar_time)
        event["opt_pullback"] = dict(
            # The dip candle as it was: its own close/high/low and the EMAs it
            # sat against. `ext` is the side's extreme (a low on a BUY, a high on
            # a SELL) and is kept alongside, so the alert can quote both without
            # implying the candle closed at its extreme.
            dip=dict(bar=hit.get("dip_bar"), ext=hit.get("dip_ext"),
                     close=hit.get("dip_close", setup.get("po_dip_close")),
                     high=hit.get("dip_high"), low=hit.get("dip_low"),
                     ema9=hit.get("dip_ema9"), ema15=hit.get("dip_ema15"),
                     below=hit.get("dip_below")),
            ema9=setup.get("po_reclaim_ema9"),
            ema15=setup.get("po_reclaim_ema15"),
            vwap=setup.get("po_reclaim_vwap"),
            leg_min=hit.get("leg_min"), gap_min=hit.get("gap_min"),
            rr=hit.get("rr"), natural_sl=hit.get("natural_sl"),
            natural_risk_pct=hit.get("natural_risk_pct"),
            sl=hit.get("sl"), target=hit.get("target"), risk_pct=hit.get("risk_pct"),
            floored=hit.get("floored"), target_swing=hit.get("target_swing"),
            anchor_bar=setup.get("po_anchor_bar"),
            seed_bar=setup["signal_bar"],
            original=dict(
                kind=(original or {}).get("kind") or setup.get("direct_kind"),
                bar=(original or {}).get("bar") or setup["signal_bar"],
                price=(original or {}).get("price"),
                observed=(original or {}).get("observed"),
                bos=(setup.get("bos") if setup.get("bos") is not None
                     else (original or {}).get("bos")),
                pullback=setup.get("pullback") or (original or {}).get("pullback"),
                seed=setup["signal_bar"],
                signal=setup["signal"],
                seed_price=setup.get("signal_price"),
            ))
    st["events"].append(event)
    # A close can arrive before the sector worker publishes that same close.
    # Retain only timely close candidates for the existing 30s delivery budget;
    # never promote historical backfill or a blocked/running detection. Advisory
    # mode never waits: a late board becomes context, not latency.
    wait_sector = (not advisory() and timely and gate['status'] == 'unknown' and
                   kind in {'CLOSE_ONLY', 'CLOSE_CONFIRMED', 'DIRECT_BOS_CONFIRMED'})
    twin = duplicate_twin(st, event) if (live or wait_sector) else None
    if twin is not None:
        event['duplicate_of'] = twin['id']
        event['live'] = False
        st["outbox"][key] = dict(event=event, status="duplicate_suppressed", suppresses=twin['id'])
        return
    if live or wait_sector:
        st["outbox"][key] = dict(event=event, status="pending", awaiting_sector=wait_sector)


def latest_entry_event(st, symbol, side, before=None):
    """The most recent delivered ORIGINAL entry event for a symbol and side.

    Used only to describe the original entry on a re-entry alert -- the
    re-entry itself is anchored on the seed and never consults this. Returns
    the latest event whose kind is a real entry (never a re-entry) at or
    before `before`, or None when the seed was never delivered. A seed that
    was never delivered is not an error: the re-entry still stands on the
    signal, the alert simply has no delivery time to quote.
    """
    if before is None:
        cutoff = None
    else:
        cutoff = stamp(before)
    best = None
    for e in st.get("events") or []:
        if e.get("symbol") != symbol or e.get("side") != side:
            continue
        if e.get("kind") not in ENTRY_KINDS:
            continue
        if cutoff is not None and stamp(e["bar"]) > cutoff:
            continue
        if best is None or stamp(e["bar"]) >= stamp(best["bar"]):
            best = e
    return best


def delivered(item):
    return bool(item) and (item.get('status') == 'sent'
                           or 'sent' in (item.get('deliveries') or {}).values())


def duplicate_twin(st, event):
    """The same setup already delivered on this candle (RUNNING vs CLOSE).

    49% of 2026-11-27's setups produced both a running and a close event on one
    candle; the close one is always the worse price for the direction (HAL
    5033.10 -> 5053.40, COCHINSHIP 1130 -> 1133, where the second alert lost
    1.15% while the first gained 1.24%). Suppress only when the twin really was
    delivered; a failed or unsent twin never blocks its own close confirmation.
    """
    if not suppress_duplicates() or event['kind'] not in ALL_ENTRY_KINDS:
        return None
    # A re-entry and an original entry on the same candle are NOT twins. They
    # are different trades at different prices, and the re-entry is evaluated
    # FIRST in apply() -- so treating them as twins silently swallowed the BOS
    # entry. Found 2026-12-14 by driving a live-mode pullback and a BOS entry
    # through emit() on one candle and watching the BOS alert disappear.
    if event['kind'] in {PULLBACK_RECLAIM_KIND, OPT_PULLBACK_KIND,
                         PULLBACK_3DIP_SECTOR_KIND}:
        # Re-entries are different trades from original entries and from one
        # another.  Only an already queued/delivered event of the SAME kind is
        # a duplicate twin; never let this additive kind swallow a BOS or the
        # original/optimized pullback alert.
        twin_kinds = {event['kind']}
    else:
        twin_kinds = ENTRY_KINDS
    for e in st['events']:
        if (e is not event and e['symbol'] == event['symbol'] and e['side'] == event['side']
                and e['bar'] == event['bar'] and e['kind'] in twin_kinds
                and queued_or_delivered(st['outbox'].get(e['id']))):
            return e
    return None


def queued_or_delivered(item):
    """True when the twin is already on its way, so the second one is noise.

    `promote_stranded_duplicates` puts a suppressed duplicate back in the queue
    if that first item never actually goes out, so nothing is lost.
    """
    return delivered(item) or (item or {}).get('status') in {'pending', 'dry_run'}


SWING_LOOKBACK = 20      # candles scanned for the swing extreme the label broke
SWING_MIN_BARS = 6       # never call a 4-candle range a swing
SWING_WATCH_MINUTES = 60  # keep watching a missed level for an hour (12 candles)
FIB_BAND = (0.15, 0.382)   # the pullback band that arms a tracked seed.
# 0.236 was the floor until 2026-12-01: KALYANKJIL seeded at 09:30, peaked at 693.50
# at 09:45, pulled back only 0.153 of the leg to 688.70 and broke 695.00 at 10:20 -
# the band never armed, so the day's first BOS was never alerted. Measured over
# 11-27/11-30/12-01: a 0.15 floor adds 27 alerts at +0.01% to the close (+0.16% with
# a -0.75% stop, 41% up) and leaves the pool edge unchanged; 0.20 adds 12 at -0.52%
# and still misses this chart, 0.10 adds 40 at -0.09%.


def swing_level(prior, sign):
    """The level the bar has to close beyond: prior window high (BUY) / low (SELL).

    Just the extreme, on purpose. A stronger rule was measured on 2026-11-30 and
    rejected: requiring a >=0.15% retracement behind the extreme, with a closed
    candle between it and the signal, cut the first-BOS fires from 100 to 75 and
    dropped MOTHERSON (10:40, BOS 163.31, +5.70% to the close) and THOMASCOOK -
    both correct first breaks - while leaving the median outcome worse
    (+0.35% -> +0.26%). Tight consolidations break out of the previous candle's
    high, so "the level is the window extreme the close clears, and nothing has
    closed beyond it earlier" is the definition that matches the charts.
    """
    if prior is None or len(prior) < SWING_MIN_BARS:
        return None, None
    column = "high" if sign > 0 else "low"
    level = float(prior[column].max() if sign > 0 else prior[column].min())
    at = int(prior[column].idxmax() if sign > 0 else prior[column].idxmin())
    return level, at


# SMC-style structure (root cause #2, 2026-12-17): a swing needs STRUCT_K bars
# each side respecting its extreme before it counts as structure. Validated on
# the 2026-12-17 verdicts against 15/16/12 + 17/12 real bars: K=2 matches 10 of
# 11 (K=1 4/11, K=5 9/11) — it kills the BHEL/POWERINDIA/BANKINDIA/GODREJCP
# false first-alerts and keeps MCX/SHRIRAMFIN/TRENT/COROMANDEL/ZYDUSLIFE fires,
# with COROMANDEL's level coming from yesterday's pivot (2,060.60), the line
# the chart drew.
STRUCT_K = 2


def struct_levels(frame):
    """Most recent CONFIRMED pivot high/low asof `frame`'s last bar.

    `frame` is the engine history (prior days) plus today's closed prefix, so
    the level can come from a prior day — the chart marks its structure off
    multi-day swings, not off the session's running extreme (the session-extreme
    rule was measured against the chart's own marks on 2026-12-17 and missed:
    BHEL 454.35 vs chart no-BOS, COROMANDEL chart line at 2060.60 vs session
    max 2060.30 from the wrong bar's perspective). Causal by construction: the
    frame only ever contains bars up to the bar being decided.

    Returns (buy_level, buy_at, sell_level, sell_at). Levels are NaN when no
    pivot is confirmed yet — callers fall back to the same-day swing extreme.
    """
    nan = float("nan")
    if frame is None or len(frame) < 2 * STRUCT_K + 1:
        return nan, None, nan, None
    try:
        hi = frame["high"].to_numpy(dtype=float)
        lo = frame["low"].to_numpy(dtype=float)
        idx = list(frame.index)
    except Exception:
        return nan, None, nan, None
    n = len(hi)
    buy, buy_at, sell, sell_at = nan, None, nan, None
    # Ascending scan: a later confirmation overwrites, so the most recent
    # confirmed pivot of each side wins — the structure a chart draws.
    for i in range(STRUCT_K, n - STRUCT_K):
        h = hi[i]
        if all(h >= hi[j] for j in range(i - STRUCT_K, i + STRUCT_K + 1) if j != i):
            buy, buy_at = h, stamp(idx[i]).isoformat()
        l = lo[i]
        if all(l <= lo[j] for j in range(i - STRUCT_K, i + STRUCT_K + 1) if j != i):
            sell, sell_at = l, stamp(idx[i]).isoformat()
    return buy, buy_at, sell, sell_at


def _struct_level(bar, sign):
    """The structure level `analyze()` injected on the bar dict.

    Returns (level, at) — (None, None) when absent or NaN, which sends the
    caller down the original same-day swing-extreme path unchanged (tests and
    any run without engine history keep their behaviour).
    """
    key = "struct_buy" if sign > 0 else "struct_sell"
    try:
        value = float(bar.get(key, float("nan")))
    except (TypeError, ValueError):
        return None, None
    if value != value:                 # NaN: no confirmed pivot yet
        return None, None
    at = bar.get(key + "_at")
    return value, (at if isinstance(at, str) and at else None)


def first_direct_before_0946(st, setup):
    """Ruled 2026-12-15: a second BOS only if the first DIRECT_BOS_CONFIRMED
    fired before 09:46 - i.e. on the 09:40-09:45 candle or an earlier one.
    Exactly one first direct alert may exist: none yet, or the second one
    already fired, closes the gate."""
    firsts = [e for e in st["events"]
              if e.get("kind") == "DIRECT_BOS_CONFIRMED"
              and e.get("symbol") == setup["symbol"]
              and e.get("side") == setup["side"]
              and e.get("seed") == setup["signal_bar"]]
    if len(firsts) != 1:
        return False
    end = stamp(firsts[0]["bar"]) + pd.Timedelta(minutes=5)
    return before(end, "09:46:00")


def momentum_bos(st, key, bar, context, now, max_lag=30, second=False):
    """The original label closed beyond its own swing extreme: first BOS, no pullback.

    `direct_original_bos` reconstructs a rally -> pullback -> arm pattern and only
    then confirms at the label's candle. Fast breakouts rarely leave such a
    pullback: the bar before the signal usually prints a new high, so no pullback
    can exist after the peak and the search falls through. The engine then seeds a
    NEW setup from the signal candle, arms on the next pullback and finally alerts
    on a higher peak - the "1st direct BOS missed, 2nd BOS fired" pattern the user
    flagged on 30-Nov: BDL 1,101.00 -> 1,113.95, HAL 5,170.22 -> 5,232.20,
    MAZDOCK 1,906.90 -> 1,924.00, MOTHERSON 163.16 -> 164.44, PARAS 1,345.26 ->
    1,378.00.

    This path keeps the same causality (closed candles only, same candle cutoff,
    same EMA rule) but asks the question the chart asks: did THIS candle close
    beyond the prior swing extreme, freshly? `bos` becomes that extreme - the line
    the chart draws - instead of a later peak.

    `second=True` is the ruled exception (2026-12-15): a CONFIRMED setup whose
    first DIRECT_BOS_CONFIRMED fired on the 09:40-09:45 candle or earlier may ask
    the same question once more on a later close - same 11:00 boundary, same EMA
    filter, same swing-extreme close test, same freshness, and only once
    (`second_bos_done`).
    """
    original = st["setups"].get(key)
    required = {"dt", "open", "high", "low", "close", "ema9", "ema10"}
    if not original or not required.issubset(context.columns):
        return False
    if second:
        if (original["phase"] != "confirmed" or not original.get("direct_bos")
                or original.get("second_bos_done")
                or not first_direct_before_0946(st, original)):
            return False
    elif original["phase"] != "rally":
        return False
    t, now = stamp(bar["dt"]), stamp(now)
    end = t + pd.Timedelta(minutes=5)
    sign = 1 if original["side"] == "BUY" else -1
    if end > now or not before(end, "11:00:00") or not ema_holds(bar, sign):
        return False
    ctx = context.copy()
    ctx["dt"] = ctx["dt"].map(stamp)
    ctx = ctx[(ctx["dt"] <= t) & (ctx["dt"].dt.strftime("%Y-%m-%d") == st["date"])]
    ctx = ctx.sort_values("dt").drop_duplicates("dt").tail(SWING_LOOKBACK + 1).reset_index(drop=True)
    if len(ctx) < SWING_MIN_BARS + 1 or stamp(ctx.iloc[-1]["dt"]) != t:
        return False
    prior = ctx.iloc[:-1]
    level, extreme_at = swing_level(prior, sign)
    struct_level, struct_at = _struct_level(bar, sign)
    if struct_level is not None:
        # SMC structure (most recent confirmed pivot, possibly a prior day)
        # supersedes the session running extreme. The first-close-beyond test
        # below is unchanged — only the level moved.
        level = struct_level
    if level is None:
        return False
    close, prev_close = float(bar["close"]), float(prior.iloc[-1]["close"])
    if sign * (close - level) <= 0:
        return False
    if sign * (prev_close - level) > 0:
        return False          # broken earlier: this is a continuation, not the first BOS
    peak = (struct_at if struct_level is not None and struct_at
            else stamp(prior.loc[extreme_at, "dt"]).isoformat())
    fired = confirm_swing_bos(
        st, key, bar, level=level,
        peak_bar=peak,
        anchor=float(prior["low"].min() if sign > 0 else prior["high"].max()),
        pullback_low=float(prior["low"].min()), pullback_high=float(prior["high"].max()),
        pattern_start=stamp(prior.iloc[0]["dt"]).isoformat(), swing_bars=len(prior),
        now=now, end=end, max_lag=max_lag, direct_kind="SWING_BOS")
    if second and fired:
        original["second_bos_done"] = True
    return fired


def confirm_swing_bos(st, key, bar, level, peak_bar, anchor, pullback_low, pullback_high,
                      pattern_start, swing_bars, now, end, max_lag, direct_kind):
    """One close just cleared the swing extreme: mark the setup confirmed and emit.

    Shared by the label-bar path (`momentum_bos`) and the patient watch
    (`watch_swing_bos`) so both send the identical alert for the identical rule.
    """
    original = st["setups"][key]
    t = stamp(bar["dt"])
    sign = 1 if original["side"] == "BUY" else -1
    if not structure_bos_ok(bar, sign):
        return False
    close = float(bar["close"])
    original.update(dict(
        anchor=anchor, peak=level, peak_bar=peak_bar,
        bos=level, pullback=None, pullback_bar=None,
        pullback_low=pullback_low, pullback_high=pullback_high,
        phase="confirmed", direct_bos=True, direct_kind=direct_kind,
        pattern_start=pattern_start, last_checked_bar=t.isoformat(),
        swing_bars=swing_bars))
    # An older tracked seed may already have alerted this same BOS close: annotate
    # that alert with this label instead of sending a second message for one break.
    same = next((e for e in st["events"] if e["symbol"] == original["symbol"] and
                 e["side"] == original["side"] and stamp(e["bar"]) == t and
                 e.get("bos") == level and
                 e["kind"] in {"CLOSE_CONFIRMED", "CLOSE_ONLY", "DIRECT_BOS_CONFIRMED"}), None)
    if same is not None:
        extra = dict(setup=key, signal=original["signal"])
        coincident = same.setdefault("coincident_original_signals", [])
        if extra not in coincident:
            coincident.append(extra)
        original["direct_bos_event"] = same["id"]
    else:
        # Option B: real close_time is `now` (data arrival). Use a wider
        # tolerance than the old 30s MAX_LAG to accommodate feed latency,
        # while still rejecting genuinely backfilled/historical data.
        fresh = 0 <= (now - end).total_seconds() <= FRESH_TOLERANCE_SECONDS
        emit(st, original, "DIRECT_BOS_CONFIRMED", t, close, now, fresh)
    return True


def arm_swing_watch(st, key, bar, context):
    """A label whose close fell short keeps its level under watch, not forgotten.

    POWERINDIA on 01-Dec closed 32,345 against a 32,350 swing high at 09:45 and
    cleared it at 10:05 — but `momentum_bos` runs once, on the label candle, so
    nothing was watching. The engine then waited for a new peak and a pullback
    and alerted at 11:55, 1.02% worse than the label close and ~1.9% worse than
    the level itself would have been. The rule is not relaxed here: same level,
    same close test, same EMA filter, simply re-asked on every later close.
    """
    original = st["setups"].get(key)
    if not original or original.get("direct_bos") or original["phase"] != "rally":
        return None
    if not {"dt", "high", "low", "close"}.issubset(context.columns):
        return None
    sign = 1 if original["side"] == "BUY" else -1
    t = stamp(bar["dt"])
    ctx = context.copy()
    ctx["dt"] = ctx["dt"].map(stamp)
    ctx = ctx[(ctx["dt"] <= t) & (ctx["dt"].dt.strftime("%Y-%m-%d") == st["date"])]
    ctx = ctx.sort_values("dt").drop_duplicates("dt").tail(SWING_LOOKBACK + 1).reset_index(drop=True)
    if len(ctx) < SWING_MIN_BARS + 1 or stamp(ctx.iloc[-1]["dt"]) != t:
        return None
    prior = ctx.iloc[:-1]
    level, extreme_at = swing_level(prior, sign)
    struct_level, struct_at = _struct_level(bar, sign)
    if struct_level is not None:
        # Same structure level momentum_bos uses: the watch arms on the chart's
        # swing, not on the session running extreme.
        level = struct_level
    if level is None:
        return None
    if sign * (float(bar["close"]) - level) > 0:
        return None                      # it closed beyond the level: momentum_bos owns this
    original["swing_watch"] = dict(
        level=level, from_bar=t.isoformat(), until=(t + pd.Timedelta(minutes=SWING_WATCH_MINUTES)).isoformat(),
        peak_bar=(struct_at if struct_level is not None and struct_at
                  else stamp(prior.loc[extreme_at, "dt"]).isoformat()),
        anchor=float(prior["low"].min() if sign > 0 else prior["high"].max()),
        pullback_low=float(prior["low"].min()), pullback_high=float(prior["high"].max()),
        pattern_start=stamp(prior.iloc[0]["dt"]).isoformat(), swing_bars=len(prior),
        signal_bar=original["signal_bar"])
    return level


def watch_swing_bos(st, symbol, bar, context, now, max_lag=30):
    """Ask the missed labels' levels again on this close. First clear wins.

    Only bars *after* the label candle are judged, only on candles that START
    before the same 11:00 morning boundary `momentum_bos` uses, and only while
    the setup is still waiting as a rally. Labels are seeded only up to the
    10:50 candle, so 10:55 - closing exactly at 11:00 - is the last candle
    that may confirm one: judging by candle END stranded every late label with
    an empty watch window (BAJAJ-AUTO, 15-Dec: level 10,678 cleared at 10,706
    on that candle, no alert could ever fire). Measured on the three 2026
    sessions: 16 extra closes clear their level inside the window at +0.44% to
    the close (+0.39% with the -0.75% stop, 62% up) against +0.27%/+0.37% for
    the labels that clear on their own candle.
    """
    required = {"dt", "open", "high", "low", "close", "ema9", "ema10"}
    watching = [k for k, s in st["setups"].items()
                if s["symbol"] == symbol and s["phase"] == "rally"
                and s.get("swing_watch") and not s.get("direct_bos")]
    if not watching or not required.issubset(context.columns):
        return False
    t, now = stamp(bar["dt"]), stamp(now)
    end = t + pd.Timedelta(minutes=5)
    # The candle must be closed, and must START before 11:00. momentum_bos's
    # end-based boundary is equivalent for label candles (seeded only up to
    # 10:50, ending by 10:55) - on a later confirming candle it excluded
    # 10:55 itself, the only candle a 10:50 label has left.
    if end > now or not before(t, "11:00:00"):
        return False
    ctx = context.copy()
    ctx["dt"] = ctx["dt"].map(stamp)
    ctx = ctx[(ctx["dt"] <= t) & (ctx["dt"].dt.strftime("%Y-%m-%d") == st["date"])]
    ctx = ctx.sort_values("dt").drop_duplicates("dt").tail(SWING_LOOKBACK + 1).reset_index(drop=True)
    if len(ctx) < 2 or stamp(ctx.iloc[-1]["dt"]) != t:
        return False
    close, prev_close = float(bar["close"]), float(ctx.iloc[-2]["close"])
    fired = False
    for key in watching:
        original = st["setups"][key]
        watch = original["swing_watch"]
        sign = 1 if original["side"] == "BUY" else -1
        level = float(watch["level"])
        if t.isoformat() <= watch["from_bar"] or t.isoformat() > watch["until"]:
            continue                     # the label's own candle belongs to momentum_bos
        if not ema_holds(bar, sign):
            continue                     # keep watching: a failed close is not a failed level
        if sign * (close - level) <= 0 or sign * (prev_close - level) > 0:
            continue                     # not cleared yet, or cleared on an earlier close
        fired = confirm_swing_bos(
            st, key, bar, level=level, peak_bar=watch["peak_bar"], anchor=watch["anchor"],
            pullback_low=watch["pullback_low"], pullback_high=watch["pullback_high"],
            pattern_start=watch["pattern_start"], swing_bars=watch["swing_bars"],
            now=now, end=end, max_lag=max_lag, direct_kind="SWING_BOS_WATCH") or fired
    return fired


def second_bos(st, symbol, bar, context, now, max_lag=30):
    """One more BOS for a setup whose first DIRECT_BOS_CONFIRMED was early.

    Ruled 2026-12-15: "allow second bos only if DIRECT_BOS_CONFIRMED fired
    before 09:46 (09:40-09:45 candle) ... intact all other as it is". A
    CONFIRMED setup with exactly one, early, direct alert asks `momentum_bos`
    the same question again on a later close: same 11:00 boundary, same EMA
    filter, same swing-extreme close test, same freshness, one second alert
    per setup (`second_bos_done`). The state machine, the pullback re-entry
    and the level watch are untouched.
    """
    required = {"dt", "open", "high", "low", "close", "ema9", "ema10"}
    if not required.issubset(context.columns):
        return False
    fired = False
    for key, s in list(st["setups"].items()):
        if s.get("symbol") != symbol or s.get("phase") != "confirmed" or not s.get("direct_bos"):
            continue
        fired = momentum_bos(st, key, bar, context, now, max_lag, second=True) or fired
    return fired


def direct_original_bos(st, key, bar, context, now, max_lag=30):
    """Find a pre-existing rally/pullback at the original label's own BOS.

    Search at most 24 completed session candles using the SAME state machine.
    Synthetic pattern anchors are local only, never real indicator labels.
    Final-label direct alerts are close-confirmed, never retrospectively running.
    """
    original = st["setups"].get(key)
    required = {"dt", "open", "high", "low", "close", "ema9", "ema10"}
    if not original or original["phase"] != "rally" or not required.issubset(context.columns):
        return False
    t, now = stamp(bar["dt"]), stamp(now)
    end = t+pd.Timedelta(minutes=5)
    if end > now or not before(end, "11:00:00") or not ema_holds(bar, 1 if original["side"] == "BUY" else -1):
        return False
    # SMC structure (#166) governs EVERY first-BOS path, including this
    # pattern reconstruction, which otherwise tracks session peaks only and
    # re-fired the BHEL/POWERINDIA/BANKINDIA false first-alerts the confirmed
    # pivot was ruled to kill. When a confirmed pivot exists, decide through
    # `momentum_bos`: same structure level, same first-close-beyond test —
    # the pattern walk can only ever bypass that rule, never satisfy it.
    struct_level, _struct_at = _struct_level(
        bar, 1 if original["side"] == "BUY" else -1)
    if struct_level is not None:
        return momentum_bos(st, key, bar, context, now, max_lag)
    ctx = context.copy()
    ctx["dt"] = ctx["dt"].map(stamp)
    ctx = ctx[(ctx["dt"] <= t) & (ctx["dt"].dt.strftime("%Y-%m-%d") == st["date"])].sort_values("dt").drop_duplicates("dt").tail(24).reset_index(drop=True)
    if len(ctx) < 5 or stamp(ctx.iloc[-1]["dt"]) != t:
        return False
    for start in range(len(ctx)-4):
        temp = fresh_state(st["date"])
        first = ctx.iloc[start].to_dict()
        code = 80 if original["side"] == "BUY" else 280
        candidate_key = seed(temp, original["symbol"], code, "PATTERN_ONLY", first, ctx.iloc[:start+1])
        candidate = temp["setups"].get(candidate_key)
        if not candidate or candidate["phase"] == "invalid":
            continue
        for i in range(start+1, len(ctx)-1):
            closed_bar(temp, original["symbol"], ctx.iloc[i].to_dict(), now, max_lag)
        if candidate["phase"] != "armed":
            continue
        # Validate the actual original-signal candle as the breakout, including
        # EMA continuity, pullback depth and missing-candle safeguards.
        closed_bar(temp, original["symbol"], bar, now, max_lag)
        if candidate["phase"] != "confirmed":
            continue
        original.update({field: candidate[field] for field in (
            "anchor", "peak", "peak_bar", "bos", "pullback_bar", "pullback", "pullback_low", "pullback_high", "rally_evidence")})
        original.update(phase="confirmed", direct_bos=True, pattern_start=stamp(first["dt"]).isoformat(),
                        last_checked_bar=t.isoformat())
        # An older indicator seed may already have alerted this same BOS close.
        same = next((e for e in st["events"] if e["symbol"] == original["symbol"] and
                     e["side"] == original["side"] and stamp(e["bar"]) == t and
                     e.get("bos") == original["bos"] and
                     e["kind"] in {"CLOSE_CONFIRMED", "CLOSE_ONLY", "DIRECT_BOS_CONFIRMED"}), None)
        if same:
            same.setdefault("coincident_original_signals", []).append(dict(setup=key, signal=original["signal"]))
            original["direct_bos_event"] = same["id"]
        else:
            # Option B: real close_time is `now` (data arrival). Use a wider
            # tolerance than the old 30s MAX_LAG to accommodate feed latency,
            # while still rejecting genuinely backfilled/historical data.
            fresh = 0 <= (now - end).total_seconds() <= FRESH_TOLERANCE_SECONDS
            emit(st, original, "DIRECT_BOS_CONFIRMED", t, float(bar["close"]), now, fresh)
        return True
    # No qualifying pullback existed inside the window: the label's own candle
    # still broke the swing extreme, so the first BOS is alerted, not skipped.
    return momentum_bos(st, key, bar, context, now, max_lag)


def closed_bar(st, symbol, bar, now, max_lag=30):
    """Advance once on a completed candle. Replay records facts, never late alerts."""
    t, now = stamp(bar["dt"]), stamp(now)
    end = t + pd.Timedelta(minutes=5)
    if end > now or t.strftime("%Y-%m-%d") != st["date"]:
        return
    # Option B: the candle's real close_time is when the data actually arrived
    # (`now`), not the assumed `bar_time + 5 min`. The feed delivers candles a
    # few seconds late, so the old `end`-based check made alerts "found late"
    # purely from feed latency. Using `now` as the close_time makes the
    # observation always fresh — the delay is just the polling gap (~1s).
    fresh = 0 <= (now - end).total_seconds() <= FRESH_TOLERANCE_SECONDS
    for s in st["setups"].values():
        if s["symbol"] != symbol or s["phase"] in TERMINAL or t <= stamp(s["signal_bar"]):
            continue
        if not before(end, "11:35:00"):
            s.update(phase="expired", invalid_reason="confirmation cutoff reached (11:35 IST)")
            continue
        previous = s.get("last_checked_bar", s["signal_bar"])
        if t <= stamp(previous):
            continue
        if s["phase"] != "intrabar" and t-stamp(previous) > pd.Timedelta(minutes=5):
            s.update(phase="invalid", invalid_reason="missing completed candle; cannot verify EMA continuity")
            continue
        s["last_checked_bar"] = t.isoformat()
        sign = 1 if s["side"] == "BUY" else -1
        c, hi, lo = (float(bar[k]) for k in ("close", "high", "low"))
        holds = ema_holds(bar, sign)
        if s["phase"] != "intrabar":
            # Tracking tolerates a shallow close-through; the seed and the
            # entry candle below stay strict.
            if not ema_holds(bar, sign, ema_tolerance_pct()):
                s.update(phase="invalid", invalid_reason=f"close through EMA9/EMA10 at {t.isoformat()} (or missing EMA data)")
                continue
            if not holds:
                undercut = ema_undercut_pct(bar, sign)
                s["ema_undercut"] = round(max(float(s.get("ema_undercut") or 0.), undercut), 3)
                s["ema_undercut_bar"] = t.isoformat()
        if s["phase"] == "intrabar":
            trigger = stamp(s["trigger_bar"])
            if t < trigger:
                continue
            if t == trigger:
                leg = sign * (s["bos"]-s["anchor"])
                depth = (s["bos"]-lo)/leg if sign == 1 else (hi-s["bos"])/leg
                intact = depth <= .5
                confirmed = sign * (c-s["bos"]) > 0 and intact and holds
                if not holds:
                    s["invalid_reason"] = "breakout candle close violates EMA9/EMA10"
                elif not intact:
                    s["invalid_reason"] = "breakout candle retraces more than 50% of rally"
                elif not confirmed:
                    s["invalid_reason"] = "breakout candle failed to close beyond BOS"
                if confirmed and not structure_bos_ok(bar, sign):
                    s.update(phase="failed", invalid_reason="no SMC structure BOS on the breakout candle")
                    continue
                s["phase"] = "confirmed" if confirmed else "failed"
                emit(st, s, "CLOSE_CONFIRMED" if confirmed else "CLOSE_FAILED", t, c, now, fresh)
                continue
            # Feed omitted the trigger candle. Never confirm from a different bar.
            s.update(phase="failed", invalid_reason="trigger candle unavailable; no false later-bar confirmation")
            emit(st, s, "CLOSE_UNAVAILABLE", trigger, c, now, False)
            continue
        if (lo <= s["anchor"] if sign == 1 else hi >= s["anchor"]):
            s.update(phase="invalid", invalid_reason="rally anchor broken")
            continue
        if s["phase"] == "armed":
            leg = sign * (s["bos"]-s["anchor"])
            depth = (s["bos"]-lo)/leg if sign == 1 else (hi-s["bos"])/leg
            if depth > .5:
                s.update(phase="invalid", invalid_reason="pullback retraced more than 50% of rally")
                continue
        if s["phase"] == "armed" and t > stamp(s["pullback_bar"]):
            if sign * (c-s["bos"]) > 0:
                if not structure_bos_ok(bar, sign):
                    continue
                s["phase"] = "confirmed"
                emit(st, s, "CLOSE_ONLY", t, c, now, fresh)
                continue
        if s["phase"] != "rally":
            continue
        trail = s.setdefault("rally_trail", [])
        trail.append({k: float(bar[k]) for k in ("close", "ema9", "ema10")})
        s["rally_trail"] = trail = trail[-RALLY_WINDOW:]
        extreme = hi if sign == 1 else lo
        if sign * (extreme-s["peak"]) > 0:
            # OHLC cannot establish intrabar order: don't arm on the same bar
            # that extends the extreme. Wait for a later, distinct pullback.
            s["peak"], s["peak_bar"] = extreme, t.isoformat()
            s["rally_evidence"] = rally_metrics(trail, sign)
            if s["rally_evidence"]["ready"]:
                s.pop("waiting_reason", None)
            continue
        if t <= stamp(s["peak_bar"]):
            continue
        if not s.get("rally_evidence", {}).get("ready", False):
            s["waiting_reason"] = "no directional rally before pullback (sideways/insufficient progress)"
            continue
        leg = sign * (s["peak"]-s["anchor"])
        if leg <= 0 or sign * (s["peak"]-s["signal_price"]) < .001 * s["signal_price"]:
            continue
        a, b = sorted((s["peak"]-sign*FIB_BAND[0]*leg, s["peak"]-sign*FIB_BAND[1]*leg))
        fib = lo <= b and hi >= a
        ema = [n for n in (9, 10) if pd.notna(bar.get(f"ema{n}")) and lo <= float(bar[f"ema{n}"]) <= hi]
        depth = (s["peak"]-lo) / leg if sign == 1 else (hi-s["peak"]) / leg
        if depth > .5:
            # The requested setup is a SMALL pullback, not a deep reversal.
            s.update(phase="invalid", invalid_reason="pullback retraced more than 50% of rally")
            continue
        if fib or ema:
            s.pop("waiting_reason", None)
            s.update(phase="armed", bos=s["peak"], pullback_bar=t.isoformat(),
                     pullback=" + ".join(([f"FIB_{FIB_BAND[0]:.3f}_{FIB_BAND[1]:.3f}"] if fib else []) +
                                        [f"EMA{n}" for n in ema]),
                     pullback_low=lo, pullback_high=hi)


def running_bar(st, symbol, bar, now):
    """Use the current observed close/last price, NOT the candle's historical wick."""
    t, now = stamp(bar["dt"]), stamp(now)
    end = t + pd.Timedelta(minutes=5)
    if t.strftime("%Y-%m-%d") != st["date"] or not (t <= now < end) or not before(end, "11:35:00"):
        return
    for s in st["setups"].values():
        if s["symbol"] != symbol or s["phase"] != "armed" or t <= stamp(s["pullback_bar"]):
            continue
        price = float(bar["close"])
        if (float(bar["low"]) <= s["anchor"] if s["side"] == "BUY" else float(bar["high"]) >= s["anchor"]):
            s.update(phase="invalid", invalid_reason="rally anchor broken during running candle")
            continue
        sign = 1 if s["side"] == "BUY" else -1
        leg = sign * (s["bos"]-s["anchor"])
        depth = (s["bos"]-float(bar["low"]))/leg if sign == 1 else (float(bar["high"])-s["bos"])/leg
        if depth > .5:
            s.update(phase="invalid", invalid_reason="pullback retraced more than 50% during running candle")
            continue
        if sign * (price-s["bos"]) > 0:
            if not structure_bos_ok(bar, sign):
                continue
            if st.get("sector_gate_required") and m16_sector.decision(st, symbol, s["side"], now)["status"] == "unknown":
                s["awaiting_sector_running_at"] = now.isoformat()
                continue
            s.pop("awaiting_sector_running_at", None)
            s.update(phase="intrabar", trigger_bar=t.isoformat())
            emit(st, s, "RUNNING_BREAK", t, price, now, True)


def session_vwap(st, symbol, upto):
    """Session VWAP for `symbol` as of bar `upto` (that bar included).

    The normal chart VWAP: typical price (H+L+C)/3 weighted by volume over
    the symbol's recorded bars from the open of `upto`'s session — the same
    formula telemetry uses for `vwap_dist_pct`. Returns None when it cannot
    be computed (no recorded bars, or zero total volume): callers must treat
    None as "condition not provable" and refuse the signal.
    """
    bars = (st.get("audit_bars") or {}).get(symbol) or {}
    date = upto.strftime("%Y-%m-%d")
    num = den = 0.0
    for dt, b in bars.items():
        try:
            t = stamp(dt)
            if t.strftime("%Y-%m-%d") != date or t > upto:
                continue
            typ = (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0
            vol = float(b.get("volume") or 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        if vol <= 0:
            continue
        num += typ * vol
        den += vol
    return (num / den) if den > 0 else None


def pullback_reclaim(st, symbol, bar, now, fresh):
    """One re-entry alert when a dip after an original entry is reclaimed.

    The rule, as asked for and as drawn on the 2026-12-14 charts:

        after an original entry, a candle CLOSES below EMA9 or EMA15
        the NEXT candle closes back ABOVE EMA9   ->   BUY re-entry alert
        mirrored for SELL (close above either, then a close back below EMA9)

    Tightened 2026-12-16 (user ruling): the reclaim candle must ALSO clear
    the dip candle's own extreme and close beyond the session VWAP —
    BUY: (close > dip high OR wick high > dip high) AND close > VWAP;
    SELL: (close < dip low OR wick low < dip low) AND close < VWAP.
    The dip-extreme test may be met by the close OR the reclaim candle's
    own wick (refined same day); the EMA9 reclaim and the VWAP test stay
    close-based — a wick alone never sends the alert. The VWAP is the
    normal chart one (`session_vwap`); if it cannot be computed the
    reclaim is blocked. A close that clears EMA9 but fails these
    conditions is not a reclaim: that pullback attempt is consumed (the
    dip is dropped, the symbol stays eligible for a fresh single dip) —
    only a true multi-candle dip (consecutive closes beyond the EMA)
    still voids and disqualifies the day, exactly as ruled 2026-12-14.

    The dip must be a SINGLE candle (ruled 2026-12-14, user instruction):
    a second candle also closing beyond the EMA AFTER the seed voids the
    pullback AND disqualifies the symbol for the rest of the day
    (``pb_done``) -- no re-entry at all, not even from a later, clean
    single-dip pullback. A redelivery of the same dip candle is not a
    second dip, and dips before the seed never count.

    It is deliberately NOT a BOS test: no swing level, no fib band, no second
    pullback. Only the first dip+reclaim per symbol per day alerts; after it
    fires that symbol is finished for the day (``done`` below). The 11:35
    confirmation cutoff, the sector gate and the movers gate are the ones the
    BOS entries already use — they are inherited by calling ``emit``.

    Why "either EMA" and "above EMA9": on ANGELONE 2026-12-11 the 10:00 candle
    closed 381.20 — below EMA15 (381.24) but above EMA9 (381.44) — and the
    reclaim came at 10:55. If the dip required EMA9 as well, that chart would
    not exist. The reclaim, in every one of the three examples, is a close
    back above EMA9 specifically.

    The dip candle and the reclaim candle must be adjacent (both bars present
    and five minutes apart) so a feed gap can never be read as a reclaim.
    """
    t = stamp(bar["dt"])
    end = t + pd.Timedelta(minutes=5)
    # The end-of-day cut is the BOS one, applied the BOS way: the candle has to
    # CLOSE before 11:35, and a bar that has not closed yet is never evidence.
    if t.strftime("%Y-%m-%d") != st["date"] or end > now or not before(end, "11:35:00"):
        return
    try:
        c = float(bar["close"])
        e9, e15 = float(bar["ema9"]), float(bar["ema15"])
    except (KeyError, TypeError, ValueError):
        return
    if not (pd.notna(e9) and pd.notna(e15)):
        return
    # ONE re-entry per SYMBOL per day, as specified. The flag lives on the
    # setup, so a symbol carrying two seats (two seeds -- GMRAIRPORT and SRF
    # both do on 12-11) would otherwise fire twice: the second seat has its own
    # empty `pb_done`. Ask the symbol, not just this seat.
    for other in st["setups"].values():
        if other["symbol"] == symbol and (other.get("pb_done") or other.get("pb_emitted")):
            return
    for s in st["setups"].values():
        if s["symbol"] != symbol or s.get("pb_done") or s.get("pb_emitted"):
            continue
        # `expire()` runs at the end of every cycle and retires an unfinished
        # setup at 11:35. That is the BOS tracking deadline, not this entry's:
        # a re-entry is a fresh 5-minute event and may legitimately fire after
        # the original setup has stopped being tracked. Skipping it here was
        # the reason the shipped version could never alert on a dip that
        # happened late in the morning.
        if s.get("pb_late"):
            continue
        # "The original entry" IS the indicator signal -- the same seed the
        # BOS engine tracks from. It is not the later BOS confirmation: the
        # engine can hold a setup for an hour or more before that lands
        # (MTARTECH was seeded SELL-EX1 at 09:35 and its BOS close-confirmed
        # only at 11:40). The pullback the user wants is the one after the
        # SIGNAL, because that is the candle the chart labels and the one the
        # trade idea starts from, while the setup sits there being tracked.
        #
        # This is deliberately NOT derived from st["events"]: a seed exists in
        # st["setups"] and gets tracked whether or not anything was ever
        # delivered for it.
        seed_t = stamp(s["signal_bar"])
        if t <= seed_t:
            continue          # the dip has to be AFTER the original signal
        sign = 1 if s["side"] == "BUY" else -1
        broke = []
        if (c < e9 if sign > 0 else c > e9):
            broke.append("EMA9")
        if (c < e15 if sign > 0 else c > e15):
            broke.append("EMA15")
        if broke:
            # A close beyond either EMA is the dip. The dip must be a SINGLE
            # candle (ruled 2026-12-14): a SECOND dip candle after the seed
            # voids the pullback AND disqualifies the symbol for the rest of
            # the day -- no later clean single dip may earn the re-entry
            # either. A redelivery of the same candle is not a second dip.
            prev = s.get("pb_dip")
            if prev and t > stamp(prev["bar"]):
                s["pb_dip"] = None
                s["pb_done"] = True
                continue
            # The dip's own extremes ride along: the reclaim must close
            # beyond them (ruling 2026-12-16). Missing high/low (a hand-
            # built state) leaves them None, which blocks the reclaim.
            s["pb_dip"] = dict(bar=t.isoformat(), close=c, ema9=e9, ema15=e15,
                               below="+".join(broke),
                               high=float(bar["high"]) if bar.get("high") is not None else None,
                               low=float(bar["low"]) if bar.get("low") is not None else None)
            continue
        dip = s.get("pb_dip")
        if not dip:
            continue          # no dip yet; a pull up from nothing is not a re-entry
        if t == stamp(dip["bar"]):
            continue
        if (t - stamp(dip["bar"])) > pd.Timedelta(minutes=5):
            # Feed gap: the "next candle" is not the next candle. Drop the dip
            # rather than pair two closes that are not adjacent. One dip that
            # a gap broke up is not a multi-candle dip: the symbol stays
            # eligible (the gap only kills that pullback, as before).
            s["pb_dip"] = None
            continue
        # Ruled 2026-12-16 (refined same day): closing back beyond EMA9 is
        # not enough. The reclaim must ALSO clear the dip candle's own
        # extreme — the CLOSE or the reclaim candle's own WICK may do it
        # (BUY: close or high > dip high; SELL: close or low < dip low) —
        # and the CLOSE must be beyond the session VWAP (BUY: close > VWAP;
        # SELL: close < VWAP; the wick cannot satisfy either EMA9 or VWAP:
        # all three conditions together, never one alone). No computable
        # VWAP (no volume) blocks the reclaim — unprovable is not met. A
        # failure consumes THIS pullback only: the dip is dropped and the
        # symbol stays eligible for a fresh single dip; only consecutive
        # closes beyond the EMA still void the day.
        dip_ext = dip.get("high") if sign > 0 else dip.get("low")
        wick = bar.get("high") if sign > 0 else bar.get("low")
        vwap = session_vwap(st, symbol, t)
        if dip_ext is None or vwap is None:
            s["pb_dip"] = None
            continue
        ext = float(dip_ext)
        clears_ext = (c > ext) if sign > 0 else (c < ext)
        if wick is not None:
            clears_ext = clears_ext or ((float(wick) > ext) if sign > 0
                                        else (float(wick) < ext))
        if not clears_ext or not ((c > vwap) if sign > 0 else (c < vwap)):
            s["pb_dip"] = None
            continue
        # The candle right after the dip closed back beyond EMA9 on the
        # wanted side of it, cleared the dip's extreme (by close or by
        # wick) and closed beyond the VWAP. That is the re-entry.
        #
        # Delivery policy is the BOS one: a live, timely reclaim alerts; one
        # discovered late is still recorded in the audit but never delivered as
        # if it were fresh. `emit` already forces live=False for an offline
        # replay or M16_LATE_ALERTS=0; this adds the freshness half, which the
        # BOS entries get from `fresh` being False on the same conditions.
        # Recorded before delivery so both the live and the audit-only path
        # carry the evidence the alert prints (ruling 2026-12-16).
        s["pb_reclaim_vwap"] = vwap
        s["pb_reclaim_ext"] = float(wick) if wick is not None else None
        if not live_ok(s, fresh):
            # An expired setup would have been skipped above, so this path is
            # reached on the same close and must not swallow the state: mark
            # the symbol done so the next close is not re-examined.
            s["pb_emitted"] = t.isoformat()
            s["pb_done"] = True
            s["pb_late"] = True
            emit(st, s, PULLBACK_RECLAIM_KIND, t, c, now, False)
            continue
        s["pb_emitted"] = t.isoformat()
        s["pb_done"] = True
        s["pb_reclaim_ema9"], s["pb_reclaim_ema15"] = e9, e15
        # The anchor is the seed (the indicator signal), which is what the
        # rule is defined on. Recorded so the alert states what it used.
        s["pb_anchor_bar"] = seed_t.isoformat()
        emit(st, s, PULLBACK_RECLAIM_KIND, t, c, now, fresh)


def expire(st, now):
    if not before(now, "11:35:00"):
        for s in st["setups"].values():
            if s["phase"] not in TERMINAL:
                s.update(phase="expired", invalid_reason="confirmation cutoff reached (11:35 IST)")
                # A dip already on record keeps its chance at the very next
                # close, which is the same cutoff boundary the BOS entries use.
                # Without this, expiring the setup also discarded the dip.
                if s.get("pb_dip") and not s.get("pb_dropped_note"):
                    s["pb_dropped_note"] = "setup expired at the 11:35 cutoff before the dip was reclaimed"
