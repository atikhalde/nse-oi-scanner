"""SMC structure levels, the broker closed-bar path and the reversal-label
movers exemption — the two 2026-12-17 root causes plus the reversal ruling.

`struct_levels` is verdict-pinned: STRUCT_K=2 over real 15/16/12 + 17/12
bars reproduces 10 of the 11 2026-12-17 BOS verdicts (K=1 scored 4/11, K=5
9/11) — it kills the BHEL/POWERINDIA/BANKINDIA/GODREJCP false first-alerts and
keeps MCX/SHRIRAMFIN/TRENT/COROMANDEL/ZYDUSLIFE, with COROMANDEL's level
(2,060.60) coming from yesterday's pivot, the line the chart drew.
"""
import unittest
from unittest.mock import patch, Mock

import pandas as pd

import m16_model as M
import m16_runner as R

DAY = "2026-11-20"


def at(t):
    return pd.Timestamp(f"{DAY} {t}", tz=M.IST)


def bar(t, o=104, h=105, l=103, c=104, e9=104, e10=104):
    return dict(dt=at(t).isoformat(), open=o, high=h, low=l, close=c, volume=100,
                ema9=e9, ema10=e10)


def invert(b):
    r = dict(b)
    r.update(open=200 - b['open'], high=200 - b['low'], low=200 - b['high'],
             close=200 - b['close'], ema9=200 - b['ema9'], ema10=200 - b['ema10'])
    return r


def frame_of(bars):
    df = pd.DataFrame([dict(b) for b in bars])
    df.index = pd.DatetimeIndex(pd.to_datetime(list(df["dt"]), utc=True)).tz_convert(M.IST)
    return df[["open", "high", "low", "close", "volume"]]


class StructLevelsTests(unittest.TestCase):
    def test_tiny_or_missing_frames_have_no_structure(self):
        for frame in (None, frame_of([bar('09:15'), bar('09:20')])):
            buy, buy_at, sell, sell_at = M.struct_levels(frame)
            self.assertTrue(buy != buy)
            self.assertTrue(sell != sell)
            self.assertIsNone(buy_at)
            self.assertIsNone(sell_at)

    def test_most_recent_confirmed_pivot_wins(self):
        # Highs: a pivot at 09:25 (104) and a later one at 09:40 (105).
        rows = [bar('09:15', h=100), bar('09:20', h=102), bar('09:25', h=104),
                bar('09:30', h=103), bar('09:35', h=101), bar('09:40', h=105),
                bar('09:45', h=100), bar('09:50', h=98)]
        buy, buy_at, _, _ = M.struct_levels(frame_of(rows))
        self.assertEqual(buy, 105.0)
        self.assertEqual(buy_at, at('09:40').isoformat())

    def test_sell_side_pivot_low(self):
        # 09:40 must not itself be a pivot low (09:30's 96 would tie it).
        rows = [bar('09:15', l=99), bar('09:20', l=97), bar('09:25', l=95),
                bar('09:30', l=96), bar('09:35', l=98), bar('09:40', l=97),
                bar('09:45', l=99), bar('09:50', l=100)]
        _, _, sell, sell_at = M.struct_levels(frame_of(rows))
        self.assertEqual(sell, 95.0)
        self.assertEqual(sell_at, at('09:25').isoformat())

    def test_pivot_without_two_right_bars_is_not_confirmed(self):
        # Best high sits one bar from the end: no K=2 right side inside the
        # frame, so nothing is structure yet (NaN → session-extreme fallback).
        rows = [bar('09:15', h=100, l=99), bar('09:20', h=101, l=98),
                bar('09:25', h=102, l=97), bar('09:30', h=103, l=96),
                bar('09:35', h=104, l=95), bar('09:40', h=103, l=96)]
        buy, _, sell, _ = M.struct_levels(frame_of(rows))
        self.assertTrue(buy != buy)
        self.assertTrue(sell != sell)


