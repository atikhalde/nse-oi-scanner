#!/usr/bin/env python3
"""Render the offline M16 paper-trade report with an optional M6 CHoCH ledger.

This is a reports-only path: it does not alter either live runner, write a live
ledger, or send Telegram notifications.

    python3 analysis/paper_report_sample.py <state16.json> <out.pdf> \
        [--m6-state state6.json]

By default, the performance book contains explicit F&O rows with
per-destination ``sent`` delivery evidence. M6 entries with path=choch need the
same evidence; without it they are returned as audit-only rows with no
invented stop, exit, R, or P&L. The historical ``--include-recorded`` mode
instead allows otherwise eligible M6 CHoCH ledger entries to enter performance
without sent evidence. That mode never changes their recorded delivery
provenance: missing, pending, and failed outcomes are not relabelled as sent.
Rows without a valid entry candle/stop/risk plan remain audit-only. The live
runners and Telegram behaviour are not changed.
"""
from __future__ import annotations

import csv
import json
import math
import statistics as st
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd

EXP = 250_000            # notional per trade: Rs50,000 x 5
SWING = 5
ATR_N = 14

STREAM_OF = {
    'DIRECT_BOS_CONFIRMED': 'BOS', 'CLOSE_CONFIRMED': 'BOS', 'CLOSE_ONLY': 'BOS',
    'PULLBACK_EMA_RECLAIM': 'PB_EMA', 'PULLBACK_OPT_RECLAIM': 'PB_OPT',
    'PULLBACK_EMA_RECLAIM_3DIP_SECTOR': '3DIP',
    'M6_CHOCH': 'CHoCH',
}
KSHORT = {'DIRECT_BOS_CONFIRMED': 'BOS-D', 'CLOSE_CONFIRMED': 'BOS-C',
          'CLOSE_ONLY': 'BOS-O', 'PULLBACK_EMA_RECLAIM': 'PB-EMA',
          'PULLBACK_OPT_RECLAIM': 'PB-OPT', 'PULLBACK_EMA_RECLAIM_3DIP_SECTOR': 'PB-3DIP',
          'M6_CHOCH': 'CHoCH'}
EXCLUDED_KINDS = ('RUNNING_BREAK', 'CLOSE_FAILED', 'RISK-UPDATE')
PLANS = [('A', 'candle', False), ('A+', 'candle', True),
         ('C', 'wick', False), ('C+', 'wick', True),
         ('B', 'swing', False), ('B+', 'swing', True)]
RULES = ('SL', 'T1', 'EMA9', 'EOD')
# who owns a candle claimed by several streams (structure outranks the reclaim variants)
PRECEDENCE = ['BOS', 'CHoCH', '3DIP', 'PB_OPT', 'PB_EMA']
SHORT = {'BOS': 'BOS', 'CHoCH': 'CHoCH', '3DIP': '3DP', 'PB_OPT': 'PBO', 'PB_EMA': 'PEM'}
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FNO_UNIVERSE = ROOT / 'fno_universe.csv'


def load_fno_symbols(path=None):
    """Read the explicit F&O eligibility universe; never infer it from a signal."""
    path = Path(path) if path is not None else DEFAULT_FNO_UNIVERSE
    with path.open(newline='', encoding='utf-8') as fh:
        return {row['symbol'].strip() for row in csv.DictReader(fh)
                if (row.get('symbol') or '').strip()}


def has_sent_destination(item):
    """Return true only for an explicit per-destination ``sent`` result."""
    deliveries = (item or {}).get('deliveries') or {}
    for result in deliveries.values():
        if result == 'sent':
            return True
        if isinstance(result, dict) and result.get('status') == 'sent':
            return True
    return False


def m6_delivery_known(item):
    """Whether M6 has an explicit, non-pending per-destination outcome.

    An outbox shell, an ``:ENTRY`` marker, or a pending/dry-run result is not a
    delivery outcome.  In particular, an empty map must remain ``unknown``;
    only an explicit failed/not-configured destination result is known not to
    have been sent.  A map containing any pending result is also unknown unless
    another destination already has explicit sent evidence (which is handled
    separately by :func:`has_sent_destination`).
    """
    if not isinstance(item, dict):
        return False
    deliveries = item.get('deliveries') or {}
    if not deliveries:
        return False
    pending = {None, '', 'pending', 'sending', 'dry_run', 'unknown'}
    for result in deliveries.values():
        status = result.get('status') if isinstance(result, dict) else result
        if status in pending:
            return False
    return True


# ---------------------------------------------------------------- simulation
def friction(qty, entry, exit_px):
    buy, sell = qty * entry, qty * exit_px
    brk = min(0.0003 * buy, 20) + min(0.0003 * sell, 20)
    stt = 0.00025 * sell
    exch = 0.0000307 * (buy + sell)
    sebi = 0.000001 * (buy + sell)
    stamp = 0.00003 * buy
    gst = 0.18 * (brk + exch + sebi)
    slip = 0.0001 * (buy + sell)
    return brk + stt + exch + sebi + stamp + gst + slip


def atr(rows, i, n=ATR_N):
    trs = []
    for j in range(max(1, i - n), i):
        h, l, pc = rows[j][1]['high'], rows[j][1]['low'], rows[j - 1][1]['close']
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / len(trs) if trs else 0.0


def stop_levels(rows, i, px, sign):
    eb = rows[i][1]
    a = atr(rows, i)
    k = min(SWING, i)
    r_a = abs(px - (eb['low'] * 0.999 if sign > 0 else eb['high'] * 1.001))
    lv = {
        'candle': eb['low'] * 0.999 if sign > 0 else eb['high'] * 1.001,
        'wick': eb['low'] - 0.5 * a if sign > 0 else eb['high'] + 0.5 * a,
        'swing': (min(b['low'] for _, b in rows[i - k:i]) * 0.999) if sign > 0
                 else (max(b['high'] for _, b in rows[i - k:i]) * 1.001),
    }
    atr_used = a
    for key in list(lv):
        sl = lv[key]
        if (sign > 0 and sl >= px) or (sign < 0 and sl <= px):
            lv[key] = px - sign * r_a
    return lv, r_a, atr_used


def simulate(rows, i, px, sign, sl, risk_a, absorb):
    """{rule: {r, px, ts, why}} plus flags, per plan."""
    tgt = px + sign * 2 * risk_a
    cur, risk, widens, out = sl, abs(px - sl), 0, {}
    ambig = gap = False
    for ts, bar in rows[i + 1:]:
        o, h, l, c = bar['open'], bar['high'], bar['low'], bar['close']
        beyond = (l <= cur) if sign > 0 else (h >= cur)
        closed = (c <= cur) if sign > 0 else (c >= cur)
        hit_tgt = (h >= tgt) if sign > 0 else (l <= tgt)
        fill = o if ((sign > 0 and o <= cur) or (sign < 0 and o >= cur)) else cur
        gap = gap or (beyond and fill != cur)
        if hit_tgt and beyond:
            ambig = True
        if absorb and beyond and not closed and widens < 2:
            nxt = (l * 0.999) if sign > 0 else (h * 1.001)
            if abs(px - nxt) <= 2 * risk:
                cur, widens = nxt, widens + 1
                continue
        if 'SL' not in out and beyond:
            out['SL'] = {'r': sign * (fill - px) / risk, 'px': fill, 'ts': ts,
                         'why': 'SL gap' if fill != cur else ('SL after widening' if widens else 'SL')}
        if 'T1' not in out:
            if hit_tgt and not beyond:
                out['T1'] = {'r': sign * (tgt - px) / risk, 'px': tgt, 'ts': ts, 'why': 'T1 1:2'}
            elif hit_tgt and beyond:
                out['T1'] = {'r': -1.0, 'px': fill, 'ts': ts, 'why': 'SL first (ambiguous)'}
            elif beyond:
                out['T1'] = {'r': sign * (fill - px) / risk, 'px': fill, 'ts': ts, 'why': 'SL first'}
        if 'EMA9' not in out:
            if beyond:
                out['EMA9'] = {'r': sign * (fill - px) / risk, 'px': fill, 'ts': ts,
                               'why': 'SL first'}
            elif (sign > 0 and c < bar['ema9']) or (sign < 0 and c > bar['ema9']):
                out['EMA9'] = {'r': sign * (c - px) / risk, 'px': c, 'ts': ts, 'why': 'EMA9 close'}
        if len(out) == 3:
            break
    last_ts, last = rows[-1]
    for rule in ('SL', 'T1', 'EMA9'):
        if rule not in out:
            out[rule] = {'r': sign * (last['close'] - px) / risk, 'px': last['close'],
                         'ts': last_ts, 'why': '15:25'}
    out['EOD'] = {'r': sign * (last['close'] - px) / risk, 'px': last['close'],
                  'ts': last_ts, 'why': 'EOD'}
    return out, {'widens': widens, 'ambig': ambig, 'gap': gap,
                 'stop_final': cur, 't1': tgt}


def build_trades(state):
    bars, events = state['audit_bars'], state['events']
    snaps = state.get('sector_snapshots') or []
    outbox = set(state.get('outbox') or {})
    sent_ids = {
        event_id for event_id, item in (state.get('outbox') or {}).items()
        if has_sent_destination(item)
    }
    snap_ts = [(pd.Timestamp(s['close']), s.get('sectors') or {}) for s in snaps]
    edge = state.get('edge_latest') or {}
    cache = {}

    def series(sym):
        if sym not in cache:
            cache[sym] = [(pd.Timestamp(t), b) for t, b in sorted(bars[sym].items())]
        return cache[sym]

    def persist(sector, ts):
        best = None
        for sts, payload in snap_ts:
            if sts <= ts:
                best = payload
        if not best or not sector:
            return None, None
        row = best.get(sector) or {}
        return row.get('persist_bull'), row.get('persist_bear')

    trades, funnel = [], Counter()
    funnel['outbox'] = len(outbox)
    for ev in events:
        kind = ev.get('kind')
        funnel['events'] += 1
        if kind in EXCLUDED_KINDS:
            funnel[f'excluded:{kind}'] += 1
            continue
        if kind not in STREAM_OF:
            funnel['excluded:other'] += 1
            continue
        if ev.get('duplicate_of'):
            funnel['excluded:duplicate'] += 1
            continue
        sym = ev['symbol']
        if sym not in bars or ev['bar'] not in bars[sym]:
            funnel['excluded:no_bars'] += 1
            continue
        px = float(ev['price'])
        sign = 1 if ev['side'] == 'BUY' else -1
        rows = series(sym)
        t0 = pd.Timestamp(ev['bar'])
        i = [t for t, _ in rows].index(t0)
        lv, risk_a, atr_used = stop_levels(rows, i, px, sign)
        if risk_a / px * 100 > 2.0:
            funnel['excluded:risk_cap'] += 1
            continue
        qty = math.floor(EXP / px)
        if qty < 1:
            funnel['excluded:qty'] += 1
            continue
        mg = ev.get('movers_gate') or {}
        sg = ev.get('sector_gate') or {}
        # M6's ledger does not carry the original seed bar.  Keep that unknown
        # instead of inventing a zero-lag seed when a synthetic M6 event is used.
        if ev.get('seed'):
            seed = pd.Timestamp(ev['seed'])
        elif ev.get('kind') == 'M6_CHOCH':
            seed = None
        else:
            # Preserve the original M16 fallback for older event fixtures.
            seed = pd.Timestamp(ev['bar'])
        obs = pd.Timestamp(ev.get('observed') or ev['bar'])
        lag = (obs - seed).total_seconds() / 60 if seed is not None else None
        sector = sg.get('sector')
        pb, pbe = persist(sector, t0)
        ed = (edge.get(sym) or {}).get('edge_detail') or {}
        coinc = ev.get('coincident_original_signals') or []
        setup = (ev.get('direct_kind') or ev.get('pullback') or ev.get('pullback_reclaim')
                 or ev.get('ema_undercut') or '—')
        if isinstance(setup, dict):          # 3DIP carries {'dip': {...}}, not a label
            setup = '3DIPsect' if 'dip' in setup else (next(iter(setup), '—') or '—')
        if coinc:
            setup = f'{setup}×{len(coinc)}'
        row = {
            'date': state.get('date', ''), 'bar': t0, 'time': ev['bar'][11:16],
            'event_id': ev.get('id'), 'bar_close': rows[i][1]['close'],
            'alert_recorded': bool(ev.get('alert_recorded')),
            'symbol': sym, 'side': ev['side'], 'stream': STREAM_OF[kind], 'kind': kind,
            'signal': str(ev.get('signal') or ''),
            'setup': (str(setup).replace('SWING_BOS', 'SWG').replace('SWG_WATCH', 'SWG-W')
                      .replace('FIB_0.150_0.382', 'F15-38').replace('F0.150_0.382', 'F15-38')
                      .replace('FIB_', 'F')[:9]), 'seed': seed, 'lag': lag,
            'px': px, 'qty': qty, 'notional': qty * px,
            'blocked': bool(ev.get('movers_blocked_at_emit')),
            'sent': ev.get('id') in sent_ids,
            'outbox_present': ev.get('id') in outbox,
            'live': ev.get('live'),
            'movers_action': mg.get('action'),
            'movers_exempt': bool(ev.get('movers_exempt_reversal')),
            'price_mismatch': abs(float(ev['price']) - rows[i][1]['close']) > 0.01,
            'movers_on': bool(mg.get('on_list')), 'movers_rank': mg.get('rank'),
            'movers_of': mg.get('of'), 'movers_reason': ('not on list' if 'not on the' in (mg.get('reason') or '')
                              else (f'rank {mg.get("rank")}/{mg.get("of")}' if mg.get('rank')
                                    else 'on list')),
            'sector': sector or '?', 'sector_rank': sg.get('known_rank'),
            'sector_score': sg.get('score'), 'sector_below70': sg.get('boards_above70'),
            'persist_bull': pb, 'persist_bear': pbe,
            'oi_pct': ed.get('oi_pct'), 'rvol': ed.get('rvol'),
            'atr15': atr_used / px * 100,
            'plans': {}, 'flags': {}, 'risk': {}, 'sl': {}, 'levels': lv,
        }
        for name, level, absorb in PLANS:
            sl = lv[level]
            risk = abs(px - sl)
            if risk / px * 100 > 2.0:
                continue
            out, flags = simulate(rows, i, px, sign, sl, risk_a, absorb)
            row['plans'][name] = out
            row['flags'][name] = flags
            row['risk'][name] = risk / px * 100
            row['sl'][name] = sl
        if row['plans']:
            trades.append(row)

    tag_overlaps(trades, funnel)
    return trades, funnel, snap_ts


