"""Detailed M16 PDF review from observed state, never invented trade outcomes."""
from __future__ import annotations
from collections import Counter
from html import escape
from pathlib import Path
from pprint import pformat
import textwrap

import pandas as pd


def section(st, title):
    """One section's lines, looked up by title rather than by number.

    Section numbers are display order, and they shift whenever a real section is
    added - which is exactly what happened when the OI section landed between
    movers and the delivery ledger. Callers that key on the number break for a
    reason that has nothing to do with what they are testing, so the number is
    stripped here and only the title is matched.
    """
    wanted = str(title).strip()
    for name, lines in sections(st):
        bare = str(name).split(". ", 1)[-1].strip()
        if bare == wanted or str(name).strip() == wanted or bare.startswith(wanted):
            return lines
    return []


def movers_text(event):
    """The movers verdict for one event, as the audit states it."""
    value = (event or {}).get('movers')
    if not value:
        return ''
    try:
        import m16_movers
        text = m16_movers.line(value)
        action = ((event or {}).get('movers_gate') or {}).get('action')
        if (event or {}).get('movers_exempt_3dip_sector'):
            text += " · movers membership replaced by the 3-dip sector gate"
        elif action and action not in {'pass'}:
            text += f" · gate {action.replace('_', ' ')}"
        return text
    except Exception:
        return ''


def oi_text(event):
    """The change in open interest for one event, as the audit states it.

    The audit answers "what did the bot know when it sent this?", so it carries
    the same signed % change the alert showed - not the 0-100 sub-score, which
    is a compressed rank that reads like a small move even when the raw change
    was large. Events recorded before 2026-12-12 have no raw figure, so it is
    rebuilt from the score under the rule that produced it; a saturated
    rebuild means "15% or more" and is noted as such.
    """
    detail = (event or {}).get('edge_detail') or {}
    pct = detail.get('oi_pct')
    try:
        pct = float(pct) if pct is not None else None
    except (TypeError, ValueError):
        pct = None
    if pct is None:
        try:
            import m16_edge
            pct = m16_edge.oi_pct_from_score(
                ((event or {}).get('edge_signals') or {}).get('oi'),
                detail.get('oi_direction'), (event or {}).get('side'))
        except Exception:
            return ''
    if pct is None:
        # No reading and nothing that can be rebuilt from. Say so in the same
        # words the alert uses - never the raw direction word, and never the
        # 0-100 score dressed up as a quantity.
        direction = detail.get('oi_direction')
        return {'rise': 'OI rising', 'fall': 'OI falling'}.get(direction, 'OI n/a')
    if pct == 0:
        return 'OI flat'
    text = f"OI {pct:+.2f}%"
    if abs(abs(pct) - 15.0) < 0.005:
        text += ' (capped)'
    return text


def movers_summary(st):
    """How the entries sat on the movers lists, and whether the exchange served us."""
    events = [e for e in st.get('events', []) if (e.get('movers') or {}).get('status')]
    if not events:
        return ['No movers verdicts recorded for this session.']
    def source(event):
        return (event.get('movers') or {}).get('source') or 'NSE'
    ok = [e for e in events if e['movers'].get('status') == 'OK']
    exch = [e for e in ok if source(e) == 'NSE']
    own = [e for e in ok if source(e) == 'own-bars']
    on = [e for e in ok if e['movers'].get('on_list')]
    stale = [e for e in events if e['movers'].get('status') == 'stale']
    missing = [e for e in events if e['movers'].get('status') == 'unavailable']
    entries = [e for e in ok if e.get('kind') in {'CLOSE_CONFIRMED', 'CLOSE_ONLY',
                                                   'DIRECT_BOS_CONFIRMED',
                                                   'PULLBACK_EMA_RECLAIM',
                                                   'PULLBACK_EMA_RECLAIM_3DIP_SECTOR'}]
    entries_exch = [e for e in entries if source(e) == 'NSE']
    passed = [e for e in entries_exch if e['movers'].get('on_list')]
    passed_own = [e for e in entries if source(e) == 'own-bars' and e['movers'].get('on_list')]
    lines = [f"Verdicts recorded: {len(events)} events | from the exchange: {len(exch)} "
             f"({len([e for e in exch if e['movers'].get('on_list')])} on the list) | "
             f"from our own bars: {len(own)} "
             f"({len([e for e in own if e['movers'].get('on_list')])} on the list) | "
             f"stale: {len(stale)} | unavailable: {len(missing)}",
             movers_gate_line(st),
             ("Counterfactual, nothing was suppressed: a strict top-20 movers gate would have "
              f"passed {len(passed)} of {len(entries_exch)} entries checked against the exchange's "
              f"own lists and blocked {len(entries_exch) - len(passed)}"
              if entries_exch else
              "Counterfactual, nothing was suppressed: no entry was checked against the exchange's "
              "own lists this session")
             + (f"; against our own bars it would have passed {len(passed_own)} of "
                f"{len(entries)} entries."
                if own else "."),
             'Category follows the stock: the exchange F&O list for names with an F&O contract, '
             'a like-for-like non-F&O reference ranked from our own bars for the rest (the '
             'market-wide all-securities list is context only: a curated extra is almost never '
             'on it). BUY is checked against gainers, SELL against losers. '
             "The exchange lists are its published top rows (20 of each), so rank is positional; "
             "an entry marked 'own bars' is ranked from our own last price vs previous close "
             "(the M2 rule) and is a reference, not the exchange's answer."]
    if not exch and own:
        health = (st.get('telemetry_audit') or {}).get('movers') or {}
        trace = health.get('trace') or []
        why = '; '.join(f"{t.get('transport')} {str(t.get('host', '')).split('//')[-1]} "
                        f"{t.get('url')} -> {t.get('error') or t.get('note') or t.get('status')}"
                        for t in trace[-3:])
        lines.append("The exchange's lists were never reachable this session"
                     + (f" ({why})" if why else "") + "; every line above came from our own bars.")
    for e in on[:40]:
        m = e['movers']
        tag = "own bars" if source(e) == 'own-bars' else "exchange"
        lines.append(f"{str(e.get('observed', ''))[11:19]} {e.get('symbol')} {e.get('side')} "
                     f"#{m.get('rank')} of {m.get('of')} ({m.get('category')} {m.get('list')}, "
                     f"{tag}) day {float(m.get('per_change') or 0):+.2f}%")
    return lines