class MomentumStructureTests(unittest.TestCase):
    """momentum_bos reads the injected structure level; absent/NaN = old rule."""

    def trend(self, break_close=111.0, prev_close=106.6):
        return [bar('09:15', o=100, h=101, l=99.5, c=100.5, e9=100, e10=100),
                bar('09:20', o=100.5, h=102, l=100.4, c=101.8, e9=100.6, e10=100.3),
                bar('09:25', o=101.8, h=104, l=101.5, c=103.8, e9=101.5, e10=100.9),
                bar('09:30', o=103.8, h=110, l=103.6, c=109.5, e9=103.9, e10=102.6),
                bar('09:35', o=109.5, h=109.6, l=106.5, c=107.0, e9=105.6, e10=104.3),
                bar('09:40', o=107, h=107.8, l=105.8, c=prev_close, e9=106.2, e10=105.3),
                bar('09:45', o=107.8, h=111.5, l=107.4, c=break_close, e9=107.4, e10=106.0)]

    def seed(self, rows):
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[-1], pd.DataFrame(rows))
        return st, key

    def test_first_close_beyond_the_structure_level_fires(self):
        rows = self.trend()
        rows[-1]['struct_buy'] = 108.0
        rows[-1]['struct_buy_at'] = at('09:30').isoformat()
        st, key = self.seed(rows)
        self.assertTrue(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))
        self.assertEqual(st['setups'][key]['bos'], 108.0)   # structure, not 110.0

    def test_prior_close_already_beyond_structure_is_not_a_first_bos(self):
        # BHEL shape: the structure level broke on an earlier candle, so the
        # label's close is a continuation, not the first break.
        rows = self.trend()
        rows[-1]['struct_buy'] = 106.0
        st, key = self.seed(rows)
        self.assertFalse(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))
        self.assertFalse(st['events'])

    def test_structure_above_the_close_blocks_the_fire(self):
        rows = self.trend()
        rows[-1]['struct_buy'] = 112.0
        st, key = self.seed(rows)
        self.assertFalse(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))

    def test_nan_structure_falls_back_to_the_session_extreme(self):
        rows = self.trend()
        rows[-1]['struct_buy'] = float('nan')
        rows[-1]['struct_buy_at'] = None
        st, key = self.seed(rows)
        self.assertTrue(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))
        self.assertEqual(st['setups'][key]['bos'], 110.0)

    def test_sell_side_uses_struct_sell(self):
        rows = list(map(invert, self.trend()))
        rows[-1]['struct_sell'] = 92.0        # prev inverted close 93.4, break 89.0
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 210, 'SELL-EX10', rows[-1], pd.DataFrame(rows))
        self.assertTrue(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))
        self.assertEqual(st['setups'][key]['bos'], 92.0)

    def test_arm_watches_the_structure_level(self):
        rows = self.trend()                    # close 111 under structure 112
        rows[-1]['struct_buy'] = 112.0
        rows[-1]['struct_buy_at'] = at('09:30').isoformat()
        st, key = self.seed(rows)
        self.assertEqual(M.arm_swing_watch(st, key, rows[-1], pd.DataFrame(rows)), 112.0)
        watch = st['setups'][key]['swing_watch']
        self.assertEqual(watch['level'], 112.0)
        self.assertEqual(watch['peak_bar'], at('09:30').isoformat())