def tag_overlaps(trades, funnel):
    """Tag candles claimed by multiple streams; never add the books together."""
    bybar = {}
    for t in trades:
        bybar.setdefault((t['symbol'], t['side'], t['bar']), []).append(t)
    for grp in bybar.values():
        streams = [g['stream'] for g in grp]
        owner = min(streams, key=lambda x: PRECEDENCE.index(x))
        for g in grp:
            g['also'] = [x for x in dict.fromkeys(streams) if x != g['stream']]
            g['shared'] = len(streams) > 1
            g['owner'] = g['stream'] == owner
    funnel['unique_entries'] = len(bybar)
    funnel['shared_entries'] = sum(1 for v in bybar.values() if len(v) > 1)
    return bybar


REASON_TEXT = {
    'not_alerted': 'not alerted / no eligible entry outbox',
    'movers_blocked': 'movers gate blocked at emit',
    'not_delivered': 'no per-destination sent result',
    'delivery_unknown': 'per-destination delivery unknown',
    'non_fno': 'not in fno_universe.csv',
}


def eligibility_reasons(row, fno_symbols, include_recorded=False):
    """Return every failed eligibility check for a simulated source row.

    M16 always requires an actual, non-blocked alert and per-destination sent
    evidence.  In the explicit historical recorded-CHoCH mode, M6 ledger rows
    use the same F&O, emit-block, candle, and risk guards but do not require a
    delivery result.  Delivery is provenance, not a hidden performance claim:
    ``sent=None`` and ``sent=False`` remain unknown and explicitly failed.

    PB_OPT's documented movers exemption is not treated as a block merely
    because its movers list verdict says ``block``.  An actual emit-time block
    remains a hard exclusion for both streams.
    """
    reasons = []
    if row.get('blocked'):
        reasons.extend(['not_alerted', 'movers_blocked'])
    if row.get('source') == 'M6':
        if not include_recorded and row.get('sent') is not True:
            # ``delivery_known`` means an explicit per-destination outcome,
            # not merely that an outbox shell or :ENTRY marker exists.
            known = row.get('delivery_known')
            if known is None:  # compatibility with older synthetic row fixtures
                known = bool(row.get('outbox_present'))
            reasons.append('not_delivered' if known else 'delivery_unknown')
    else:
        if not row.get('outbox_present') or row.get('live') is False:
            reasons.append('not_alerted')
        if not row.get('sent'):
            reasons.append('not_delivered')
    if row.get('symbol') not in fno_symbols:
        reasons.append('non_fno')
    # Preserve order while avoiding duplicate labels when several checks fail.
    return list(dict.fromkeys(reasons))


def record_exclusions(funnel, row, reasons, prefix=''):
    """Count a unique excluded row and each independent failed check."""
    funnel[f'{prefix}excluded:eligibility'] += 1
    for reason in reasons:
        funnel[f'{prefix}excluded:{reason}'] += 1
        stream = row.get('stream')
        if stream:
            funnel[f'{prefix}excluded:{stream}:{reason}'] += 1


def audit_row(row, reasons, native_exit=None):
    """Make an audit-only row with no plans, exits, R, or P&L attached."""
    result = {key: row.get(key) for key in (
        'date', 'bar', 'time', 'symbol', 'side', 'px', 'signal', 'source',
        'event_id', 'm6_key', 'sent', 'outbox_present', 'delivery_known',
        'alert_recorded', 'price_mismatch', 'bar_close')}
    result['reason'] = '; '.join(REASON_TEXT.get(reason, reason) for reason in reasons)
    if native_exit is not None:
        result['native_exit'] = native_exit
    return result


# --------------------------------------------------------------- M6 source

def build_report_trades(state, m6_state=None, fno_symbols=None, fno_universe=None,
                        include_recorded=False):
    """Build the eligible performance book and an M6 audit roster.

    M16 uses its durable outbox and explicit per-destination sent evidence.
    M6 normally uses the same rule.  With ``include_recorded=True``, an M6
    ``path=choch`` ledger row is enough to supply the entry record, while F&O
    membership, emit-time blocks, valid candles, and stop/risk plans remain
    mandatory.  The row's delivery fields are preserved rather than inferred.
    Ineligible M6 entries are returned without plans or P&L so missing bars or
    other invalid simulation inputs are never filled in by guesswork.
    """
    if fno_symbols is None:
        fno_symbols = load_fno_symbols(fno_universe)
    else:
        fno_symbols = set(fno_symbols)

    raw_m16, raw_m16_funnel, _ = build_trades(state)
    for t in raw_m16:
        t['source'] = 'M16'
        t['delivery_known'] = True
        t['entry_source'] = 'M16 event'

    eligible_m16 = []
    m16_excluded = 0
    raw_unique = raw_m16_funnel.get('unique_entries', 0)
    raw_shared = raw_m16_funnel.get('shared_entries', 0)
    for t in raw_m16:
        reasons = eligibility_reasons(t, fno_symbols)
        if reasons:
            record_exclusions(raw_m16_funnel, t, reasons)
            m16_excluded += 1
        else:
            eligible_m16.append(t)

    # Overlap ownership is computed on the eligible book only.  Preserve the
    # raw candidate counts separately for the signal-funnel audit table.
    m16_counts = Counter(raw_m16_funnel)
    tag_overlaps(eligible_m16, m16_counts)
    m16_counts['m16_candidates'] = len(raw_m16)
    m16_counts['m16_eligible'] = len(eligible_m16)
    m16_counts['m16_excluded'] = m16_excluded
    m16_counts['m16_raw_unique_entries'] = raw_unique
    m16_counts['m16_raw_shared_entries'] = raw_shared
    m16_counts['m16_unique_entries'] = m16_counts.get('unique_entries', 0)

    empty = Counter({
        'm16_events': len(state.get('events') or []),
        'm6_entries': 0, 'm6_simulated': 0, 'm6_simulated_candidates': 0,
        'm6_recorded_only': 0, 'm6_delivery_unknown': 0,
        'm6_price_mismatch': 0, 'm6_include_recorded': bool(include_recorded),
        'm6_recorded_performance': 0, 'm6_confirmed_sent': 0,
    })
    if not m6_state or m6_state.get('date') != state.get('date'):
        empty.update(m16_counts)
        empty['recorded_unique_entries'] = m16_counts.get('unique_entries', 0)
        empty['entry_times'] = len({
            (t['date'], t['time']) for t in eligible_m16 if t['owner']})
        empty['recorded_entry_times'] = empty['entry_times']
        return eligible_m16, empty, []

    events, native = [], {}
    source_outbox = m6_state.get('outbox') or {}
    alert_markers = set(m6_state.get('alerts') or [])
    m6_outbox = {}
    for tkey, tr in sorted((m6_state.get('trades') or {}).items()):
        if tr.get('path') != 'choch':
            continue
        bar = f"{m6_state['date']}T{tr['time']}:00+05:30"
        event_id = f'M6:{tkey}:ENTRY'
        # Accept the same durable outbox shape as M16, keyed by either the
        # ledger id or the report event id.  No outbox means delivery unknown.
        for key in (event_id, tkey, f'{tkey}:ENTRY', f'M6:{tkey}'):
            if key in source_outbox:
                m6_outbox[event_id] = source_outbox[key]
                break
        ev = {
            'id': event_id, 'symbol': tr['symbol'], 'side': tr['side'],
            'bar': bar, 'observed': bar, 'seed': None, 'price': float(tr['entry']),
            'alert_recorded': f'{tkey}:ENTRY' in alert_markers or event_id in alert_markers,
            'kind': 'M6_CHOCH', 'direct_kind': 'CHoCH', 'signal': tr.get('signal') or 'CHoCH',
            'sector_gate': {'sector': tr.get('sector'), 'known_rank': None,
                            'score': None, 'boards_above70': None},
            # Only explicit ledger fields can suppress an entry.  Do not infer
            # a live emit/gate verdict from the absence of an outbox record.
            'movers_gate': tr.get('movers_gate') or {},
            'movers_blocked_at_emit': bool(tr.get('movers_blocked_at_emit', False)),
            'movers_exempt_reversal': bool(tr.get('movers_exempt_reversal', False)),
            'coincident_original_signals': tr.get('coincident_original_signals') or [],
            'duplicate_of': tr.get('duplicate_of'),
            'live': tr.get('live'),
        }
        events.append(ev)
        native[event_id] = (tkey, tr)

    # Reuse the exact simulator, but supply only explicit M6 delivery records.
    m6_source = dict(state)
    m6_source.update(date=m6_state['date'], events=events, outbox=m6_outbox)
    m6_trades, m6_funnel, _ = build_trades(m6_source)
    traded_ids = {t['event_id'] for t in m6_trades}
    eligible_m6, recorded = [], []

    for t in m6_trades:
        t['source'] = 'M6'
        t['entry_source'] = 'M6 ledger'
        t['recorded_choch'] = bool(include_recorded)
        item = m6_outbox.get(t['event_id'])
        known = m6_delivery_known(item)
        t['delivery_known'] = known
        if has_sent_destination(item):
            t['sent'] = True
            t['delivery_provenance'] = 'confirmed_sent'
        elif known:
            t['sent'] = False
            t['delivery_provenance'] = 'explicit_failed'
        else:
            # None means unknown, not "not sent" and never evidence of sending.
            t['sent'] = None
            t['delivery_provenance'] = 'unknown'
        reasons = eligibility_reasons(t, fno_symbols, include_recorded=include_recorded)
        if reasons:
            record_exclusions(m6_funnel, t, reasons, prefix='m6_')
            tkey, tr = native[t['event_id']]
            recorded.append(audit_row(t, reasons, tr.get('exit_text') or 'not closed'))
        else:
            eligible_m6.append(t)

    # Entries without a usable entry bar/plan also remain visible, but never
    # receive an invented stop, exit, R, or P&L.
    for ev in events:
        if ev['id'] in traded_ids:
            continue
        tkey, tr = native[ev['id']]
        item = m6_outbox.get(ev['id'])
        known = m6_delivery_known(item)
        sent = (True if has_sent_destination(item) else (False if known else None))
        pseudo = {
            'date': m6_state['date'], 'bar': pd.Timestamp(ev['bar']),
            'time': tr['time'], 'symbol': tr['symbol'], 'side': tr['side'],
            'px': float(tr['entry']), 'signal': tr.get('signal') or 'CHoCH',
            'source': 'M6', 'event_id': ev['id'], 'm6_key': tkey,
            'sent': sent, 'outbox_present': item is not None,
            'delivery_known': known,
            'delivery_provenance': ('confirmed_sent' if sent is True else
                                    'explicit_failed' if sent is False else 'unknown'),
            'recorded_choch': bool(include_recorded),
            'blocked': bool(ev.get('movers_blocked_at_emit')),
            'alert_recorded': bool(ev.get('alert_recorded')),
        }
        reasons = eligibility_reasons(pseudo, fno_symbols, include_recorded=include_recorded)
        record_exclusions(m6_funnel, pseudo, reasons, prefix='m6_')
        sym_rows = (state.get('audit_bars') or {}).get(tr['symbol']) or {}
        has_entry_bar = any(pd.Timestamp(ts) == pd.Timestamp(ev['bar']) for ts in sym_rows)
        if not has_entry_bar:
            reasons.append('M6 entry candle is absent from state16 audit_bars')
        else:
            reasons.append('risk cap >2% or no valid stop plan')
        recorded.append(audit_row(pseudo, reasons, tr.get('exit_text') or 'not closed'))

    trades = eligible_m16 + eligible_m6
    funnel = Counter(m16_counts)
    # Preserve every M6 exclusion, not just the two display counters below.
    # build_trades uses unprefixed keys; eligibility_reasons uses m6_ prefixes.
    for key, value in m6_funnel.items():
        if key.startswith('m6_'):
            funnel[key] += value
        elif key.startswith('excluded:'):
            funnel['m6_' + key] += value
    funnel['m16_events'] = len(state.get('events') or [])
    funnel['m6_include_recorded'] = bool(include_recorded)
    funnel['m6_entries'] = len(events)
    funnel['m6_simulated_candidates'] = len(m6_trades)
    funnel['m6_simulated'] = len(eligible_m6)
    funnel['m6_recorded_only'] = len(recorded)
    funnel['m6_alert_markers'] = sum(1 for ev in events if ev.get('alert_recorded'))
    funnel['m6_delivery_unknown'] = sum(
        1 for ev in events if not m6_delivery_known(m6_outbox.get(ev['id'])))
    funnel['m6_not_delivered'] = sum(
        1 for ev in events
        if m6_delivery_known(m6_outbox.get(ev['id']))
        and not has_sent_destination(m6_outbox[ev['id']]))
    funnel['m6_recorded_performance'] = sum(
        1 for t in eligible_m6 if t.get('sent') is not True)
    funnel['m6_confirmed_sent'] = sum(
        1 for t in eligible_m6 if t.get('sent') is True)
    funnel['m6_non_fno'] = sum(1 for ev in events if ev['symbol'] not in fno_symbols)
    funnel['m6_price_mismatch'] = sum(1 for t in m6_trades if t['price_mismatch'])
    funnel['m6_excluded:no_bars'] = m6_funnel.get('excluded:no_bars', 0)
    funnel['m6_excluded:risk_cap'] = m6_funnel.get('excluded:risk_cap', 0)
    # Keep the original M16 event count in `events`; M6 is a separate ledger.
    funnel['events'] = m16_counts.get('events', 0)
    funnel['outbox'] = m16_counts.get('outbox', 0)
    tag_overlaps(trades, funnel)
    funnel['m6_shared'] = sum(1 for t in eligible_m6 if t.get('shared'))

    all_recorded = trades + recorded
    funnel['recorded_unique_entries'] = len({
        (t['symbol'], t['side'], t['bar']) for t in all_recorded
    })
    funnel['entry_times'] = len({
        (t['date'], t['time']) for t in trades if t['owner']
    })
    funnel['recorded_entry_times'] = len({
        (t['date'], t['time']) for t in all_recorded
    })
    return trades, funnel, recorded


