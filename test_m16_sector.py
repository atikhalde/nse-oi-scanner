import os
import unittest
from unittest.mock import patch
import m16_sector as G
import m16_model as M
import m16_runner as R
from test_m16_runner import armed, at, bar


def state(score=71):
    return dict(sector_gate_required=True, sector_snapshots=[dict(
        close=at('09:55').isoformat(), observed=at('09:55:01').isoformat(),
        sectors={'BANK': dict(persist_bull=score, persist_bear=10),
                 'A': dict(persist_bull=90, persist_bear=95),
                 'B': dict(persist_bull=80, persist_bear=85),
                 'C': dict(persist_bull=60, persist_bear=75)})])


class SectorTests(unittest.TestCase):
    # These regressions describe the strict, fail-closed gate. That path is no
    # longer the default (M16_SECTOR_MODE=advisory), but it must keep working:
    # it is the rollback switch and the shadow comparison.
    def setUp(self):
        self._gate = patch.dict(os.environ, {'M16_SECTOR_MODE': 'gate'})
        self._gate.start()
        # Sector tests exercise the sector gate; give synthetic entries a
        # definitive movers pass. Strict movers behavior lives in
        # test_m16_movers.
        import m16_movers
        self._movers = patch.object(
            m16_movers, 'decision',
            lambda *a, **k: dict(mode='gate', action='pass', status='OK', on_list=True,
                                 rank=1, of=1, list='gainers', category='F&O',
                                 source='NSE', reason='synthetic test pass'))
        self._movers.start()

    def tearDown(self):
        self._movers.stop()
        self._gate.stop()

    def test_threshold_direction_and_rank(self):
        self.assertEqual(G.decision(state(), 'AXISBANK', 'BUY', at('09:55:02'))['status'], 'pass')
        self.assertEqual(G.decision(state(70), 'AXISBANK', 'BUY', at('09:55:02'))['status'], 'block')
        self.assertEqual(G.decision(state(59), 'AXISBANK', 'BUY', at('09:55:02'))['status'], 'block')
        self.assertEqual(G.decision(state(), 'AXISBANK', 'SELL', at('09:55:02'))['status'], 'block')

    def test_no_future_or_stale_board(self):
        self.assertEqual(G.decision(state(), 'AXISBANK', 'BUY', at('09:55:00'))['status'], 'unknown')
        self.assertEqual(G.decision(state(), 'AXISBANK', 'BUY', at('10:00:01'))['status'], 'unknown')
        self.assertEqual(G.decision(state(), 'AXISBANK', 'BUY', at('09:59:59'))['status'], 'pass')

    def test_unknown_sector_and_missing_board(self):
        self.assertEqual(G.decision(state(), 'MISSING', 'BUY', at('09:55:02'))['status'], 'unknown')
        self.assertEqual(G.decision(dict(sector_gate_required=True), 'AXISBANK', 'BUY', at('09:55:02'))['status'], 'unknown')

    def test_model_blocks_but_retains_technical_event(self):
        st, _ = armed()
        st['sector_gate_required'] = True
        M.closed_bar(st, 'AXISBANK', bar('09:50', h=111, l=108, c=110.5, e9=109, e10=108), at('09:55:02'))
        self.assertEqual(len(st['events']), 1)
        self.assertEqual(len(st['outbox']), 1)
        self.assertTrue(next(iter(st['outbox'].values()))['awaiting_sector'])
        self.assertEqual(st['events'][0]['sector_gate']['status'], 'unknown')

    def test_model_pass_and_send_protection(self):
        st, _ = armed()
        st.update(state())
        M.closed_bar(st, 'AXISBANK', bar('09:50', h=111, l=108, c=110.5, e9=109, e10=108), at('09:55:02'))
        self.assertEqual(len(st['outbox']), 1)
        e=st['events'][0]
        self.assertTrue(R.sector_send_ok(st,e,at('09:55:03')))
        self.assertFalse(R.sector_send_ok(st,e,at('10:00:01')))
        e.pop('sector_gate')
        self.assertFalse(R.sector_send_ok(st,e,at('09:55:03')))

    def test_worker_rejects_incomplete_board(self):
        with patch.object(R.shared, 'preload', return_value=(0,0)), patch.object(R.shared, 'fetch_indices', return_value={}), patch.object(G, 'fetch_members', return_value={}):
            with self.assertRaises(ValueError): G.refresh(at('09:55:02'))

    def test_complete_worker_output_is_json_serializable(self):
        import json
        import pandas as pd
        import numpy as np
        from types import SimpleNamespace
        frame = pd.DataFrame([bar('09:50')])
        indices = list(R.shared.FM.OFFICIAL_TICKERS.values())+[R.shared.FM.NIFTY_TICKER,R.shared.FM.VIX_TICKER]
        members = {s for group in R.shared.MEMBERS.values() for s in group}
        board = SimpleNamespace(sectors={sec: dict(persist_bull=np.float64(75),persist_bear=np.float64(25)) for sec in set(R.shared.FM.OFFICIAL_TICKERS)|set(R.shared.MEMBERS)})
        with patch.object(R.shared,'preload',return_value=(len(members),len(set(indices)))), patch.object(R.shared,'fetch_indices',return_value={s:frame for s in indices}), patch.object(
                G,'fetch_members',return_value={s:frame for s in members}), patch.object(
                R.shared,'symbol_history',return_value={'ok':True}), patch.object(
                R.shared,'build_board',return_value=(board,'complete')):
            result=G.refresh(at('09:55:02'))
        json.dumps(result,allow_nan=False)
        self.assertEqual(len(result['sectors']),30)

    def test_failure_update_remains_available_with_missing_board(self):
        st=state()
        self.assertTrue(R.sector_send_ok(st,dict(kind='CLOSE_FAILED'),at('10:00:01')))

    def pending_close(self):
        st, _ = armed()
        st['sector_gate_required'] = True
        M.closed_bar(st, 'AXISBANK', bar('09:50', h=111, l=108, c=110.5, e9=109, e10=108), at('09:55:02'))
        return st

    def test_dry_run_close_waits_for_board_then_delivers_once(self):
        st = self.pending_close()
        with patch.object(R.time, 'monotonic', return_value=0), patch.object(R.tg, 'send_message_to') as send:
            R.flush(st, at('09:55:03'), dry_run=True)
            self.assertEqual(next(iter(st['outbox'].values()))['status'], 'pending')
            st['sector_snapshots'] = state()['sector_snapshots']
            st['sector_snapshots'][0]['observed'] = at('09:55:05').isoformat()
            R.flush(st, at('09:55:06'), dry_run=True)
            R.flush(st, at('09:55:07'), dry_run=True)
            send.assert_not_called()
        self.assertEqual(next(iter(st['outbox'].values()))['status'], 'dry_run')
        self.assertTrue(st['events'][0]['live'])
        self.assertEqual(st['events'][0]['sector_gate_at_detection']['status'], 'unknown')
        self.assertEqual(st['events'][0]['sector_eligible_at'], at('09:55:06').isoformat())

    def test_pending_close_survives_json_restart(self):
        import json
        st = json.loads(json.dumps(self.pending_close()))
        st['sector_snapshots'] = state()['sector_snapshots']
        with patch.object(R.time, 'monotonic', return_value=0):
            R.flush(st, at('09:55:05'), dry_run=True)
        self.assertEqual(st['events'][0]['sector_gate']['status'], 'pass')
        self.assertTrue(st['events'][0]['live'])

    def test_late_board_cannot_resurrect_expired_close(self):
        st = self.pending_close()
        st['sector_snapshots'] = state()['sector_snapshots']
        with patch.object(R.time, 'monotonic', return_value=0), patch.object(R.tg,'send_message_to') as send:
            # close 09:55 + 135s: past FRESH_TOLERANCE_SECONDS, so the close is
            # genuinely expired when the board finally arrives.
            R.flush(st, at('09:57:15'), dry_run=True)
            send.assert_not_called()
        self.assertEqual(next(iter(st['outbox'].values()))['status'], 'expired_unsent')
        self.assertFalse(st['events'][0]['live'])

    def test_disqualified_board_rejects_waiting_close(self):
        st = self.pending_close()
        st['sector_snapshots'] = state(69)['sector_snapshots']
        with patch.object(R.time,'monotonic', return_value=0):
            R.flush(st, at('09:55:05'), dry_run=True)
        self.assertEqual(next(iter(st['outbox'].values()))['status'], 'sector_rejected')
        self.assertFalse(st['events'][0]['live'])

    def test_decision_reports_the_score_slope_and_board_breadth(self):
        st = dict(sector_gate_required=True, sector_snapshots=[
            dict(close=at(t).isoformat(), observed=at(t).isoformat(),
                 sectors={'BANK': dict(persist_bull=v, persist_bear=10),
                          'A': dict(persist_bull=90, persist_bear=95),
                          'B': dict(persist_bull=80, persist_bear=85)})
            for t, v in (('09:30', 60.), ('09:35', 70.), ('09:40', 80.), ('09:45', 88.), ('09:50', 92.))])
        d = G.decision(st, 'AXISBANK', 'BUY', at('09:54:59'))
        self.assertEqual(d['status'], 'pass')
        self.assertEqual(d['slope15'], 22.0)          # 92 (09:50) - 70 (09:35)
        self.assertEqual(d['boards_above70'], 3)
        self.assertEqual(d['known_rank'], 1)

    def test_stale_board_still_reports_the_last_known_context(self):
        st = state()
        d = G.decision(st, 'AXISBANK', 'BUY', at('10:05:00'))
        self.assertEqual(d['status'], 'unknown')
        self.assertEqual(d['sector'], 'BANK')
        self.assertEqual(d['score'], 71.0)
        self.assertGreater(d['board_age_seconds'], 300)

    def test_old_backfill_is_never_queued_for_sector_retry(self):
        st, key = armed()
        st['sector_gate_required'] = True
        M.emit(st, st['setups'][key], 'CLOSE_ONLY', at('09:50'), 111, at('12:00'), False)
        self.assertFalse(st['outbox'])

    def test_unknown_running_break_is_never_backdated(self):
        st, key = armed()
        st['sector_gate_required'] = True
        M.emit(st, st['setups'][key], 'RUNNING_BREAK', at('09:50'),111,at('09:52'),True)
        self.assertFalse(st['outbox'])
        self.assertFalse(st['events'][0]['live'])

    def test_sector_baskets_cannot_use_dhan_fallback(self):
        import pandas as pd
        with patch.object(R.shared.feeds,'fetch_bars_yahoo',return_value=pd.DataFrame([bar('09:50')])) as yahoo, patch.object(
                R.shared.feeds,'fetch_today',side_effect=AssertionError('Dhan-capable path forbidden')):
            bars=G.fetch_members(['AXISBANK'],at('09:55:02'))
        self.assertIn('AXISBANK',bars)
        yahoo.assert_called_once()

    def test_board_delayed_close_sends_to_both_bots_once_without_network(self):
        st=self.pending_close()
        st['sector_snapshots']=state()['sector_snapshots']
        with patch.object(R.time,'monotonic',return_value=0), patch.object(R,'save'), patch.object(
                R,'telegram_targets',return_value=[('test-token-one','chat-one'),('test-token-two','chat-two')]), patch.object(
                R.tg,'send_message_to',return_value=True) as send:
            R.flush(st,at('09:55:06'))
            R.flush(st,at('09:55:07'))
        self.assertEqual(send.call_count,2)
        self.assertEqual(next(iter(st['outbox'].values()))['status'],'sent')

    def test_sector_probe_after_hours_checks_final_close_without_state_or_bot(self):
        with patch.object(R.shared,'now_ist',return_value=at('21:00')), patch.object(
                G,'refresh',return_value=dict(close=at('15:30').isoformat(),sectors={str(i):{} for i in range(30)},meta='complete')) as refresh, patch.object(
                R,'save') as save, patch.object(R.tg,'send_message_to') as send:
            self.assertTrue(R.sector_probe())
        self.assertEqual(refresh.call_args.args[0],at('15:30'))
        save.assert_not_called(); send.assert_not_called()

    def test_sector_probe_failure_is_explicit(self):
        with patch.object(R.shared,'now_ist',return_value=at('10:00')), patch.object(G,'refresh',side_effect=ValueError('TEST latest=none')):
            self.assertFalse(R.sector_probe())

    def test_missing_sector_never_silently_promotes_known_third(self):
        st=state(71)
        st['sector_snapshots'][0]['missing_sectors']=['INSURANCE']
        verdict=G.decision(st,'AXISBANK','BUY',at('09:55:02'))
        self.assertEqual(verdict['status'],'unknown')
        self.assertEqual(verdict['known_rank'],3)
        self.assertEqual(verdict['worst_rank'],4)
        st['sector_snapshots'][0]['sectors']['BANK']['persist_bull']=85
        verdict=G.decision(st,'AXISBANK','BUY',at('09:55:02'))
        self.assertEqual(verdict['status'],'pass')
        self.assertEqual(verdict['worst_rank'],3)

    def test_affected_sector_itself_is_unknown(self):
        st=state()
        st['sector_snapshots'][0]['missing_sectors']=['INSURANCE']
        self.assertEqual(G.decision(st,'ICICIPRULI','BUY',at('09:55:02'))['status'],'unknown')

    def test_guaranteed_pass_survives_every_possible_unknown_score(self):
        import copy
        for side,key in [('BUY','persist_bull'),('SELL','persist_bear')]:
            for known_score in (69,70,71,85,99):
                partial=state()
                partial['sector_snapshots'][0]['sectors']['BANK'][key]=known_score
                partial['sector_snapshots'][0]['missing_sectors']=['UNKNOWN']
                verdict=G.decision(partial,'AXISBANK',side,at('09:55:02'))
                if verdict['status']!='pass': continue
                for unknown_score in (0,70,71,85,99,100):
                    full=copy.deepcopy(partial)
                    full['sector_snapshots'][0]['missing_sectors']=[]
                    full['sector_snapshots'][0]['sectors']['UNKNOWN']=dict(persist_bull=unknown_score,persist_bear=unknown_score)
                    self.assertEqual(G.decision(full,'AXISBANK',side,at('09:55:02'))['status'],'pass')

    def test_missing_icicipruli_excludes_whole_insurance_not_entire_board(self):
        import pandas as pd
        from types import SimpleNamespace
        frame=pd.DataFrame([bar('09:50')])
        indices=list(R.shared.FM.OFFICIAL_TICKERS.values())+[R.shared.FM.NIFTY_TICKER,R.shared.FM.VIX_TICKER]
        members={s for group in R.shared.MEMBERS.values() for s in group}
        expected=(set(R.shared.FM.OFFICIAL_TICKERS)|set(R.shared.MEMBERS))-{'INSURANCE'}
        def build(close,today,bars,idx,history):
            self.assertFalse(set(R.shared.MEMBERS['INSURANCE']) & set(bars))
            R.shared._SYNTH_Y_CACHE[('INSURANCE',today)]={'test':'incomplete'}
            return SimpleNamespace(sectors={sec:dict(persist_bull=80,persist_bear=20) for sec in expected}), '17 official / 12 synthetic'
        with patch.object(R.shared,'preload',return_value=(len(members),len(set(indices)))), patch.object(
                R.shared,'fetch_indices',return_value={s:frame for s in indices}), patch.object(
                G,'fetch_members',return_value={s:frame for s in members if s!='ICICIPRULI'}), patch.object(
                R.shared,'symbol_history',return_value={'ok':True}), patch.object(R.shared,'build_board',side_effect=build):
            result=G.refresh(at('09:55:02'))
        self.assertEqual(len(result['sectors']),29)
        self.assertEqual(result['missing_members'],['ICICIPRULI'])
        self.assertEqual(result['missing_sectors'],['INSURANCE'])
        self.assertFalse(result['complete'])
        self.assertNotIn(('INSURANCE',at('09:55:02').strftime('%Y-%m-%d')),R.shared._SYNTH_Y_CACHE)

    def test_real_engine_other_persistence_scores_do_not_depend_on_missing_sector(self):
        import numpy as np
        n=18
        def inputs(offset):
            c=np.linspace(100+offset,105+offset,n)
            return dict(o=c-.1,h=c+.5,l=c-.5,c=c,c_full=np.concatenate([np.linspace(98,100,30),c]),
                        prev_close=100.,day_open=c[0],or_high=max(c[:6])+.5,or_low=min(c[:6])-.5)
        all_inputs={s:inputs(i) for i,s in enumerate(['BANK','FMCG','PHA','INSURANCE'])}
        full=R.shared.FM.compute_board(all_inputs,dict(n_intra=np.linspace(0,1,n)),15.,90)['sectors']
        partial=R.shared.FM.compute_board({s:v for s,v in all_inputs.items() if s!='INSURANCE'},dict(n_intra=np.linspace(0,1,n)),15.,90)['sectors']
        for s in partial:
            self.assertEqual(partial[s]['persist_bull'],full[s]['persist_bull'])
            self.assertEqual(partial[s]['persist_bear'],full[s]['persist_bear'])

    def test_dormant_icicipruli_history_restores_complete_board_and_third_rank(self):
        import pandas as pd
        from types import SimpleNamespace
        now = pd.Timestamp('2026-11-26 09:55:02', tz='Asia/Kolkata')
        frame = pd.DataFrame([dict(dt='2026-11-26T09:50:00+05:30', open=100, high=102, low=99, close=101, volume=100)])
        indices = list(R.shared.FM.OFFICIAL_TICKERS.values())+[R.shared.FM.NIFTY_TICKER,R.shared.FM.VIX_TICKER]
        members = {s for group in R.shared.MEMBERS.values() for s in group}
        expected = set(R.shared.FM.OFFICIAL_TICKERS) | set(R.shared.MEMBERS)
        def fake_history(sym, today):
            last = '2026-10-22' if sym == 'ICICIPRULI' else '2026-11-25'
            return dict(ok=True, last_day=last)
        def build(close, today, bars, idx, history):
            self.assertNotIn('ICICIPRULI', bars)
            self.assertFalse(history['ICICIPRULI']['ok'])
            self.assertIn('HDFCLIFE', bars)
            return SimpleNamespace(sectors={sec: dict(persist_bull=80, persist_bear=20) for sec in expected}), '17 official / 13 synthetic'
        with patch.object(R.shared, 'preload', return_value=(len(members), len(set(indices)))), patch.object(
                R.shared, 'fetch_indices', return_value={s: frame for s in indices}), patch.object(
                G, 'fetch_members', return_value={s: frame for s in members if s != 'ICICIPRULI'}) as fm, patch.object(
                R.shared, 'symbol_history', side_effect=fake_history), patch.object(R.shared, 'build_board', side_effect=build):
            result = G.refresh(now)
        self.assertNotIn('ICICIPRULI', fm.call_args.args[0])
        self.assertEqual(len(result['sectors']), 30)
        self.assertTrue(result['complete'])
        self.assertEqual(result['missing_sectors'], [])
        self.assertEqual(result['dormant_members'], ['ICICIPRULI'])
        st = dict(sector_gate_required=True, sector_snapshots=[dict(
            close=now.floor('5min').isoformat(), observed=now.isoformat(),
            missing_sectors=[], dormant_members=['ICICIPRULI'],
            sectors={'A': dict(persist_bull=95, persist_bear=10),
                     'B': dict(persist_bull=88, persist_bear=10),
                     'INSURANCE': dict(persist_bull=78, persist_bear=10),
                     'C': dict(persist_bull=60, persist_bear=10)})])
        self.assertEqual(G.decision(st, 'HDFCLIFE', 'BUY', now)['status'], 'pass')
        self.assertEqual(G.decision(st, 'ICICIPRULI', 'BUY', now)['status'], 'unknown')

    def test_refresh_reuses_shared_bars_and_aborts_before_members_when_indices_stale(self):
        import pandas as pd
        from types import SimpleNamespace
        frame = pd.DataFrame([bar('09:50')])
        indices = list(R.shared.FM.OFFICIAL_TICKERS.values())+[R.shared.FM.NIFTY_TICKER,R.shared.FM.VIX_TICKER]
        members = sorted({s for group in R.shared.MEMBERS.values() for s in group})
        expected = set(R.shared.FM.OFFICIAL_TICKERS) | set(R.shared.MEMBERS)
        with patch.object(R.shared, 'preload', return_value=(len(members), len(set(indices)))), patch.object(
                R.shared, 'fetch_indices', return_value={}), patch.object(G, 'fetch_members') as fm:
            with self.assertRaisesRegex(ValueError, 'global/index inputs missing'):
                G.refresh(at('09:55:02'))
            fm.assert_not_called()
        shared_bars = {s: frame for s in members[:-1]}
        board = SimpleNamespace(sectors={sec: dict(persist_bull=75, persist_bear=25) for sec in expected})
        with patch.object(R.shared, 'preload', return_value=(len(members), len(set(indices)))), patch.object(
                R.shared, 'fetch_indices', return_value={s: frame for s in indices}), patch.object(
                G, 'fetch_members', return_value={members[-1]: frame}) as fm, patch.object(
                R.shared, 'symbol_history', return_value={'ok': True}), patch.object(
                R.shared, 'build_board', return_value=(board, 'complete')):
            result = G.refresh(at('09:55:02'), shared_bars=shared_bars)
        self.assertEqual(fm.call_args.args[0], [members[-1]])
        self.assertEqual(len(result['sectors']), 30)

    def test_running_break_holds_armed_while_sector_unknown_then_fires_when_board_arrives(self):
        st, key = armed()
        st['sector_gate_required'] = True
        b = bar('09:55', o=109, h=111.5, l=108.5, c=110.8)
        M.running_bar(st, 'AXISBANK', b, at('09:55:02'))
        self.assertEqual(st['setups'][key]['phase'], 'armed')
        self.assertFalse(st['events'])
        st['sector_snapshots'] = state()['sector_snapshots']
        st['sector_snapshots'][0]['observed'] = at('09:55:04').isoformat()
        M.running_bar(st, 'AXISBANK', b, at('09:55:05'))
        self.assertEqual(st['setups'][key]['phase'], 'intrabar')
        self.assertEqual(len(st['events']), 1)
        self.assertTrue(st['events'][0]['live'])
        self.assertEqual(len(st['outbox']), 1)

    def test_refresh_rejects_before_first_five_minute_close_without_network_calls(self):
        with patch.object(R.shared, 'fetch_indices') as fi, patch.object(
                R.shared, 'preload') as pre, patch.object(G, 'fetch_members') as fm:
            with self.assertRaisesRegex(ValueError, '09:20'):
                G.refresh(at('09:16:02'))
        fi.assert_not_called()
        pre.assert_not_called()
        fm.assert_not_called()