class DirectPatternStructureTests(unittest.TestCase):
    """`direct_original_bos` defers to the structure-governed momentum path.

    The pattern reconstruction tracks session peaks only, so without this
    delegation it re-fired the BHEL/POWERINDIA/BANKINDIA false first-alerts
    that the confirmed pivot (#166) was ruled to kill — the pattern walk can
    bypass the first-close test, never satisfy it.
    """

    def trend(self, break_close=111.0, prev_close=106.6):
        return [bar('09:15', o=100, h=101, l=99.5, c=100.5, e9=100, e10=100),
                bar('09:20', o=100.5, h=102, l=100.4, c=101.8, e9=100.6, e10=100.3),
                bar('09:25', o=101.8, h=104, l=101.5, c=103.8, e9=101.5, e10=100.9),
                bar('09:30', o=103.8, h=110, l=103.6, c=109.5, e9=103.9, e10=102.6),
                bar('09:35', o=109.5, h=109.6, l=106.5, c=107.0, e9=105.6, e10=104.3),
                bar('09:40', o=107, h=107.8, l=105.8, c=prev_close, e9=106.2, e10=105.3),
                bar('09:45', o=107.8, h=111.5, l=107.4, c=break_close, e9=107.4, e10=106.0)]

    def seed(self, rows):
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[-1], pd.DataFrame(rows))
        return st, key

    def test_structure_above_the_close_kills_the_pattern_path(self):
        # BHEL shape: structure 112 sits above the break close 111, so neither
        # the pattern walk nor momentum may fire.
        rows = self.trend()
        rows[-1]['struct_buy'] = 112.0
        rows[-1]['struct_buy_at'] = at('09:30').isoformat()
        st, key = self.seed(rows)
        self.assertFalse(M.direct_original_bos(st, key, rows[-1],
                                               pd.DataFrame(rows), at('09:50:10')))
        self.assertFalse(st['events'])

    def test_first_close_beyond_structure_fires_with_the_pivot_level(self):
        # The delegation must keep the structure level as the BOS, not the
        # pattern's session peak (110.0).
        rows = self.trend()
        rows[-1]['struct_buy'] = 108.0
        rows[-1]['struct_buy_at'] = at('09:30').isoformat()
        st, key = self.seed(rows)
        self.assertTrue(M.direct_original_bos(st, key, rows[-1],
                                              pd.DataFrame(rows), at('09:50:10')))
        self.assertEqual(st['setups'][key]['bos'], 108.0)
        self.assertTrue(st['events'])

    def test_nan_structure_keeps_the_original_path(self):
        rows = self.trend()
        rows[-1]['struct_buy'] = float('nan')
        rows[-1]['struct_buy_at'] = None
        st, key = self.seed(rows)
        fired = M.direct_original_bos(st, key, rows[-1], pd.DataFrame(rows),
                                      at('09:50:10'))
        self.assertTrue(fired)
        self.assertEqual(st['setups'][key]['bos'], 110.0)   # session extreme