# --------------------------------------------------------------- aggregation
def agg(trades, plan, rule='EMA9'):
    return [t['plans'][plan][rule]['r'] for t in trades if plan in t['plans']]


def money(trades, plan, rule='EMA9'):
    gross = cost = 0.0
    for t in trades:
        if plan not in t['plans']:
            continue
        exit_px = t['plans'][plan][rule]['px']
        sign = 1 if t['side'] == 'BUY' else -1
        gross += sign * t['qty'] * (exit_px - t['px'])
        cost += friction(t['qty'], t['px'], exit_px)
    return gross, cost


def net_rupees(t, plan, rule='EMA9'):
    """Net rupees for one trade on one plan/rule: gross minus the friction model."""
    ex = t['plans'][plan][rule]
    sign = 1 if t['side'] == 'BUY' else -1
    return sign * t['qty'] * (ex['px'] - t['px']) - friction(t['qty'], t['px'], ex['px'])


def net_wins(trades, plan, rule='EMA9'):
    """One wins definition everywhere: net rupees after friction are positive."""
    return sum(1 for t in trades
               if plan in t['plans'] and net_rupees(t, plan, rule) > 0)


def win_rate(trades, plan, rule='EMA9'):
    n = sum(1 for t in trades if plan in t['plans'])
    return 100 * net_wins(trades, plan, rule) / n if n else 0.0


def build_delivery_roster(trades, state, head='A'):
    """Return delivered/eligible rows and delivered-but-ineligible audit rows.

    Matching is by the durable event ID, never by symbol and time: duplicate
    alerts can share both and must not be collapsed into one performance row.
    M6 rows are added only when their own row carries explicit sent evidence.
    """
    outbox = state.get('outbox') or {}
    events_by_id = {e.get('id'): e for e in (state.get('events') or [])}
    rows_by_event = {t['event_id']: t for t in trades if t.get('event_id')}
    send = Counter()
    delivered, not_traded = [], []
    delivery_alerts = 0

    for event_id, item in outbox.items():
        event = item.get('event') or {}
        deliveries = item.get('deliveries') or {}
        if not has_sent_destination(item):
            continue
        delivery_alerts += 1
        for destination, result in deliveries.items():
            status = result.get('status') if isinstance(result, dict) else result
            send[(destination, status)] += 1
        kind = event.get('kind') or ''
        hm = str(event.get('bar') or '')[11:16]
        trade = rows_by_event.get(event_id)
        record = {
            'hm': hm, 'symbol': str(event.get('symbol') or ''),
            'side': event.get('side'), 'kind': kind,
            'px': float(event.get('price') or 0.0), 'tr': trade,
        }
        if trade is not None and trade['kind'] == kind and head in trade['plans']:
            exit_row = trade['plans'][head]['EMA9']
            sign = 1 if trade['side'] == 'BUY' else -1
            record.update(
                ex=exit_row,
                net=sign * trade['qty'] * (exit_row['px'] - trade['px'])
                - friction(trade['qty'], trade['px'], exit_row['px']),
            )
            delivered.append(record)
        else:
            full_event = events_by_id.get(event_id) or event
            if kind in EXCLUDED_KINDS:
                reason = 'running break' if kind == 'RUNNING_BREAK' else 'close failed'
            elif full_event.get('duplicate_of'):
                reason = 'duplicate'
            elif trade is not None and trade['kind'] == kind:
                reason = 'no headline-plan row'
            else:
                reason = 'no eligible book row'
            record['why'] = reason
            not_traded.append(record)

    for trade in trades:
        if (trade.get('source') != 'M6' or trade.get('sent') is not True
                or head not in trade.get('plans', {})):
            continue
        exit_row = trade['plans'][head]['EMA9']
        sign = 1 if trade['side'] == 'BUY' else -1
        delivered.append({
            'hm': trade['time'], 'symbol': trade['symbol'], 'side': trade['side'],
            'kind': trade['kind'], 'px': trade['px'], 'tr': trade, 'ex': exit_row,
            'net': sign * trade['qty'] * (exit_row['px'] - trade['px'])
            - friction(trade['qty'], trade['px'], exit_row['px']),
        })

    delivered.sort(key=lambda row: (row['hm'], row['symbol']))
    not_traded.sort(key=lambda row: (row['hm'], row['symbol']))
    return delivered, not_traded, send, delivery_alerts


def recorded_choch_roster(trades, head='A'):
    """Return M6 performance rows without confirmed sent evidence.

    These rows are paper-P&L records, not a Telegram-delivery roster.  Their
    provenance is deliberately retained as unknown or explicitly failed.
    """
    rows = []
    for trade in trades:
        if (trade.get('source') != 'M6' or trade.get('sent') is True
                or head not in trade.get('plans', {})):
            continue
        exit_row = trade['plans'][head]['EMA9']
        sign = 1 if trade['side'] == 'BUY' else -1
        rows.append({
            'hm': trade['time'], 'symbol': trade['symbol'], 'side': trade['side'],
            'kind': trade['kind'], 'px': trade['px'], 'tr': trade, 'ex': exit_row,
            'net': sign * trade['qty'] * (exit_row['px'] - trade['px'])
            - friction(trade['qty'], trade['px'], exit_row['px']),
        })
    return rows


def paired(trades, a, b, rule='EMA9'):
    diffs = [t['plans'][a][rule]['r'] - t['plans'][b][rule]['r']
             for t in trades if a in t['plans'] and b in t['plans']]
    if len(diffs) < 3:
        return 0.0, 0.0, 0.0
    m = st.mean(diffs)
    se = st.stdev(diffs) / math.sqrt(len(diffs))
    return m, 1.96 * se, (m / se if se else 0.0)


def ci95(vals):
    return 1.96 * st.stdev(vals) / math.sqrt(len(vals)) if len(vals) >= 3 else 0.0


def fnum(v, dp=2, dash='—'):
    return dash if v is None or v == '' else f'{v:.{dp}f}'


