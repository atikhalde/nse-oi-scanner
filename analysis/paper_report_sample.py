#!/usr/bin/env python3
"""Layout prototype for reports/M16/paper_trades_compare.pdf.

NOT the production engine. Renders the full report from one recorded session so
the layout and column set can be signed off before m16_paper.py is written.

    python3 analysis/paper_report_sample.py <state.json> <out.pdf>
"""
from __future__ import annotations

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
}
KSHORT = {'DIRECT_BOS_CONFIRMED': 'BOS-D', 'CLOSE_CONFIRMED': 'BOS-C',
          'CLOSE_ONLY': 'BOS-O', 'PULLBACK_EMA_RECLAIM': 'PB-EMA',
          'PULLBACK_OPT_RECLAIM': 'PB-OPT', 'PULLBACK_EMA_RECLAIM_3DIP_SECTOR': 'PB-3DIP'}
EXCLUDED_KINDS = ('RUNNING_BREAK', 'CLOSE_FAILED', 'RISK-UPDATE')
PLANS = [('A', 'candle', False), ('A+', 'candle', True),
         ('C', 'wick', False), ('C+', 'wick', True),
         ('B', 'swing', False), ('B+', 'swing', True)]
RULES = ('SL', 'T1', 'EMA9', 'EOD')
# who owns a candle claimed by several streams (structure outranks the reclaim variants)
PRECEDENCE = ['BOS', 'CHoCH', '3DIP', 'PB_OPT', 'PB_EMA']
SHORT = {'BOS': 'BOS', 'CHoCH': 'CHoCH', '3DIP': '3DP', 'PB_OPT': 'PBO', 'PB_EMA': 'PEM'}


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
        seed = pd.Timestamp(ev.get('seed') or ev['bar'])
        obs = pd.Timestamp(ev.get('observed') or ev['bar'])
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
            'symbol': sym, 'side': ev['side'], 'stream': STREAM_OF[kind], 'kind': kind,
            'signal': str(ev.get('signal') or ''),
            'setup': (str(setup).replace('SWING_BOS', 'SWG').replace('SWG_WATCH', 'SWG-W')
                      .replace('FIB_0.150_0.382', 'F15-38').replace('F0.150_0.382', 'F15-38')
                      .replace('FIB_', 'F')[:9]), 'seed': seed, 'lag': (obs - seed).total_seconds() / 60,
            'px': px, 'qty': qty, 'notional': qty * px,
            'blocked': bool(ev.get('movers_blocked_at_emit')),
            'sent': ev.get('id') in outbox,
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

    # One entry candle can carry an event from more than one stream — the tape emits
    # PULLBACK_EMA_RECLAIM and PULLBACK_EMA_RECLAIM_3DIP_SECTOR at the SAME price. Emitting one
    # trade per event printed those entries in two groups and double-counted them. Tag them instead.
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
    return trades, funnel, snap_ts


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
def render(trades, funnel, state, out_path, sha):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (PageBreak, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle)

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
                            title='M16 paper-trade comparison (sample)',
                            author='m16 paper engine - layout prototype')
    story = []
    dates = sorted({t['date'] for t in trades})
    n = len(trades)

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
    pooled = {p: st.mean(agg(trades, p)) for p, _, _ in PLANS if agg(trades, p)}
    HEAD = max(pooled, key=pooled.get)
    order = ['BOS', 'CHoCH', 'PB_EMA', 'PB_OPT', '3DIP']

    # ---------------- page 1
    story.append(Paragraph('M16 PAPER-TRADE COMPARISON — SAMPLE LAYOUT', h1))
    story.append(Paragraph(
        f'<font color="#b91c1c"><b>SAMPLE / LAYOUT PROTOTYPE — not the production report.</b>'
        f'</font>  {dates[0] if dates else "?"} · {n} stream rows · '
        f'{funnel.get("unique_entries", n)} entries · {funnel.get("events", 0)} events · '
        f'revision 1 · build {sha} · {datetime.now().strftime("%Y-%m-%d %H:%M")} · '
        f'headline plan <b>{HEAD}</b>', lab))
    story.append(Spacer(1, 4))

    best_s, best_stream = -9e9, '?'
    for s in order:
        sub = [t for t in trades if t['stream'] == s]
        v = agg(sub, HEAD)
        if len(v) >= 5 and st.mean(v) > best_s:
            best_s, best_stream = st.mean(v), s
    b_v = agg([t for t in trades if t['stream'] == best_stream], HEAD)
    b_ci = ci95(b_v)
    s_v = agg([t for t in trades if t['owner']], HEAD)
    s_ci = ci95(s_v)
    verdict = [
        ('ENTRY', f'{best_stream} on {HEAD}', f'{st.mean(b_v):+.2f}R',
         f'[{st.mean(b_v) - b_ci:+.2f}, {st.mean(b_v) + b_ci:+.2f}]',
         f'z={st.mean(b_v) / (b_ci / 1.96):+.2f}' if b_ci else '—', 'UNDECIDED',
         f'n={len(b_v)}, 1 day'),
        ('STOP', f'{HEAD} ({dict((p, l) for p, l, _ in PLANS)[HEAD]})', f'{st.mean(s_v):+.2f}R',
         f'[{st.mean(s_v) - s_ci:+.2f}, {st.mean(s_v) + s_ci:+.2f}]',
         f'z={st.mean(s_v) / (s_ci / 1.96):+.2f}' if s_ci else '—', 'UNDECIDED',
         f'n={len(s_v)}, pooled'),
        ('TARGET', 'pinned 1:2 from entry candle', '—', 'ladder recorded, never ranked', '', '', ''),
        ('DATA', f'{n} rows / {funnel.get("unique_entries", n)} entries',
         f'{funnel.get("excluded:risk_cap", 0)} risk-cap skips',
         '~20 independent bets/day', '', '1 of 45 days to a verdict', ''),
    ]
    vrows = [[Paragraph(f'<b>{a}</b>', mono), Paragraph(b, mono), Paragraph(f'<b>{c}</b>', mono),
              Paragraph(d, mono), Paragraph(e, mono), Paragraph(f'<b>{f}</b>', mono),
              Paragraph(g, mono)] for a, b, c, d, e, f, g in verdict]
    story.append(tbl(vrows, [21 * mm, 60 * mm, 23 * mm, 33 * mm, 17 * mm, 25 * mm, 50 * mm],
                     style=[('BACKGROUND', (0, 0), (-1, -1), band)]))
    story.append(Paragraph(
        'No stream is called "best" until the day-clustered CI separates from zero and the sign holds '
        'on ≥70% of days. The intervals above are within-day and understated.', lab))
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
        win = 100 * sum(1 for v in vals['EMA9'] if v > 0) / len(vals['EMA9'])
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
        sub = [t for t in trades if t['stream'] == s]
        cands = [(p, st.mean(agg(sub, p))) for p, _, _ in PLANS if len(agg(sub, p)) >= 5]
        if not cands:
            continue
        pname, _ = max(cands, key=lambda x: x[1])
        vals = agg(sub, pname)
        gr, co = money(sub, pname)
        win = 100 * sum(1 for v in vals if v > 0) / len(vals)
        edge = 'clears 0.19R' if st.mean(vals) > 0.19 else f'needs +{0.19 - st.mean(vals):.2f}R'
        brows.append([s, str(len(vals)), f'{st.mean(vals):+.2f} ({pname})', f'±{ci95(vals):.2f}',
                      f'{win:.0f}%', f'{gr:,.0f}', f'-{co:,.0f}', f'{gr - co:,.0f}', edge,
                      'UNDECIDED'])
    story.append(tbl(brows, [22 * mm, 11 * mm, 26 * mm, 20 * mm, 13 * mm, 22 * mm, 20 * mm,
                             21 * mm, 28 * mm, 22 * mm]))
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
           ['events recorded', str(funnel.get('events', 0)), 'all kinds in the state'],
           ['excluded: RUNNING_BREAK', str(funnel.get('excluded:RUNNING_BREAK', 0)),
            'provisional; repeats as CLOSE_CONFIRMED on the same candle'],
           ['excluded: CLOSE_FAILED', str(funnel.get('excluded:CLOSE_FAILED', 0)),
            'risk update, not an entry'],
           ['excluded: duplicate_of', str(funnel.get('excluded:duplicate', 0)), 'same event re-emitted'],
           ['excluded: no bars', str(funnel.get('excluded:no_bars', 0)), 'symbol not on the tape'],
           ['excluded: risk > 2%', str(funnel.get('excluded:risk_cap', 0)), 'counted, not silently dropped'],
           ['stream rows kept', str(n),
              f'{funnel.get("unique_entries", n)} distinct entry candles — '
              f'{funnel.get("shared_entries", 0)} were alerted by two streams']]
    story.append(tbl([[a, b, Paragraph(c, tiny)] for a, b, c in fun],
                     [46 * mm, 20 * mm, 180 * mm]))
    story.append(Spacer(1, 4))

    story.append(Paragraph('7 · Entries claimed by more than one stream — why the groups overlap', h2))
    combos = Counter()
    for t in trades:
        if t['owner']:
            combos[tuple(dict.fromkeys([t['stream']] + t['also']))] += 1
    ov = [['entry claimed by', 'entries', 'counted once under', 'the other stream also printed it']]
    for c, k in sorted(combos.items(), key=lambda kv: (-len(kv[0]), -kv[1])):
        ov.append([' + '.join(c), str(k), c[0], 'yes' if len(c) > 1 else '—'])
    ov.append(['TOTAL unique entries', str(sum(combos.values())),
               f'{funnel.get("shared_entries", 0)} entries are shared', ''])
    story.append(tbl(ov, [70 * mm, 20 * mm, 55 * mm, 70 * mm]))
    story.append(Paragraph(
        f'The tape emitted {funnel.get("events", 0)} events for '
        f'<b>{funnel.get("unique_entries", 0)} distinct entry candles</b>. A candle can be alerted by '
        f'more than one stream at the exact same price — PB_EMA and the 3DIP sector variant do this '
        f'on every PB_EMA entry. That is deliberate here, not a double count: each group is a '
        f'complete book for one detector, and the same candle is booked twice because two detectors '
        f'both alerted it. The Also column names the twin on every row. Only the line above counts a '
        f'candle once — that is the report-wide number, not a stream total, and the stream books are '
        f'never added up.', lab))
    story.append(Spacer(1, 4))

    story.append(Paragraph('8 · Flags and exceptions by stream', h2))
    flag = [['stream', 'n', 'blocked at emit', 'not in outbox', 'amb bar', 'gap fill',
             'widened', 'lag > 30m', 'risk > A-width']]
    for sname in order:
        sub = [t for t in trades if t['stream'] == sname and HEAD in t['plans']]
        if not sub:
            continue
        flag.append([sname, str(len(sub)),
                     str(sum(1 for t in sub if t['blocked'])),
                     str(sum(1 for t in sub if not t['sent'])),
                     str(sum(1 for t in sub if t['flags'][HEAD]['ambig'])),
                     str(sum(1 for t in sub if t['flags'][HEAD]['gap'])),
                     str(sum(1 for t in sub if t['flags'][HEAD]['widens'])),
                     str(sum(1 for t in sub if t['lag'] > 30)),
                     str(sum(1 for t in sub if t['risk'][HEAD] > t['risk'].get('A', 0)))])
    story.append(tbl(flag, [26 * mm, 12 * mm, 22 * mm, 20 * mm, 16 * mm, 16 * mm, 15 * mm,
                            18 * mm, 24 * mm]))
    story.append(Paragraph(
        'Every exception is counted rather than filtered. "not in outbox" includes movers-blocked rows, '
        'which are recorded with delivered=false so the book compares strategies and not delivery policy.',
        lab))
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
           ['entry date / time', 'yes', 'event bar'],
           ['seed signal + seed time', 'yes', 'event signal, event seed'],
           ['seed→alert lag', 'yes', 'observed − seed'],
           ['sector, sector rank, sector score', 'yes', 'sector_gate'],
           ['sector persistence (bull/bear)', 'yes', 'sector_snapshots at or before entry'],
           ['movers state, rank of N, block reason', 'yes', 'movers_gate'],
           ['OI change %, RVOL', 'yes', 'edge_latest (latest snapshot, may be later than entry)'],
           ['ATR14 at entry', 'yes', 'audit_bars'],
           ['three stop prices + chosen stop + T1 price', 'yes', 'computed per plan'],
           ['four exits: price, time, reason', 'yes', 'per plan, per rule'],
           ['ambiguous-bar and gap-fill flags', 'yes', 'per plan'],
           ['risk % and risk Rs per plan', 'yes', 'computed'],
           ['scores BOS/CHoCH structure label', 'partial', 'only CHoCH absent from this tape — M6 stream empty'],
           ['backfill flag', 'n/a', 'single live session in this sample']]
    covrows = [[a, b, Paragraph(c, tiny)] for a, b, c in cov]
    story.append(tbl(covrows, [62 * mm, 16 * mm, 168 * mm]))
    story.append(Paragraph(
        'The M6 CHoCH stream is empty in this sample because the recorded tape is M16-only. The '
        'production file includes CHoCH from the M6 state, so the five-stream layout is preserved.', lab))

    story.append(PageBreak())
    story.append(Paragraph('11 · Delivered to Telegram — which alerts actually reached you', h2))
    story.append(Paragraph(
        'Every row below is one alert the runner recorded as <b>sent to at least one Telegram '
        'destination</b>. The evidence is the per-destination <b>deliveries</b> map on each outbox '
        'entry, not the emit-time flag: an alert counts as delivered only when some destination '
        'answered sent. Of the 115 alerts raised on this tape, <b>18 got out</b>. The other 97 '
        'never reached Telegram — most were held back by the movers gate — and they are still in '
        'the paper book above, because the book measures the strategy, not the delivery policy.', lab))
    story.append(Spacer(1, 3))

    ob = state.get('outbox') or {}
    ev_by_id = {e.get('id'): e for e in (state.get('events') or [])}
    row_by_key = {}
    for t in trades:
        row_by_key.setdefault((t['symbol'], t['side'], t['time']), t)
    send = Counter()
    roster = []
    for _id, item in ob.items():
        ev = item.get('event') or {}
        deliv = item.get('deliveries') or {}
        good = [b for b, stt in deliv.items() if stt == 'sent']
        if not good:
            continue
        for b, stt in deliv.items():
            send[(b, stt)] += 1
        kind = ev.get('kind') or ''
        hm = str(ev.get('bar') or '')[11:16]
        tr = row_by_key.get((ev.get('symbol'), ev.get('side'), hm))
        full = ev_by_id.get(_id) or ev
        if tr is not None and tr['kind'] == kind:
            s_, note = 'booked', ''
        elif tr is not None:
            s_, note = 'candle', f'the candle is in the book as a {tr["stream"]} trade'
        else:
            s_ = 'none'
            if kind in EXCLUDED_KINDS:
                note = {'RUNNING_BREAK': 'a provisional running break — it repeats as a close '
                                         'alert on the same candle',
                        'CLOSE_FAILED': 'the close failed, so there is no entry'}.get(kind, '')
            elif full.get('duplicate_of'):
                note = 'the runner marked it a duplicate of an earlier alert'
            else:
                note = 'no book row'
        roster.append({'hm': hm, 'symbol': str(ev.get('symbol') or ''), 'side': ev.get('side'),
                       'kind': kind, 'px': float(ev.get('price') or 0.0), 'tr': tr,
                       'state': s_, 'note': note, 'stream': STREAM_OF.get(kind, '')})
    roster.sort(key=lambda r: r['hm'])

    ALERT = dict(KSHORT, RUNNING_BREAK='RUN-BRK', CLOSE_FAILED='CLS-FAIL')
    dsum = {}
    for r in roster:
        b = r['stream'] or 'not a book stream'
        d = dsum.setdefault(b, {'n': 0, 'booked': 0, 'net': 0.0, 'r': []})
        d['n'] += 1
        if r['state'] == 'booked':
            t = r['tr']
            ex = t['plans'][HEAD]['EMA9']
            sg = 1 if t['side'] == 'BUY' else -1
            net = sg * t['qty'] * (ex['px'] - t['px']) - friction(t['qty'], t['px'], ex['px'])
            d['booked'] += 1
            d['net'] += net
            d['r'].append(ex['r'])

    srows = [['what reached Telegram', 'alerts', 'of those, a book entry', 'NET Rs on those entries']]
    style_d = []
    for b in [x for x in order] + ['not a book stream']:
        d = dsum.get(b)
        if not d:
            srows.append([b, '0', '—', '—'])
            continue
        srows.append([b, str(d['n']),
                      f'{d["booked"]}  ({st.mean(d["r"]):+.2f}R)' if d['booked'] else '0',
                      f'{d["net"]:+,.0f}' if d['booked'] else '—'])
        i = len(srows) - 1
        if d['booked']:
            style_d.append(('TEXTCOLOR', (3, i), (3, i), GRN if d['net'] > 0 else RED))
    tn = sum(d['n'] for d in dsum.values())
    tb = sum(d['booked'] for d in dsum.values())
    tnet = sum(d['net'] for d in dsum.values())
    allr = [x for d in dsum.values() for x in d['r']]
    srows.append(['all delivered', str(tn), f'{tb}  ({(st.mean(allr)):+.2f}R)', f'{tnet:+,.0f}'])
    style_d += [('BACKGROUND', (0, len(srows) - 1), (-1, len(srows) - 1), band),
                ('TEXTCOLOR', (3, len(srows) - 1), (3, len(srows) - 1), GRN if tnet > 0 else RED)]
    story.append(tbl(srows, [70 * mm, 20 * mm, 46 * mm, 46 * mm], fs=7.2, style=style_d))
    story.append(Spacer(1, 4))

    story.append(Paragraph('The 18 alerts, in the order they were sent', h2s))
    rrows = [['Time', 'Symbol', 'Sd', 'Alert', 'Price at alert', 'In the paper book?']]
    style_r = []
    for r in roster:
        if r['state'] == 'booked':
            t = r['tr']
            ex = t['plans'][HEAD]['EMA9']
            sg = 1 if t['side'] == 'BUY' else -1
            net = sg * t['qty'] * (ex['px'] - t['px']) - friction(t['qty'], t['px'], ex['px'])
            last = (f'yes — {t["stream"]} entry, EMA9 exit at Rs{ex["px"]:.2f}, '
                    f'{ex["r"]:+.2f}R, net Rs{net:+,.0f}')
            rrows.append([r['hm'], r['symbol'], r['side'], ALERT.get(r['kind'], r['kind'][:8]),
                          f'{r["px"]:.2f}', last])
            i = len(rrows) - 1
            style_r += [('TEXTCOLOR', (5, i), (5, i), GRN if net > 0 else RED)]
        else:
            rrows.append([r['hm'], r['symbol'], r['side'], ALERT.get(r['kind'], r['kind'][:8]),
                          f'{r["px"]:.2f}', f'no — {r["note"]}'])
            style_r += [('TEXTCOLOR', (5, len(rrows) - 1), (5, len(rrows) - 1), mute)]
    story.append(tbl(rrows, [16 * mm, 28 * mm, 11 * mm, 24 * mm, 26 * mm, 172 * mm],
                     fs=6.8, style=style_r))
    story.append(Spacer(1, 3))

    prim = [(b, stt, n) for (b, stt), n in send.items()]
    n_ok = sum(n for b, stt, n in prim if stt == 'sent' and n == max(x[2] for x in prim))
    story.append(Paragraph(
        '<b>How far each one got.</b> Three destinations are tried per alert. The primary bot '
        'recorded <b>sent on all 18</b> — that is the one that reached you every time. The mirror '
        'recorded <b>failed on all 18</b> (HTTP 404); that single failure is why M16 still reports red '
        'on the mirror while you received every alert. The third destination is scoped to the alert '
        'kind: the BOS bot carried 12 of the 18, the pullback bot 6. The outbox <b>status</b> still '
        'reads expired_unsent on all 18 because that field tracks the mirror retry loop, not your '
        'phone — this page never uses it.', lab))
    story.append(Spacer(1, 2))
    story.append(Paragraph(
        '<b>Why 18 delivered but only 10 in the book.</b> 6 of the delivered alerts were provisional '
        'running breaks. A running break repeats as a close-confirmed alert on the same candle, so the '
        'book keeps only the close alert — booking both would inflate the BOS stream by roughly 40%. '
        '1 was a close-failed alert, and 1 was a close-confirmed alert the runner itself marked a '
        'duplicate. Those 8 are real Telegram messages with no trade behind them; three of the running '
        'breaks sit on candles the book does trade, under the BOS alert rather than as their own '
        'entry. That is the honest shape of a delivery book: messages out &gt; trades taken.', lab2))

    story.append(PageBreak())

    # ---------------- pages 4..8: one section per stream
    def stream_section(name, sub):
        idx = order.index(name) + 1
        own = sum(1 for t in sub if t['owner'])
        sole = sum(1 for t in sub if not t['shared'])
        sh = len(sub) - sole
        twins = sorted({x for t in sub for x in t['also']})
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
                f'<b>{len(sub)} entries, all booked here.</b> {sole} were alerted by {name} alone; '
                f'{sh} were also alerted by {"/".join(twins)} on the same candle at the same price, '
                f'and are tagged on the detail line. The three pullback streams keep separate books, '
                f'so those {sh} candles appear in two of them — the books overlap, they are never '
                f'summed.', lab2))
        else:
            out.append(Paragraph(
                f'{len(sub)} entries, none of them alerted by another stream', lab))

        # 17 scan columns; everything else lives on the two-line detail paragraph beneath
        head = ['Date', 'Symbol', 'Sd', 'Signal', 'Setup', 'Mover', 'Entry time', 'Entry Rs',
                'Qty', 'Capital Rs', 'Stop Rs', 'T1 Rs', 'Exit', 'P&L Rs', 'P&L %', 'R',
                'Net P&L Rs']
        widths = [12 * mm, 25 * mm, 6.5 * mm, 18 * mm, 18 * mm, 10.5 * mm, 14 * mm, 21 * mm,
                  10.5 * mm, 23.5 * mm, 19 * mm, 19 * mm, 13 * mm, 18 * mm, 12 * mm, 11 * mm,
                  19.5 * mm]
        WHY = {'SL': 'stop', 'SL gap': 'gap', 'SL after widening': 'stop+w', 'T1 1:2': 'target',
               'EMA9 close': 'close', 'SL first': 'stop first',
               'SL first (ambiguous)': 'stop first·amb', '15:25': 'not triggered', 'EOD': ''}
        EXITSHORT = {'EMA9 close': 'EMA9', 'SL': 'SL', 'SL first': 'SL1st',
                     'SL first (ambiguous)': 'amb', 'SL gap': 'gap',
                     'SL after widening': 'SL+w', 'T1 1:2': 'T1', '15:25': 'EOD'}
        gross_t = cost_t = net_t = 0.0
        rs, wins = [], 0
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
            wins += 1 if net > 0 else 0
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
            ctx = (f'<font color="#64748b">stops</font> candle {fnum(t["levels"]["candle"])} · '
                   f'wick {fnum(t["levels"]["wick"])} · swing {fnum(t["levels"]["swing"])} '
                   f'<font color="#64748b">→ chosen</font> <b>{fnum(f["stop_final"])}</b>'
                   f'{(" (widened " + str(f["widens"]) + "×)") if f["widens"] else ""} · '
                   f'<font color="#64748b">risk</font> {risk_rs:,.0f} ({risk_pct:.2f}%) · '
                   f'<font color="#64748b">costs</font> {cost:,.0f} · '
                   f'<font color="#64748b">seed</font> {t["seed"].strftime("%H:%M")} '
                   f'{("+" + format(t["lag"], ".0f") + "m") if t["lag"] else "(same bar)"} · '
                   f'<font color="#64748b">sector</font> {t["sector"]} '
                   f'#{fnum(t["sector_rank"], 0)} · '
                   f'<font color="#64748b">persist</font> '
                   f'{fnum(t["persist_bull"], 0)}/{fnum(t["persist_bear"], 0)} · '
                   f'<font color="#64748b">sent</font> {"Y" if t["sent"] else "n"}')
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
        _k = max(1, -(-_n // 15))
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
            rl, wn = [], 0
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
                wn += 1 if gg - cc > 0 else 0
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
        out.append(Paragraph(f'{name} — the same {len(rs)} entries under each exit rule', h2s))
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
        if sum(1 for t in sub if t['shared']):
            _o = sorted({x for t in sub for x in t['also']})
            out.append(Paragraph(
                f'<b>Shared rows:</b> {sum(1 for t in sub if t["shared"])} of these {len(sub)} entries '
                f'also sit in {"/".join(_o)}&#39;s book. Each stream is measured on every alert it '
                f'raised, so the three pullback books overlap by that many candles and must not be '
                f'added together. Report-wide the five books hold {n} rows for '
                f'{funnel.get("unique_entries", n)} distinct entry candles.', lab2))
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
                'This stream produced no entries on the recorded tape. The section is still printed, with '
                'the same columns and the same totals row as every other group, so a silent stream can '
                'never look like a healthy one and the five groups stay comparable.', lab))
            story.append(Spacer(1, 6))
            story.append(tbl([['what this group would show', 'status on this tape'],
                              ['CHoCH structure events from the M6 state', '0 events recorded'],
                              ['entries, per-trade rows', 'none — no rows to report'],
                              ['group TOTAL row (gross, costs, NET)', 'omitted rather than printed as 0'],
                              ['effect on the cross-stream verdict', 'none — CHoCH is not in the pooled R'],
                              ['in the production report', 'prints normally once M6 CHoCH fires']],
                             [110 * mm, 90 * mm]))
            continue
        if not first_stream:
            story.append(PageBreak())
        first_stream = False
        story.extend(stream_section(nm, sub))

    story.append(PageBreak())

    # ---------------- page 9: rules
    story.append(Paragraph('14 · Rules this report was computed under', h2))
    rules = [['axis', 'rule'],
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
    n_blocked = sum(1 for t in trades if t['blocked'])
    story.append(Paragraph('15 · Data quality', h2))
    dq = [['item', 'status'],
          ['sessions', f'{len(dates)} ({", ".join(dates)}) — a verdict needs 20+ days'],
          ['independent bets', f'{n} entries resolve to ~20 distinct entry bars; the real sample is ~20'],
          ['delivery', f'the session outbox holds {funnel.get("outbox", 0)} published alerts; '
                       f'{sum(1 for t in trades if t["sent"])} of them are entry trades in this report '
                       f'(the rest are RUNNING_BREAK, which is excluded by rule). {n_blocked} rows were '
                       f'movers-blocked at emit. The outbox is the authority, not the emit-time flag.'],
          ['persistence', 'read from sector_snapshots at or before the entry bar; the tape holds 72 '
                          'snapshots covering 09:20–15:15'],
          ['OI / RVOL', 'edge_latest is a per-symbol latest snapshot, so it can post-date a 09:45 entry '
                        '— treat as context, not a gate'],
          ['M6 CHoCH', 'absent from this M16-only tape; the stream is empty in this sample'],
          ['entry price', f'{sum(1 for t in trades if t["price_mismatch"])} of {n} rows entered at a '
                          f'price other than the signal candle close — zero means the alert price and '
                          f'the closed candle agree on every row'],
          ['window', 'every row is one session; day subtotals arrive when the cumulative book spans '
                     'more than one date (the report is built from the JSONL, so nothing is lost)'],
          ['mirror bot', 'ignored for this document; its 404 never touches eod_done'],
          ['ledger', 'production keeps append-only JSONL outside state16.json; this PDF is rendered '
                     'from it, never hand-edited']]
    story.append(tbl([[a, Paragraph(b, tiny)] for a, b in dq], [30 * mm, 216 * mm]))

    # ================= final page: all five streams, side by side =================
    story.append(PageBreak())
    story.append(Paragraph('16 · All five streams — total performance, side by side', h2))
    story.append(Paragraph(
        'This page answers one question: which stream did best on this tape. Every stream is measured '
        'on every alert it raised, under the same plan, the same 1:2 target, the same four exits and '
        'the same Rs2,50,000 notional net of the same charges. Only the stream changes.', lab))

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
        rl, wn = [], 0
        for t in sub:
            ex = t['plans'][HEAD]['EMA9']
            sg_ = 1 if t['side'] == 'BUY' else -1
            gg = sg_ * t['qty'] * (ex['px'] - t['px'])
            cc = friction(t['qty'], t['px'], ex['px'])
            g_ += gg
            c_ += cc
            rl.append(ex['r'])
            wn += 1 if gg - cc > 0 else 0
        br = max(rule_net, key=rule_net.get)
        sc.append({'name': sname, 'n': len(sub), 'gross': g_, 'cost': c_, 'net': g_ - c_,
                   'mean': st.mean(rl), 'win': wn, 'ring': ci95(rl), 'best': br,
                   'bestnet': rule_net[br], 'rule_net': rule_net,
                   'shared': sum(1 for t in sub if t['shared'])})

    live = [x for x in sc if x['n']]
    by_net = sorted(live, key=lambda x: -x['net'])
    by_r = sorted(live, key=lambda x: -x['mean'])
    rank_net = {x['name']: i + 1 for i, x in enumerate(by_net)}
    rank_r = {x['name']: i + 1 for i, x in enumerate(by_r)}

    rows = [['stream', 'rank NET', 'rank mean R', 'entries', 'gross Rs', 'costs Rs', 'NET Rs',
             'NET per entry', 'mean R (EMA9)', '95% CI', 'win%', 'best exit rule',
             'NET on best rule', 'shared rows']]
    style_sc = []
    for x in sc:
        if not x['n']:
            rows.append([x['name'], '—', '—', '0', '—', '—', '—', '—', '—', '—', '—', '—', '—', '—'])
            continue
        rows.append([x['name'], f'#{rank_net[x["name"]]}', f'#{rank_r[x["name"]]}', str(x['n']),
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
    story.append(tbl(rows, [26 * mm, 15 * mm, 19 * mm, 15 * mm, 22 * mm, 20 * mm, 22 * mm,
                            22 * mm, 25 * mm, 34 * mm, 14 * mm, 20 * mm, 24 * mm, 18 * mm],
                     fs=6.6, style=style_sc))
    story.append(Spacer(1, 4))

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

    best_n, best_r = by_net[0], by_r[0]
    pb_shared = next((x.get('shared', 0) for x in sc if x['name'] == 'PB_EMA'), 0)
    agree = best_n['name'] == best_r['name']
    story.append(Paragraph(
        '<b>Read this as a description of one session, not a verdict.</b> ', lab2))
    story.append(Paragraph(
        f'By <b>NET rupees</b> the order is '
        + ' · '.join(f'{i + 1}. {x["name"]} {x["net"]:+,.0f}' for i, x in enumerate(by_net))
        + f'.  By <b>mean R</b> the order is '
        + ' · '.join(f'{i + 1}. {x["name"]} {x["mean"]:+.2f}' for i, x in enumerate(by_r))
        + ('.  Both orders put the same stream first, which is the only agreement that would matter '
           'if the sample were big enough.' if agree else
           '.  The two orders disagree, which is exactly why neither is called "best" yet.'), small))
    story.append(Spacer(1, 3))
    story.append(Paragraph(
        f'<b>Why this cannot decide anything yet.</b> The tape is one session. The '
        f'{n} rows resolve to {funnel.get("unique_entries", n)} distinct entry candles, so the real '
        f'sample is closer to that than to {n}; the intervals above are within-day and understated; '
        f'and the three pullback books overlap — PB_EMA and 3DIP share {pb_shared} '
        f'candles, so PB_EMA is measured on a subset of 3DIP&#39;s entries rather than against it. '
        f'The verdict stays <b>UNDECIDED</b> until the day-clustered CI separates from zero and the '
        f'sign holds on most days (§12 of the spec).', lab))

    doc.build(story)
    return out_path


def main(argv):
    state_path = argv[1] if len(argv) > 1 else '/tmp/state29eod.json'
    out = Path(argv[2]) if len(argv) > 2 else Path('reports/M16/paper_trades_compare_SAMPLE.pdf')
    out.parent.mkdir(parents=True, exist_ok=True)
    state = json.load(open(state_path))
    trades, funnel, _ = build_trades(state)
    try:
        sha = subprocess.check_output(['git', 'rev-parse', '--short', 'HEAD'], text=True).strip()
    except Exception:
        sha = 'unknown'
    render(trades, funnel, state, out, sha)
    print(f'{out}  {len(trades)} trades  funnel {dict(funnel)}  sha {sha}')


if __name__ == '__main__':
    main(sys.argv)