class ScannerClosedTests(unittest.TestCase):
    """Dhan-first closed bars for the scanner; Yahoo never loses the cycle."""

    def yahoo(self, *hhmm):
        rows = [dict(dt=at(t), open=1.0, high=1.0, low=1.0, close=1.0, volume=1.0)
                for t in hhmm]
        df = pd.DataFrame(rows)
        df['t'] = [t for t in hhmm]
        return df

    def dhan(self, *hhmm):
        rows = [dict(dt=at(t), open=2.0, high=2.0, low=2.0, close=2.0, volume=2.0)
                for t in hhmm]
        return pd.DataFrame(rows)

    def run_helper(self, yahoo_df, dhan_df=None, cursor=None, now='09:52',
                   dhan_ok=True, raises=None, sid='TCS'):
        fetch = Mock(return_value=dhan_df)
        if raises is not None:
            fetch.side_effect = raises
        with patch.object(R.shared.L, 'SID', {'TCS': 123}), \
                patch.object(R.feeds, 'dhan_ok', return_value=dhan_ok), \
                patch.object(R.feeds, 'fetch_bars_dhan', fetch):
            out = R._scanner_closed('TCS', yahoo_df, cursor, at(now))
        return out, fetch

    def test_no_token_keeps_yahoo_and_spends_no_broker_call(self):
        y = self.yahoo('09:45')
        out, fetch = self.run_helper(y, dhan_ok=False)
        self.assertIs(out, y)
        fetch.assert_not_called()

    def test_broker_bars_replace_yahoo_when_a_new_bar_exists(self):
        y = self.yahoo('09:45')
        out, fetch = self.run_helper(y, self.dhan('09:45', '09:50'),
                                     cursor=at('09:40').isoformat(), now='09:56')
        self.assertEqual(list(out['t']), ['09:45', '09:50'])
        self.assertTrue((out['close'] == 2.0).all())     # broker rows, not Yahoo's
        fetch.assert_called_once()

    def test_no_new_closed_bar_spends_no_broker_call(self):
        y = self.yahoo('09:45')
        out, fetch = self.run_helper(y, self.dhan('09:50'),
                                     cursor=at('09:45').isoformat())
        self.assertIs(out, y)
        fetch.assert_not_called()

    def test_broker_error_falls_back_to_yahoo(self):
        y = self.yahoo('09:45')
        out, _ = self.run_helper(y, raises=RuntimeError('429'))
        self.assertIs(out, y)

    def test_broker_behind_the_feed_keeps_yahoo(self):
        y = self.yahoo('09:45')
        out, _ = self.run_helper(y, self.dhan('09:40'),
                                 cursor=at('09:40').isoformat())
        self.assertIs(out, y)

    def test_forming_broker_bar_is_excluded(self):
        y = self.yahoo('09:45')
        out, _ = self.run_helper(y, self.dhan('09:45', '09:50'),
                                 cursor=at('09:40').isoformat(), now='09:52')
        self.assertEqual(list(out['t']), ['09:45'])      # 09:50+5m > 09:52

    def test_empty_closed_feed_returns_unchanged(self):
        y = self.yahoo()
        out, fetch = self.run_helper(y, self.dhan('09:45'))
        self.assertIs(out, y)
        fetch.assert_not_called()


class ReversalMoversExemptionTests(unittest.TestCase):
    """Reversal labels bypass ONLY the movers gate (2026-12-17 user spec)."""

    def emit_event(self, signal, side='BUY'):
        st = M.fresh_state(DAY)
        setup = dict(symbol='AXISBANK', side=side,
                     signal_bar=at('09:45').isoformat(), signal=signal, bos=110.0)
        block = dict(mode='gate', action='block', status='OK', on_list=False,
                     rank=None, of=20, list='gainers' if side == 'BUY' else 'losers',
                     category='F&O', source='NSE', reason='not on the list')
        with patch.object(M.m16_movers, 'enabled', return_value=True), \
                patch.object(M.m16_movers, 'decision', return_value=block), \
                patch.object(M.m16_movers, 'verdict',
                             return_value={'on_list': False, 'rank': None}), \
                patch.object(M.m16_sector, 'decision',
                             return_value=dict(status='pass')), \
                patch.object(M, 'advisory', return_value=True):
            M.emit(st, setup, 'CLOSE_CONFIRMED', at('09:50'), 111.0,
                   at('09:50:10'), True)
        return st['events'][0]

    def test_buy_reversal_bypasses_the_movers_block(self):
        event = self.emit_event('BUY-REVERSAL2')
        self.assertTrue(event['live'])
        self.assertFalse(event['movers_blocked_at_emit'])
        self.assertTrue(event['movers_exempt_reversal'])

    def test_sell_reversal_bypasses_the_movers_block(self):
        event = self.emit_event('SELL-REVERSAL2', side='SELL')
        self.assertTrue(event['live'])
        self.assertTrue(event['movers_exempt_reversal'])

    def test_plain_label_stays_blocked(self):
        event = self.emit_event('BUY-EX11')
        self.assertFalse(event['live'])
        self.assertTrue(event['movers_blocked_at_emit'])
        self.assertFalse(event['movers_exempt_reversal'])

    def test_reversal_still_records_the_movers_verdict_for_the_audit(self):
        event = self.emit_event('BUY-REVERSAL1')
        self.assertEqual(event['movers_gate']['action'], 'block')
        self.assertTrue(event['live'])


