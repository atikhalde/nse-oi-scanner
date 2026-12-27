"""Sector board for M16: context on every alert, optional hard gate.

`M16_SECTOR_MODE=advisory` (default) returns the sector's score, 15-minute
slope, rank and board breadth so the alert can print them; it never blocks a
send. `gate` restores the fail-closed persistence-only gate (score > 70 and a
top-3 rank, waiting for publication) exactly as it was.
"""
import math
from concurrent.futures import ThreadPoolExecutor
import pandas as pd


def stamp(t):
    t = pd.Timestamp(t)
    return t.tz_localize('Asia/Kolkata') if t.tzinfo is None else t.tz_convert('Asia/Kolkata')


SCORE_SLOPE_BARS = 3   # 15 minutes of 5m boards


def _context(snap, sec, key, now, eligible):
    """Score, rank, slope and board breadth for one sector on one board.

    The slope matters more than the level: on 2026-11-26/27 alerts whose home
    sector score had fallen 1-5 points in the previous 15 minutes went 0-for-7
    (mean -1.01%), while a score rising 1-5 points went 11-for-15 (mean +0.43%).
    A high, flat score is a sector whose move is already behind it.
    """
    if not snap or sec not in snap.get('sectors', {}):
        return {}
    metrics = snap['sectors'][sec]
    if key not in metrics:
        return {}
    score = float(metrics[key])
    ordered = sorted(snap['sectors'], key=lambda s: -float(snap['sectors'][s].get(key, 0.)))
    prior = None
    for i in range(len(eligible) - 1, -1, -1):
        if stamp(eligible[i]['close']) <= stamp(snap['close']) - pd.Timedelta(minutes=5 * SCORE_SLOPE_BARS):
            prior = eligible[i]
            break
    try:
        slope = round(score - float(prior['sectors'][sec][key]), 2) if prior and sec in prior['sectors'] else None
    except (KeyError, TypeError, ValueError):
        slope = None
    breadth = sum(1 for s in snap['sectors'] if float(snap['sectors'][s].get(key, 0.)) > 70)
    return dict(sector=sec, score=score, top3=ordered[:3], known_rank=ordered.index(sec) + 1,
                slope15=slope, boards_above70=breadth,
                close=snap['close'], observed=snap['observed'],
                board_age_seconds=round((stamp(now) - stamp(snap['close'])).total_seconds(), 1))


def decision(st, symbol, side, now):
    if not st.get('sector_gate_required'):
        return dict(status='disabled')
    import m6_runner as shared
    now = stamp(now)
    eligible = [s for s in st.get('sector_snapshots', [])
                if stamp(s['observed']) <= now and stamp(s['close']) <= now]
    if not eligible:
        return dict(status='unknown', reason='sector board unavailable')
    snap = max(eligible, key=lambda s: stamp(s['close']))
    sec = shared.SECTOR_OF.get(symbol)
    key = 'persist_bull' if side == 'BUY' else 'persist_bear'
    # Do not silently reuse an older candle once the next candle has closed.
    if stamp(snap['close']) != now.floor('5min') or stamp(snap['close']).date() != now.date():
        # The unpublished board is not a verdict, but the last one is still
        # useful context for an advisory label.
        return dict(status='unknown', reason='sector board stale',
                    **_context(snap, sec, key, now, eligible))
    if symbol in snap.get('dormant_members', []):
        return dict(status='unknown', reason='symbol feed dormant', sector=sec)
    metrics = snap['sectors'].get(sec)
    if not metrics:
        return dict(status='unknown', reason='home sector unavailable', sector=sec)
    evidence = _context(snap, sec, key, now, eligible)
    if not evidence:
        return dict(status='unknown', reason='home sector metrics unavailable', sector=sec)
    missing = snap.get('missing_sectors', [])
    evidence.update(missing_sectors=missing,
                    worst_rank=evidence['known_rank'] + len(missing))
    score, rank = evidence['score'], evidence['known_rank']
    if not math.isfinite(score) or score <= 70 or rank > 3:
        return dict(status='block', **evidence)
    if evidence['worst_rank'] > 3:
        return dict(status='unknown', reason='top-three rank uncertain with missing sector', **evidence)
    return dict(status='pass', **evidence)