# --------------------------------------------------------------------- PDF
def render(trades, funnel, state, out_path, sha, recorded_only=None):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (PageBreak, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle)
    import re

    _Paragraph = Paragraph

    def Paragraph(text, style):
        # ReportLab paragraphs use XML-ish markup.  Escape bare ampersands so
        # P&L and other labels are rendered literally, while existing <b> and
        # <font> markup and already-escaped entities remain intact.
        text = re.sub(r'&(?!([A-Za-z]+|#[0-9]+|#x[0-9A-Fa-f]+);)', '&amp;', str(text))
        return _Paragraph(text, style)

    font = 'Helvetica'
    for cand in ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
                 '/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf'):
        if Path(cand).exists():
            if 'ReportFont' not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont('ReportFont', cand))
            font = 'ReportFont'
            break

    ink, mute = colors.HexColor('#0f172a'), colors.HexColor('#64748b')
    line, head = colors.HexColor('#cbd5e1'), colors.HexColor('#164e63')
    band, red = colors.HexColor('#f1f5f9'), colors.HexColor('#fee2e2')
    GRN, RED, GRNBG = colors.HexColor('#15803d'), colors.HexColor('#b91c1c'), colors.HexColor('#f0fdf4')

    small = ParagraphStyle('s', fontName=font, fontSize=7.2, leading=9.4, textColor=ink)
    tiny = ParagraphStyle('t', fontName=font, fontSize=6.0, leading=7.7, textColor=ink)
    h1 = ParagraphStyle('h1', parent=small, fontSize=15, leading=19, textColor=head,
                        alignment=TA_CENTER, spaceAfter=2)
    h2 = ParagraphStyle('h2', parent=small, fontSize=10, leading=13, textColor=head,
                        spaceAfter=4, spaceBefore=3)
    mono = ParagraphStyle('m', fontName=font, fontSize=6.9, leading=10.2, textColor=ink)
    lab = ParagraphStyle('lab', parent=tiny, textColor=mute)
    lab2 = ParagraphStyle('lab2', parent=tiny, textColor=colors.HexColor('#b45309'))
    h2s = ParagraphStyle('h2s', parent=small, fontSize=9, leading=12, textColor=head,
                         spaceBefore=6, spaceAfter=3)
    exits = ParagraphStyle('exits', fontName=font, fontSize=5.3, leading=6.5, textColor=ink,
                           leftIndent=2, spaceBefore=0)
    h1g = ParagraphStyle('h1g', parent=small, fontSize=12.5, leading=16, textColor=colors.white,
                         spaceAfter=0, spaceBefore=0, alignment=0, leftIndent=4)

    doc = SimpleDocTemplate(str(out_path), pagesize=landscape(A4),
                            leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=8 * mm, bottomMargin=9 * mm,
                            title='M16/M6 paper-trade comparison — recorded session',
                            author='paper-trade comparison report')
    story = []
    recorded_only = recorded_only or []
    dates = sorted({t['date'] for t in trades})
    n = len(trades)
    has_m6 = bool(funnel.get('m6_entries', 0))
    recorded_mode = bool(has_m6 and funnel.get('m6_include_recorded'))
    if recorded_mode:
        m6_limit_note = (
            f'{funnel.get("m6_simulated", 0)} recorded M6 CHoCH entries are eligible for '
            f'performance; {funnel.get("m6_recorded_only", 0)} remain audit-only with no P&L. '
            f'{funnel.get("m6_delivery_unknown", 0)} ledger entries have unknown delivery; '
            'unknown or failed outcomes are not relabelled as sent.'
        )
    elif has_m6:
        m6_limit_note = (
            f'{funnel.get("m6_simulated", 0)} M6 CHoCH entries are eligible; '
            f'{funnel.get("m6_recorded_only", 0)} are audit-only in §11 with no P&L. '
            f'{funnel.get("m6_delivery_unknown", 0)} have unknown per-destination delivery.'
        )
    else:
        m6_limit_note = ('No M6 state was supplied, so CHoCH has no eligible rows; '
                         'this is not a zero-performance result.')

    def tbl(data, widths, style=None, header=True, fs=6.6):
        import os
        if os.environ.get('LAYOUT_CHECK'):
            tag = str(data[0][0])[:14] if data else '?'
            spanned, merged = set(), {}
            for st_ in (style or []):
                if st_[0] == 'SPAN':
                    (c0, r0), (c1, r1) = st_[1], st_[2]
                    merged[(c0, r0)] = sum(widths[c0:c1 + 1])
                    for r in range(r0, r1 + 1):
                        for c in range(c0, c1 + 1):
                            if (c, r) != (c0, r):
                                spanned.add((c, r))
            for ri, row in enumerate(data):
                if len(row) != len(widths):
                    print(f'  COLS [{tag}] row {ri}: {len(row)} cells vs {len(widths)} widths')
                    break
                for ci, cell in enumerate(row):
                    if not isinstance(cell, str) or (ci, ri) in spanned:
                        continue
                    w = pdfmetrics.stringWidth(cell, font, fs) / mm
                    avail = (merged.get((ci, ri), widths[ci]) / mm) - 0.8
                    if w > avail:
                        print(f'  OVERFLOW [{tag}] r{ri}c{ci}: {cell[:20]!r} {w:.1f} > {avail:.1f}mm')
        t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
        base = [('FONTNAME', (0, 0), (-1, -1), font),
                ('FONTSIZE', (0, 0), (-1, -1), fs),
                ('LEADING', (0, 0), (-1, -1), fs + 1.4),
                ('TEXTCOLOR', (0, 0), (-1, -1), ink),
                ('GRID', (0, 0), (-1, -1), 0.25, line),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 1.4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 1.4)]
        if header:
            base += [('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e0f2fe'))]
        t.setStyle(TableStyle(base + (style or [])))
        return t

    # headline plan = best pooled EMA9 across the six plans
    owner_trades = [t for t in trades if t.get('owner')]
    pooled = {p: st.mean(agg(owner_trades, p)) for p, _, _ in PLANS if agg(owner_trades, p)}
    HEAD = max(pooled, key=pooled.get) if pooled else 'A'
    order = ['BOS', 'CHoCH', 'PB_EMA', 'PB_OPT', '3DIP']
    cross_overlaps = [t for t in trades if t.get('source') == 'M6' and t.get('shared')]
    cross_overlap_note = '; '.join(
        f'{t["symbol"]} {t["time"]} is tagged '
        f'{" + ".join(sorted([t["stream"]] + t["also"], key=PRECEDENCE.index))}'
        for t in cross_overlaps
    ) or 'no M6/M16 overlap on this tape'

    # ---------------- page 1
    headline_label = ('Eligible F&O performance — M16 delivered + recorded CHoCH'
                      if recorded_mode else 'Delivered F&O entries only')
    story.append(Paragraph('M16/M6 ELIGIBLE PAPER-TRADE COMPARISON', h1))
    story.append(Paragraph(
        f'<font color="#164e63"><b>{headline_label} — reports only.</b></font><br/>'
        f'{dates[0] if dates else "?"} · {n} eligible common-rule rows · '
        f'{funnel.get("unique_entries", n)} eligible entry candles · '
        f'{funnel.get("m6_entries", 0)} M6 CHoCH ledger entries '
        f'({funnel.get("m6_recorded_only", 0)} audit-only) · '
        f'{funnel.get("m16_events", funnel.get("events", 0))} M16 events · '
        f'build {sha} · {datetime.now().strftime("%Y-%m-%d %H:%M")} · '
        f'headline plan <b>{HEAD}</b>', lab))
    story.append(Spacer(1, 4))

    best_s, best_stream = -9e9, '—'
    for s in order:
        sub = [t for t in trades if t['stream'] == s]
        v = agg(sub, HEAD)
        if len(v) >= 5 and st.mean(v) > best_s:
            best_s, best_stream = st.mean(v), s
    b_v = agg([t for t in trades if t['stream'] == best_stream], HEAD)
    b_ci = ci95(b_v)
    s_v = agg(owner_trades, HEAD)
    s_ci = ci95(s_v)
    best_mean = st.mean(b_v) if b_v else None
    stop_mean = st.mean(s_v) if s_v else None
    verdict = [
        ('ENTRY', f'{best_stream} on {HEAD}' if best_stream != '—' else 'no eligible stream',
         f'{best_mean:+.2f}R' if best_mean is not None else '—',
         f'[{best_mean - b_ci:+.2f}, {best_mean + b_ci:+.2f}]' if best_mean is not None else '—',
         f'z={best_mean / (b_ci / 1.96):+.2f}' if b_ci and best_mean is not None else '—',
         'UNDECIDED', f'n={len(b_v)}, 1 day'),
        ('STOP', f'{HEAD} ({dict((p, l) for p, l, _ in PLANS)[HEAD]})',
         f'{stop_mean:+.2f}R' if stop_mean is not None else '—',
         f'[{stop_mean - s_ci:+.2f}, {stop_mean + s_ci:+.2f}]' if stop_mean is not None else '—',
         f'z={stop_mean / (s_ci / 1.96):+.2f}' if s_ci and stop_mean is not None else '—',
         'UNDECIDED', f'n={len(s_v)} unique candles'),
        ('TARGET', 'pinned 1:2 from entry candle', '—', 'ladder recorded, never ranked', '', '', ''),
        ('DATA', f'{n} rows / {funnel.get("unique_entries", n)} candles',
         f'{funnel.get("m6_recorded_only", 0)} M6 audit-only',
         f'{funnel.get("entry_times", 0)} distinct entry times', '', '1 day of the 20 needed', ''),
    ]
    vrows = [[Paragraph(f'<b>{a}</b>', mono), Paragraph(b, mono), Paragraph(f'<b>{c}</b>', mono),
              Paragraph(d, mono), Paragraph(e, mono), Paragraph(f'<b>{f}</b>', mono),
              Paragraph(g, mono)] for a, b, c, d, e, f, g in verdict]
    story.append(tbl(vrows, [21 * mm, 60 * mm, 23 * mm, 33 * mm, 17 * mm, 25 * mm, 50 * mm],
                     style=[('BACKGROUND', (0, 0), (-1, -1), band)]))
    story.append(Paragraph(
        'ENTRY is measured on the stream\'s own rows; STOP is the de-duplicated book, one row per '
        'entry candle, so the two n values differ by design. ' + m6_limit_note + ' No stream is called "best" until the '
        'day-clustered CI separates from zero and the sign holds on ≥70% of days — the intervals above '
        'are within-day and understated.', lab))
    story.append(Spacer(1, 5))

    story.append(Paragraph('1 · Six stop plans — same entries, same target, same exit rule', h2))
    rows = [['plan', 'stop level', 'absorb', 'width', 'Rs risk', 'widened', 'win% (EMA9)',
             'SL', 'T1 1:2', 'EMA9', 'EOD', 'best']]
    for name, level, absorb in PLANS:
        sub = [t for t in trades if name in t['plans']]
        if not sub:
            continue
        w = st.mean(t['risk'][name] for t in sub)
        wid = 100 * sum(1 for t in sub if t['flags'][name]['widens']) / len(sub)
        vals = {r: agg(sub, name, r) for r in RULES}
        win = win_rate(sub, name)
        rows.append([name, level, 'yes' if absorb else '—', f'{w:.2f}%',
                     f'{w / 100 * EXP:,.0f}', f'{wid:.0f}%', f'{win:.0f}%',
                     f'{st.mean(vals["SL"]):+.2f}', f'{st.mean(vals["T1"]):+.2f}',
                     f'{st.mean(vals["EMA9"]):+.2f}', f'{st.mean(vals["EOD"]):+.2f}',
                     max(RULES, key=lambda r: st.mean(vals[r]))])
    story.append(tbl(rows, [14 * mm, 20 * mm, 14 * mm, 15 * mm, 17 * mm, 16 * mm, 19 * mm,
                            16 * mm, 17 * mm, 17 * mm, 17 * mm, 14 * mm]))
    story.append(Paragraph(
        'Mean R per trade. Target is 2× entry-candle risk under every plan, worth 2.00R only on A and '
        'A+, 1.28R on B and B+. Win% rises with stop width while expectancy does not — not an improvement.',
        lab))

    story.append(PageBreak())

    # ---------------- page 2: friction, streams, grid
    story.append(Paragraph('2 · Friction — the number every stream has to beat', h2))
    fr = [['cost line', 'rate', 'basis', 'per round trip @ Rs2.5L'],
          ['brokerage', '0.03% or Rs20, lower', 'both sides', 'Rs 40.00'],
          ['STT', '0.025%', 'sell side only', 'Rs 62.50'],
          ['exchange transaction', '0.00307%', 'both sides', 'Rs 15.35'],
          ['SEBI turnover', 'Rs10 / crore', 'both sides', 'Rs 0.50'],
          ['stamp duty', '0.003%', 'buy side only', 'Rs 7.50'],
          ['GST', '18%', 'brokerage+exchange+SEBI', 'Rs 10.05'],
          ['slippage (declared)', '0.01% / side', 'both sides', 'Rs 50.00'],
          ['TOTAL', '0.074% of notional', 'Rs185.90', 'Rs185.90 = 0.19R at mean risk']]
    story.append(tbl(fr, [32 * mm, 44 * mm, 42 * mm, 60 * mm],
                     style=[('BACKGROUND', (0, -1), (-1, -1), red)]))
    story.append(Spacer(1, 4))

    story.append(Paragraph('3 · Streams side by side (headline plan ' + HEAD + ')', h2))
    brows = [['stream', 'n', 'EMA9 R', '95% CI', 'win%', 'gross Rs', 'friction', 'net Rs',
              'break-even', 'verdict']]
    for s in order:
        sub = [t for t in trades if t['stream'] == s and HEAD in t['plans']]
        if not sub:
            continue
        vals = agg(sub, HEAD)
        gr, co = money(sub, HEAD)
        win = win_rate(sub, HEAD)
        edge = 'clears 0.19R' if st.mean(vals) > 0.19 else f'needs +{0.19 - st.mean(vals):.2f}R'
        brows.append([s, str(len(vals)), f'{st.mean(vals):+.2f}', f'±{ci95(vals):.2f}',
                      f'{win:.0f}%', f'{gr:,.0f}', f'-{co:,.0f}', f'{gr - co:,.0f}', edge,
                      'UNDECIDED'])
    story.append(tbl(brows, [22 * mm, 11 * mm, 22 * mm, 18 * mm, 20 * mm, 22 * mm, 20 * mm,
                             21 * mm, 28 * mm, 22 * mm]))
    story.append(Paragraph(
        'Every stream on the same basis: plan ' + HEAD + ', EMA9 exit, one row per '
        'eligible F&O entry. Win% counts a trade that made money after friction, so it can only '
        'be read with the net column. Which plan each stream likes best is section 4, not a separate '
        'basis for this table. ' +
        (f'CHoCH has {funnel.get("m6_simulated", 0)} eligible rows; '
         f'{funnel.get("m6_recorded_only", 0)} audit-only entries are excluded from its P&L.'
         if has_m6 else 'No M6 state was supplied; CHoCH has no eligible rows in this build.'),
        lab))
    story.append(Spacer(1, 4))

    story.append(Paragraph('4 · Full grid — mean EMA9 R, streams × plans', h2))
    grid = [['stream'] + [p for p, _, _ in PLANS] + ['spread', 'best plan']]
    for s in order:
        sub = [t for t in trades if t['stream'] == s]
        if not sub:
            continue
        cells, nums = [], []
        for p, _, _ in PLANS:
            v = agg(sub, p)
            cells.append(f'{st.mean(v):+.2f}' if v else '—')
            if v:
                nums.append((st.mean(v), p))
        nums.sort(reverse=True)
        grid.append([s] + cells +
                    [f'{nums[0][0] - nums[-1][0]:.2f}' if nums else '—',
                     f'{nums[0][1]}' if nums else '—'])
    story.append(tbl(grid, [26 * mm] + [20 * mm] * 6 + [20 * mm, 22 * mm]))
    story.append(Spacer(1, 4))

    story.append(Paragraph('5 · Per-stream exit mix under the headline plan ' + HEAD, h2))
    mix = [['stream', 'n', 'SL hits', 'T1 hits', 'EMA9 exits', 'EOD exits', 'gap fills',
            'ambiguous', 'widened']]
    for s in order:
        sub = [t for t in trades if t['stream'] == s and HEAD in t['plans']]
        if not sub:
            continue
        c = Counter(t['plans'][HEAD]['EMA9']['why'] for t in sub)
        sl_hits = sum(v for k, v in c.items() if k.startswith('SL'))
        mix.append([s, str(len(sub)), str(sl_hits), str(c.get('T1 1:2', 0)),
                    str(c.get('EMA9 close', 0)), str(c.get('15:25', 0) + c.get('EOD', 0)),
                    str(sum(1 for t in sub if t['flags'][HEAD]['gap'])),
                    str(sum(1 for t in sub if t['flags'][HEAD]['ambig'])),
                    str(sum(1 for t in sub if t['flags'][HEAD]['widens']))])
    story.append(tbl(mix, [26 * mm] + [18 * mm] * 8))
    story.append(Paragraph(
        'The EMA9 rule is the headline, so its exit mix is the one that matters: every trade ends as a '
        'stop, a target, an EMA9 close-through or a 15:25 square-off — nothing is left open.', lab))

    story.append(PageBreak())

    # ---------------- page 3: signal funnel + features
    story.append(Paragraph('6 · Signal funnel — every event accounted for', h2))
    fun = [['step', 'count', 'note'],
           ['M16 events recorded', str(funnel.get('m16_events', funnel.get('events', 0))),
            'all kinds in state16.json'],
           ['excluded: RUNNING_BREAK', str(funnel.get('excluded:RUNNING_BREAK', 0)),
            'provisional; repeats as CLOSE_CONFIRMED on the same candle'],
           ['excluded: CLOSE_FAILED', str(funnel.get('excluded:CLOSE_FAILED', 0)),
            'risk update, not an entry'],
           ['excluded: duplicate_of', str(funnel.get('excluded:duplicate', 0)), 'same event re-emitted'],
           ['M16 simulated candidates', str(funnel.get('m16_candidates', 0)),
            f'after kind guards; no-bars {funnel.get("excluded:no_bars", 0)}, '
            f'risk-cap {funnel.get("excluded:risk_cap", 0)}'],
           ['excluded: not alerted / emit-blocked',
            f'{funnel.get("excluded:not_alerted", 0)} / {funnel.get("excluded:movers_blocked", 0)}',
            'overlapping checks: no eligible outbox or movers_blocked_at_emit'],
           ['excluded: no sent destination', str(funnel.get('excluded:not_delivered', 0)),
            'includes rows with no outbox; delivery is never inferred'],
           ['excluded: non-F&O', str(funnel.get('excluded:non_fno', 0)),
            'symbol absent from fno_universe.csv; checks can overlap'],
           ['M16 eligible rows', str(funnel.get('m16_eligible', 0)),
            f'{funnel.get("m16_excluded", 0)} unique candidates excluded; '
            'the three eligibility checks above are not additive'],
           ['M6 CHoCH ledger', str(funnel.get('m6_entries', 0)),
            f'{funnel.get("m6_simulated", 0)} eligible + '
            f'{funnel.get("m6_recorded_only", 0)} audit-only; '
            f'{funnel.get("m6_delivery_unknown", 0)} delivery unknown; no audit P&L'],
           ['eligible stream rows kept', str(n),
            f'{funnel.get("unique_entries", n)} distinct eligible candles; '
            f'{funnel.get("shared_entries", 0)} shared; '
            f'{funnel.get("recorded_unique_entries", funnel.get("unique_entries", n))} including audit-only']]
    story.append(tbl([[a, b, Paragraph(c, tiny)] for a, b, c in fun],
                     [46 * mm, 20 * mm, 180 * mm]))
    story.append(Spacer(1, 4))

    story.append(Paragraph('7 · One candle, two streams — own book vs counted once', h2))
    ov = [['stream', 'own book', 'shared with a twin', 'unique to it',
           'owned candles']]
    t_own = t_uniq = t_once = 0
    for sname in order:
        sub = [t for t in trades if t['stream'] == sname]
        tw = Counter()
        for t in sub:
            for o in t['also']:
                tw[o] += 1
        uniq = sum(1 for t in sub if not t['shared'])
        once = sum(1 for t in sub if t['owner'])
        t_own += len(sub)
        t_uniq += uniq
        t_once += once
        ov.append([sname, str(len(sub)),
                   (', '.join(f'{o} ({k})' for o, k in tw.most_common()) or '—'),
                   str(uniq), str(once)])
    ov.append(['all five streams', str(t_own),
               f'{funnel.get("shared_entries", 0)} candles alerted twice', str(t_uniq), str(t_once)])
    story.append(tbl(ov, [40 * mm, 28 * mm, 62 * mm, 32 * mm, 48 * mm],
                     style=[('BACKGROUND', (0, -1), (-1, -1), band)]))
    story.append(Paragraph(
        f'M16 has {funnel.get("m16_candidates", 0)} simulated candidates; after alert, delivery and '
        f'F&O eligibility, <b>{funnel.get("m16_eligible", 0)} rows</b> remain for '
        f'<b>{funnel.get("m16_unique_entries", 0)} distinct entry candles</b>. M6 contributes '
        f'{funnel.get("m6_entries", 0)} CHoCH ledger entries: {funnel.get("m6_simulated", 0)} eligible '
        f'and {funnel.get("m6_recorded_only", 0)} audit-only. The combined eligible book has {n} rows '
        f'for <b>{funnel.get("unique_entries", 0)} distinct candles</b>, with '
        f'{funnel.get("shared_entries", 0)} shared candles ({funnel.get("m6_shared", 0)} of them M6/M16). '
        f'{cross_overlap_note}. Each group contains only its eligible F&O entries, so stream '
        f'books are never added together. Only the pooled line counts a candle once; audit-only entries '
        f'have no P&L and are not in that book.', lab))
    story.append(Spacer(1, 4))

    story.append(Paragraph('8 · Eligibility and exception flags by stream', h2))
    flag = [['stream', 'n', 'blocked at emit', 'not in outbox', 'amb bar', 'gap fill',
             'widened', 'lag > 30m', 'risk > A-width']]
    for sname in order:
        sub = [t for t in trades if t['stream'] == sname and HEAD in t['plans']]
        if not sub:
            continue
        flag.append([sname, str(len(sub)),
                     str(sum(1 for t in sub if t['blocked'])),
                     str(sum(1 for t in sub if t.get('source', 'M16') == 'M16'
                             and not t.get('outbox_present', False))),
                     str(sum(1 for t in sub if t['flags'][HEAD]['ambig'])),
                     str(sum(1 for t in sub if t['flags'][HEAD]['gap'])),
                     str(sum(1 for t in sub if t['flags'][HEAD]['widens'])),
                     str(sum(1 for t in sub if t['lag'] is not None and t['lag'] > 30)),
                     str(sum(1 for t in sub if t['risk'][HEAD] > t['risk'].get('A', 0)))])
    story.append(tbl(flag, [26 * mm, 12 * mm, 22 * mm, 20 * mm, 16 * mm, 16 * mm, 15 * mm,
                            18 * mm, 24 * mm]))
    if recorded_mode:
        eligibility_note = (
            'M16 rows passed the F&O, alert/outbox and per-destination sent checks. Recorded M6 '
            'CHoCH rows passed F&O, explicit emit-block, candle and stop/risk guards without '
            'requiring sent evidence; their sent field remains true, false, or unknown as recorded. '
            'The zero blocked/not-in-outbox counts are scope checks, not claims that other signals '
            'did not exist. Excluded candidates are counted in §6.'
        )
    else:
        eligibility_note = (
            'Every included row passed the F&O, alert/outbox and per-destination sent checks; the zero '
            'blocked/not-in-outbox counts are a scope check, not a claim that other signals did not exist. '
            'Excluded candidates are counted in §6. ' +
            ('M6 CHoCH entries without explicit delivery evidence are audit-only and have no P&L; unknown '
             'is not counted as either sent or unsent.' if has_m6 else
             'No M6 state was supplied, so no M6 delivery status is inferred.')
        )
    story.append(Paragraph(eligibility_note, lab))
    story.append(Spacer(1, 4))

    story.append(PageBreak())
    story.append(Paragraph('9 · Paired comparisons — the only differences that can be tested', h2))
    prows = [['comparison', 'ΔR', '95% CI', 'z', 'reading']]
    for a, b, note in (('A+', 'A', 'absorption on the candle stop'),
                       ('C+', 'C', 'absorption on the wick stop'),
                       ('B+', 'B', 'absorption on the swing stop'),
                       ('C', 'A', 'wick stop vs candle stop'),
                       ('C+', 'A+', 'best plan vs best plain plan')):
        m, ci, z = paired(trades, a, b)
        prows.append([f'{a} vs {b}', f'{m:+.3f}', f'[{m - ci:+.3f}, {m + ci:+.3f}]', f'{z:+.2f}',
                      ('no measurable difference — ' if abs(m) <= ci else 'separates on this day only — ') + note])
    story.append(tbl(prows, [24 * mm, 17 * mm, 32 * mm, 13 * mm, 150 * mm]))
    story.append(Spacer(1, 4))

    story.append(Paragraph('10 · Feature coverage — what each trade carries', h2))
    cov = [['field', 'present', 'source'],
           ['entry date / time', 'yes', 'M16 event bar or M6 ledger time'],
           ['seed signal + seed time', 'partial', 'M16 event seed; M6 ledger does not store the seed'],
           ['seed→alert lag', 'partial', 'observed − seed for M16; unknown for M6'],
           ['sector, sector rank, sector score', 'partial', 'M16 sector_gate; M6 ledger sector only'],
           ['sector persistence (bull/bear)', 'yes', 'M16 sector_snapshots at or before entry'],
           ['movers state, rank of N, block reason', 'partial', 'M16 movers_gate; not recorded in M6 ledger'],
           ['OI change %, RVOL', 'partial', 'M16 edge_latest context; may post-date entry'],
           ['ATR14 at entry', 'yes', 'M16 audit_bars when present'],
           ['three stop prices + chosen stop + T1 price', 'yes', 'computed per plan for simulated rows'],
           ['four exits: price, time, reason', 'yes', 'per plan, per rule for simulated rows'],
           ['ambiguous-bar and gap-fill flags', 'yes', 'per plan for simulated rows'],
           ['risk % and risk Rs per plan', 'yes', 'computed for simulated rows'],
           ['BOS/CHoCH structure label', 'yes', 'M6 CHoCH ledger path=choch'],
           ['backfill flag', 'n/a', 'single live session in this sample']]
    covrows = [[a, b, Paragraph(c, tiny)] for a, b, c in cov]
    story.append(tbl(covrows, [62 * mm, 16 * mm, 168 * mm]))
    if recorded_mode:
        coverage_note = (
            f'M6 CHoCH is read from state6.json trades with path=choch, not from the M16 event path. '
            f'{funnel.get("m6_simulated_candidates", 0)} entries have bars for the simulator; '
            f'{funnel.get("m6_simulated", 0)} are eligible and {funnel.get("m6_recorded_only", 0)} '
            f'are audit-only in §11. Seed times and movers ranks remain unknown when absent. '
            'In this historical recorded mode, ledger entries support performance without requiring '
            'per-chat delivery; unknown/failed delivery is preserved and never guessed.'
        )
    elif has_m6:
        coverage_note = (
            f'M6 CHoCH is read from state6.json trades with path=choch, not from the M16 event path. '
            f'{funnel.get("m6_simulated_candidates", 0)} entries have bars for the simulator; '
            f'{funnel.get("m6_simulated", 0)} are eligible and {funnel.get("m6_recorded_only", 0)} '
            f'are audit-only in §11. Seed times and movers ranks remain unknown when absent; '
            f'per-chat delivery is required for eligibility and is never guessed.'
        )
    else:
        coverage_note = (
            'No M6 state was supplied. Use --m6-state with an explicit per-destination delivery map '
            'to add eligible CHoCH entries; ledger entries alone are not delivery evidence.'
        )
    story.append(Paragraph(coverage_note, lab))

    story.append(PageBreak())

    delivered, not_traded, send, delivery_alerts = build_delivery_roster(
        trades, state, head=HEAD)
    recorded_performance = (recorded_choch_roster(trades, head=HEAD)
                            if recorded_mode else [])
    performance = delivered + recorded_performance
    performance.sort(key=lambda row: (row['hm'], row['symbol'],
                                      row['tr'].get('source', '')))
    m6_delivered = sum(1 for row in delivered if row['tr'].get('source') == 'M6')
    m16_delivered_count = sum(1 for row in delivered if row['tr'].get('source') == 'M16')
    sent_performance = sum(1 for row in performance if row['tr'].get('sent') is True)

    ALERT = dict(KSHORT, RUNNING_BREAK='RUN-BRK', CLOSE_FAILED='CLS-FAIL')
    dsum = {}
    for r in performance:
        b = r['tr']['stream']
        d = dsum.setdefault(b, {'n': 0, 'sent': 0, 'net': 0.0, 'r': []})
        d['n'] += 1
        d['sent'] += int(r['tr'].get('sent') is True)
        d['net'] += r['net']
        d['r'].append(r['ex']['r'])

    srows = [['stream', 'performance rows', 'sent-confirmed', 'mean R (EMA9)', 'NET Rs']]
    style_d = []
    for b in order:
        d = dsum.get(b)
        if not d:
            continue
        srows.append([b, str(d['n']), str(d['sent']),
                      f'{st.mean(d["r"]):+.2f}R', f'{d["net"]:+,.0f}'])
        i2 = len(srows) - 1
        style_d += [('TEXTCOLOR', (3, i2), (3, i2), GRN if st.mean(d['r']) > 0 else RED),
                    ('TEXTCOLOR', (4, i2), (4, i2), GRN if d['net'] > 0 else RED)]
    tnet = sum(r['net'] for r in performance)
    tr_all = [r['ex']['r'] for r in performance]
    delivered_mean = st.mean(tr_all) if tr_all else 0.0
    srows.append(['all five streams', str(len(performance)), str(sent_performance),
                  f'{delivered_mean:+.2f}R' if tr_all else '—', f'{tnet:+,.0f}'])
    style_d += [('BACKGROUND', (0, len(srows) - 1), (-1, len(srows) - 1), band),
                ('TEXTCOLOR', (3, len(srows) - 1), (3, len(srows) - 1),
                 GRN if delivered_mean > 0 else RED),
                ('TEXTCOLOR', (4, len(srows) - 1), (4, len(srows) - 1),
                 GRN if tnet > 0 else RED)]

    if recorded_mode:
        m6_delivery_note = (
            f'{funnel.get("m6_simulated", 0)} recorded CHoCH performance rows are included '
            f'({funnel.get("m6_confirmed_sent", 0)} confirmed sent; '
            f'{funnel.get("m6_recorded_performance", 0)} without confirmed sent); '
            f'{funnel.get("m6_recorded_only", 0)} remain audit-only with no P&L. '
            f'{funnel.get("m6_delivery_unknown", 0)} ledger entries have unknown delivery; '
            'unknown and explicit failed outcomes are not claimed as sent.'
        )
    elif has_m6:
        m6_delivery_note = (
            f'{m6_delivered} M6 CHoCH entries have explicit sent evidence and are included; '
            f'{funnel.get("m6_recorded_only", 0)} are audit-only, including '
            f'{funnel.get("m6_delivery_unknown", 0)} with unknown delivery.'
        )
    else:
        m6_delivery_note = 'No M6 state was supplied; no M6 delivery claim is made.'

    section_title = (
        f'11 · Delivery evidence + recorded CHoCH performance — {len(performance)} eligible entries'
        if recorded_mode else
        f'11 · Delivered to Telegram and traded — the {len(delivered)} eligible entries'
    )
    story.append(Paragraph(section_title, h2))
    if recorded_mode:
        story.append(Paragraph(
            'M16 rows require an outbox entry and explicit per-destination <b>sent</b> evidence. '
            'Recorded CHoCH rows use the M6 <b>path=choch ledger entry</b> (and its :ENTRY '
            'marker where present) as the historical entry record; delivery unknown or failed '
            'does not invent a send. The table includes both confirmed-sent and recorded-only '
            'performance, and the Source / delivery column keeps those provenance classes separate. '
            f'Of the {funnel.get("m16_events", funnel.get("events", 0))} M16 events, '
            f'<b>{delivery_alerts} have a sent destination</b> and <b>{m16_delivered_count} '
            f'M16 rows are eligible trades</b>. Across M16 and recorded M6, '
            f'<b>{len(performance)} performance rows</b> are listed. ' + m6_delivery_note, lab))
    else:
        story.append(Paragraph(
            'Only F&O alerts that <b>both reached Telegram and became an eligible paper-book entry</b> '
            'are on this page. Delivered means a destination in the outbox <b>deliveries</b> map '
            'recorded sent — not the emit-time flag, outbox status, or an M6 :ENTRY marker. Of the '
            f'{funnel.get("m16_events", funnel.get("events", 0))} M16 events on this tape, '
            f'<b>{delivery_alerts} have a sent destination</b> and <b>{m16_delivered_count} M16 rows '
            f'are eligible trades</b>. Across M16 and M6, {len(delivered)} eligible delivered entries '
            'are listed. ' + m6_delivery_note, lab))
    story.append(Spacer(1, 3))
    story.append(tbl(srows, [46 * mm, 32 * mm, 32 * mm, 38 * mm, 38 * mm],
                     fs=7.4, style=style_d))
    story.append(Spacer(1, 4))

    story.append(Paragraph(
        (f'The {len(performance)} eligible performance rows, with delivery provenance'
         if performance else 'No eligible performance rows on this tape'), h2s))
    rrows = [['Time', 'Symbol', 'Sd', 'Alert', 'Entry Rs', 'Qty', 'Exit Rs (EMA9)', 'R',
              'Net Rs', 'Source / delivery']]
    style_r = []
    for r in performance:
        t = r['tr']
        source = t.get('source', 'M16')
        if source == 'M6':
            delivery = ('sent' if t.get('sent') is True else
                        'failed' if t.get('sent') is False else 'unknown')
            provenance = f'M6 ledger · {delivery}'
        else:
            provenance = 'M16 · sent'
        rrows.append([r['hm'], r['symbol'], r['side'], ALERT.get(r['kind'], r['kind'][:8]),
                      f'{t["px"]:.2f}', str(t['qty']), f'{r["ex"]["px"]:.2f}',
                      f'{r["ex"]["r"]:+.2f}', f'{r["net"]:+,.0f}', provenance])
        i2 = len(rrows) - 1
        style_r += [('TEXTCOLOR', (7, i2), (7, i2), GRN if r['ex']['r'] > 0 else RED),
                    ('TEXTCOLOR', (8, i2), (8, i2), GRN if r['net'] > 0 else RED),
                    ('BACKGROUND', (8, i2), (8, i2), GRNBG if r['net'] > 0 else red)]
    story.append(tbl(rrows, [18 * mm, 30 * mm, 12 * mm, 24 * mm, 26 * mm, 16 * mm,
                             30 * mm, 18 * mm, 30 * mm, 70 * mm], fs=6.4, style=style_r))
    story.append(Spacer(1, 3))

    sent_total = sum(n for (b, stt), n in send.items() if stt == 'sent')
    n_fail = sum(n for (b, stt), n in send.items() if stt == 'failed')
    if recorded_mode:
        proof_text = (
            f'<b>Delivery provenance.</b> The M16 per-destination map records <b>{sent_total} '
            f'sent</b> and <b>{n_fail} failed</b> destination results across {delivery_alerts} '
            f'M16 alerts. Recorded CHoCH rows are paper-performance records, not a claim that '
            f'Telegram delivery is known. Explicitly sent M6 rows in this roster: {m6_delivered}.'
        )
    else:
        proof_text = (
            f'<b>Proof they were sent.</b> The per-destination map records <b>{sent_total} sent</b> '
            f'destination results and <b>{n_fail} failed</b> destination results across '
            f'{delivery_alerts} M16 alerts. The outbox status is not used as delivery evidence; the map '
            f'is the source of truth. Explicitly delivered M6 entries in this roster: {m6_delivered}.'
        )
    story.append(Paragraph(proof_text, lab))
    story.append(Spacer(1, 2))
    why_n = Counter(r['why'] for r in not_traded)
    reason_text = ', '.join(
        f'{count} {label}' for label, count in (
            ('running break', why_n.get('running break', 0)),
            ('close-failed', why_n.get('close failed', 0)),
            ('duplicate', why_n.get('duplicate', 0)),
            ('no eligible book row', why_n.get('no eligible book row', 0)),
            ('no headline-plan row', why_n.get('no headline-plan row', 0)),
        ) if count
    ) or 'none'
    story.append(Paragraph(
        f'<b>What is not here.</b> {len(not_traded)} further delivered M16 alerts did not become '
        f'eligible entries: {reason_text}. A running break repeats as a close alert on the same '
        f'candle and the book keeps only the close alert — booking both would inflate BOS. They are '
        f'counted in the funnel on page 3 and nowhere given a P&L.', lab2))

    story.append(PageBreak())

    # ---------------- audit-only roster within section 11
    if recorded_only:
        story.append(Paragraph('M6 CHoCH audit-only entries — excluded from the performance book', h2))
        missing_bars = sum('absent from state16' in r['reason'] for r in recorded_only)
        marker_count = sum(1 for r in recorded_only if r.get('alert_recorded'))
        if recorded_mode:
            audit_note = (
                f'The M6 ledger contains {funnel.get("m6_entries", 0)} CHoCH entries; '
                f'{funnel.get("m6_simulated", 0)} are eligible and {len(recorded_only)} are below. '
                f'{marker_count} of {len(recorded_only)} audit rows have their :ENTRY marker recorded. '
                f'{missing_bars} lack an entry candle in state16 audit_bars. In recorded mode, '
                'unknown or failed delivery alone does not exclude a row; these rows are excluded '
                'for non-F&O membership, an emit-time block, a missing candle, or risk/plan failure. '
                'Every row below has no invented stop, exit, R or P&L and no delivery claim.'
            )
        else:
            audit_note = (
                f'The M6 ledger contains {funnel.get("m6_entries", 0)} CHoCH entries; '
                f'{funnel.get("m6_simulated", 0)} are eligible and {len(recorded_only)} are below. '
                f'{marker_count} of {len(recorded_only)} audit rows have their :ENTRY marker recorded; '
                f'a marker records the alert attempt, not delivery. {missing_bars} also lack an entry '
                f'candle in state16 audit_bars. The other reasons are explicit in each row: unknown or '
                f'failed delivery, non-F&O membership, or risk/plan failure. Every row below has no '
                f'invented stop, exit, R or P&L and is not claimed as Telegram-delivered without '
                f'per-destination evidence.'
            )
        story.append(Paragraph(audit_note, lab2))
        story.append(Spacer(1, 3))
        rr = [['Time', 'Symbol', 'Sd', 'Entry Rs', 'M6 signal', 'Why excluded from eligible P&L']]
        for r in sorted(recorded_only, key=lambda x: (x['bar'], x['symbol'])):
            marker = ':ENTRY marker recorded; ' if r.get('alert_recorded') else ''
            rr.append([r['time'], r['symbol'], r['side'][0], f'{r["px"]:.2f}', r['signal'],
                       Paragraph(marker + r['reason'], tiny)])
        story.append(tbl(rr, [18 * mm, 30 * mm, 12 * mm, 26 * mm, 30 * mm, 158 * mm], fs=6.8))
        story.append(Spacer(1, 3))
        story.append(Paragraph(
            'These rows are an entry audit, not a performance sample. Their native M6 exit labels '
            'remain in state6.json but are deliberately not substituted for the report’s fixed '
            '1:2/EMA9 rules. No CHoCH total including audit-only entries is claimed.', lab))
        story.append(PageBreak())

    # ---------------- pages 4..8: one section per stream
    def stream_section(name, sub):
        idx = order.index(name) + 1
        sole = sum(1 for t in sub if not t['shared'])
        sh = len(sub) - sole
        twins = sorted({x for t in sub for x in t['also']})
        if name == 'CHoCH' and recorded_mode:
            gtxt = (f'GROUP {idx} of 5  ·  S{idx}  ·  {name}   —   {len(sub)} eligible recorded entries · '
                    f'{funnel.get("m6_confirmed_sent", 0)} sent / '
                    f'{funnel.get("m6_recorded_performance", 0)} unconfirmed · '
                    f'{funnel.get("m6_recorded_only", 0)} audit-only · plan {HEAD}   ·   '
                    f'book = EMA9   ·   Rs2,50,000 notional')
        elif name == 'CHoCH':
            gtxt = (f'GROUP {idx} of 5  ·  S{idx}  ·  {name}   —   {len(sub)} eligible entries · '
                    f'{funnel.get("m6_recorded_only", 0)} M6 audit-only · plan {HEAD}   ·   '
                    f'book = EMA9   ·   Rs2,50,000 notional')
        else:
            gtxt = (f'GROUP {idx} of 5  ·  S{idx}  ·  {name}   —   {len(sub)} entries   ·   '
                    f'plan {HEAD}   ·   book = EMA9   ·   Rs2,50,000 notional')
        out = []

        def band(txt):
            return tbl([[Paragraph(txt, h1g)]], [274.5 * mm], header=False, fs=12,
                       style=[('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#164e63')),
                              ('TOPPADDING', (0, 0), (-1, -1), 3),
                              ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                              ('LINEBELOW', (0, 0), (-1, -1), 1.2, ink)])
        out.append(band(gtxt))
        if sh:
            out.append(Paragraph(
                f'<b>{len(sub)} eligible F&O entries, all booked here.</b> {sole} were '
                f'alerted by {name} alone; {sh} were also alerted by {"/".join(twins)} on the same '
                f'entry candle and are tagged on the detail line. The books overlap and are never summed.'
                + (f' {funnel.get("m6_recorded_only", 0)} additional M6 entries are audit-only in §11.'
                   if name == 'CHoCH' else ''), lab2))
        else:
            out.append(Paragraph(
                f'{len(sub)} eligible F&O entries, none alerted by another stream'
                + (f'; {funnel.get("m6_recorded_only", 0)} further M6 entries are audit-only in §11.'
                   if name == 'CHoCH' else ''), lab))

        # 17 scan columns; everything else lives on the two-line detail paragraph beneath
        head = ['Date', 'Symbol', 'Sd', 'Signal', 'Setup', 'Mover', 'Entry time', 'Entry Rs',
                'Qty', 'Capital Rs', 'Stop Rs', 'T1 Rs', 'Exit', 'P&L Rs', 'P&L %', 'R',
                'Net P&L Rs']
        widths = [12 * mm, 25 * mm, 6.5 * mm, 18 * mm, 18 * mm, 10.5 * mm, 14 * mm, 21 * mm,
                  12 * mm, 23.5 * mm, 19 * mm, 19 * mm, 13 * mm, 18 * mm, 12 * mm, 11 * mm,
                  19.5 * mm]
        WHY = {'SL': 'stop', 'SL gap': 'gap', 'SL after widening': 'stop+w', 'T1 1:2': 'target',
               'EMA9 close': 'close', 'SL first': 'stop first',
               'SL first (ambiguous)': 'stop first·amb', '15:25': 'not triggered', 'EOD': ''}
        EXITSHORT = {'EMA9 close': 'EMA9', 'SL': 'SL', 'SL first': 'SL1st',
                     'SL first (ambiguous)': 'amb', 'SL gap': 'gap',
                     'SL after widening': 'SL+w', 'T1 1:2': 'T1', '15:25': 'EOD'}
        gross_t = cost_t = net_t = 0.0
        rs, wins = [], net_wins(sub, HEAD)
        pairs = []
        for t in sub:
            if HEAD not in t['plans']:
                continue
            ex = t['plans'][HEAD]['EMA9']
            f = t['flags'][HEAD]
            sign = 1 if t['side'] == 'BUY' else -1
            gross = sign * t['qty'] * (ex['px'] - t['px'])
            cost = friction(t['qty'], t['px'], ex['px'])
            net = gross - cost
            gross_t += gross
            cost_t += cost
            net_t += net
            rs.append(ex['r'])
            risk_rs = t['qty'] * abs(t['px'] - f['stop_final'])
            risk_pct = abs(t['px'] - f['stop_final']) / t['px'] * 100
            ra = [t['date'][5:], t['symbol'], t['side'][0],
                  (t['signal'].replace('NORMAL SELL', 'SELL-N').replace('NORMAL BUY', 'BUY-N')
                   .replace('BUY-REVERSAL', 'REV')[:8]),
                  t['setup'][:9],
                  (f'{t["movers_rank"]}/{t["movers_of"]}' if t['movers_rank']
                   else ('blk' if t['blocked'] else '—')),
                  t['time'], f'{t["px"]:,.2f}',
                  str(t['qty']) + (f'w{f["widens"]}' if f['widens'] else ''),
                  f'{t["notional"]:,.0f}',
                  fnum(f['stop_final']), fnum(f['t1']),
                  EXITSHORT.get(ex['why'], ex['why'][:6]),
                  f'{gross:,.0f}', f'{sign * (ex["px"] - t["px"]) / t["px"] * 100:+.2f}',
                  f'{ex["r"]:+.2f}', f'{net:,.0f}']
            # ---- detail line 1: how the stop was built, what it costs, where the trade sits
            seed_text = (t['seed'].strftime('%H:%M') if t.get('seed') is not None
                         else 'not recorded')
            lag_text = ((f'+{t["lag"]:.0f}m' if t['lag'] else '(same bar)')
                        if t.get('lag') is not None else 'unknown')
            sent_text = ('unknown' if t.get('sent') is None else
                         ('confirmed' if t.get('sent') is True else 'failed'))
            source_label = t.get('entry_source') or t.get('source', 'M16')
            ctx = (f'<font color="#64748b">stops</font> candle {fnum(t["levels"]["candle"])} · '
                   f'wick {fnum(t["levels"]["wick"])} · swing {fnum(t["levels"]["swing"])} '
                   f'<font color="#64748b">→ chosen</font> <b>{fnum(f["stop_final"])}</b>'
                   f'{(" (widened " + str(f["widens"]) + "×)") if f["widens"] else ""} · '
                   f'<font color="#64748b">risk</font> {risk_rs:,.0f} ({risk_pct:.2f}%) · '
                   f'<font color="#64748b">costs</font> {cost:,.0f} · '
                   f'<font color="#64748b">seed</font> {seed_text} {lag_text} · '
                   f'<font color="#64748b">sector</font> {t["sector"]} '
                   f'#{fnum(t["sector_rank"], 0)} · '
                   f'<font color="#64748b">persist</font> '
                   f'{fnum(t["persist_bull"], 0)}/{fnum(t["persist_bear"], 0)} · '
                   f'<font color="#64748b">source</font> {source_label} · '
                   f'<font color="#64748b">delivery</font> {sent_text}')
            if t['price_mismatch']:
                ctx += (f' · <font color="#b45309">entry price {t["px"]:.2f} differs from saved '
                        f'bar close {t.get("bar_close", 0):.2f}; M6 ledger price used</font>')
            if t['also']:
                ctx += ' · <font color="#b45309">also ' + \
                       '+'.join(SHORT.get(x, x) for x in t['also']) + '</font>'
            bits = []
            for rule, label in (('SL', 'SL'), ('T1', 'T1'), ('EMA9', 'EMA9'), ('EOD', 'EOD')):
                o = t['plans'][HEAD][rule]
                cash = sign * t['qty'] * (o['px'] - t['px']) - friction(t['qty'], t['px'], o['px'])
                c = '#15803d' if o['r'] > 0 else '#b91c1c'
                wh = WHY.get(o['why'], o['why'])
                extra = f' · {wh}' if wh else ''
                star = ' ◂ booked' if rule == 'EMA9' else ''
                bits.append(f'<font color="{c}"><b>{label}</b> {o["px"]:,.2f} '
                            f'@{o["ts"].strftime("%H:%M")}{extra} · <b>{o["r"]:+.2f}R</b> · '
                            f'<b>{cash:+,.0f}</b></font>{star}')
            det = ctx + '<br/>' + '<font color="#94a3b8">▸ exits</font>&nbsp; ' + \
                  '&nbsp;&nbsp;│&nbsp;&nbsp;'.join(bits)
            rb = [Paragraph(det, exits)] + [''] * (len(widths) - 1)
            pairs.append((ra, rb, gross, net, ex['r']))

        # balanced pagination: no orphan page holding a single trade
        _n = max(len(pairs), 1)
        # Ten two-line trades plus the group totals fit a landscape page;
        # fifteen can push the totals onto an orphan page by themselves.
        _k = max(1, -(-_n // 10))
        CH = -(-_n // _k)
        for ci in range(0, _n, CH):
            part = pairs[ci:ci + CH]
            if ci:
                out.append(PageBreak())
                out.append(band(f'GROUP {idx} of 5 · S{idx} · {name} — continued, entries '
                                f'{ci + 1}–{ci + len(part)} of {len(pairs)}'))
                out.append(Spacer(1, 2))
            if not ci:
                out.append(Paragraph(
                    '<font color="#64748b">row</font> = the EMA9 book · '
                    '<font color="#64748b">line 1</font> = the three stop prices, the chosen stop, '
                    'rupee risk, costs, seed candle, sector, persistence and delivery · '
                    '<font color="#64748b">line 2</font> = what each of the four exits would have '
                    'paid, green if it made money, red if it lost', lab))
            data, cstyle = [head], []
            for ra, rb, gross, net, rr in part:
                data += [ra, rb]
                i0 = len(data) - 2
                cstyle += [('SPAN', (0, i0 + 1), (-1, i0 + 1)),
                           ('BACKGROUND', (0, i0), (-1, i0), GRNBG if net > 0 else red),
                           ('BACKGROUND', (0, i0 + 1), (-1, i0 + 1),
                            colors.HexColor('#f8fafc') if net > 0 else colors.HexColor('#fef2f2')),
                           ('TEXTCOLOR', (13, i0), (13, i0), GRN if gross > 0 else RED),
                           ('TEXTCOLOR', (14, i0), (14, i0), GRN if gross > 0 else RED),
                           ('TEXTCOLOR', (15, i0), (15, i0), GRN if rr > 0 else RED),
                           ('TEXTCOLOR', (16, i0), (16, i0), GRN if net > 0 else RED),
                           ('TOPPADDING', (0, i0 + 1), (-1, i0 + 1), 0.8),
                           ('BOTTOMPADDING', (0, i0 + 1), (-1, i0 + 1), 0.8),
                           ('LINEBELOW', (0, i0 + 1), (-1, i0 + 1), 0.6, ink)]
            out.append(tbl(data, widths, fs=6.6, style=cstyle))
            out.append(Spacer(1, 2))

        # ---- group totals: every exit rule totals up, so the book is not one rule's opinion
        rtab = [['exit rule', 'entries', 'mean R', 'gross Rs', 'costs Rs', 'NET Rs', 'wins',
                 'net per entry']]
        for rule in ('SL', 'T1', 'EMA9', 'EOD'):
            g_ = c_ = 0.0
            rl, wn = [], net_wins(sub, HEAD, rule)
            for t in sub:
                if HEAD not in t['plans']:
                    continue
                o = t['plans'][HEAD][rule]
                sg_ = 1 if t['side'] == 'BUY' else -1
                gg = sg_ * t['qty'] * (o['px'] - t['px'])
                cc = friction(t['qty'], t['px'], o['px'])
                g_ += gg
                c_ += cc
                rl.append(o['r'])
            nm_ = 'EMA9 ◂ booked' if rule == 'EMA9' else rule
            rtab.append([nm_, str(len(rl)), f'{st.mean(rl):+.2f}', f'{g_:,.0f}', f'-{c_:,.0f}',
                         f'{g_ - c_:,.0f}', f'{wn}/{len(rl)} ({100 * wn / max(len(rl), 1):.0f}%)',
                         f'{(g_ - c_) / max(len(rl), 1):,.0f}'])
        rstyle = []
        for i in range(4):
            row = rtab[i + 1]
            netv = float(row[5].replace(',', ''))
            rstyle += [('TEXTCOLOR', (5, i + 1), (5, i + 1), GRN if netv > 0 else RED),
                       ('TEXTCOLOR', (2, i + 1), (2, i + 1), GRN if row[2].startswith('+') else RED),
                       ('TEXTCOLOR', (7, i + 1), (7, i + 1), GRN if netv > 0 else RED)]
        rstyle += [('BACKGROUND', (0, 3), (-1, 3), colors.HexColor('#e0f2fe'))]
        out.append(Paragraph(f'{name} — the same {len(rs)} simulated entries under each exit rule', h2s))
        out.append(tbl(rtab, [34 * mm, 20 * mm, 22 * mm, 30 * mm, 28 * mm, 32 * mm, 42 * mm,
                              36 * mm], fs=6.8, style=rstyle))

        mean_r = st.mean(rs) if rs else 0.0
        mix = Counter(t['plans'][HEAD]['EMA9']['why'] for t in sub if HEAD in t['plans'])
        u_net, u_n = 0.0, 0
        for t in sub:
            if HEAD not in t['plans'] or not t['owner']:
                continue
            ex = t['plans'][HEAD]['EMA9']
            sg_ = 1 if t['side'] == 'BUY' else -1
            u_net += sg_ * t['qty'] * (ex['px'] - t['px']) - friction(t['qty'], t['px'], ex['px'])
            u_n += 1
        _risk_t, _npl = 0.0, sum(1 for t in sub if HEAD in t['plans'])
        for t in sub:
            if HEAD in t['plans']:
                _risk_t += t['qty'] * abs(t['px'] - t['flags'][HEAD]['stop_final'])
        mean_risk = _risk_t / _npl if _npl else 0.0
        _cells = ['TOTAL', f'{name} · {len(rs)} entries · EMA9 book', '', '', '', '',
                  '', f'{mean_risk:,.0f} mean risk', '', '', '', '', f'n={len(rs)}',
                  f'{gross_t:,.0f}', '', f'{mean_r:+.2f}', f'{net_t:,.0f}']
        assert len(_cells) == len(widths), f'totals row {len(_cells)} vs {len(widths)}'
        out.append(tbl([_cells], widths, header=False, fs=7,
                       style=[('BACKGROUND', (0, 0), (-1, -1), GRNBG if net_t > 0 else red),
                              ('SPAN', (1, 0), (5, 0)),
                              ('TEXTCOLOR', (13, 0), (13, 0), GRN if gross_t > 0 else RED),
                              ('TEXTCOLOR', (15, 0), (15, 0), GRN if mean_r > 0 else RED),
                              ('TEXTCOLOR', (16, 0), (16, 0), GRN if net_t > 0 else RED)]))
        mixline = ' · '.join(f'{k} {v}' for k, v in sorted(mix.items(), key=lambda kv: -kv[1]))
        out.append(Paragraph(
            f'<b>Stream totals (EMA9 book):</b> gross <b>Rs {gross_t:,.0f}</b> · costs+slip '
            f'<b>Rs {cost_t:,.0f}</b> · <b>NET Rs {net_t:,.0f}</b> · mean {mean_r:+.2f}R · '
            f'wins {wins}/{len(rs)} ({100 * wins / max(len(rs), 1):.0f}%) · EMA9 exit mix: '
            f'{mixline}', small))
        # Overlap and recorded-only scope are disclosed in the group header and §7.
        # Do not append a second trailing paragraph here: with a full detail page it
        # can be orphaned by itself on an otherwise empty PDF page.
        return out

    first_stream = True
    for nm in order:
        sub = sorted([t for t in trades if t['stream'] == nm],
                     key=lambda t: (t['date'], t['bar'], t['symbol']))
        if not sub:
            if not first_stream:
                story.append(PageBreak())
            first_stream = False
            _i = order.index(nm) + 1
            story.append(tbl([[Paragraph(f'GROUP {_i} of 5 · S{_i} · {nm} — no entries on this tape',
                                         h1g)]], [262.5 * mm], header=False, fs=12.5,
                             style=[('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#164e63')),
                                    ('TOPPADDING', (0, 0), (-1, -1), 3),
                                    ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                                    ('LINEBELOW', (0, 0), (-1, -1), 1.2, ink)]))
            story.append(Spacer(1, 3))
            story.append(Paragraph(
                'This stream has no eligible F&O entries on the supplied tape. Empty is '
                'not zero performance: excluded signals and audit-only rows are not assigned an exit '
                'or P&L.', lab))
            story.append(Spacer(1, 6))
            empty_note = (f'{funnel.get("m6_entries", 0)} M6 CHoCH ledger entries; '
                          f'{funnel.get("m6_recorded_only", 0)} audit-only in §11'
                          if nm == 'CHoCH' and has_m6 else 'no eligible entries on this tape')
            story.append(tbl([['source / accounting', 'status on this tape'],
                              ['recorded source entries', empty_note],
                              ['simulated rows', '0 — no rows to report'],
                              ['group totals', 'omitted rather than printed as zero performance'],
                              ['cross-stream effect', 'no rows; no P&L or ranking contribution']],
                             [110 * mm, 90 * mm]))
            continue
        if not first_stream:
            story.append(PageBreak())
        first_stream = False
        story.extend(stream_section(nm, sub))

    story.append(PageBreak())

    # ---------------- page 9: rules
    story.append(Paragraph('12 · Rules this report was computed under', h2))
    if recorded_mode:
        eligibility_rule = (
            'M16: F&O membership + actual entry alert (not emit-blocked) + outbox membership + '
            'at least one per-destination sent result. Historical recorded M6 CHoCH: F&O membership '
            '+ path=choch ledger entry (with :ENTRY marker where present) + explicit emit-block '
            'guard + valid entry candle/stop/risk plan; outbox/sent evidence is not required. '
            'Unknown, pending, and failed delivery remain delivery provenance, never a sent claim.'
        )
    else:
        eligibility_rule = (
            'F&O universe membership + actual entry alert (not emit-blocked) + outbox membership + '
            'at least one per-destination sent result. M6 needs the same explicit delivery evidence; '
            'unknown delivery is audit-only.'
        )
    rules = [['axis', 'rule'],
             ['eligibility', eligibility_rule],
             ['entry', 'close of the SIGNAL candle, closed candles only. RUNNING_BREAK, CLOSE_FAILED, '
                       'RISK-UPDATE and duplicate_of excluded and counted in §6. Entry price must equal '
                       'the alert price or the row is flagged.'],
             ['stop A', 'entry-candle extreme ± 0.1%'],
             ['stop C', 'entry-candle extreme − 0.5 × ATR14'],
             ['stop B', 'highest high / lowest low of the 5 bars before entry ± 0.1%'],
             ['absorption', 'post-entry bar wicks through and closes back inside → stop moves beyond '
                            'that wick, max 2 widenings, each capped at 2× initial risk. A bar that '
                            'CLOSES through exits at the close.'],
             ['target', '2 × entry-candle risk. One price, identical under all six plans.'],
             ['exits', 'SL · T1 · EMA9 close-through · 15:25 square-off, all four recorded per trade '
                       'per plan with price, time and reason. EMA9 is warmed with prior history, '
                       'matching the live convention (analysis/m16_replay_1217.py:520).'],
             ['intrabar tie', 'stop fills first, flagged "amb" and counted.'],
             ['gaps', 'if a bar opens beyond the level the fill is the open, flagged "gap".'],
             ['sizing', 'Rs2,50,000 notional per trade (Rs50,000 × 5). Size never changes, so rupee '
                        'risk varies with stop width — shown per trade as risk Rs.'],
             ['risk cap', 'risk_pct > 2% → not entered, counted in the funnel.'],
             ['statistics', 'paired ΔR, day-clustered CI, DECIDED / LEANING / UNDECIDED verdicts, '
                            'plateau and parsimony guards.']]
    rules += [['per-trade column', 'SL A / SL C / SL B are the three stop PRICES (candle, wick, '
                                  'swing); SL is the chosen plan stop after any absorption widening '
                                  '(wN on the Qty cell); T1 is the fixed 1:2 target price, identical '
                                  'under all six plans; Risk is the rupee amount from Entry to that '
                                  'final SL; Exit/Exit t/AvgExit/P&L/R/Net are the EMA9 book.'],
              ['exit line', 'the second line of every trade prices all four rules independently — '
                            'price @ time · trigger · R · rupees, green when that rule made money, '
                            'red when it lost. ◂ booked marks the rule the columns above use.'],
              ['Mover / Also', 'Mover is the movers-list rank of N at the alert, "blk" = suppressed by '
                               'the gate. Also names a twin stream that alerted the same candle.'],
              ['colour', 'green = profit on that rule or that column, red = loss. Costs are shown '
                         'unsigned-negative because they always reduce P&L.']]
    story.append(tbl([[a, Paragraph(b, tiny)] for a, b in rules], [26 * mm, 220 * mm]))
    story.append(Spacer(1, 4))
    n_blocked = funnel.get('excluded:movers_blocked',
                           sum(1 for t in trades if t['blocked']))
    mismatches = [t for t in trades if t['price_mismatch']]
    if mismatches:
        mismatch_text = '; '.join(
            f'{t["symbol"]}: entry Rs{t["px"]:.2f} vs saved candle close '
            f'Rs{t.get("bar_close", 0):.2f}' for t in mismatches
        )
        price_note = (f'{len(mismatches)} of {n} rows differ from the saved M16 candle close by '
                      f'more than Rs0.01 — {mismatch_text}. The source entry price is retained; '
                      f'neither source is overwritten.')
    else:
        price_note = (f'All {n} eligible rows agree with the saved M16 candle close within Rs0.01. '
                      'No price discrepancy is hidden.')
    snapshots = state.get('sector_snapshots') or []
    snapshot_note = (f'read from sector_snapshots at or before the entry bar; {len(snapshots)} '
                     'snapshots are available' if snapshots else
                     'no sector_snapshots are present; persistence is unknown, not zero')
    if recorded_mode:
        m6_quality_note = (
            f'{funnel.get("m6_simulated", 0)} recorded eligible; '
            f'{funnel.get("m6_recorded_only", 0)} audit-only in the §11 roster; '
            f'{funnel.get("m6_delivery_unknown", 0)} delivery unknown; '
            f'{funnel.get("m6_confirmed_sent", 0)} confirmed sent; no invented P&L'
        )
        delivery_m6_note = (
            f'Recorded CHoCH performance uses ledger entries; '
            f'{funnel.get("m6_recorded_performance", 0)} performance rows lack confirmed sent '
            'evidence and remain labelled unknown or failed. '
        )
        delivery_rule_note = (
            'M16 delivery is read from per-destination deliveries, never from emit-time flags or '
            'outbox status. M6 recorded mode preserves delivery provenance separately from P&L; '
            'an :ENTRY marker is not a send result.'
        )
        delivery_evidence_note = (
            'per-destination outbox deliveries are used for M16; recorded M6 CHoCH uses the '
            'path=choch ledger entry for historical performance eligibility, with delivery '
            'provenance shown separately. '
        )
    elif has_m6:
        m6_quality_note = (
            f'{funnel.get("m6_simulated", 0)} eligible; '
            f'{funnel.get("m6_recorded_only", 0)} audit-only in the §11 roster; '
            f'{funnel.get("m6_delivery_unknown", 0)} delivery unknown; no invented P&L'
        )
        delivery_m6_note = (
            'M6 CHoCH entries without explicit delivery evidence remain unknown and are audit-only. '
        )
        delivery_rule_note = (
            'Delivery is read from per-destination deliveries, never from emit-time flags, '
            'outbox status, or an M6 :ENTRY marker.'
        )
        delivery_evidence_note = (
            'per-destination outbox deliveries are used for M16; M6 requires the same explicit '
            'evidence. '
        )
    else:
        m6_quality_note = 'not supplied; CHoCH has no eligible rows in this M16-only build'
        delivery_m6_note = 'No M6 delivery claim is made. '
        delivery_rule_note = 'No M6 delivery status is inferred.'
        delivery_evidence_note = 'No M6 state was supplied. '
    story.append(Paragraph('13 · Data quality', h2))
    dq = [['item', 'status'],
          ['sessions', f'{len(dates)} ({", ".join(dates)}) — a verdict needs 20+ sessions, about '
                       f'6–10 weeks once day clustering is accounted for (spec §12)'],
          ['sample size', f'{n} eligible stream rows resolve to {funnel.get("unique_entries", n)} '
                          f'distinct entry candles and {funnel.get("entry_times", 0)} distinct '
                          f'entry times after once-only ownership. Entry times are a clustering '
                          f'diagnostic, not a claim of statistically independent bets; one session is '
                          f'still the whole sample. {funnel.get("m6_recorded_only", 0)} audit-only '
                          f'M6 entries are excluded from P&L.'],
          ['delivery', f'{delivery_alerts} M16 alerts have per-destination delivery evidence; '
                       f'{m16_delivered_count} eligible M16 rows are confirmed sent and '
                       f'{len(not_traded)} delivered alerts did not become eligible entries (listed '
                       f'by reason on page 11). {funnel.get("excluded:not_alerted", 0)} candidates '
                       f'failed alert/outbox checks and {n_blocked} were movers-blocked at emit; '
                       f'they are not in the performance book. ' + delivery_m6_note +
                       delivery_rule_note],
          ['persistence', snapshot_note],
          ['OI / RVOL', 'edge_latest is a per-symbol latest snapshot, so it can post-date a 09:45 entry '
                        '— treat as context, not a gate'],
          ['M6 CHoCH', m6_quality_note],
          ['entry price', price_note],
          ['window', f'{len(dates)} recorded session(s): {", ".join(dates)}. No cross-session '
                     'verdict is made; this PDF is rendered from the supplied state, not hand-edited'],
          ['delivery evidence', delivery_evidence_note +
                                (f'{funnel.get("m6_delivery_unknown", 0)} supplied M6 entries have '
                                 'no per-chat delivery record' if has_m6 else
                                 'no M6 state was supplied')],
          ['source files', 'this PDF is rendered from the supplied M16/M6 state JSON files; '
                           'the report path writes no live ledger and sends no notification']]
    story.append(tbl([[a, Paragraph(b, tiny)] for a, b in dq], [30 * mm, 216 * mm]))

    # ================= final page: all five streams, side by side =================
    story.append(PageBreak())
    story.append(Paragraph('14 · All five streams — eligible F&O performance'
                           + (' (CHoCH audit-only)' if has_m6 and not funnel.get('m6_simulated', 0) else ''), h2))
    if recorded_mode:
        final_intro = (
            'This page answers one question: which stream did best on the eligible tape. M16 rows '
            'are delivery-proven; CHoCH rows are historical recorded-ledger performance, with '
            'unknown/failed delivery kept as provenance rather than presented as sent. Every stream '
            'uses the same plan, 1:2 target, four exits and Rs2,50,000 notional net of the same '
            'charges. Excluded signals are not silently treated as zero-performance trades.'
        )
    else:
        final_intro = (
            'This page answers one question: which stream did best on the eligible tape. Every stream is '
            'measured on every eligible F&O entry, under the same plan, the same 1:2 target, '
            'the same four exits and the same Rs2,50,000 notional net of the same charges. Only the '
            'stream changes; excluded signals are not silently treated as zero-performance trades.'
        )
    story.append(Paragraph(final_intro, lab))

    sc = []
    for sname in order:
        sub = [t for t in trades if t['stream'] == sname and HEAD in t['plans']]
        if not sub:
            sc.append({'name': sname, 'n': 0})
            continue
        rule_net = {}
        for rule in ('SL', 'T1', 'EMA9', 'EOD'):
            gg = cc = 0.0
            for t in sub:
                o = t['plans'][HEAD][rule]
                sg_ = 1 if t['side'] == 'BUY' else -1
                gg += sg_ * t['qty'] * (o['px'] - t['px'])
                cc += friction(t['qty'], t['px'], o['px'])
            rule_net[rule] = gg - cc
        g_ = c_ = 0.0
        rl, wn = [], net_wins(sub, HEAD)
        for t in sub:
            ex = t['plans'][HEAD]['EMA9']
            sg_ = 1 if t['side'] == 'BUY' else -1
            gg = sg_ * t['qty'] * (ex['px'] - t['px'])
            cc = friction(t['qty'], t['px'], ex['px'])
            g_ += gg
            c_ += cc
            rl.append(ex['r'])
        br = max(rule_net, key=rule_net.get)
        sc.append({'name': sname, 'n': len(sub), 'gross': g_, 'cost': c_, 'net': g_ - c_,
                   'mean': st.mean(rl), 'win': wn, 'ring': ci95(rl), 'best': br,
                   'bestnet': rule_net[br], 'rule_net': rule_net,
                   'shared': sum(1 for t in sub if t['shared'])})

    live = [x for x in sc if x['n']]
    # Audit-only ledger rows do not by themselves make the eligible CHoCH
    # simulator sample partial.  In recorded mode, rank the valid eligible
    # candidates and disclose the separate audit roster; in legacy mode, an
    # eligible count below the simulator-candidate count remains partial.
    choch_partial = bool(
        has_m6 and funnel.get('m6_simulated', 0) < funnel.get('m6_simulated_candidates', 0)
    )
    rankable = [x for x in live if x['name'] != 'CHoCH' or not choch_partial]
    by_net = sorted(rankable, key=lambda x: -x['net'])
    by_r = sorted(rankable, key=lambda x: -x['mean'])
    rank_net = {x['name']: i + 1 for i, x in enumerate(by_net)}
    rank_r = {x['name']: i + 1 for i, x in enumerate(by_r)}

    if recorded_mode:
        final_scope = (
            f'All totals below use eligible F&O performance rows: {n} rows across '
            f'{funnel.get("unique_entries", n)} distinct candles. M16 rows are delivery-proven; '
            f'CHoCH contributes {funnel.get("m6_simulated", 0)} recorded ledger rows '
            f'({funnel.get("m6_confirmed_sent", 0)} confirmed sent) and '
            f'{funnel.get("m6_recorded_only", 0)} audit-only invalid rows with no P&L. '
            + ('CHoCH is partial and is not ranked. ' if choch_partial else 'CHoCH is ranked on its '
               'valid recorded simulator candidates. ')
            + f'{cross_overlap_note}; the pooled STOP book counts a shared candle once.'
        )
    elif has_m6:
        final_scope = (
            f'All totals below use eligible F&O rows only: {n} rows across '
            f'{funnel.get("unique_entries", n)} distinct candles. CHoCH has '
            f'{funnel.get("m6_simulated", 0)} eligible rows and '
            f'{funnel.get("m6_recorded_only", 0)} audit-only entries with no P&L'
            + ('; CHoCH is partial and is not ranked. ' if choch_partial else '. ')
            + f'{cross_overlap_note}; the pooled STOP book counts a shared candle once.'
        )
    else:
        final_scope = (
            f'All totals below use eligible F&O M16 rows only: {n} rows across '
            f'{funnel.get("unique_entries", n)} distinct candles. No M6 state was supplied, so CHoCH '
            f'has no eligible rows and is not ranked. The pullback books retain their overlap tags.'
        )
    story.append(Paragraph(final_scope, lab2))
    story.append(Spacer(1, 3))

    rows = [['stream', 'NET rank', 'R rank', 'entries', 'gross Rs', 'costs Rs', 'NET Rs',
             'net/entry', 'mean R', '95% CI', 'win%', 'best exit',
             'best NET', 'shared']]
    style_sc = []
    for x in sc:
        if not x['n']:
            rows.append([x['name'], '—', '—', '0', '—', '—', '—', '—', '—', '—', '—', '—', '—', '—'])
            continue
        entry_count = (
            (f'{x["n"]} recorded +{funnel.get("m6_recorded_only", 0)} audit-only'
             if recorded_mode else
             f'{x["n"]} eligible +{funnel.get("m6_recorded_only", 0)} audit-only')
            if x['name'] == 'CHoCH' else str(x['n'])
        )
        ranks = (('partial', 'partial') if x['name'] == 'CHoCH' and choch_partial else
                 (f'#{rank_net[x["name"]]}', f'#{rank_r[x["name"]]}'))
        rows.append([x['name'], ranks[0], ranks[1], entry_count,
                     f'{x["gross"]:,.0f}', f'-{x["cost"]:,.0f}', f'{x["net"]:,.0f}',
                     f'{x["net"] / x["n"]:,.0f}', f'{x["mean"]:+.2f}R',
                     f'{x["mean"] - x["ring"]:+.2f} to {x["mean"] + x["ring"]:+.2f}',
                     f'{100 * x["win"] / x["n"]:.0f}%', x['best'], f'{x["bestnet"]:,.0f}',
                     str(x['shared'])])
        i = len(rows) - 1
        style_sc += [('TEXTCOLOR', (6, i), (6, i), GRN if x['net'] > 0 else RED),
                     ('TEXTCOLOR', (7, i), (7, i), GRN if x['net'] > 0 else RED),
                     ('TEXTCOLOR', (8, i), (8, i), GRN if x['mean'] > 0 else RED),
                     ('TEXTCOLOR', (12, i), (12, i), GRN if x['bestnet'] > 0 else RED),
                     ('BACKGROUND', (0, i), (-1, i), GRNBG if x['net'] > 0 else red)]
    story.append(tbl(rows, [23 * mm, 13 * mm, 15 * mm, 32 * mm, 19 * mm, 18 * mm, 19 * mm,
                            18 * mm, 20 * mm, 29 * mm, 12 * mm, 17 * mm, 20 * mm, 15 * mm],
                     fs=6.4, style=style_sc))
    story.append(Spacer(1, 4))

    # Once-only pooled statistics are separate from every individual stream book.
    pooled_net = sum(net_rupees(t, HEAD) for t in owner_trades)
    pooled_r = agg(owner_trades, HEAD)
    pooled_mean = st.mean(pooled_r) if pooled_r else 0.0
    story.append(Paragraph(
        f'<b>Pooled once-only check:</b> {len(owner_trades)} owned candles, mean '
        f'{pooled_mean:+.2f}R, NET Rs {pooled_net:,.0f} under {HEAD}/EMA9. '
        f'This is not an extra stream and must not be added to the five stream totals. '
        + (f'{cross_overlap_note}; pooled ownership assigns the shared candle once.'
           if has_m6 else 'No M6 CHoCH row is present in this M16-only build.'),
        lab2))
    story.append(Spacer(1, 3))

    # the same five streams against all four exits, so "best stream" is not an artefact of one rule
    story.append(Paragraph('Every stream against every exit rule — NET Rs on the same entries', h2s))
    mx = [['stream', 'SL', 'T1 1:2', 'EMA9 (booked)', 'EOD']]
    style_mx = []
    for x in sc:
        if not x['n']:
            mx.append([x['name'], '—', '—', '—', '—'])
            continue
        row = [x['name']]
        for rule in ('SL', 'T1', 'EMA9', 'EOD'):
            row.append(f'{x["rule_net"][rule]:,.0f}')
        mx.append(row)
        i = len(mx) - 1
        for j, rule in enumerate(('SL', 'T1', 'EMA9', 'EOD')):
            style_mx += [('TEXTCOLOR', (j + 1, i), (j + 1, i),
                          GRN if x['rule_net'][rule] > 0 else RED)]
        style_mx += [('BACKGROUND', (3, i), (3, i), colors.HexColor('#e0f2fe'))]
    story.append(tbl(mx, [60 * mm, 45 * mm, 45 * mm, 45 * mm, 45 * mm], fs=7, style=style_mx))
    story.append(Spacer(1, 4))

    pb_shared = next((x.get('shared', 0) for x in sc if x['name'] == 'PB_EMA'), 0)
    if by_net and by_r:
        best_n, best_r = by_net[0], by_r[0]
        agree = best_n['name'] == best_r['name']
        story.append(Paragraph(
            '<b>Read this as a description of one session, not a verdict.</b> ', lab2))
        story.append(Paragraph(
            'By <b>NET rupees</b> the order is '
            + ' · '.join(f'{i + 1}. {x["name"]} {x["net"]:+,.0f}' for i, x in enumerate(by_net))
            + '.  By <b>mean R</b> the order is '
            + ' · '.join(f'{i + 1}. {x["name"]} {x["mean"]:+.2f}' for i, x in enumerate(by_r))
            + ('.  CHoCH is omitted from these orders because its sample is partial. '
               if choch_partial else '. ')
            + ('Both orders put the same stream first, which is the only agreement that would matter '
               'if the sample were big enough.' if agree else
               'The two orders disagree, which is exactly why neither is called "best" yet.'), small))
    else:
        story.append(Paragraph(
            '<b>No stream ranking is available.</b> There are no eligible rows in a rankable stream; '
            'this is not a zero-performance result.', small))
    story.append(Spacer(1, 3))
    story.append(Paragraph(
        f'<b>Why this cannot decide anything yet.</b> The tape is one session. The '
        f'{n} rows resolve to {funnel.get("unique_entries", n)} distinct entry candles and '
        f'{funnel.get("entry_times", 0)} distinct entry times after once-only ownership, so the '
        f'sample is not {n} independent bets; the intervals above are within-day and understated. '
        + (f'PB_EMA and 3DIP share {pb_shared} eligible candles, so their books overlap.'
           if pb_shared else
           'The eligible pullback books have no shared candles on this tape, so no cross-stream '
           'overlap adjustment is needed.')
        + f' The verdict stays <b>UNDECIDED</b> until the day-clustered CI separates from zero and '
        f'the sign holds on most days (spec §12).', lab))

    doc.build(story)
    return out_path


def main(argv):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('state', nargs='?', default='/tmp/state29eod.json',
                        help='M16 state JSON containing events and audit_bars')
    parser.add_argument('output', nargs='?', default='reports/M16/paper_trades_compare_SAMPLE.pdf',
                        help='destination PDF')
    parser.add_argument('--m6-state', default=None,
                        help='optional M6 state JSON; adds path=choch ledger entries')
    parser.add_argument('--fno-universe', default=str(DEFAULT_FNO_UNIVERSE),
                        help='CSV containing the explicit F&O eligibility universe')
    parser.add_argument('--include-recorded', '--include-recorded-choch',
                        dest='include_recorded', action='store_true',
                        help='historical M6 CHoCH mode: allow ledger entries without sent evidence; '
                             'preserve delivery provenance and all simulation guards')
    args = parser.parse_args(argv[1:])
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.state) as fh:
        state = json.load(fh)
    m6_state = None
    if args.m6_state:
        with open(args.m6_state) as fh:
            m6_state = json.load(fh)
    trades, funnel, recorded = build_report_trades(
        state, m6_state, fno_universe=args.fno_universe,
        include_recorded=args.include_recorded)
    try:
        sha = subprocess.check_output(['git', 'rev-parse', '--short', 'HEAD'], text=True).strip()
    except Exception:
        sha = 'unknown'
    render(trades, funnel, state, out, sha, recorded_only=recorded)
    print(f'{out}  {len(trades)} eligible rows  {len(recorded)} M6 audit-only  '
          f'funnel {dict(funnel)}  sha {sha}')


if __name__ == '__main__':
    main(sys.argv)