class StructureBosGateTests(unittest.TestCase):
    """The SMC structure BOS gate: an entry alert needs a same-bar BOS."""

    def _bar(self, smc_bos):
        b = dict(dt="2026-12-21T10:00:00+05:30", close=100.0, high=101.0, low=99.0,
                 open=99.5, volume=1000.0, ema9=99.0, ema10=98.5)
        if smc_bos is not None:
            b["smc_bos"] = smc_bos
        return b

    def test_annotated_bar_without_bos_is_blocked(self):
        self.assertFalse(M.structure_bos_ok(self._bar(()), 1))
        self.assertFalse(M.structure_bos_ok(self._bar((1,)), -1))

    def test_same_direction_bos_is_allowed(self):
        self.assertTrue(M.structure_bos_ok(self._bar((-1,)), -1))
        self.assertTrue(M.structure_bos_ok(self._bar((1,)), 1))

    def test_unannotated_bar_stays_open(self):
        self.assertTrue(M.structure_bos_ok(self._bar(None), 1))

    def test_annotated_bar_with_none_value_blocks(self):
        """2026-12-22: `smc_bos=None` is "no BOS printed", NOT "unannotated".

        The runner writes the key on every closed bar; `None` means the
        structure engine printed no BOS on that candle. Treating it as open
        made the whole gate inert — 21 of 29 delivered entries on 22/12 fired
        on a `smc_bos=None` candle (SWIGGY 09:45, 360ONE 10:05, CROMPTON,
        BOSCHLTD, CAMS, YESBANK, MANAPPURAM, JUBLFOOD …).
        """
        b = self._bar(())
        b["smc_bos"] = None
        self.assertFalse(M.structure_bos_ok(b, 1))
        self.assertFalse(M.structure_bos_ok(b, -1))

    def test_running_break_blocked_when_annotation_is_none(self):
        st = M.fresh_state("2026-12-21")
        setup = dict(id="A:1", symbol="A", side="SELL", signal="SELL-EX3",
                     signal_bar="2026-12-21T09:30:00+05:30", bias=-1,
                     anchor=105.0, peak=100.0, bos=100.0,
                     pullback_bar="2026-12-21T09:50:00+05:30",
                     phase="armed", rally_trail=[])
        st["setups"]["A:1"] = setup
        bar = dict(dt="2026-12-21T09:55:00+05:30", open=100.0, high=100.2, low=98.5,
                   close=99.0, volume=100.0, ema9=101.0, ema10=101.5, smc_bos=None)
        with patch.object(M, "before", return_value=True):
            M.running_bar(st, "A", bar, M.stamp("2026-12-21T09:56:00+05:30"))
            self.assertEqual(st["events"], [])
            self.assertEqual(setup["phase"], "armed")
            bar["smc_bos"] = (-1,)
            M.running_bar(st, "A", bar, M.stamp("2026-12-21T09:56:00+05:30"))
            self.assertEqual([e["kind"] for e in st["events"]], ["RUNNING_BREAK"])

    def test_short_frame_leaves_bars_unannotated(self):
        # A frame too short for the structure engine (<= INTERNAL_SIZE+1 bars)
        # makes smc_bos_index return None: the runner must OMIT the key so the
        # gate stays open, not write smc_bos=None and block every entry.
        import m6_choch as C
        import pandas as pd
        import m16_runner as R
        short = pd.DataFrame({
            "dt": pd.date_range("2026-12-22 09:15", periods=C.INTERNAL_SIZE + 1,
                                freq="5min", tz="Asia/Kolkata"),
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1.0})
        self.assertIsNone(R.smc_bos_index(short))
        long = pd.DataFrame({
            "dt": pd.date_range("2026-12-22 09:15", periods=C.INTERNAL_SIZE + 12,
                                freq="5min", tz="Asia/Kolkata"),
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1.0})
        self.assertIsInstance(R.smc_bos_index(long), dict)

    def test_running_break_requires_structure_bos(self):
        st = M.fresh_state("2026-12-21")
        setup = dict(id="A:1", symbol="A", side="BUY", signal="BUY-EX1",
                     signal_bar="2026-12-21T09:30:00+05:30", bias=1,
                     anchor=95.0, peak=100.0, bos=100.0,
                     pullback_bar="2026-12-21T09:50:00+05:30",
                     phase="armed", rally_trail=[])
        st["setups"]["A:1"] = setup
        bar = dict(dt="2026-12-21T09:55:00+05:30", open=100.0, high=101.5, low=99.8,
                   close=101.0, volume=100.0, ema9=99.0, ema10=98.0, smc_bos=())
        with patch.object(M, "before", return_value=True):
            M.running_bar(st, "A", bar, M.stamp("2026-12-21T09:56:00+05:30"))
            self.assertEqual(st["events"], [])
            self.assertEqual(setup["phase"], "armed")
            bar["smc_bos"] = (1,)
            M.running_bar(st, "A", bar, M.stamp("2026-12-21T09:56:00+05:30"))
            self.assertEqual([e["kind"] for e in st["events"]], ["RUNNING_BREAK"])