# The 3-dip re-entry has its own sector contract.  It deliberately does not
# reuse decision(): that gate is the older top-3, strictly->70, current-board
# gate and must remain byte-for-byte compatible with the original alerts.
PULLBACK_ENTRY_RANK_MAX = 5
PULLBACK_ENTRY_SCORE_MIN = 70.0
# A board is useful only while it is a current five-minute publication.  Use
# the publication timestamp rather than the candle close: a board published a
# few seconds after a close is still fresh for that close's alert.  The
# boundary is inclusive (a 300-second-old publication is stale).
PULLBACK_ENTRY_BOARD_MAX_AGE_SECONDS = 300.0


def pullback_entry_decision(st, symbol, side, now):
    """Sector evidence for the additive 1--3 dip re-entry.

    This is intentionally *not* the legacy ``decision`` gate.  The replay for
    this rule reads the latest board that was fully published at the alert
    observation (``observed <= now``), including a just-published previous
    board when the current one is still in flight.  Future/unpublished boards
    are never used.  A board whose publication is at least five minutes old is
    stale and fails closed.  Missing home sectors, dormant feeds, and a rank
    that could be pushed outside the top five by missing sectors also fail
    closed.  The directional score is inclusive at 70, as requested; the old
    gate's strict ``>70`` is not changed.

    ``known_rank`` is the rank among the sectors present in the board.
    ``worst_rank`` conservatively adds every missing sector ahead of the home
    sector.  A known rank of five can therefore still be unknown when the
    board is incomplete; it is never silently treated as a pass.
    """
    empty = dict(status='unknown', sector=None, reason='sector board unavailable',
                 rule='PULLBACK_EMA_RECLAIM_3DIP_SECTOR')
    try:
        now = stamp(now)
    except (AttributeError, TypeError, ValueError):
        return empty
    if not isinstance(st, dict):
        return empty
    try:
        eligible = [s for s in (st.get('sector_snapshots') or [])
                    if stamp(s['observed']) <= now and stamp(s['close']) <= now
                    and stamp(s['close']).date() == now.date()]
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return empty
    if not eligible:
        return empty
    eligible.sort(key=lambda s: (stamp(s['close']), stamp(s['observed'])))
    snap = eligible[-1]
    import m6_runner as shared
    sec = shared.SECTOR_OF.get(symbol)
    # A tuple, rather than a set, also gives malformed unhashable sides a
    # fail-closed response instead of raising before the gate can record it.
    if side not in ('BUY', 'SELL'):
        return dict(empty, sector=sec, reason='invalid side')
    key = 'persist_bull' if side == 'BUY' else 'persist_bear'
    try:
        dormant = snap.get('dormant_members') or []
        if not isinstance(dormant, (list, tuple, set)):
            raise TypeError('invalid dormant member list')
        if symbol in dormant:
            return dict(empty, sector=sec, reason='symbol feed dormant')
        metrics = snap.get('sectors') or {}
        if (not isinstance(metrics, dict) or not sec or sec not in metrics
                or not isinstance(metrics[sec], dict) or key not in metrics[sec]):
            return dict(empty, sector=sec, reason='home sector metrics unavailable',
                        close=snap.get('close'), observed=snap.get('observed'))
        # _context ranks every sector.  Reject malformed or non-finite values
        # anywhere in that ranking, not just in the home sector, so NaN cannot
        # silently change a top-five position.
        for values in metrics.values():
            if not isinstance(values, dict):
                raise TypeError('invalid sector metrics')
            value = values.get(key)
            if value is not None and not math.isfinite(float(value)):
                raise ValueError('non-finite sector persistence')
    except (AttributeError, TypeError, ValueError, OverflowError):
        return dict(empty, sector=sec, reason='invalid sector board metrics',
                    close=snap.get('close'), observed=snap.get('observed'))
    try:
        evidence = _context(snap, sec, key, now, eligible)
        if not evidence:
            return dict(empty, sector=sec, reason='home sector metrics unavailable')
        score = float(evidence['score'])
        if not math.isfinite(score):
            return dict(empty, sector=sec, reason='non-finite sector persistence',
                        close=snap.get('close'), observed=snap.get('observed'))
        missing_value = snap.get('missing_sectors') or []
        if not isinstance(missing_value, (list, tuple, set)):
            raise TypeError('invalid missing sector list')
        missing = list(missing_value)
        evidence.update(missing_sectors=missing,
                        worst_rank=evidence['known_rank'] + len(missing),
                        publication_age_seconds=round(
                            (now-stamp(snap['observed'])).total_seconds(), 1),
                        rule='PULLBACK_EMA_RECLAIM_3DIP_SECTOR',
                        min_score=PULLBACK_ENTRY_SCORE_MIN,
                        max_rank=PULLBACK_ENTRY_RANK_MAX)
        publication_age = (now-stamp(snap['observed'])).total_seconds()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return dict(empty, sector=sec, reason='invalid sector board metrics')
    if publication_age >= PULLBACK_ENTRY_BOARD_MAX_AGE_SECONDS:
        return dict(status='unknown', reason='sector board stale', **evidence)
    rank = evidence['known_rank']
    if score < PULLBACK_ENTRY_SCORE_MIN or rank > PULLBACK_ENTRY_RANK_MAX:
        return dict(status='block', **evidence)
    if evidence['worst_rank'] > PULLBACK_ENTRY_RANK_MAX:
        return dict(status='unknown',
                    reason='top-five rank uncertain with missing sector', **evidence)
    return dict(status='pass', **evidence)