def oi_summary(st, tape=None):
    """The change in open interest, as the session saw it.

    The audit already has a movers section; this is its OI twin, so a reader can
    ask the same questions of both feeds: how often was the reading there, what
    did it say at each alert, and what did the five-minute tape capture.

    OI% is the signed % change since the previous close - the number NSE
    publishes - so it is shown as a signed percentage. The 0-100 sub-score is
    never shown here: it is an input to conviction, not a quantity to read.
    """
    events = list(st.get('events') or [])
    with_oi = [e for e in events if ((e.get('edge_detail') or {}).get('oi_pct') is not None
                                     or (e.get('edge_signals') or {}).get('oi') is not None)]
    lines = []
    if not with_oi:
        lines.append("No OI readings were attached to any event this session.")
    else:
        raw = [e for e in events if (e.get('edge_detail') or {}).get('oi_pct') is not None]
        rebuilt = [e for e in with_oi if e not in raw]
        rises = sum(1 for e in raw if float(e['edge_detail']['oi_pct']) > 0)
        falls = sum(1 for e in raw if float(e['edge_detail']['oi_pct']) < 0)
        lines.append(f"Events carrying an OI reading: {len(with_oi)} of {len(events)} "
                     f"| raw OI%: {len(raw)} ({rises} rising, {falls} falling) "
                     f"| rebuilt from the sub-score: {len(rebuilt)}")
        if rebuilt and not raw:
            lines.append("Every reading this session predates 2026-12-12, so OI% is rebuilt "
                         "from the sub-score under the rule that produced it. A rebuilt "
                         "+/-15% means '15% or more', not a precise figure.")
    for e in with_oi[:60]:
        detail = e.get('edge_detail') or {}
        pct = detail.get('oi_pct')
        pct_s = (f"{float(pct):+.2f}%" if pct is not None else 'rebuilt')
        lines.append(f"{str(e.get('observed', ''))[11:19]} {e.get('symbol')} {e.get('side')} "
                     f"{e.get('kind')} | OI {pct_s} ({detail.get('oi_direction') or '?'})"
                     + (f" | from the {str(e.get('edge_bar'))[11:16]} candle"
                        if e.get('edge_bar') else ""))
    # The five-minute tape is a different record from the per-event reading and
    # can fail independently, so it gets its own coverage line rather than being
    # inferred from the events above.
    try:
        import oi_tape
        facts = oi_tape.summary(st.get('date')) if tape is None else tape
        lines.append("Five-minute OI tape: " + oi_tape.coverage_line(facts))
        if facts.get('symbols'):
            top = facts['symbols'][:5]
            lines.append("Widest OI moves in the tape: " + ", ".join(
                f"{entry['symbol']} {entry['extreme']:+.2f}% (at {entry['extreme_t']})"
                for entry in top))
    except Exception as exc:                       # pragma: no cover - defensive
        lines.append(f"Five-minute OI tape unavailable: {type(exc).__name__}: {exc}"[:160])
    return lines