# BEL 2026-12-29, 09:15..10:00, verbatim from state16.json's audit_bars.
# The chart draws a bearish BOS at 406.55 (the 09:25 low) and breaks it on the
# 10:00 candle (close 406.50) — the same candle that seeded SELL-EX2.
BEL_2912_OPEN = [
    ("09:15", 411.05, 411.80, 408.40, 408.80),
    ("09:20", 408.80, 409.15, 407.40, 407.50),
    ("09:25", 407.45, 407.55, 406.55, 406.80),
    ("09:30", 406.85, 408.75, 406.75, 408.40),
    ("09:35", 408.40, 408.95, 407.85, 408.65),
    ("09:40", 408.65, 409.00, 408.55, 408.85),
    ("09:45", 408.80, 409.20, 408.60, 409.10),
    ("09:50", 409.10, 409.10, 408.00, 408.00),
    ("09:55", 408.20, 408.20, 407.30, 407.70),
    ("10:00", 407.65, 407.80, 406.30, 406.50),
]


def bel_frame(rows=None):
    rows = rows or BEL_2912_OPEN
    return pd.DataFrame([dict(dt=str(pd.Timestamp(f"2026-12-29 {t}", tz=M.IST)),
                              open=o, high=h, low=l, close=c, volume=1000.0)
                         for t, o, h, l, c in rows])