def fetch_members(members, now):
    """Explicit Yahoo-only basket feed: never calls the shared Dhan fallback."""
    import m6_runner as S
    import m16_transport
    m16_transport.install()
    def one(sym):
        return sym, S._prep(S.feeds.fetch_bars_yahoo(sym, rng='1d', timeout=(2, 3)))
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(one, members))


def warm(day):
    """Prime the dedicated process before the first session candle closes."""
    import m6_runner as S
    import m16_transport
    m16_transport.install()
    members = sorted({s for group in S.MEMBERS.values() for s in group})
    indices = list(S.FM.OFFICIAL_TICKERS.values())+[S.FM.NIFTY_TICKER, S.FM.VIX_TICKER]
    return S.preload(day, members, indices, log=lambda _: None)


def dormant_members(history, stale_days=7):
    """Identify stale/delisted universe entries whose local history trails peers."""
    dates = [pd.Timestamp(rec['last_day']).normalize()
             for rec in history.values() if rec.get('ok') and rec.get('last_day') is not None]
    if not dates:
        return set()
    latest = max(dates)
    return {sym for sym, rec in history.items()
            if rec.get('ok') and rec.get('last_day') is not None
            and (latest - pd.Timestamp(rec['last_day']).normalize()).days > stale_days}


_DORMANT_BASELINE_READY: set[tuple[str, str, tuple[str, ...]]] = set()