def movers_gate_line(st):
    """What the movers gate actually did to this session's entries."""
    import m16_movers
    from collections import Counter
    events = st.get('events', [])
    exempt = [e for e in events if e.get('movers_exempt_3dip_sector')]
    gated = [e['movers_gate'] for e in events
             if isinstance(e.get('movers_gate'), dict)
             and not e.get('movers_exempt_3dip_sector')]
    if not gated:
        if exempt:
            return ("Movers gate: additive 3-dip sector entries replace movers membership; "
                    "their movers verdicts are context only, not delivery suppressions.")
        return "Movers gate: no entry carried a gate decision this session."
    counts = Counter(g.get('action') for g in gated)
    order = ('pass', 'pass_unchecked', 'advisory', 'block', 'block_unchecked', 'off')
    parts = [f"{counts[a]} {a.replace('_', ' ')}" for a in order if counts.get(a)]
    suppressed = counts.get('block', 0) + counts.get('block_unchecked', 0)
    line = (f"Movers gate: mode {m16_movers.gate_mode()} | list missing or stale -> "
            f"{m16_movers.unavailable_policy()} | accepted source: {m16_movers.source_policy()} | "
            + ", ".join(parts)
            + (f" — {suppressed} entr{'y' if suppressed == 1 else 'ies'} suppressed and never sent."
               if suppressed else " — nothing was suppressed."))
    if exempt:
        line += (f" | {len(exempt)} additive 3-dip sector entr{'y' if len(exempt) == 1 else 'ies'} "
                 "replaced movers membership; those verdicts are context only.")
    return line


def delivery_counts(st):
    """How many recorded observations actually became deliveries.

    ONE definition, because the two documents disagreed: on 2026-12-28 the TXT
    said "Alerts delivered: 13 … historical only: 88" while the telemetry JSON's
    audit block said `alerts: 104`, the same number under a name that reads like
    a delivery count. Both are now computed here.
    """
    events = st.get('events', [])
    outbox = st.get('outbox', {})
    sent = [v for v in outbox.values()
            if v.get('status') == 'sent' or 'sent' in (v.get('deliveries') or {}).values()]
    duplicates = [e for e in events if e.get('duplicate_of')]
    return dict(recorded_events=len(events), delivered=len(sent),
                duplicate_suppressed=len(duplicates),
                not_delivered=len(outbox) - len(sent) - len(duplicates),
                no_outbox_item=len(events) - len(outbox),
                live=sum(1 for e in events if e.get('live')),
                historical_only=sum(1 for e in events
                                    if not e.get('live') and not e.get('duplicate_of')))


ENTRY_KINDS = {"DIRECT_BOS_CONFIRMED", "CLOSE_CONFIRMED", "CLOSE_ONLY", "RUNNING_BREAK"}


def structure_text(st):
    """One line: how the bars were structure-annotated, and the two-view drift.

    2026-12-29 (BEL) is why this line exists. The reference chart drew a
    bearish BOS at 406.55 on the 10:00 candle; the live annotation had no break
    on that bar, the structure gate therefore refused the direct entry, and the
    alert arrived at 11:20 on the leg extreme — 1.4% worse and a loser. The
    annotation is now the UNION of a fixed 10-session window and the day's own
    bars, and every bar records which view(s) printed the break (`src`: "dw"
    both, "w" window only, "d" day only). This line reports that mix, the
    disagreements, and the tag/layer flavour of every recorded entry, so a
    chart mismatch is visible in the report instead of invisible in the state.
    """
    total = annotated = 0
    src_mix = Counter()
    drift = []
    annotated_bars = {}
    for sym, rows in (st.get('audit_bars') or {}).items():
        for stamp, bar in (rows or {}).items():
            total += 1
            if not isinstance(bar, dict) or 'smc_break' not in bar:
                continue
            annotated += 1
            entry = bar.get('smc_break')
            annotated_bars.setdefault(sym, {})[stamp] = entry
            if not entry:
                continue
            src = str(entry.get('src') or '?')
            src_mix[src] += 1
            if src in {'w', 'd'}:
                drift.append((sym, str(stamp)[11:16], src))
    in_window = [d for d in drift if '09:20' <= d[1] <= '11:30']
    flavours = Counter()
    for e in st.get('events') or []:
        if e.get('kind') not in ENTRY_KINDS or e.get('duplicate_of'):
            continue
        rows = annotated_bars.get(e.get('symbol')) or {}
        if e.get('bar') not in rows:
            continue                    # bar not recorded: nothing to claim
        entry = rows.get(e.get('bar'))
        side = -1 if str(e.get('side')).upper() == 'SELL' else 1
        if not entry:
            flavours['no break on the candle'] += 1
            continue
        tag = ('BOS' if side in (entry.get('bos') or ())
               else 'CHoCH' if side in (entry.get('choch') or ()) else 'opposite direction only')
        layers = sorted((entry.get('levels') or {}).keys())
        flavours[f"{tag} ({'/'.join(layers) or 'level n/a'})"] += 1
    examples = ', '.join(f"{sym} {hm} {'window-only' if src == 'w' else 'day-only'}"
                         for sym, hm, src in in_window[:4])
    line = (f"Structure annotation: {annotated} of {total} recorded bars carried a structure frame "
            f"(both views {src_mix.get('dw', 0)}, window only {src_mix.get('w', 0)}, "
            f"day only {src_mix.get('d', 0)}, no break on the candle {annotated - sum(src_mix.values())}); "
            f"the two views disagreed on {len(drift)} bars, {len(in_window)} of them inside the "
            f"09:20-11:30 entry window" + (f" ({examples})" if examples else ""))
    if flavours:
        line += f"; structure flavour of recorded entries: {dict(flavours)}"
    return line