class NonFnoTelemetryCellTests(unittest.TestCase):
    """A non-F&O stock in the stock block must carry its reference rank.

    Regression for 2026-12-01: `stock_block` only installed quotes for the M6
    sector members, so extras reached the EOD stock report with no movers cell
    and the non-F&O gate had no like-for-like reference in the parent process.
    """

    def test_stock_block_installs_its_quotes_before_ranking_a_non_fno_name(self):
        import pandas as pd
        import m16_movers as Mv
        import m16_telemetry
        Mv.set_snapshot(None)
        Mv.set_derived(None)
        self.addCleanup(Mv.set_snapshot, None)
        self.addCleanup(Mv.set_derived, None)
        idx = pd.date_range('2026-11-30 09:15', periods=40, freq='5min', tz='Asia/Kolkata')
        frame = pd.DataFrame(dict(open=108., high=110., low=107., close=109.1, volume=10,
                                  ema9=108., ema10=107.), index=idx)
        from types import SimpleNamespace
        universe = SimpleNamespace(SECTOR_OF={'URBANCO': 'NEWAGE'}, SEC_STOCKS={})
        with patch.object(Mv, 'group_of', return_value='NON-F&O'), patch.object(
                    m16_telemetry, 'stock_metrics',
                    return_value=dict(close=109.1, per_change=9.1)):
            G.stock_block(universe, {}, {'URBANCO': frame},
                          {'URBANCO': dict(prev_close=100.0)},
                          seconds='2026-11-30 10:45:00+05:30')
        self.assertEqual(Mv.ranks_for('URBANCO', 'NON-F&O',
                                      at=pd.Timestamp('2026-11-30 10:46', tz='Asia/Kolkata')),
                         {'movers_gain_rank': 1, 'movers_gain_of': 1,
                          'movers_source': 'own-bars'})


if __name__ == '__main__':
    unittest.main()