class StructureBreakParityTests(unittest.TestCase):
    """2026-12-29 BEL: the chart's BOS must be annotatable and must pass the gate.

    The reference chart drew a bearish BOS at 406.55 (the 09:25 low) and broke
    it on the 10:00 candle (close 406.50), seeding SELL-EX2 there. The live
    annotation recorded no BOS on that bar — the carried bias made the same
    break a CHoCH — so the BOS-only gate deleted the chart's own signal, and the
    alert only came at 11:20 on the leg extreme 401.65 (1.4% worse, a loser).
    """

    def test_choch_break_satisfies_the_gate(self):
        bar = dict(smc_break=dict(dirs=(-1,), bos=(), choch=(-1,),
                                  levels={"internal": 406.55}, src="dw"))
        self.assertTrue(M.structure_bos_ok(bar, -1))
        self.assertFalse(M.structure_bos_ok(bar, 1))

    def test_smc_break_takes_precedence_over_the_legacy_field(self):
        bar = dict(smc_bos=(1,), smc_break=dict(dirs=(-1,), bos=(-1,), choch=(), src="dw"))
        self.assertTrue(M.structure_bos_ok(bar, -1))
        self.assertFalse(M.structure_bos_ok(bar, 1))

    def test_annotated_bar_without_any_break_still_blocks(self):
        self.assertFalse(M.structure_bos_ok(dict(smc_break=None), -1))
        self.assertFalse(M.structure_bos_ok(dict(smc_break=dict(dirs=(), bos=(), choch=())), 1))

    def test_bel_10_00_break_is_annotated_at_the_chart_level(self):
        frame = bel_frame()
        index = R.structure_annotation(frame, frame)
        entry = index[pd.Timestamp("2026-12-29 10:00", tz=M.IST)]
        self.assertEqual(entry["dirs"], (-1,))
        self.assertEqual(entry["levels"]["internal"], 406.55)
        self.assertEqual(entry["src"], "dw")     # both views printed it
        self.assertTrue(M.structure_bos_ok(dict(smc_break=entry), -1))

    def test_window_drops_an_incomplete_older_session(self):
        # A prior session that stops at 11:00 corrupts every pivot registered
        # after it (m6_choch.frame_complete), so it is dropped whole instead of
        # silently shortening a leg window.
        rows = []
        for day, end in (("2026-12-24", "15:25"), ("2026-12-26", "11:00")):
            for t in pd.date_range(f"{day} 09:15", f"{day} {end}", freq="5min", tz=M.IST):
                rows.append(dict(dt=str(t), open=100.0, high=101.0, low=99.0,
                                 close=100.0, volume=1.0))
        rows += [dict(b) for b in bel_frame().to_dict("records")]
        frame = pd.DataFrame(rows)
        window = R.structure_window(frame)
        days = set(pd.to_datetime(window["dt"]).dt.strftime("%Y-%m-%d"))
        self.assertEqual(days, {"2026-12-24", "2026-12-29"})

    def test_union_keeps_a_break_only_the_days_own_bars_print(self):
        # The live frame lost BEL's 10:00 pivot; the day's own bars printed it.
        # The union must keep it and record which view saw it.
        t = pd.Timestamp("2026-12-29 10:00", tz=M.IST)
        day_view = {t: {"bos": {-1}, "choch": set(), "levels": {"internal": 406.55}}}
        calls = []

        def fake(frame, *a, **k):
            calls.append(1)
            return day_view if len(calls) > 1 else {}

        with patch.object(R, "_structure_events_by_bar", side_effect=fake):
            index = R.structure_annotation(bel_frame(), bel_frame())
        self.assertEqual(index[t]["dirs"], (-1,))
        self.assertEqual(index[t]["src"], "d")
        self.assertTrue(M.structure_bos_ok(dict(smc_break=index[t]), -1))

    def test_day_only_view_is_authoritative_when_the_window_has_none(self):
        t = pd.Timestamp("2026-12-29 10:00", tz=M.IST)
        day_view = {t: {"bos": {-1}, "choch": set(), "levels": {"internal": 406.55}}}
        with patch.object(R, "_structure_events_by_bar",
                          side_effect=lambda *a, **k: None):
            self.assertIsNone(R.structure_annotation(bel_frame(), bel_frame()))
        with patch.object(R, "_structure_events_by_bar", side_effect=[None, day_view]):
            index = R.structure_annotation(bel_frame(), bel_frame())
        self.assertEqual(index[t]["src"], "d")

    def test_bos_only_mode_restores_the_old_policy(self):
        # The rollback switch: M16_STRUCTURE_TAGS=bos is the pre-2026-12-29 rule
        # and must still refuse a CHoCH-only candle.
        import os
        bar = dict(smc_break=dict(dirs=(-1,), bos=(), choch=(-1,), src="dw"))
        self.assertTrue(M.structure_bos_ok(bar, -1))
        with patch.dict(os.environ, {"M16_STRUCTURE_TAGS": "bos"}):
            self.assertFalse(M.structure_bos_ok(bar, -1))
            self.assertTrue(M.structure_bos_ok(
                dict(smc_break=dict(dirs=(-1,), bos=(-1,), choch=(), src="dw")), -1))

    def test_union_switch_disables_the_day_only_view(self):
        import os
        t = pd.Timestamp("2026-12-29 10:00", tz=M.IST)
        day_view = {t: {"bos": {-1}, "choch": set(), "levels": {"internal": 406.55}}}
        with patch.object(R, "_structure_events_by_bar", side_effect=[{}, day_view]):
            with patch.dict(os.environ, {"M16_STRUCTURE_UNION": "0"}):
                self.assertEqual(R.structure_annotation(bel_frame(), bel_frame()), {})
        with patch.object(R, "_structure_events_by_bar", side_effect=[{}, day_view]):
            index = R.structure_annotation(bel_frame(), bel_frame())
        self.assertEqual(index[t]["src"], "d")

    def test_legacy_smc_bos_index_is_unchanged(self):
        index = R.smc_bos_index(bel_frame())
        self.assertEqual(index[pd.Timestamp("2026-12-29 10:00", tz=M.IST)], (-1,))
        self.assertIsNone(R.smc_bos_index(bel_frame(BEL_2912_OPEN[:6])))