def refresh(now, shared_bars=None, prev_close=None):
    """Dedicated process: no M6 state, orders or Telegram functions called.

    `prev_close` is the session-frozen {symbol: close} baseline from the runner;
    without it a worker re-reading data/history mid-day would rank the own-bars
    movers and score the board against a different previous close.
    """
    import m6_runner as S
    import m16_transport
    m16_transport.install()
    now = stamp(now)
    if prev_close:
        S.set_frozen_prev_close(now.strftime('%Y-%m-%d'), prev_close)
    close = now.floor('5min')
    if close < now.normalize() + pd.Timedelta(hours=9, minutes=20):
        raise ValueError('first 5m session candle has not closed yet (09:20 IST)')
    today = now.strftime('%Y-%m-%d')
    target = (close-pd.Timedelta(minutes=5)).strftime('%H:%M')
    members = sorted({s for group in S.MEMBERS.values() for s in group})
    indices = list(S.FM.OFFICIAL_TICKERS.values())+[S.FM.NIFTY_TICKER, S.FM.VIX_TICKER]
    # Validate global/official index publication BEFORE fetching 60+ basket
    # equities, so an early pre-publication check never wastes stock quota.
    with ThreadPoolExecutor(max_workers=2) as pool:
        idx_job = pool.submit(S.fetch_indices, indices)
        warm_job = pool.submit(S.preload, today, members, indices, log=lambda _: None)
        idx = idx_job.result()
        _, history_count = warm_job.result()
    if history_count != len(set(indices)):
        raise ValueError('sector index warm-up history unavailable')
    def is_current(frame):
        frame = S._today_only(S._prep(frame), today)
        return S._has_bar(S._closed_bars(frame, close), target)

    # Shared NIFTY/VIX and official-index inputs remain mandatory. Never
    # allow a missing global input to change all sector scores silently.
    bad_indices = [name for name in indices if not is_current(idx.get(name))]
    if bad_indices:
        raise ValueError(f'sector board global/index inputs missing for {target}: '+', '.join(bad_indices))
    history = {sym: dict(S.symbol_history(sym, today)) for sym in members}
    dormant = dormant_members(history)
    for sym in dormant:
        history[sym]['ok'] = False
    for sec, group in S.MEMBERS.items():
        dropped = tuple(sorted(set(group) & dormant))
        if dropped and (sec, today, dropped) not in _DORMANT_BASELINE_READY:
            S._SYNTH_Y_CACHE.pop((sec, today), None)
            _DORMANT_BASELINE_READY.add((sec, today, dropped))
    active_members = [sym for sym in members if sym not in dormant]
    reusable = {sym: shared_bars[sym] for sym in active_members
                if shared_bars and sym in shared_bars and is_current(shared_bars[sym])}
    needed = [sym for sym in active_members if sym not in reusable]
    fetched = fetch_members(needed, now) if needed else {}
    bars = {**fetched, **reusable}
    missing_members = [sym for sym in active_members if not is_current(bars.get(sym)) or not history[sym].get('ok')]
    missing_sectors = sorted(
        sec for sec, group in S.MEMBERS.items()
        if not (set(group) - dormant) or ((set(group) - dormant) & set(missing_members))
    )
    # Exclude the ENTIRE affected basket when an active member is missing.
    # decision() bounds that unknown rank via worst_rank = rank + len(missing).
    safe_bars = {sym: frame for sym, frame in bars.items()
                 if S.SECTOR_OF.get(sym) not in missing_sectors and sym not in dormant}
    try:
        board, meta = S.build_board(close, today, safe_bars, idx, history)
    finally:
        # _synth_input may populate a prior-day baseline before discovering
        # that all current members were excluded. Do not retain a baseline
        # built from incomplete history for the eventual recovery candle.
        for sec in missing_sectors:
            S._SYNTH_Y_CACHE.pop((sec, today), None)
    expected = set(S.FM.OFFICIAL_TICKERS) | set(S.MEMBERS)
    known = expected-set(missing_sectors)
    if board is None or set(board.sectors) != known:
        raise ValueError('sector board does not match validated current inputs')
    sectors = {sec: {key: float(metrics[key]) for key in ('persist_bull', 'persist_bear')}
               for sec, metrics in board.sectors.items()}
    if any(not math.isfinite(value) for metrics in sectors.values() for value in metrics.values()):
        raise ValueError('non-finite sector persistence')
    # Telemetry: every member's own numbers and M6's stock-level score/rank for
    # both sides, on the same board. Never fatal - the alert path only needs the
    # persistence block above, and a missing member simply has no row.
    day_return = {sec: metrics.get('day_ret') for sec, metrics in board.sectors.items()}
    for sec, value in day_return.items():
        if value is not None and isinstance(value, (int, float)) and math.isfinite(float(value)):
            sectors[sec]['day_ret'] = round(float(value), 4)
    stocks, coverage, own_quotes = stock_block(S, board, safe_bars, history, seconds=close)
    return dict(close=close.isoformat(), observed=pd.Timestamp.now(tz='Asia/Kolkata').isoformat(),
                sectors=sectors, stocks=stocks, coverage=coverage,
                meta=meta, complete=not missing_sectors,
                missing_sectors=missing_sectors, missing_members=missing_members,
                dormant_members=sorted(dormant),
                rank_policy='known_rank + missing_sector_count <= 3',
                # The last price and previous close of every member, so the parent
                # process can rank its own gainers/losers: this refresh runs in a
                # worker process, and a snapshot noted here never reaches it.
                own_quotes=own_quotes)