def sections(st):
    """Plain-text sections shared by PDF, TXT and offline assertions."""
    setups = st.get('setups', {})
    events = st.get('events', [])
    bars = st.get('audit_bars', {})
    dormant = set(st.get('inactive_symbols', []))
    provider_counts = dict(Counter('usable' if x.get('ok') else 'unusable'
                                   for sym, x in st.get('feed_health', {}).items() if sym not in dormant))
    dormant_note = f"; dormant excluded: {sorted(dormant)}" if dormant else ""
    outbox = st.get('outbox', {})
    counts = delivery_counts(st)
    sent = [v for v in outbox.values() if v.get('status') == 'sent' or 'sent' in (v.get('deliveries') or {}).values()]
    duplicates = [e for e in events if e.get('duplicate_of')]
    modes = dict(Counter(e.get('sector_mode') or st.get('sector_mode') or 'unknown' for e in events)) or {
        (st.get('sector_mode') or 'unknown'): 0}
    new_sector_events = [e for e in events
                         if e.get('sector_gate_rule') == 'PULLBACK_EMA_RECLAIM_3DIP_SECTOR']
    if set(modes) == {'unknown'}:
        policy = ("Sector mode: not recorded in this state (written before the advisory switch); "
                  "the events below were produced by the fail-closed gate: score > 70 and top-3 rank required")
    else:
        policy = (f"Sector mode: {', '.join(f'{k} ({v} events)' for k, v in modes.items())} | "
                  + ("the board is CONTEXT on every alert, never a send filter"
                     if 'advisory' in modes else "fail-closed gate: score > 70 and top-3 rank required"))
    if new_sector_events:
        # Keep legacy reports verbatim, but do not describe the additive
        # mandatory sector entry as though its board were advisory context.
        has_legacy_events = any(e.get('sector_gate_rule') != 'PULLBACK_EMA_RECLAIM_3DIP_SECTOR'
                                for e in events)
        if has_legacy_events:
            policy = policy.replace(
                "the board is CONTEXT on every alert, never a send filter",
                "the board is CONTEXT on legacy alerts, never a send filter")
            policy = policy.replace(
                "fail-closed gate: score > 70 and top-3 rank required",
                "legacy fail-closed gate: score > 70 and top-3 rank required")
            policy = policy.replace(
                "the events below were produced by the fail-closed gate",
                "the legacy events below were produced by the fail-closed gate")
        else:
            # A new-only state has no legacy gate to describe.
            policy = policy.split(' | ', 1)[0]
        policy += (" | additive 3-dip sector entries use a separate mandatory gate: "
                   "directional rank <= 5 and persistence >= 70; movers membership is replaced")
    coverage = [f"Date: {st.get('date', '?')} (IST) | Mode: {st.get('mode', 'feed-polled observations; historical events are not live alerts')}",
                policy,
                f"Original tracked signals: {len(setups)}; continuation observations: {len(events)}",
                f"Setup phases: {dict(Counter(s.get('phase', '?') for s in setups.values()))}",
                f"Persistence-only sector board required: {st.get('sector_gate_required', False)}; decisions: {dict(Counter(e.get('sector_gate', {}).get('status', 'legacy') for e in events))}; snapshots: {len(st.get('sector_snapshots', []))}",
                f"Event types: {dict(Counter(e.get('kind', '?') for e in events))}",
                f"Recorded completed candles: {sum(len(b) for b in bars.values())} across {len(bars)} symbols.",
                f"Alerts delivered: {counts['delivered']}; duplicate-suppressed (same candle already delivered): {counts['duplicate_suppressed']}; "
                f"not delivered: {counts['not_delivered']}; events with no outbox item: {counts['no_outbox_item']}",
                f"Promoted after a board wait (live flag): {counts['live']}; historical only: {counts['historical_only']}",
                f"Delayed re-entry alerts (BOS found late, priced at discovery): {sum(bool(e.get('late')) for e in events)}"
                + (f" | delays {dict(Counter(round(e['late']['delay_minutes'], 1) for e in events if e.get('late')))}" if any(e.get('late') for e in events) else ""),
                f"Monitoring last checked: {st.get('monitoring_health', {}).get('at', st.get('health_notice', {}).get('checked_at', '?'))}; affected symbols: {len(st.get('monitoring_health', {}).get('affected', st.get('health_notice', {}).get('affected', [])))}",
                f"Provider results (latest response, not a latency guarantee): {provider_counts}{dormant_note}; full per-symbol details in appendix",
                "Late backfill cannot reconstruct missed intrabar crossings; wall-clock-expired setups may remain expired, so historical matches are not a complete opportunity count.",
                structure_text(st),
                f"Diagnostic records omitted by retention cap: {st.get('diagnostics_omitted', 0)}",
                "Coverage is OBSERVED data only. Discovery covers the universe before 11:00; seeded stocks are then watched through market close.",
                "Entry confirmation cutoff remains strictly before 11:35. Later prices are research observations, NOT new entries or trades.",
                "M16 is alerts-only: no executed fills, transaction costs, SL exits or realized P&L are claimed.",
                "Five-minute OHLC cannot reconstruct historical intrabar crossing times or the order of wicks.",
                "Missing candles, unobserved sessions and legacy-state details are not fabricated."]
    yield '1. Executive summary and coverage', coverage
    advisory_rule = ('Default sector mode is ADVISORY: every fresh signal is delivered and the M6 persistence board appears as context (score, 15-minute slope, rank, board breadth). Setting M16_SECTOR_MODE=gate restores the fail-closed board (score >70 and top-3 rank, waiting for publication).')
    if new_sector_events:
        advisory_rule = advisory_rule.replace(
            'every fresh signal is delivered', 'every fresh legacy signal is delivered')
        advisory_rule += (' The additive 3-dip sector entry is separate: its directional rank/persistence test is mandatory even in advisory mode.')
    yield '2. Rules and interpretation', [
        'All final chart labels/EX variants seed tracking; previews 90/290 excluded. Seed confirmed before 11:00; BOS confirmation before 11:35.',
        'Pre-pullback rally: >=3 completed candles, >=2 directional advances, >=0.3% progress, efficiency >=0.65 and both EMA slopes directional.',
        'From seed through confirmation, BUY closes >= both EMA9/10; SELL closes <= both. Wick touches allowed. Missing continuity invalidates.',
        'Structure confirmation: the entry candle must carry a same-direction structure break from the SMC engine (internal or swing layer) — BOS or CHoCH, because the tag is a function of carried bias and not a stable fact; the break itself is. The annotation is the UNION of a fixed 10-session window and the day\'s own bars, so a chart-visible break a stale leg state lost is still annotated. A candle with no break at all still blocks the entry.',
        'Fib 0.150-0.382 band or EMA9/10 wick touch; freeze prior extreme as BOS. >50% retracement invalidates. ' + advisory_rule,
        'Duplicate policy: one alert per symbol/side/candle. When a running alert was already delivered for that candle, its close confirmation is recorded as duplicate_suppressed instead of sent again (M16_SUPPRESS_DUPLICATES=0 keeps both). A CLOSE_FAILED risk update is never suppressed.',
        'RUNNING_BREAK is provisional. CLOSE_CONFIRMED and CLOSE_FAILED describe the SAME candle. CLOSE_ONLY means no intrabar crossing was observed.',
        'DIRECT_BOS_CONFIRMED: the original final indicator label itself occurs on a qualifying BOS close. Either a reconstructed rally/pullback pattern precedes it, or the label is the first close beyond the prior 20-candle swing high (BUY) / low (SELL) with no earlier close beyond it - the first direct BOS a chart would mark. Prior price-pattern evidence, not a fabricated earlier indicator signal; no second pullback required.',
        'DELAYED re-entry: when a close-confirmed BOS is first discovered 30s-15min late and price is still within 0.75% of the frozen BOS, the alert is sent priced at the discovery candle and labelled DELAYED. Provisional RUNNING_BREAK alerts are never delayed-issued.',
        'PULLBACK_EMA_RECLAIM: a second, separate entry alert, not a BOS confirmation. After an original entry on that symbol, a close beyond EMA9 OR EMA15 (below for a BUY, above for a SELL) is the dip; the IMMEDIATELY NEXT candle closing back across EMA9 is the re-entry. The dip must be a SINGLE candle: if a second candle also closes beyond the EMA after the seed, the pullback is void, the symbol is disqualified for the rest of the day, and no re-entry at all may fire (ruled 2026-12-14). No swing level and no fib band are used. Only the first reclaim per symbol per day alerts. The dip and reclaim candles must be adjacent, so a feed gap can never manufacture one. EVERY OTHER RULE IS THE BOS RULE: the candle must close before 11:35, an unclosed bar is never evidence, and a reclaim discovered late is recorded in this appendix but delivered as (not an entry).',
        'PULLBACK_EMA_RECLAIM_3DIP_SECTOR: an additive, independent entry with 1-3 consecutive dip closes and a reclaim on the immediately following candle. It requires directional sector rank <= 5 and persist_bull/persist_bear >= 70 at the alert observation; stale or missing board evidence fails closed. Its p3_* state, sector gate and movers exemption are separate from PULLBACK_EMA_RECLAIM and PULLBACK_OPT_RECLAIM.',
        'Delayed feed, computation, Telegram and GitHub scheduling can add latency. Poll cadence is not a zero-delay market-data guarantee.',
        'Complete recorded values are in the appendix, including per-bot delivery identifiers (hashes, never credentials).']
    signals = []
    for s in st.get('signal_audit', []):
        signals.append(f"{s.get('bar')} {s.get('symbol')} code={s.get('code')} {s.get('signal')} | {s.get('decision')} | {s.get('reason', '')} | observed={s.get('observed', '?')} historical={s.get('historical', '?')}")
    yield '3. Indicator signal audit / selection decisions', signals or ['No signal-decision journal available for this state. See tracked seeds and legacy coverage limits.']
    reasons = Counter(s.get('invalid_reason', s.get('waiting_reason', s.get('phase', '?')))
                      for s in setups.values() if s.get('phase') != 'confirmed')
    yield '4. Blocked, invalid, waiting and expired reasons', [f'{n} x {why}' for why,n in reasons.most_common()] or ['No tracked setups.']
    detail = []
    for key, s in sorted(setups.items()):
        detail.extend([f"SETUP {key}",
                       f"{s.get('symbol')} {s.get('side')} {s.get('signal')} | seed {s.get('signal_bar')} price {s.get('signal_price')}",
                       f"Phase {s.get('phase')}; reason {s.get('invalid_reason', s.get('waiting_reason', '-'))}",
                       f"Anchor {s.get('anchor')}; extreme {s.get('peak')} at {s.get('peak_bar')}; BOS {s.get('bos')}",
                       ("Pullback not required - the original label is the first break of the "
                        f"{s.get('swing_bars', 'prior')}-candle swing (no retracement before it)"
                        if s.get('direct_kind') == 'SWING_BOS' else
                        ("Pullback not required - the level was cleared by a later close "
                        f"({(s.get('swing_watch') or {}).get('from_bar', '?')} label watched to "
                        f"{(s.get('swing_watch') or {}).get('until', '?')})"
                        if s.get('direct_kind') == 'SWING_BOS_WATCH' else
                        f"Pullback {s.get('pullback')} at {s.get('pullback_bar')}; low/high {s.get('pullback_low')}/{s.get('pullback_high')}")),
                       'Pre-pullback rally evidence: '+pformat(s.get('rally_evidence', {})),
                       'Last checked closed candle: '+str(s.get('last_checked_bar')), ''])
    yield '5. Every tracked setup - rally, pullback, BOS and final state', detail or ['None.']
    yield '6. Phase-change timeline', [pformat(t, width=110) for t in st.get('transitions', [])] or ['No transition journal available.']
    yield '7. Running / closing alert observations', [pformat(e, width=110) for e in events] or ['No continuation observations.']
    paths = []
    # Only candles AFTER the event candle: a same-bar high/low could precede
    # the crossing, so it cannot be used as a post-entry excursion.
    for e in events:
        symbol = e['symbol']
        later = [b for t,b in sorted(bars.get(symbol, {}).items()) if pd.Timestamp(t) > pd.Timestamp(e['bar'])]
        if not later or not e.get('price'):
            paths.append(f"{e['id']}: no later recorded candles; no path inferred.")
            continue
        ref = float(e['price'])
        high, low, last = max(b['high'] for b in later), min(b['low'] for b in later), later[-1]['close']
        if e['side'] == 'BUY':
            favorable, adverse, change = (high/ref-1)*100, (low/ref-1)*100, (last/ref-1)*100
        else:
            favorable, adverse, change = (1-low/ref)*100, (1-high/ref)*100, (1-last/ref)*100
        paths.append(f"{symbol} {e['kind']} at {e['bar']} ref {ref:.4f} | later candles {len(later)} | "
                     f"directional best {favorable:+.3f}%, worst {adverse:+.3f}%, last {change:+.3f}% | last recorded {later[-1]['dt']}")
    yield '8. Later price behavior - observations, NOT trade P&L', [
        'Exclude the event candle. No assumed entry execution, stop, target, fees or guaranteed tradable prices. Values can remain negative/positive throughout; they are raw extrema, not clipped MFE/MAE.'] + (paths or ['No events to evaluate.'])
    yield '9. Movers at each alert (exchange list, else our own bars)', movers_summary(st)
    yield '10. Change in open interest at each alert, and the five-minute tape', oi_summary(st)
    yield '11. Bot delivery and stale-send audit', alert_ledger(st)
    yield '12. Feed, engine and retention diagnostics', [pformat(d, width=110) for d in st.get('diagnostics', [])] or ['No diagnostics recorded; this alone does not prove uninterrupted data coverage.']
    coverage = []
    for symbol, values in sorted(bars.items()):
        keys = sorted(values)
        if not keys:
            continue
        seeded = any(s.get('symbol') == symbol for s in setups.values())
        end = '15:25' if seeded else '10:50'
        expected = pd.date_range(st['date']+' 09:15', st['date']+' '+end, freq='5min', tz='Asia/Kolkata')
        actual = {pd.Timestamp(k) for k in keys}
        missing = [t.strftime('%H:%M') for t in expected if t not in actual]
        coverage.append(f"{symbol}: {len(keys)} candles | {keys[0]} through {keys[-1]} | {'seeded full-day' if seeded else 'discovery-only'} | absent expected bars: {', '.join(missing) or 'none'}")
    yield '13. Per-symbol candle coverage', coverage or ['No candle journal available. Legacy states cannot supply missing history.']
    yield '14. COMPLETE SAVED AUDIT - all recorded fields', pformat(st, width=110, sort_dicts=False).splitlines()