class SessionPrevCloseFreezeTests(unittest.TestCase):
    """A mid-session history refresh must not move the session's prev_close.

    2026-12-21: 348/350 symbols had a different prev_close in `gap_sensitivity`
    (09:15) than in the EOD `history_provenance` (LUPIN 2252 vs 2285, session
    restarted twice). LUPIN was ranked -1.34% against 2252 and stayed off the
    own-bars losers list (rank 63) instead of -2.03% against the real prior
    close. The first session's closes are frozen for the whole day.
    """

    def test_first_session_freezes_and_restart_restores(self):
        import m6_runner as S
        S.clear_frozen_prev_close()
        try:
            st = {"date": "2026-12-21", "history_provenance": {"LUPIN": {"prev_close": 2252.0}}}
            cache = {"LUPIN": {"ok": True, "prev_close": 2252.0},
                     "X": {"ok": True, "prev_close": 10.0}}
            frozen = R.freeze_session_prev_close(st, cache, ())
            self.assertEqual(frozen, {"LUPIN": 2252.0, "X": 10.0})
            self.assertEqual(st["session_prev_close"], frozen)
            self.assertEqual(S.frozen_prev_close("2026-12-21"), frozen)
            # A restart re-reads a moved history tail (2285): the frozen
            # baseline wins, and the disagreement is recorded for the report.
            st2 = {"date": "2026-12-21", "session_prev_close": dict(frozen),
                   "history_provenance": {"LUPIN": {"prev_close": 2285.0}}}
            self.assertEqual(R.freeze_session_prev_close(
                st2, {"LUPIN": {"ok": True, "prev_close": 2285.0}}, ()), {"LUPIN": 2252.0, "X": 10.0})
            self.assertEqual(st2["prev_close_frozen_restores"],
                             {"LUPIN": {"frozen": 2252.0, "history": 2285.0}})
            # symbol_history returns the frozen close for the session.
            self.assertEqual(S.frozen_prev_close("2026-12-22"), None)
        finally:
            S.clear_frozen_prev_close()

    def test_worker_cache_carries_the_frozen_prev_close(self):
        import m6_runner as S
        S.clear_frozen_prev_close()
        try:
            S.set_frozen_prev_close("2026-12-21", {"LUPIN": 2252.0})
            cache = {"ok": True, "day": "2026-12-21"}
            with patch.object(S, "symbol_history",
                              return_value={"ok": True, "prev_close": 2285.0, "eng_hist": []}):
                R._WORKER_HISTORY.clear()
                fixed = R._resolve_worker_cache("LUPIN", cache)
            self.assertEqual(fixed["prev_close"], 2252.0)
        finally:
            S.clear_frozen_prev_close()
            R._WORKER_HISTORY.clear()