def stock_block(S, board, safe_bars, history, seconds=None):
    """Per-member telemetry for one candle: raw movement + M6 score/rank, both sides."""
    import m16_telemetry
    import m16_movers
    stocks, covered = {}, {}
    for sec, members in S.SEC_STOCKS.items():
        covered[sec] = dict(members=len(members), covered=0)
    try:
        sec_sides = {sec: ['BUY', 'SELL'] for sec in S.SEC_STOCKS}
        ranked = S.rank_sector_stocks(board, sec_sides, safe_bars, history, seconds)
    except Exception as exc:
        ranked = {}
        for sec in covered:
            covered[sec]['error'] = f'{type(exc).__name__}: {exc}'[:120]
    for (sec, side), members in ranked.items():
        for sym, row in members.items():
            cell = stocks.setdefault(sym, dict(sector=sec))
            cell[f'score_{side.lower()}'] = row['score']
            cell[f'rank_{side.lower()}'] = row['rank']
            cell[f'of_{side.lower()}'] = len(members)
            cell.setdefault('components', dict(row['components']))
    own_quotes, close_ts = {}, None
    for sym, frame in safe_bars.items():
        sec = S.SECTOR_OF.get(sym)
        close_ts = pd.Timestamp(seconds)
        if close_ts.tzinfo is None:
            close_ts = close_ts.tz_localize('Asia/Kolkata')
        metrics = None
        try:
            metrics = m16_telemetry.stock_metrics(
                frame, (history.get(sym) or {}).get('prev_close'), close_ts)
        except Exception:
            metrics = None
        if metrics is None:
            continue
        cell = stocks.setdefault(sym, dict(sector=sec))
        cell.update(metrics)
        # The same last price and previous close the NSE movers ladder cannot
        # always reach: enough to rank our own gainers/losers (the M2 rule).
        prev_close = (history.get(sym) or {}).get('prev_close')
        if metrics.get('close') and prev_close:
            own_quotes[sym] = (metrics['close'], prev_close)
        # Where the stock stood on NSE's own movers list at this candle.
        try:
            # Non-F&O cells need the like-for-like reference. The board's own
            # rows are the F&O sector members, so install this candle's quotes
            # before asking (a fresh exchange snapshot must not starve it).
            if m16_movers.group_of(sym) != "F&O":
                m16_movers.note_quotes(own_quotes, at=close_ts)
            cell.update(m16_movers.ranks_for(sym, m16_movers.group_of(sym), at=close_ts))
        except Exception:
            pass
        if sec in covered:
            covered[sec]['covered'] += 1
    if own_quotes:
        m16_movers.note_quotes(own_quotes, at=close_ts)
    return stocks, covered, own_quotes