def alert_ledger(st):
    """One readable line per alert: delivered, duplicate-suppressed or not sent.

    The full raw outbox dict is still in the appendix; this is the summary a
    reader needs to answer "what did the bot actually send today?".
    """
    lines, outbox = [], st.get('outbox', {})
    events = {e.get('id'): e for e in st.get('events', [])}
    for key, item in outbox.items():
        e = item.get('event') or events.get(key) or {}
        delivered = item.get('status') == 'sent' or 'sent' in (item.get('deliveries') or {}).values()
        if delivered:
            state = 'DELIVERED'
        elif item.get('status') == 'duplicate_suppressed':
            first = events.get(item.get('suppresses')) or {}
            state = f"DUPLICATE of {str(first.get('bar', '?'))[11:16]} alert (same candle)"
        elif item.get('status') == 'sector_rejected':
            state = 'NOT SENT (gate mode: sector)'
        elif item.get('status') == 'expired_unsent':
            state = 'NOT SENT (expired before delivery)'
        else:
            state = f"NOT SENT ({item.get('status', '?')})"
        gate = e.get('sector_gate_at_send') or e.get('sector_gate') or {}
        ctx = ''
        if gate.get('sector'):
            ctx = f" | {gate['sector']} {float(gate.get('score') or 0):.1f}"
            if gate.get('slope15') is not None:
                ctx += f" ({float(gate['slope15']):+.1f}/15m)"
            if gate.get('known_rank'):
                ctx += f" rank {gate['known_rank']}"
            if gate.get('status') == 'unknown':
                ctx += ' unverified'
        ext = None
        if e.get('bos') and e.get('price'):
            sign = 1 if e.get('side') == 'BUY' else -1
            try:
                ext = sign * (float(e['price']) - float(e['bos'])) / float(e['bos']) * 100.
            except (TypeError, ValueError, ZeroDivisionError):
                ext = None
        ext_s = f" | ext {ext:+.2f}%" if ext is not None else ''
        ema_s = f" | EMA undercut {float(e['ema_undercut']):.2f}%" if e.get('ema_undercut') else ''
        late_s = f" | late {e['late']['delay_minutes']:.1f} min" if e.get('late') else ''
        mirror = f"{sum(1 for v in (item.get('deliveries') or {}).values() if v == 'sent')} destination(s)"
        movers_s = f" | {movers_text(e)}" if movers_text(e) else ''
        oi_s = f" | {oi_text(e)}" if oi_text(e) else ''
        lines.append(f"{str(e.get('observed', ''))[11:19]} {e.get('symbol', '?')} {e.get('side', '?')} "
                     f"{e.get('kind', '?')} @ {e.get('price')} | {state}{ctx}{movers_s}{oi_s}{ext_s}{ema_s}{late_s}"
                     + (f" | {mirror}" if delivered else ''))
    suppressed = [e for e in st.get('events', []) if e.get('duplicate_of') and e.get('id') not in outbox]
    for e in suppressed:
        lines.append(f"{str(e.get('observed', ''))[11:19]} {e.get('symbol')} {e.get('side')} {e.get('kind')} "
                     f"@ {e.get('price')} | DUPLICATE not sent (kept {e['duplicate_of'].split(':')[2:4]})")
    counts = Counter('delivered' if (v.get('status') == 'sent' or 'sent' in (v.get('deliveries') or {}).values())
                     else ('duplicate' if v.get('status') == 'duplicate_suppressed' else 'not sent')
                     for v in outbox.values())
    lines.insert(0, f"Outbox summary: {dict(counts)}")
    lines.extend(['TXT delivery acknowledgements: '+pformat(st.get('eod_deliveries', {})),
                  'PDF delivery acknowledgements (snapshot before sending): '+pformat(st.get('eod_pdf_deliveries', {}))])
    # Why a destination failed, when an earlier attempt in the same day already
    # recorded it: a bare `failed` sent nobody looking at the HTTP status
    # (2026-12-16: the mirror rejected every EOD document).
    fail_reasons = st.get('delivery_fail_reasons', {})
    if fail_reasons:
        lines.append('Delivery failure reasons: '+pformat(fail_reasons))
    lines.append('Sending after a crash is uncertain, not proof of delivery. Reports cannot contain acknowledgements received after their own creation.')
    return lines


def build_pdf(st, path):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Preformatted, Spacer, PageBreak

    font = 'Helvetica'
    for candidate in ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', '/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf'):
        if Path(candidate).exists():
            font = 'M16Audit'
            if font not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(font, candidate))
            break
    printable_w = A4[0] - 72
    normal = ParagraphStyle('audit', fontName=font, fontSize=8, leading=11, spaceAfter=3, wordWrap='CJK')
    heading = ParagraphStyle('heading', parent=normal, fontSize=13, leading=17, spaceAfter=10, textColor=colors.HexColor('#164e63'))
    title = ParagraphStyle('title', parent=heading, fontSize=18, leading=24, alignment=TA_CENTER)
    appendix_pre = ParagraphStyle('appendix_pre', fontName=font, fontSize=6.5, leading=8, spaceAfter=0)
    story = [Paragraph('M16 FULL-DAY CONTINUATION AUDIT', title),
             Paragraph(escape(str(st.get('date', '?'))) + ' - IST', normal), Spacer(1, 10)]
    for i, (name, lines) in enumerate(sections(st)):
        if i:
            story.append(PageBreak())
        story.append(Paragraph(escape(name), heading))
        if i == 11:
            # Render the full saved-state dump in bounded Preformatted blocks so
            # 150k+ appendix lines build in ~5s instead of ~105s with zero truncation.
            wrapped = []
            for line in lines:
                for physical in str(line).splitlines() or ['']:
                    for part in textwrap.wrap(physical, width=110, replace_whitespace=False, drop_whitespace=False) or [' ']:
                        text = ''.join(c if ord(c) >= 32 or c == '\t' else ' ' for c in part).expandtabs(4)
                        if font == 'Helvetica':
                            text = text.encode('cp1252', errors='replace').decode('cp1252')
                        if len(text) <= 80 or pdfmetrics.stringWidth(text, font, 6.5) <= printable_w:
                            wrapped.append(text)
                        else:
                            buf = ''
                            for ch in text:
                                if buf and pdfmetrics.stringWidth(buf + ch, font, 6.5) > printable_w:
                                    wrapped.append(buf)
                                    buf = ch
                                else:
                                    buf += ch
                            wrapped.append(buf or ' ')
            for k in range(0, len(wrapped), 55):
                story.append(Preformatted('\n'.join(wrapped[k:k + 55]), appendix_pre))
            continue
        for line in lines:
            # Bounded flowables prevent LayoutError from extremely long keys,
            # diagnostics or a large nested saved-state string. No truncation.
            for physical in str(line).splitlines() or ['']:
                for part in textwrap.wrap(physical, width=115, replace_whitespace=False, drop_whitespace=False) or [' ']:
                    text = ''.join(c if ord(c) >= 32 or c == '\t' else ' ' for c in part)
                    if font == 'Helvetica':
                        text = text.encode('cp1252', errors='replace').decode('cp1252')
                    story.append(Paragraph(escape(text).replace('  ', '&nbsp; '), normal))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    def footer(canvas, doc):
        canvas.setFont(font, 7)
        canvas.drawString(36, 20, f"M16 {st.get('date', '?')} | Observed data only; not executed trades")
        canvas.drawRightString(A4[0]-36, 20, f'Page {doc.page}')
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36,
                      title=f"M16 full-day audit {st.get('date', '')}", author='M16').build(story, onFirstPage=footer, onLaterPages=footer)
    return path
