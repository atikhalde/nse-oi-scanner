"""Offline M16 state machine, timing, isolation and delivery regressions."""
import contextlib
import copy
import io
import json
import csv
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import pandas as pd
import dhan_ids
import m16_model as M
import m16_runner as R

DAY = "2026-11-20"

_MOVERS_TMP = None
_MOVERS_ROOTS = {}
_MOVERS_FETCH = None
_MOVERS_GATE = None
_MOVERS_DECISION_PATCH = None
_REAL_MOVERS_DECISION = None


def setUpModule():
    """Point the movers tape/report at a temp dir: the live-session tests below do
    reach the sampling hook, and nothing may land in the checkout (the workflow
    commits `movers_report_*.pdf`).

    Also keep the exchange out of the process. On a runner that can reach NSE
    the movers thread fills the snapshot and the gate starts blocking the
    synthetic AXISBANK fixtures, which empties the outbox these tests read —
    that is exactly how the 2026-12-02 session died before it began.
    """
    global _MOVERS_TMP, _MOVERS_FETCH, _MOVERS_GATE
    _MOVERS_FETCH = os.environ.get("M16_MOVERS_FETCH")
    _MOVERS_GATE = os.environ.get("M16_MOVERS_GATE")
    os.environ["M16_MOVERS_FETCH"] = "0"
    # These fixtures are synthetic and predate the movers contract. The strict
    # entry gate is exercised in test_m16_movers; keep this module focused on
    # the state machine, timing, sector gate and delivery ledger. Give every
    # synthetic entry a definitive pass so the unrelated machinery is tested.
    global _MOVERS_DECISION_PATCH, _REAL_MOVERS_DECISION
    import m16_movers
    _REAL_MOVERS_DECISION = m16_movers.decision
    _MOVERS_DECISION_PATCH = patch.object(
        m16_movers, "decision",
        lambda *a, **k: dict(mode="gate", action="pass", status="OK", on_list=True,
                             rank=1, of=1, list="gainers", category="F&O",
                             source="NSE", reason="synthetic test pass"))
    _MOVERS_DECISION_PATCH.start()
    import movers_report
    import movers_tape
    _MOVERS_TMP = Path(tempfile.mkdtemp())
    for module in (movers_tape, movers_report):
        _MOVERS_ROOTS[module.__name__] = module.ROOT
        module.ROOT = _MOVERS_TMP


def tearDownModule():
    import shutil
    import movers_report
    import movers_tape
    if _MOVERS_FETCH is None:
        os.environ.pop("M16_MOVERS_FETCH", None)
    else:
        os.environ["M16_MOVERS_FETCH"] = _MOVERS_FETCH
    if _MOVERS_GATE is None:
        os.environ.pop("M16_MOVERS_GATE", None)
    else:
        os.environ["M16_MOVERS_GATE"] = _MOVERS_GATE
    if _MOVERS_DECISION_PATCH is not None:
        _MOVERS_DECISION_PATCH.stop()
    for module in (movers_tape, movers_report):
        module.ROOT = _MOVERS_ROOTS.get(module.__name__, module.ROOT)
    if _MOVERS_TMP:
        shutil.rmtree(_MOVERS_TMP, ignore_errors=True)


@contextlib.contextmanager
def gate_mode(**env):
    """Pin the legacy strict sector gate for tests that describe it."""
    with patch.dict(os.environ, {'M16_SECTOR_MODE': 'gate', **env}):
        yield


def at(t):
    return pd.Timestamp(f"{DAY} {t}", tz=M.IST)


def bar(t, o=104, h=105, l=103, c=104, e9=104, e10=104):
    return dict(dt=at(t).isoformat(), open=o, high=h, low=l, close=c, volume=100,
                ema9=e9, ema10=e10)


def invert(b):
    r = dict(b)
    r.update(open=200-b['open'], high=200-b['low'], low=200-b['high'], close=200-b['close'],
             ema9=200-b['ema9'], ema10=200-b['ema10'])
    return r


def armed(sell=False):
    st = M.fresh_state(DAY)
    first = bar("09:30", h=105, l=100)
    middle = bar("09:35", o=104, h=107, l=104, c=106.5, e9=105.5, e10=105)
    peak = bar("09:40", o=106, h=110, l=105, c=109, e9=107.5, e10=107)
    pullback = bar("09:45", o=109, h=109, l=107, c=108, e9=108, e10=107.8)
    if sell:
        first, middle, peak, pullback = map(invert, (first, middle, peak, pullback))
    key = M.seed(st, "AXISBANK", 211 if sell else 111, "SELL-EX11" if sell else "BUY-EX11",
                 first, pd.DataFrame([first]))
    M.closed_bar(st, "AXISBANK", middle, at("09:40:01"))
    M.closed_bar(st, "AXISBANK", peak, at("09:45:01"))
    M.closed_bar(st, "AXISBANK", pullback, at("09:50:01"))
    return st, key


GATE_PASS = dict(status='pass', sector='BANK', score=90.0, known_rank=1, worst_rank=1,
                 missing_sectors=[], slope15=2.4, boards_above70=2, close=at('09:55').isoformat(),
                 observed=at('09:55:20').isoformat(), top3=['BANK'])
GATE_BLOCK = dict(status='block', sector='BANK', score=41.0, known_rank=9, worst_rank=10,
                  missing_sectors=[], slope15=-2.6, boards_above70=5, close=at('09:55').isoformat(),
                  observed=at('09:55:20').isoformat())
GATE_UNKNOWN = dict(status='unknown', reason='sector board stale')


class AdvisoryAndDuplicateTests(unittest.TestCase):
    """Advisory board, one alert per candle, highlighted symbol."""

    def emitted(self, kind='RUNNING_BREAK', gate=None, price=111.0, now='09:52', env=None):
        st, key = armed()
        st['sector_gate_required'] = True
        with patch.dict(os.environ, env or {}), patch.object(
                R.m16_sector, 'decision', return_value=dict(gate if gate is not None else GATE_PASS)):
            M.emit(st, st['setups'][key], kind, at('09:50'), price, at(now), True)
        return st

    def test_blocked_board_still_emits_in_advisory_mode(self):
        st = self.emitted(gate=GATE_BLOCK, now='09:52')
        self.assertEqual(len(st['outbox']), 1)
        event = st['events'][0]
        self.assertTrue(event['live'])
        self.assertEqual(event['sector_mode'], 'advisory')
        self.assertEqual(event['sector_gate']['status'], 'block')

    def test_gate_mode_still_blocks_a_qualified_sector(self):
        with gate_mode():
            st = self.emitted(gate=GATE_BLOCK)
        self.assertEqual(st['outbox'], {})
        self.assertFalse(st['events'][0]['live'])

    @staticmethod
    def item_for(st, kind):
        return next(v for v in st['outbox'].values() if v['event']['kind'] == kind)

    def test_duplicate_close_is_suppressed_after_a_delivered_running_alert(self):
        st = self.emitted()
        next(iter(st['outbox'].values()))['status'] = 'sent'
        with patch.object(R.m16_sector, 'decision', return_value=dict(GATE_PASS)):
            M.emit(st, st['setups'][next(iter(st['setups']))], 'CLOSE_CONFIRMED', at('09:50'), 111.4, at('09:55:02'), True)
        item = self.item_for(st, 'CLOSE_CONFIRMED')
        self.assertEqual(item['status'], 'duplicate_suppressed')
        self.assertEqual(item['event']['duplicate_of'], st['events'][0]['id'])
        self.assertFalse(item['event']['live'])

    def test_duplicate_is_delivered_when_the_first_alert_failed(self):
        st = self.emitted()
        next(iter(st['outbox'].values()))['status'] = 'failed'
        with patch.object(R.m16_sector, 'decision', return_value=dict(GATE_PASS)):
            M.emit(st, st['setups'][next(iter(st['setups']))], 'CLOSE_CONFIRMED', at('09:50'), 111.4, at('09:55:02'), True)
        item = self.item_for(st, 'CLOSE_CONFIRMED')
        self.assertEqual(item['status'], 'pending')
        self.assertNotIn('duplicate_of', item['event'])

    def test_pending_twin_suppresses_the_second_alert_of_one_candle(self):
        st = self.emitted()                       # RUNNING_BREAK stays pending
        with patch.object(R.m16_sector, 'decision', return_value=dict(GATE_PASS)):
            M.emit(st, st['setups'][next(iter(st['setups']))], 'CLOSE_CONFIRMED', at('09:50'), 111.4, at('09:55:02'), True)
        self.assertEqual(self.item_for(st, 'CLOSE_CONFIRMED')['status'], 'duplicate_suppressed')

    def test_suppressed_duplicate_is_promoted_when_its_twin_never_goes_out(self):
        st = self.emitted()
        with patch.object(R.m16_sector, 'decision', return_value=dict(GATE_PASS)):
            M.emit(st, st['setups'][next(iter(st['setups']))], 'CLOSE_CONFIRMED', at('09:50'), 111.4, at('09:55:02'), True)
        running = self.item_for(st, 'RUNNING_BREAK')
        running['status'] = 'failed'
        with patch.object(R, 'save'), patch.object(R, 'telegram_targets', return_value=[('t', 'c')]), patch.object(
                R.tg, 'send_message_to', return_value=True) as send, patch.object(
                R.m16_sector, 'decision', return_value=dict(GATE_PASS)):
            R.flush(st, at('09:55:05'))
        self.assertEqual(send.call_count, 1)      # the promoted close alert, not twice
        self.assertEqual(self.item_for(st, 'CLOSE_CONFIRMED')['status'], 'sent')
        self.assertEqual(self.item_for(st, 'CLOSE_CONFIRMED')['promoted_from_duplicate'], 'failed')
        self.assertTrue(any('never went out' in str(d.get('reason')) for d in st['diagnostics']))

    def test_risk_update_is_never_suppressed(self):
        st = self.emitted()
        next(iter(st['outbox'].values()))['status'] = 'sent'
        with patch.object(R.m16_sector, 'decision', return_value=dict(GATE_PASS)):
            M.emit(st, st['setups'][next(iter(st['setups']))], 'CLOSE_FAILED', at('09:50'), 109.0, at('09:55:02'), True)
        self.assertEqual(len(st['outbox']), 2)
        self.assertNotEqual(self.item_for(st, 'CLOSE_FAILED')['status'], 'duplicate_suppressed')

    def test_non_fno_stock_alert_is_blocked(self):
        # A non-F&O name is on the movers list (the synthetic gate passes) but
        # must not be alerted: only F&O stocks are alerted from the next session.
        st, key = armed()
        st['sector_gate_required'] = True
        with patch.object(R.m16_sector, 'decision', return_value=dict(GATE_PASS)), \
                patch.object(M.m16_movers, 'group_of', return_value="NON-F&O"):
            M.emit(st, st['setups'][key], 'RUNNING_BREAK', at('09:50'), 111.0, at('09:52'), True)
        self.assertEqual(st['outbox'], {})                 # nothing queued for delivery
        self.assertFalse(st['events'][0]['live'])          # recorded, but not delivered

    def test_non_fno_risk_update_still_goes_out(self):
        # A risk update about a non-F&O alert already sent before the block took
        # effect is never suppressed by the non-F&O block.
        st, key = armed()
        st['sector_gate_required'] = True
        with patch.object(R.m16_sector, 'decision', return_value=dict(GATE_PASS)), \
                patch.dict(os.environ, {'M16_BLOCK_NON_FNO': '0'}), \
                patch.object(M.m16_movers, 'group_of', return_value="NON-F&O"):
            M.emit(st, st['setups'][key], 'RUNNING_BREAK', at('09:50'), 111.0, at('09:52'), True)
            running = st['events'][0]
            self.assertTrue(running['live'])
            st['outbox'][running['id']] = dict(event=running, status='sent')
        # Block takes effect; the risk update about the already-sent alert still goes out.
        with patch.object(R.m16_sector, 'decision', return_value=dict(GATE_PASS)), \
                patch.object(M.m16_movers, 'group_of', return_value="NON-F&O"):
            M.emit(st, st['setups'][key], 'CLOSE_FAILED', at('09:50'), 109.0, at('09:55:02'), True)
        self.assertEqual(len(st['outbox']), 2)
        self.assertTrue(self.item_for(st, 'CLOSE_FAILED')['event']['live'])

    def test_non_fno_block_can_be_switched_off(self):
        st, key = armed()
        st['sector_gate_required'] = True
        with patch.dict(os.environ, {'M16_BLOCK_NON_FNO': '0'}), \
                patch.object(R.m16_sector, 'decision', return_value=dict(GATE_PASS)), \
                patch.object(M.m16_movers, 'group_of', return_value="NON-F&O"):
            M.emit(st, st['setups'][key], 'RUNNING_BREAK', at('09:50'), 111.0, at('09:52'), True)
        self.assertEqual(len(st['outbox']), 1)
        self.assertTrue(st['events'][0]['live'])

    def test_suppression_can_be_switched_off(self):
        st, key = armed()
        st['sector_gate_required'] = True
        with patch.dict(os.environ, {'M16_SUPPRESS_DUPLICATES': '0'}), patch.object(
                R.m16_sector, 'decision', return_value=dict(GATE_PASS)):
            M.emit(st, st['setups'][key], 'RUNNING_BREAK', at('09:50'), 111.0, at('09:52'), True)
            next(iter(st['outbox'].values()))['status'] = 'sent'
            M.emit(st, st['setups'][key], 'CLOSE_CONFIRMED', at('09:50'), 111.4, at('09:55:02'), True)
        self.assertEqual(len(st['outbox']), 2)
        self.assertTrue(all(v['status'] in {'pending', 'sent'} for v in st['outbox'].values()))

    def test_alert_highlights_the_symbol_and_carries_the_context(self):
        st = self.emitted(gate=GATE_BLOCK, price=111.2)
        event = st['events'][0]
        text = R.alert_text(event)
        self.assertIn('BANK 41.00 (-2.6 ↓) · rank 9 · 5 sectors above 70', text)
        self.assertIn('below the old gate — advisory only', text)
        self.assertIn('Sector score is falling', text)
        self.assertIn('entry +1.09% beyond BOS', text)
        self.assertIn('Tier B', text)
        markup = R.alert_text(event, markup=True)
        self.assertIn('<b><a href="https://charts.dhan.co/?symbol=NSEE5900:AXISBANK">'
                      'AXISBANK</a></b> @ 111.20', markup)
        self.assertNotIn('&lt;', markup)

    def test_symbol_with_an_ampersand_is_escaped_inside_the_bold_tag(self):
        st = self.emitted()
        event = dict(st['events'][0])
        event['symbol'] = 'M&M'
        markup = R.alert_text(event, markup=True)
        self.assertIn('<b><a href="https://charts.dhan.co/?symbol=NSEE2031:M%26M">'
                      'M&amp;M</a></b> @', markup)
        self.assertNotIn('&lt;', markup)

    def test_extended_entry_and_tier_a_are_labelled(self):
        st = self.emitted(kind='CLOSE_CONFIRMED', price=112.0, now='09:55:02')
        event = dict(st['events'][0])
        event['signal'] = 'BUY-EX17'
        event['bar'] = at('10:30').isoformat()
        text = R.alert_text(event)
        self.assertIn('EXTENDED — a retest of BOS is the better entry', text)
        self.assertIn('Tier A', text)
        self.assertNotIn('early window', text)

    def test_ema_undercut_is_reported_in_the_alert(self):
        st = self.emitted()
        event = dict(st['events'][0])
        event['ema_undercut'] = 0.19
        self.assertIn('undercut EMA9/10 by 0.19%', R.alert_text(event))


class ChartLinkTests(unittest.TestCase):
    """Tapping the stock name in an alert opens Dhan's own TradingCharts chart."""

    def event(self, symbol="AXISBANK"):
        return dict(symbol=symbol, side="BUY", price=111.2, bos=110.0, pullback="none",
                    signal="CLOSE_CONFIRMED",
                    seed=pd.Timestamp("2026-11-20 09:30", tz="Asia/Kolkata"),
                    bar=pd.Timestamp("2026-11-20 09:45", tz="Asia/Kolkata"),
                    observed=pd.Timestamp("2026-11-20 09:45:20", tz="Asia/Kolkata"),
                    kind="CLOSE_CONFIRMED", sector_gate={"status": "disabled"})

    def test_symbol_is_a_chart_link_and_a_bold_name(self):
        markup = R.alert_text(self.event(), markup=True)
        self.assertEqual(markup.count("<a href="), 2)          # chart + Dhan app
        self.assertIn('<b><a href="https://charts.dhan.co/?symbol=NSEE5900:AXISBANK">'
                      'AXISBANK</a></b>', markup)
        self.assertIn("</a></b> @ 111.20", markup)

    def test_a_second_link_opens_the_dhan_android_app(self):
        markup = R.alert_text(self.event(), markup=True)
        app_line = markup.splitlines()[-1]
        self.assertTrue(app_line.startswith("📱 <a href=\"https://dhan.go.link/"))
        self.assertIn("adj_deeplink=dhan%3A%2F%2FLogin", app_line)
        self.assertIn("adj_fallback=https%3A%2F%2Fcharts.dhan.co%2F%3Fsymbol%3DNSEE5900%3AAXISBANK",
                      app_line)
        self.assertIn(">Chart</a>", app_line)
        self.assertNotIn("&adj_", app_line)      # every & must be escaped in an attribute
        self.assertIn("&amp;adj_", app_line)

    def test_the_app_link_can_be_switched_off(self):
        with patch.dict(os.environ, {"M16_APP_LINK": "0"}):
            markup = R.alert_text(self.event(), markup=True)
            plain = R.alert_text(self.event(), markup=False)
        self.assertEqual(markup.count("<a href="), 1)
        self.assertNotIn("dhan.go.link", markup)
        self.assertNotIn("Dhan app", plain)

    def test_the_in_app_route_is_configurable_without_a_code_change(self):
        with patch.dict(os.environ, {"M16_APP_DEEPLINK": "dhan://Chart?symbol={symbol}"}):
            markup = R.alert_text(self.event(), markup=True)
        self.assertIn("adj_deeplink=dhan%3A%2F%2FChart%3Fsymbol%3DAXISBANK", markup)
        self.assertNotIn("dhan%3A%2F%2FLogin", markup)
        # the web fallback still points at the same stock's chart
        self.assertIn("adj_fallback=https%3A%2F%2Fcharts.dhan.co%2F%3Fsymbol%3DNSEE5900%3AAXISBANK",
                      markup)

    def test_the_app_link_template_is_overridable(self):
        with patch.dict(os.environ, {"M16_APP_URL_TEMPLATE":
                                     "https://example.test/app?to={fallback}"}):
            markup = R.alert_text(self.event(), markup=True)
        self.assertIn("href=\"https://example.test/app?to=https%3A%2F%2Fcharts.dhan.co%2F%3Fsymbol"
                      "%3DNSEE5900%3AAXISBANK\"", markup)

    def test_plain_text_alerts_stay_plain(self):
        text = R.alert_text(self.event(), markup=False)
        self.assertNotIn("<a", text)
        self.assertIn("M16 BUY · AXISBANK @ 111.20", text)
        self.assertIn("📱 Chart: https://dhan.go.link/", text)   # TXT/PDF keeps it

    def test_the_template_is_configurable_and_ampersands_are_escaped(self):
        with patch.dict(os.environ, {"M16_CHART_URL_TEMPLATE":
                                     "https://example.test/c?symbol={instrument}&tf=5"}):
            markup = R.alert_text(self.event(), markup=True)
        self.assertIn('href="https://example.test/c?symbol=NSEE5900:AXISBANK&amp;tf=5"', markup)
        self.assertNotIn("&tf=5", markup)          # unescaped & would break the parser

    def test_the_link_stays_inside_dhan(self):
        url = R.tg.chart_url("AXISBANK", 5900)
        self.assertTrue(url.startswith("https://charts.dhan.co/?symbol="))
        self.assertNotIn("tradingview", url.lower())
        self.assertNotIn("tv.dhan.co", url)
        self.assertNotIn("tradingcharts.co", url)   # the standalone site, not Dhan
        self.assertEqual(url, "https://charts.dhan.co/?symbol=NSEE5900:AXISBANK")

    def test_the_instrument_key_uses_the_dhan_security_id_when_known(self):
        self.assertEqual(R.tg.chart_instrument("TCS", 11536), "NSEE11536:TCS")   # Dhan's own link
        self.assertEqual(R.tg.chart_instrument("ATHERENERGY"), "NSE:ATHERENERGY")  # no id
        self.assertEqual(R.security_id("AXISBANK"), 5900)
        self.assertIsNone(R.security_id("ATHERENERGY"))

    def test_hyphenated_and_ampersand_symbols_are_url_quoted(self):
        self.assertEqual(R.tg.chart_url("BAJAJ-AUTO", 16669),
                         "https://charts.dhan.co/?symbol=NSEE16669:BAJAJ-AUTO")
        self.assertEqual(R.tg.chart_url("M&M", 2031),
                         "https://charts.dhan.co/?symbol=NSEE2031:M%26M")

    def test_an_extra_name_without_an_id_still_links(self):
        markup = R.alert_text(self.event("ATHERENERGY"), markup=True)
        self.assertIn('<a href="https://charts.dhan.co/?symbol=NSE:ATHERENERGY">'
                      'ATHERENERGY</a>', markup)

    def test_the_parse_reject_retry_keeps_both_links(self):
        markup = R.alert_text(self.event("M&M"), markup=True)
        healed = R.tg._heal_html(markup)
        self.assertIn('<a href="https://charts.dhan.co/?symbol=NSEE2031:M%26M">', healed)
        self.assertIn("</a></b>", healed)
        self.assertNotIn("&lt;a", healed)
        self.assertIn(">M&amp;M</a></b>", healed)                # label survives the retry
        self.assertNotIn("&amp;amp;", healed)
        app = [ln for ln in healed.splitlines() if "dhan.go.link" in ln]
        self.assertEqual(len(app), 1)
        self.assertTrue(app[0].startswith("📱 <a href=\"https://dhan.go.link/"))
        self.assertIn("&amp;adj_deeplink=dhan%3A%2F%2FLogin", app[0])

    def test_the_alert_body_is_otherwise_unchanged(self):
        markup = R.alert_text(self.event(), markup=True)
        plain = R.alert_text(self.event(), markup=False)
        body = markup.splitlines()[1]
        self.assertEqual(re.sub(r"<[^>]+>", "", body).replace("&amp;", "&"),
                         plain.splitlines()[1])


class TestAlertSelfTest(unittest.TestCase):
    """--test-alert must prove the links, not just connectivity."""

    def test_self_test_sends_a_labelled_sample_with_both_links(self):
        sent = []
        with patch.object(R, "telegram_targets", return_value=[("tok", "chat")]), patch.object(
                R.tg, "send_message_to", side_effect=lambda t, c, text: sent.append(text) or True):
            self.assertTrue(R.test_alert())
        self.assertEqual(len(sent), 2)
        self.assertIn("M16 bot connected", sent[0])
        sample = sent[1]
        self.assertTrue(sample.startswith("🧪 M16 SAMPLE ALERT"))
        self.assertIn('<b><a href="https://charts.dhan.co/?symbol=', sample)
        self.assertIn("dhan.go.link", sample)
        self.assertIn(">Chart</a>", sample)
        self.assertNotIn('&adj_', sample)          # attributes stay escaped

    def test_a_failed_sample_send_fails_the_self_test(self):
        with patch.object(R, "telegram_targets", return_value=[("tok", "chat")]), patch.object(
                R.tg, "send_message_to", side_effect=[True, False]):
            self.assertFalse(R.test_alert())


class AppLinkProbeTests(unittest.TestCase):
    """--probe-app-links must offer the plausible in-app chart routes to test."""

    def test_candidates_cover_the_plausible_shapes(self):
        urls = [u for _, u in R.tg.app_link_candidates("AXISBANK", 5900)]
        self.assertTrue(all(u.startswith("dhan://") for u in urls))
        self.assertEqual(len(urls), len(set(urls)))                    # no duplicates
        self.assertIn("dhan://Chart?symbol=AXISBANK", urls)
        self.assertIn("dhan://Chart?securityId=5900&exchangeSegment=NSE_EQ", urls)
        self.assertIn("dhan://Chart?symbol=NSEE5900:AXISBANK", urls)   # raw, quoted once later

    def test_each_candidate_is_reachable_from_telegram_as_an_https_link(self):
        # Telegram only follows http(s); a raw dhan:// anchor never opens anything.
        for _, route in R.tg.app_link_candidates("AXISBANK", 5900):
            url = R.tg.app_url("AXISBANK", 5900, route)
            self.assertTrue(url.startswith("https://dhan.go.link/"), url)
            self.assertNotIn("%25", url)                                # no double-encoding
            self.assertIn("adj_deeplink=dhan%3A%2F%2F", url)

    def test_the_probe_message_lists_every_link_numbered(self):
        captured = {}
        with patch("builtins.print", side_effect=lambda *a, **k: captured.setdefault("out", a[0])):
            self.assertTrue(R.probe_app_links("AXISBANK", dry_run=True))
        text = captured["out"]
        self.assertIn("Dhan app chart-link probe (v2)", text)
        self.assertIn("0. Login (control", text)
        self.assertIn('href="https://dhan.go.link/?adj_t=tunb1sj&amp;adj_deeplink=dhan%3A%2F%2FChart'
                      '%3Fsymbol%3DAXISBANK', text)
        self.assertIn("&amp;adj_fallback=", text)                      # escaped attribute
        self.assertNotIn('href="dhan://', text)                        # never a dead raw scheme
        for i in range(0, 13):
            self.assertIn(f"\n{i}. ", text)

    def test_probe_delivers_and_reports_destination_failures(self):
        with patch.object(R, "telegram_targets", return_value=[("t", "c")]), patch.object(
                R.tg, "send_message_to", return_value=True) as send:
            self.assertTrue(R.probe_app_links("AXISBANK"))
            self.assertEqual(send.call_count, 1)
            self.assertIn("https://dhan.go.link/", send.call_args[0][2])


DETAILED_MASTER = """SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_CUSTOM_SYMBOL,SEM_INSTRUMENT_NAME
NSE,E,11536,TCS,TCS,EQUITY
NSE,E,2885,RELIANCE,RELIANCE,EQUITY
NSE,E,5900,AXISBANK,AXISBANK,EQUITY
BSE,E,500325,RELIANCE,RELIANCE,EQUITY
NSE,D,5001,NIFTY,FUTIDX,FUTIDX
"""
COMPACT_MASTER = """EXCH_ID,SEGMENT,SECURITY_ID,SYMBOL,INSTRUMENT
NSE,E,5900,AXISBANK,EQUITY
NSE,E,2031,M&M,EQUITY
"""
# Same symbol in two series plus a name that only lives in the BSE book: exactly
# the shape that left HEG/GSPL/GUJGASLTD/JBCHEPHARM without a Dhan id in the
# 2026-11-27 run.
MIXED_MASTER = """SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_CUSTOM_SYMBOL,SEM_INSTRUMENT_NAME
NSE,E,5900,AXISBANK,AXISBANK,EQUITY
BSE,E,5901,AXISBANK,AXISBANK,EQUITY
NSE,BE,1234,HEG,HEG,EQUITY
NSE,E,1235,HEG,HEG,EQUITY
BSE,BE,500182,GSPL,GSPL,EQUITY
NSE,E,1236,"M&M","M&M",EQUITY
"""
SHIFTED_MASTER = """EXCH_ID,SEGMENT,SECURITY_ID,SYMBOL,INSTRUMENT
NSE,E,999,AXISBANK,EQUITY
"""
# The 2026-11-27 18:47Z master listed MOTHERSON twice: a blank-instrument row
# (25510) ahead of the real equity row (4204). Accepting the blank row shadowed
# the trusted id and took the agreement down to 208/209.
SECOND_MASTER = """EXCH_ID,SEGMENT,SECURITY_ID,SYMBOL,INSTRUMENT
NSE,E,5324,GSPL,EQUITY
"""
SHADOW_MASTER = """SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_CUSTOM_SYMBOL,SEM_INSTRUMENT_NAME
NSE,E,25510,MOTHERSON,MOTHERSON,
NSE,E,4204,MOTHERSON,MOTHERSON,EQUITY
"""


class DhanIdTests(unittest.TestCase):
    """Extra/mapped names need a Dhan id: candle fallback + pinned chart link."""

    def test_detailed_master_keeps_nse_equity_only(self):
        parsed = dhan_ids.parse_master(DETAILED_MASTER)
        self.assertEqual(parsed, {"TCS": 11536, "RELIANCE": 2885, "AXISBANK": 5900})

    def test_compact_master_layout_also_parses(self):
        self.assertEqual(dhan_ids.parse_master(COMPACT_MASTER), {"AXISBANK": 5900, "M&M": 2031})

    def test_unknown_layout_parses_to_nothing(self):
        self.assertEqual(dhan_ids.parse_master("foo,bar\n1,2\n"), {})

    def test_trade_to_trade_series_is_kept_and_equity_series_wins(self):
        # NSE/BE is a real chartable id; when the same name also trades in the
        # ordinary series that one must win regardless of file order.
        self.assertEqual(dhan_ids.parse_master(MIXED_MASTER),
                         {"AXISBANK": 5900, "HEG": 1235, "M&M": 1236})

    def test_watch_reports_where_an_unresolved_name_lives(self):
        parsed, seen = dhan_ids.parse_master(MIXED_MASTER, watch=["GSPL", "HEG", "GONE"])
        self.assertNotIn("GSPL", parsed)          # BSE-only → still no NSE id
        self.assertEqual(seen["GSPL"], "BSE/BE/EQUITY")   # …but we can say why
        self.assertEqual(seen["HEG"], "NSE/BE/EQUITY")    # first row for that ticker
        self.assertNotIn("GONE", seen)            # not listed at all

    def test_fetch_text_skips_an_empty_body_and_falls_through(self):
        class R:
            def __init__(self, ok, text):
                self.ok, self.text = ok, text

        def fake_get(url, timeout=0):
            return R(url.endswith("good"), COMPACT_MASTER if url.endswith("good") else "")

        with patch.object(dhan_ids.requests, "get", side_effect=fake_get):
            text, url = dhan_ids.fetch_text(["https://x/empty", "https://x/good"])
        self.assertEqual(text, COMPACT_MASTER)
        self.assertEqual(url, "https://x/good")
        with patch.object(dhan_ids.requests, "get", return_value=R(False, "")):
            with self.assertRaises(RuntimeError):
                dhan_ids.fetch_text(["https://x/404"])

    def test_a_blank_instrument_row_cannot_shadow_the_equity_row(self):
        self.assertEqual(dhan_ids.parse_master(SHADOW_MASTER), {"MOTHERSON": 4204})

    def test_watch_still_reports_a_name_that_only_has_a_blank_instrument_row(self):
        parsed, seen = dhan_ids.parse_master(SHADOW_MASTER, watch=["MOTHERSON"])
        self.assertEqual(parsed, {"MOTHERSON": 4204})
        self.assertEqual(seen["MOTHERSON"], "NSE/E/?")   # the unqualified row

    def test_a_name_missing_from_one_master_is_found_in_the_next(self):
        def fake(urls, timeout=90):
            if "detailed" in urls[0]:
                return MIXED_MASTER, urls[0]
            if "compact" in urls[0]:
                return SECOND_MASTER, urls[0]
            raise RuntimeError("HTTP 404")

        with patch.object(dhan_ids, "fetch_text", side_effect=fake):
            ids, seen, tried = dhan_ids.resolve_from_masters(
                ["AXISBANK", "GSPL", "ZZZZ"],
                ["https://x/detailed.csv", "https://x/compact.csv", "https://x/dead.csv"])
        self.assertEqual(ids.get("AXISBANK"), 5900)
        self.assertEqual(ids.get("GSPL"), 5324)      # from the compact file
        self.assertNotIn("ZZZZ", ids)
        self.assertEqual(tried, ["https://x/detailed.csv", "https://x/compact.csv",
                                 "https://x/dead.csv"])

    def test_resolve_from_masters_never_raises_when_every_source_fails(self):
        with patch.object(dhan_ids, "fetch_text", side_effect=RuntimeError("offline")):
            ids, seen, tried = dhan_ids.resolve_from_masters(["HEG"], ["https://x/a"])
        self.assertEqual((ids, seen, tried), ({}, {}, ["https://x/a"]))

    def test_disagreements_names_the_symbol_and_both_ids(self):
        self.assertEqual(
            dhan_ids.disagreements({"MOTHERSON": 25510, "TCS": 11536},
                                   {"MOTHERSON": 4204, "TCS": 11536}),
            {"MOTHERSON": "4204->25510"})
        self.assertEqual(dhan_ids.disagreements({"TCS": 11536}, {"TCS": 11536}), {})

    def test_validation_accepts_a_matching_map(self):
        with patch.object(dhan_ids, "_MIN_AGREED", 1):
            ok, agreed, checked = dhan_ids.validate({"TCS": 11536, "X": 1}, {"TCS": 11536})
        self.assertTrue(ok)
        self.assertEqual((agreed, checked), (1, 1))

    def test_validation_rejects_a_shifted_map(self):
        with patch.object(dhan_ids, "_MIN_AGREED", 1):
            ok, agreed, checked = dhan_ids.validate({"TCS": 99, "RELIANCE": 98},
                                                      {"TCS": 11536, "RELIANCE": 2885})
        self.assertFalse(ok)
        self.assertEqual((agreed, checked), (0, 2))

    def test_save_writes_only_the_wanted_symbols_and_load_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "ids.csv"
            n = dhan_ids.save({"TCS": 11536, "ZZZ": 1}, ["TCS", "AXISBANK"], fp)
            self.assertEqual(n, 1)
            self.assertEqual(dhan_ids.load(fp), {"TCS": 11536})
            self.assertTrue(fp.read_text().startswith("symbol,securityId\n"))

    def test_refresh_rejects_a_disagreeing_master_without_writing(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                dhan_ids, "MAP_FILE", Path(tmp) / "ids.csv"), patch.object(
                dhan_ids, "_MIN_AGREED", 1), patch.object(
                dhan_ids, "fetch_text", return_value=(SHIFTED_MASTER, "test://master")):
            self.assertFalse(R.shared.L.mode_refresh_dhan_ids())
            self.assertFalse((Path(tmp) / "ids.csv").exists())

    def test_refresh_accepts_and_limits_the_map_to_the_universe(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                dhan_ids, "MAP_FILE", Path(tmp) / "ids.csv"), patch.object(
                dhan_ids, "_MIN_AGREED", 1), patch.object(
                dhan_ids, "_MIN_AGREEMENT", 0.0), patch.object(
                dhan_ids, "fetch_text", return_value=(MIXED_MASTER, "test://master")), \
                patch.object(R.shared.L, "bootstrap_symbols", return_value=["AXISBANK", "HEG"]):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(R.shared.L.mode_refresh_dhan_ids())
            loaded = dhan_ids.load(Path(tmp) / "ids.csv")
            self.assertEqual(loaded.get("AXISBANK"), 5900)
            self.assertNotIn("NOT_IN_UNIVERSE", loaded)

    def test_refresh_names_every_id_that_disagrees_with_the_trusted_map(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                dhan_ids, "MAP_FILE", Path(tmp) / "ids.csv"), patch.object(
                dhan_ids, "_MIN_AGREED", 1), patch.object(
                dhan_ids, "_MIN_AGREEMENT", 0.0), patch.object(
                dhan_ids, "fetch_text", return_value=(SHIFTED_MASTER, "test://master")), \
                patch.object(R.shared.L, "FNO_SID", {"AXISBANK": 5900}), \
                patch.object(R.shared.L, "bootstrap_symbols", return_value=["AXISBANK"]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertTrue(R.shared.L.mode_refresh_dhan_ids())
            self.assertIn("disagreements={'AXISBANK': '5900->999'}", buf.getvalue())
            # …and the map keeps the trusted id, never the master's.
            self.assertEqual(dhan_ids.load(Path(tmp) / "ids.csv"), {"AXISBANK": 5900})

    def test_refresh_keeps_a_master_id_for_a_name_whose_fno_id_is_blank(self):
        # A blank fno_universe id means "not pinned yet", not "authoritative":
        # the refresh must write the master's id for ACUTAAS-style names instead
        # of overwriting it with the blank.
        master = ("SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,"
                  "SEM_CUSTOM_SYMBOL,SEM_INSTRUMENT_NAME\n"
                  "NSE,E,5900,AXISBANK,AXISBANK,EQUITY\n"
                  "NSE,E,777,ACUTAAS,ACUTAAS,EQUITY\n")
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                dhan_ids, "MAP_FILE", Path(tmp) / "ids.csv"), patch.object(
                dhan_ids, "_MIN_AGREED", 1), patch.object(
                dhan_ids, "fetch_text", return_value=(master, "test://master")), \
                patch.object(R.shared.L, "FNO_SID", {"AXISBANK": 5900, "ACUTAAS": ""}), \
                patch.object(R.shared.L, "bootstrap_symbols",
                             return_value=["AXISBANK", "ACUTAAS"]):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(R.shared.L.mode_refresh_dhan_ids())
            self.assertEqual(dhan_ids.load(Path(tmp) / "ids.csv"),
                             {"AXISBANK": 5900, "ACUTAAS": 777})

    def test_refresh_uses_the_second_master_for_a_name_the_first_one_lacks(self):
        def fake(urls=dhan_ids.MASTER_URLS, timeout=90):
            if "detailed" in urls[0]:
                return MIXED_MASTER, urls[0]
            return SECOND_MASTER, urls[0]

        with tempfile.TemporaryDirectory() as tmp, patch.object(
                dhan_ids, "MAP_FILE", Path(tmp) / "ids.csv"), patch.object(
                dhan_ids, "_MIN_AGREED", 1), patch.object(
                dhan_ids, "_MIN_AGREEMENT", 0.0), patch.object(
                dhan_ids, "MASTER_URLS", ("https://x/detailed.csv", "https://x/compact.csv")), \
                patch.object(dhan_ids, "fetch_text", side_effect=fake), \
                patch.object(R.shared.L, "bootstrap_symbols",
                             return_value=["AXISBANK", "GSPL"]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertTrue(R.shared.L.mode_refresh_dhan_ids())
            out = buf.getvalue()
            self.assertIn("DHAN IDS fallback=['GSPL']", out)
            self.assertIn("unresolved=[]", out)
            self.assertEqual(dhan_ids.load(Path(tmp) / "ids.csv").get("GSPL"), 5324)

    def test_refresh_logs_why_a_name_stayed_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                dhan_ids, "MAP_FILE", Path(tmp) / "ids.csv"), patch.object(
                dhan_ids, "_MIN_AGREED", 1), patch.object(
                dhan_ids, "_MIN_AGREEMENT", 0.0), patch.object(
                dhan_ids, "fetch_text", return_value=(MIXED_MASTER, "test://master")), \
                patch.object(R.shared.L, "bootstrap_symbols",
                             return_value=["AXISBANK", "GSPL", "HEG", "NOWHERE"]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertTrue(R.shared.L.mode_refresh_dhan_ids())
            out = buf.getvalue()
            self.assertIn("unresolved=['GSPL', 'NOWHERE']", out)
            self.assertIn("'GSPL': 'BSE/BE/EQUITY'", out)
            self.assertIn("'NOWHERE': 'NOT LISTED'", out)

    def test_an_extra_name_with_a_dhan_id_gets_the_pinned_chart_key(self):
        with patch.dict(R.shared.L.SID, {"HEG": 1234}, clear=False):
            self.assertEqual(R.security_id("HEG"), 1234)
            event = dict(symbol="HEG", side="BUY", price=100.0, bos=99.0, pullback="none",
                         signal="CLOSE_CONFIRMED",
                         seed=pd.Timestamp("2026-11-20 09:30", tz="Asia/Kolkata"),
                         bar=pd.Timestamp("2026-11-20 09:45", tz="Asia/Kolkata"),
                         observed=pd.Timestamp("2026-11-20 09:45:20", tz="Asia/Kolkata"),
                         kind="CLOSE_CONFIRMED", sector_gate={"status": "disabled"})
            markup = R.alert_text(event, markup=True)
        self.assertIn('href="https://charts.dhan.co/?symbol=NSEE1234:HEG"', markup)

    def test_the_universe_ids_never_override_fno_universe_csv(self):
        # A real F&O id is authoritative.  A blank id means unresolved in the
        # F&O file, so the best-effort Dhan fallback may fill it (and must not
        # be overwritten with a blank); with no fallback it remains blank.
        fallback = dhan_ids.load(R.ROOT / dhan_ids.MAP_FILE)
        for symbol, fno_id in R.shared.L.FNO_SID.items():
            if fno_id:
                self.assertEqual(R.shared.L.SID[symbol], fno_id)
            else:
                self.assertEqual(R.shared.L.SID[symbol], fallback.get(symbol, ""))


class BootstrapTests(unittest.TestCase):
    """The 08:45 history refresh must cover every symbol the models can name."""

    def test_bootstrap_covers_the_fno_universe_and_every_mapped_name(self):
        import live_runner as L
        syms = L.bootstrap_symbols()
        fno = [r['symbol'] for r in csv.DictReader((R.ROOT / 'fno_universe.csv').open())]
        mapped = [r['symbol'] for r in csv.DictReader((R.ROOT / 'fno_sector_map.csv').open())]
        self.assertEqual(len(syms), len(set(syms)))              # no duplicates
        self.assertEqual(syms[:len(fno)], fno)                   # F&O first, in file order
        extras = {s for s, _ in R.extra_universe()}
        self.assertEqual(set(syms), set(mapped))                 # 224 F&O + every mapped name
        self.assertEqual(len(syms), len(fno) + len(extras))      # 361 today
        self.assertEqual(len(syms), len(set(mapped)))
        self.assertTrue({s for s, _ in R.extra_universe()} <= set(syms))

    def test_bootstrap_retries_yahoo_once_before_giving_up(self):
        import live_runner as L
        frame = pd.DataFrame([dict(dt='2026-11-27 15:25:00+05:30', open=1, high=1, low=1,
                                   close=1, volume=1)])
        with patch.object(L.feeds, 'fetch_bars_yahoo', side_effect=[None, frame]) as fetch, \
                patch.object(L.time, 'sleep'):
            got = L._bootstrap_one('AXISBANK', '2026-08-01 09:15:00', '2026-11-27 15:30:00')
        self.assertIs(got, frame)
        self.assertEqual(fetch.call_count, 2)
        with patch.dict(os.environ, {'DHAN_TOKEN': ''}), patch.object(
                L.feeds, 'fetch_bars_yahoo', return_value=None) as fetch, patch.object(L.time, 'sleep'):
            self.assertIsNone(L._bootstrap_one('NOPE', 'a', 'b'))
        self.assertEqual(fetch.call_count, 2)

    def test_renamed_tickers_are_the_real_nse_symbols(self):
        mapped = {r['symbol']: r['sector'] for r in csv.DictReader((R.ROOT / 'fno_sector_map.csv').open())}
        self.assertEqual(mapped.get('APLLTD'), 'PHA')            # Alembic Pharmaceuticals
        self.assertEqual(mapped.get('BSOFT'), 'IT')              # Birlasoft
        for stale in ('ALEMBICPHARMA', 'BIRLASOFT', 'GEOJIT', 'GEOJITFSL'):
            self.assertNotIn(stale, mapped)          # GEOJITFSL left with the Rs 100 floor
        extras = {s for s, _ in R.extra_universe()}
        self.assertTrue({'APLLTD', 'BSOFT'} <= extras)
        fno = {r['symbol'] for r in csv.DictReader((R.ROOT / 'fno_universe.csv').open())}
        self.assertEqual(len(mapped), len(fno) + len(extras))


class BasketMembershipTests(unittest.TestCase):
    """BEML joins the DEF group without touching any sector score."""

    def test_beml_is_in_the_defence_group(self):
        rows = {r['symbol']: r['sector'] for r in csv.DictReader((R.ROOT / 'fno_sector_map.csv').open())}
        self.assertEqual(rows.get('BEML'), 'DEF')
        self.assertEqual(R.shared.SECTOR_OF.get('BEML'), 'DEF')
        self.assertIn('BEML', R.shared.SEC_STOCKS['DEF'])
        self.assertTrue({'BDL', 'BEL', 'BEML', 'COCHINSHIP', 'HAL', 'MAZDOCK', 'SOLARINDS'}
                        <= set(R.shared.SEC_STOCKS['DEF']))
        # The DEF group holds the whole defence complex; the basket that weights
        # the (official) DEF score is still the F&O six.
        self.assertEqual(sorted(R.shared.SEC_STOCKS['DEF']),
                         sorted(['BDL', 'BEL', 'BEML', 'COCHINSHIP', 'HAL', 'MAZDOCK', 'SOLARINDS',
                                 'GRSE', 'PARAS', 'DATAPATTNS', 'ASTRAMICRO',
                                 'MTARTECH', 'ZENTEC', 'AZAD', 'DCXINDIA', 'IDEAFORGE']))

    def test_def_is_an_index_sector_so_no_synthetic_basket_changes(self):
        self.assertEqual(R.shared.FM.OFFICIAL_TICKERS.get('DEF'), 'NIFTY_IND_DEFENCE.NS')
        self.assertNotIn('DEF', R.shared.MEMBERS)          # score = published index
        self.assertEqual(len(R.shared.MEMBERS), 13)

    def test_beml_is_still_scanned_by_m16(self):
        self.assertIn(('BEML', 'DEF'), R.extra_universe())
        self.assertNotIn('BEML', {r['symbol'] for r in csv.DictReader((R.ROOT / 'fno_universe.csv').open())})

    def test_every_extra_name_is_mapped_to_the_sector_it_declares(self):
        mapped = {r['symbol']: r['sector'] for r in csv.DictReader((R.ROOT / 'fno_sector_map.csv').open())}
        extras = R.extra_universe()
        self.assertEqual(len(extras), len({s for s, _ in extras}))          # no duplicates
        fno = {r['symbol'] for r in csv.DictReader((R.ROOT / 'fno_universe.csv').open())}
        self.assertEqual({s for s, _ in extras} & fno, set())               # never an F&O name
        self.assertGreaterEqual(len(extras), 100)                           # 139 today
        mismatched = [(s, k, mapped.get(s)) for s, k in extras if mapped.get(s) != k]
        self.assertEqual(mismatched, [])
        self.assertEqual(R.shared.SECTOR_OF.get('THERMAX'), 'CAPGOODS')
        self.assertEqual(R.shared.SECTOR_OF.get('THOMASCOOK'), 'TRAVEL')
        self.assertEqual(R.shared.SECTOR_OF.get('KPRMILL'), 'TEXTILE')

    def test_sector_map_is_unique_and_covers_the_whole_scan_universe(self):
        rows = [r for r in csv.DictReader((R.ROOT / 'fno_sector_map.csv').open())]
        syms = [r['symbol'] for r in rows]
        self.assertEqual(len(syms), len(set(syms)))          # one home sector each
        fno = {r['symbol'] for r in csv.DictReader((R.ROOT / 'fno_universe.csv').open())}
        self.assertEqual(len(rows), len(fno) + len(R.extra_universe()))   # 395 today
        self.assertEqual(syms.count('BEML'), 1)              # the one deliberate dupe
        self.assertEqual(fno | {s for s, _ in R.extra_universe()}, set(syms))

    def test_synthetic_baskets_are_weighted_by_fno_constituents_only(self):
        fno = {r['symbol'] for r in csv.DictReader((R.ROOT / 'fno_universe.csv').open())}
        for basket in R.shared.MEMBERS.values():
            self.assertTrue(set(basket) <= fno, set(basket) - fno)
        self.assertEqual(len(R.shared.MEMBERS), 13)
        # 71: 67 at the 02-Dec lock (COROMANDEL + NAVINFLUOR (CHEMICALS) and
        # DATAPATTNS (DEF) gained F&O contracts on 28-Oct-2026 and now weight
        # their synthetic baskets; KARURVYSYA (BANK) is official-index, so it
        # never enters one), then at the 30-Dec-2026 update: +ACUTAAS
        # (CHEMICALS, 25-Nov), +APARINDS/HBLENGINE/SYRMA/TDPOWERSYS (CAPGOODS)
        # and +GROWW (CAPMKTS), -IEX (CAPMKTS, demoted to extras) and
        # -INOXWIND (GREEN, demoted to extras, so it no longer weights the
        # GREEN basket). 67+1+4+1-1-1 = 71.
        self.assertEqual(sum(len(v) for v in R.shared.MEMBERS.values()), 71)
        self.assertNotIn('THERMAX', R.shared.MEMBERS['CAPGOODS'])
        self.assertNotIn('BEML', R.shared.MEMBERS.get('DEF', []))
        # and every non-official group is exactly map ∩ F&O
        rows = [r for r in csv.DictReader((R.ROOT / 'fno_sector_map.csv').open())]
        for sec, basket in R.shared.MEMBERS.items():
            expected = sorted(r['symbol'] for r in rows if r['sector'] == sec and r['symbol'] in fno)
            self.assertEqual(sorted(basket), expected, sec)

    def test_grouped_names_without_a_board_name_the_sector(self):
        line, _ = R.sector_context_lines(dict(status='unknown', sector='TEXTILE',
                                              reason='home sector unavailable'))
        self.assertIn('TEXTILE is grouped but has no board', line)
        self.assertIn('sector unverified', line)
        self.assertNotIn('TEXTILE', R.shared.SEC_STOCKS.get('__none__', []))

    def test_media_is_an_index_sector_so_its_new_members_get_a_real_board(self):
        self.assertEqual(R.shared.FM.OFFICIAL_TICKERS.get('MEDIA'), '^CNXMEDIA')
        self.assertEqual(sorted(R.shared.SEC_STOCKS['MEDIA']),
                         ['NAZARA', 'PVRINOX', 'SAREGAMA', 'SUNTV'])   # ZEEL left: Rs 67
        self.assertNotIn('MEDIA', R.shared.MEMBERS)     # score = published index

    def test_m6_never_fetches_a_basket_name_it_cannot_enter(self):
        cache = {'BEL': {}, 'HAL': {}}
        self.assertEqual(R.shared.entry_candidates({'DEF': ['BUY']}, cache), ['BEL', 'HAL'])
        self.assertNotIn('BEML', R.shared.entry_candidates({'DEF': ['BUY']}, cache))
        self.assertEqual(R.shared.entry_candidates({}, cache), [])


class ExtraUniverseTests(unittest.TestCase):
    def test_extra_universe_is_parsed_and_installed_without_touching_baskets(self):
        rows = [('GRSE', 'DEF'), ('PARAS', 'DEF')]
        for sym in ('GRSE', 'PARAS'):          # main() may already have installed them
            if sym in R.shared.L.SYMS:
                R.shared.L.SYMS.remove(sym)
        before_basket = {k: list(v) for k, v in R.shared.MEMBERS.items()}
        with patch.object(R, 'extra_universe', return_value=rows):
            added = R.install_extra_universe()
        self.assertEqual(sorted(added), ['GRSE(DEF)', 'PARAS(DEF)'])
        self.assertIn('GRSE', R.shared.L.SYMS)
        self.assertEqual(R.shared.SECTOR_OF['GRSE'], 'DEF')
        self.assertEqual({k: list(v) for k, v in R.shared.MEMBERS.items()}, before_basket)
        for sym in ('GRSE', 'PARAS'):
            R.shared.L.SYMS.remove(sym)
            R.shared.SECTOR_OF.pop(sym, None)

    def test_extra_universe_can_be_disabled(self):
        with patch.dict(os.environ, {'M16_EXTRA_UNIVERSE': '0'}):
            self.assertEqual(R.extra_universe(), [])

    def test_shipped_extra_universe_covers_the_defence_names(self):
        names = {sym for sym, _ in R.extra_universe()}
        # DATAPATTNS gained an F&O contract (28-Oct-2026) and moved into the
        # F&O universe, so it is no longer a scan-only defence extra.
        self.assertTrue({'GRSE', 'PARAS', 'ASTRAMICRO', 'BEML'} <= names)

    def test_shipped_extra_universe_is_broad_and_never_duplicates_the_fno_list(self):
        rows = R.extra_universe()
        fno = {r['symbol'] for r in csv.DictReader((R.ROOT / 'fno_universe.csv').open())}
        names = [sym for sym, _ in rows]
        self.assertGreaterEqual(len(rows), 100)                 # 137 today, all major sectors
        self.assertEqual(len(names), len(set(names)))           # no duplicate symbols
        self.assertEqual(set(names) & fno, set())               # never re-add an F&O name
        self.assertTrue(all(sym == sym.upper() and sector for sym, sector in rows))
        self.assertTrue(all(re.fullmatch(r'[A-Z0-9&-]{2,20}', sym) for sym in names))
        sectors = {sector for _, sector in rows}
        # BANK dropped out (KARURVYSYA was its only extra and gained an F&O
        # contract on 28-Oct-2026, moving into the F&O universe).
        self.assertTrue({'AUTO', 'CAPGOODS', 'CHEMICALS', 'DEF', 'FIN', 'IT', 'MEDIA',
                         'MET', 'PHA', 'REALTY', 'TEXTILE'} <= sectors)
        self.assertGreaterEqual(len(sectors), 25)

    def test_every_extra_name_clears_the_intraday_floors(self):
        """Price, liquidity, range (2.5%) and history: the four membership tests.

        Measured to the freeze date. The floors are rolling 20-session means, so by
        2026-12-01 six names sat 0.01-0.08pp under the range floor purely because
        the window rolled onto a narrow session - a prune decision for the morning
        drift report, not a reason to fail the live workflow's regressions (whose
        failure skips the EOD handoff). See analysis/m16_verify_universe.py.
        """
        import statistics as st
        from collections import defaultdict
        if not HISTORY_DIR.is_dir():
            self.skipTest(NO_HISTORY)
        lock_date = '2026-11-30'
        bad = []
        for sym, _ in R.extra_universe():
            path = R.ROOT / 'data' / 'history' / f'{sym}.csv'
            if not path.exists():
                bad.append((sym, 'no history'))
                continue
            high, low, close, vol = defaultdict(float), defaultdict(lambda: float('inf')), {}, defaultdict(float)
            for row in csv.DictReader(path.open()):
                day = row['dt'][:10]
                if day > lock_date:
                    continue
                high[day] = max(high[day], float(row['high']))
                low[day] = min(low[day], float(row['low']))
                close[day] = float(row['close'])
                vol[day] += float(row['volume'])
            days = sorted(high)[-20:]
            last = close[days[-1]]
            turnover = st.mean(vol[d] for d in days) * last / 1e7
            rng = st.mean((high[d] - low[d]) / close[d] * 100 for d in days)
            if last < 100:
                bad.append((sym, f'close {last:.2f}'))
            elif turnover < 10:
                bad.append((sym, f'Rs {turnover:.2f}cr/day'))
            elif rng < 2.5:
                bad.append((sym, f'range {rng:.2f}%'))
        self.assertEqual(bad, [])

    def test_every_documented_sector_label_exists_in_the_sector_map(self):
        sectors = {r['sector'] for r in csv.DictReader((R.ROOT / 'fno_sector_map.csv').open())}
        labels = {sector for _, sector in R.extra_universe()}
        self.assertEqual(labels - sectors, set())          # every extra mapped
        self.assertTrue({'TEXTILE', 'MEDIA', 'SUGAR', 'SHIPPING'} <= sectors)

    def test_extra_without_history_is_dormant_and_fno_names_are_not(self):
        cache = {sym: dict(ok=True, last_day='2026-11-26') for sym in R.shared.L.SYMS if sym in ('AXISBANK', 'SBIN')}
        cache['GRSE'] = dict(ok=False)
        cache['TITAN'] = dict(ok=True, last_day='2026-11-26')
        dormant = R.inactive_symbols(cache)
        self.assertIn('GRSE', dormant)          # cannot seed without prior-day history
        self.assertNotIn('AXISBANK', dormant)
        self.assertNotIn('TITAN', dormant)

    def test_bootstrap_fetches_the_extra_universe_too(self):
        import live_runner
        names = live_runner.extra_universe_symbols()
        self.assertGreaterEqual(len(names), 100)      # 139 today
        self.assertIn('GRSE', names)
        fno = {r['symbol'] for r in csv.DictReader((R.ROOT / 'fno_universe.csv').open())}
        self.assertEqual(set(names) & fno, set())     # never re-fetch an F&O name
        with patch.dict(os.environ, {'M16_EXTRA_UNIVERSE': '0'}):
            self.assertEqual(live_runner.extra_universe_symbols(), [])

    def test_extra_sector_without_a_basket_says_unverified(self):
        gate = dict(status='unknown', sector='MEDIA', reason='MEDIA not in the persistence board')
        line, _ = R.sector_context_lines(gate)
        self.assertIn('MEDIA not in the persistence board', line)
        self.assertIn('sector unverified', line)


HISTORY_DIR = Path(__file__).parent / 'data' / 'history'
# data/history is regenerated by workflow 2 "Bootstrap" and is not tracked, so a
# checkout (and CI) can legitimately have no market data. The universe checks
# below measure the whole 361-name membership against it; without the files the
# measurement is vacuous, so they skip with the reason instead of failing.
NO_HISTORY = "data/history is not present (workflow 2 Bootstrap re-downloads it)"

class LockedUniverseTests(unittest.TestCase):
    """The scan universe is frozen at 361 = 224 F&O + 137 extras (30-Dec-2026)."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'm16_verify_universe', str(R.ROOT / 'analysis' / 'm16_verify_universe.py'))
        self.V = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.V)
        self.V._STATS.clear()

    def test_the_locked_numbers_are_361_224_137(self):
        self.assertEqual(self.V.LOCKED_FNO, 224)
        self.assertEqual(self.V.LOCKED_EXTRAS, 137)
        self.assertEqual(self.V.LOCKED_TOTAL, 361)

    def test_inoxwind_has_a_recorded_floor_exemption(self):
        """INOXWIND stays non-F&O by owner instruction despite the Rs 100 price criterion."""
        self.assertIn('INOXWIND', self.V.FLOOR_EXEMPTIONS)
        self.assertIn('INOXWIND', [s for s, _ in self.V.extra_rows()])
        _, facts = self.V.check()
        self.assertEqual(facts['floor_exemptions'], ['INOXWIND'])

    def test_the_files_hold_exactly_the_locked_universe(self):
        self.assertEqual(len(self.V.fno_symbols()), 224)
        self.assertEqual(len(self.V.extra_rows()), 137)
        self.assertEqual(len(self.V.sector_map()), 361)

    def test_the_verifier_reports_no_drift(self):
        if not HISTORY_DIR.is_dir():
            self.skipTest(NO_HISTORY)
        problems, facts = self.V.check(self.V.LOCK_DATE)
        self.assertEqual(problems, [])
        self.assertEqual((facts['fno'], facts['extras'], facts['total']), (224, 137, 361))

    def test_the_live_verifier_only_ever_reports_floor_drift(self):
        """Live floors may drift under a frozen list; structure never may."""
        problems, facts = self.V.check()
        self.assertEqual((facts['fno'], facts['extras'], facts['total']), (224, 137, 361))
        unexpected = [p for p in problems if not p.startswith('extras that no longer clear the floors:')]
        self.assertEqual(unexpected, [])

    def test_the_locked_universe_covers_30_sectors(self):
        self.assertEqual(self.V.check(self.V.LOCK_DATE)[1]['extra_sectors'], 30)

    def test_the_verifier_catches_a_wrong_lock(self):
        with patch.object(self.V, 'LOCKED_EXTRAS', 140):
            problems, _ = self.V.check()
        self.assertTrue(any('locked at 140' in p for p in problems), problems)

    def test_the_verifier_catches_a_dropped_name(self):
        rows = self.V.extra_rows()
        with patch.object(self.V, 'extra_rows', lambda: rows[1:]):
            problems, _ = self.V.check()
        self.assertTrue(any('extra universe' in p or 'sector map' in p for p in problems), problems)

    def test_the_verifier_catches_a_floor_breach(self):
        with patch.object(self.V, 'MIN_RANGE_PCT', 6.0):
            problems, _ = self.V.check()
        self.assertTrue(any('no longer clear the floors' in p for p in problems), problems)

    def test_the_verifier_exits_zero_on_the_locked_universe(self):
        if not HISTORY_DIR.is_dir():
            self.skipTest(NO_HISTORY)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.V.main(['--as-of', self.V.LOCK_DATE]), 0)
        self.assertIn('exactly the locked 361', out.getvalue())


class TradeTableTests(unittest.TestCase):
    """`analysis/m16_trade_table.py` - the desk's day list, cut to the locked 361."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'm16_trade_table', str(R.ROOT / 'analysis' / 'm16_trade_table.py'))
        self.T = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.T)
        self.fno, self.extras, _ = self.T.locked()

    def test_the_universe_cut_is_224_plus_137(self):
        self.assertEqual((len(self.fno), len(self.extras)), (224, 137))

    def test_the_30nov_list_keeps_only_locked_names(self):
        rows = self.T.load('2026-11-30')
        universe = self.fno | self.extras
        entries = [r for r in rows if r['is_entry']]
        self.assertEqual(len(entries), 50)                       # what the live run fired
        self.assertEqual(len([r for r in entries if r['symbol'] in universe]), 48)
        out = {r['symbol'] for r in entries if r['symbol'] not in universe}
        self.assertEqual(out, {'HONAUT', 'NATCOPHARM'})           # pruned after that session

    def test_the_rendered_table_keeps_the_frozen_column_order(self):
        md = self.T.render('2026-11-30', self.T.load('2026-11-30'), self.fno, self.extras)
        header = ('| symbol | grp | side | type | BOS level | entry | vs BOS | breakout | '
                  'first alert (delay) | best | worst | close |')
        self.assertIn(header, md)
        self.assertEqual(md.count(header), 2)                    # one per group, never interleaved
        self.assertIn('## F&O - 33 entries', md)
        self.assertIn('## Non-F&O - 15 entries', md)

    def test_sort_best_orders_each_group_from_best_to_worst(self):
        md = self.T.render('2026-11-30', self.T.load('2026-11-30'), self.fno, self.extras, 'best')
        for block in md.split('## ')[1:3]:
            vals = [float(line.split('|')[10].strip().rstrip('%'))
                    for line in block.splitlines() if line.startswith('| **')]
            self.assertTrue(vals, block[:80])
            self.assertEqual(vals, sorted(vals, reverse=True))
        fno_block = md.split('## F&O - 33 entries')[1].split('## ')[0]
        first = [l for l in fno_block.splitlines() if l.startswith('| **')][0]
        self.assertIn('**MUTHOOTFIN**', first)          # +2.20% best
        self.assertIn('Sorted best excursion', md)

    def test_an_unknown_sort_is_refused(self):
        with self.assertRaises(SystemExit):
            self.T.render('2026-11-30', self.T.load('2026-11-30'), self.fno, self.extras, 'sharpe')

    def test_the_default_sort_stays_chronological(self):
        md = self.T.render('2026-11-30', self.T.load('2026-11-30'), self.fno, self.extras)
        fno_block = md.split('## F&O - 33 entries')[1].split('## ')[0]
        rows = [l for l in fno_block.splitlines() if l.startswith('| **')]
        self.assertIn('**DMART**', rows[0])             # 09:35 first
        self.assertIn('Chronological by breakout candle', md)

    def test_the_pruned_names_are_shown_as_excluded_not_as_entries(self):
        md = self.T.render('2026-11-30', self.T.load('2026-11-30'), self.fno, self.extras)
        body, _, tail = md.partition('### Excluded')
        self.assertNotIn('**HONAUT**', body)
        self.assertNotIn('**NATCOPHARM**', body)
        self.assertIn('**HONAUT**', tail)

    def test_close_failed_rows_never_become_entries(self):
        rows = self.T.load('2026-11-30')
        failed = [r for r in rows if not r['is_entry']]
        self.assertEqual(len(failed), 10)
        md = self.T.render('2026-11-30', rows, self.fno, self.extras)
        self.assertIn('10 CLOSE_FAILED risk updates', md)
        for r in failed:
            self.assertNotIn(f"**{r['symbol']}** | F&O | {r['side']}", md)

    def test_vs_bos_is_signed_by_side(self):
        rows = {r['symbol']: r for r in self.T.load('2026-11-30') if r['is_entry']}
        buy = rows['MOTHERSON']                                  # BUY 165.46 over BOS 164.44
        sell = rows['COFORGE']                                   # SELL 2005.10 under BOS 2008.00
        self.assertGreater(buy['vs_bos'], 0)
        self.assertGreater(sell['vs_bos'], 0)
        self.assertAlmostEqual(buy['vs_bos'], (165.46 / 164.44 - 1) * 100, places=2)
        self.assertAlmostEqual(sell['vs_bos'], (1 - 2005.10 / 2008.00) * 100, places=2)


class ContinuationTests(unittest.TestCase):
    def test_manual_recovery_at_legacy_cap_preserves_state_and_automatic_cap(self):
        st = M.fresh_state(DAY)
        st.update(session_starts=12, events=[{'id': 'already-seen'}], cursors={'TEST': at('10:50').isoformat()})
        before = copy.deepcopy(st)
        with patch.dict(os.environ, {'M16_MAX_SESSION_STARTS': '12'}):
            with self.assertRaisesRegex(SystemExit, 'automatic restart cap'):
                R.register_session_start(st, automatic=True)
            self.assertEqual(st, before)
            R.register_session_start(st, automatic=False)
            self.assertEqual(st['session_starts'], 13)
            self.assertEqual(st['automatic_session_starts'], 12)
            self.assertEqual(st['events'], before['events'])
            self.assertEqual(st['cursors'], before['cursors'])
            with self.assertRaises(SystemExit):
                R.register_session_start(st, automatic=True)

    def test_manual_starts_do_not_consume_automatic_allowance(self):
        st = M.fresh_state(DAY)
        with patch.dict(os.environ, {'M16_MAX_SESSION_STARTS': '2'}):
            R.register_session_start(st, automatic=False)
            R.register_session_start(st, automatic=True)
            R.register_session_start(st, automatic=False)
            R.register_session_start(st, automatic=True)
            self.assertEqual(st['session_starts'], 4)
            self.assertEqual(st['automatic_session_starts'], 2)
            with self.assertRaises(SystemExit): R.register_session_start(st, automatic=True)

    def test_fib_and_sell_symmetry_two_alerts(self):
        for sell in (False, True):
            st, key = armed(sell)
            self.assertEqual(st['setups'][key]['phase'], 'armed')
            self.assertIn('FIB', st['setups'][key]['pullback'])
            b = bar("09:50", o=108, h=111, l=108, c=110.1)
            if sell:
                b = invert(b)
            M.running_bar(st, 'AXISBANK', b, at('09:52:00'))
            M.running_bar(st, 'AXISBANK', b, at('09:52:01'))
            self.assertEqual(len(st['events']), 1)
            M.closed_bar(st, 'AXISBANK', b, at('09:55:01'))
            self.assertEqual([e['kind'] for e in st['events']], ['RUNNING_BREAK', 'CLOSE_CONFIRMED'])
            self.assertEqual(st['setups'][key]['phase'], 'confirmed')
            self.assertEqual(len(st['outbox']), 2)

    def test_ema9_or_ema10(self):
        for n in (9, 10):
            st, key = armed()
            s = st['setups'][key]
            s['phase'] = 'rally'
            b = bar('09:50', o=109.3, h=109.5, l=109, c=109.2, e9=108, e10=108)
            b[f'ema{n}'] = 109.1
            M.closed_bar(st, 'AXISBANK', b, at('09:55:01'))
            self.assertEqual(s['phase'], 'armed')
            self.assertEqual(s['pullback'], f'EMA{n}')

    def test_failed_close_is_not_confirmed_entry(self):
        st, key = armed()
        b = bar('09:50', h=111, l=108, c=110.5)
        M.running_bar(st, 'AXISBANK', b, at('09:52'))
        b['close'] = 109
        M.closed_bar(st, 'AXISBANK', b, at('09:55:01'))
        self.assertEqual(st['events'][-1]['kind'], 'CLOSE_FAILED')
        self.assertEqual(st['setups'][key]['phase'], 'failed')

    def test_duplicate_seed_same_bos_alerts_once(self):
        st, key = armed()
        second = copy.deepcopy(st['setups'][key])
        second['id'] += ':other-label'
        st['setups'][second['id']] = second
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:52'))
        self.assertEqual(len(st['events']), 1)
        M.closed_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:55:01'))
        self.assertEqual(len(st['events']), 2)

    def test_converging_seeds_with_different_pullback_bars_alert_once(self):
        st, key = armed()
        second = copy.deepcopy(st['setups'][key])
        second.update(id=key + ':later-seed', signal='BUY-EX', signal_bar=at('09:35').isoformat(),
                      pullback_bar=at('09:40').isoformat())
        st['setups'][second['id']] = second
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:52'))
        self.assertEqual(len(st['events']), 1)
        self.assertEqual(len(st['outbox']), 1)
        self.assertEqual(len(st['events'][0]['coincident_original_signals']), 1)
        M.closed_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:55:01'))
        self.assertEqual([e['kind'] for e in st['events']], ['RUNNING_BREAK', 'CLOSE_CONFIRMED'])
        self.assertEqual(len(st['outbox']), 2)

    def test_deep_pullback_and_anchor_break_invalid(self):
        st, key = armed()
        st['setups'][key]['phase'] = 'rally'
        M.closed_bar(st, 'AXISBANK', bar('09:50', h=109, l=104, c=108), at('09:55:01'))
        self.assertEqual(st['setups'][key]['phase'], 'invalid')
        st, key = armed()
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=99, c=111), at('09:52'))
        self.assertEqual(st['setups'][key]['phase'], 'invalid')
        self.assertFalse(st['events'])

    def test_sideways_cannot_arm_even_with_ema_touch(self):
        for sell in (False, True):
            st = M.fresh_state(DAY)
            first = bar('09:30', h=104.02, l=100, c=104, e9=103.9, e10=103.8)
            sequence = [bar('09:35', h=104.04, l=103.9, c=104.01, e9=103.91, e10=103.81),
                        bar('09:40', h=104.06, l=103.9, c=104.02, e9=103.92, e10=103.82),
                        bar('09:45', h=104.05, l=103.9, c=104.01, e9=104, e10=103.95)]
            if sell:
                first = invert(first)
                sequence = list(map(invert, sequence))
            key = M.seed(st, 'A', 211 if sell else 111, 'EX', first, pd.DataFrame([first]))
            for b in sequence:
                M.closed_bar(st, 'A', b, M.stamp(b['dt'])+pd.Timedelta(minutes=5, seconds=1))
            self.assertEqual(st['setups'][key]['phase'], 'rally')
            self.assertFalse(st['setups'][key]['rally_evidence']['ready'])

    def test_rally_requires_efficiency_and_both_ema_slopes(self):
        def trail(closes, slopes):
            return [dict(close=c, ema9=100+slopes*i, ema10=99+slopes*i) for i,c in enumerate(closes)]
        self.assertFalse(M.rally_metrics(trail([100,102,100.2,102.2], 1), 1)['ready'])
        self.assertFalse(M.rally_metrics(trail([100,101,102], -1), 1)['ready'])
        self.assertTrue(M.rally_metrics(trail([100,101,102], 1), 1)['ready'])

    def test_either_ema_close_violation_permanently_invalidates(self):
        with patch.dict(os.environ, {'M16_EMA_TOLERANCE_PCT': '0'}):
            for sell in (False, True):
                for n in (9,10):
                    st, key = armed(sell)
                    b = bar('09:50', o=108, h=109, l=107, c=107.9, e9=107.5, e10=107.5)
                    b[f'ema{n}'] = 108
                    if sell:
                        b = invert(b)
                    M.closed_bar(st, 'AXISBANK', b, at('09:55:01'))
                    self.assertEqual(st['setups'][key]['phase'], 'invalid')
                    b = bar('09:55', h=112, l=108, c=111)
                    if sell:
                        b = invert(b)
                    M.running_bar(st, 'AXISBANK', b, at('09:56'))
                    self.assertFalse(st['events'])

    def test_shallow_ema_undercut_is_tolerated_and_recorded(self):
        # BDL 2026-11-27 11:15: close 1082.30 vs EMA9 1084.40 = 0.19% undercut.
        for sell in (False, True):
            st, key = armed(sell)
            b = bar('09:50', o=108, h=109, l=107, c=107.9, e9=108.0, e10=107.95)
            if sell:
                b = invert(b)
            M.closed_bar(st, 'AXISBANK', b, at('09:55:01'))
            self.assertEqual(st['setups'][key]['phase'], 'armed')
            self.assertAlmostEqual(st['setups'][key]['ema_undercut'], 0.1, places=1)

    def test_a_real_ema_break_still_invalidates(self):
        st, key = armed()
        b = bar('09:50', o=108, h=109, l=107, c=106.0, e9=108.0, e10=107.9)  # 1.9% under
        M.closed_bar(st, 'AXISBANK', b, at('09:55:01'))
        self.assertEqual(st['setups'][key]['phase'], 'invalid')

    def test_wick_and_equal_close_allowed_but_missing_candle_fails_closed(self):
        st, key = armed()
        M.closed_bar(st, 'AXISBANK', bar('09:50', o=108, h=109, l=107, c=108, e9=108, e10=107.9), at('09:55:01'))
        self.assertEqual(st['setups'][key]['phase'], 'armed')
        st, key = armed()
        M.closed_bar(st, 'AXISBANK', bar('09:55', h=112, l=108, c=111), at('10:00:01'))
        self.assertEqual(st['setups'][key]['phase'], 'invalid')
        self.assertIn('missing', st['setups'][key]['invalid_reason'])

    def test_breakout_close_through_ema_is_failed_confirmation(self):
        st, key = armed()
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:52'))
        M.closed_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111, e9=111.1, e10=110.5), at('09:55:01'))
        self.assertEqual(st['setups'][key]['phase'], 'failed')
        self.assertEqual(st['events'][-1]['kind'], 'CLOSE_FAILED')

    def test_wick_alone_no_running_alert(self):
        st, _ = armed()
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=109), at('09:52'))
        self.assertFalse(st['events'])

    def test_close_only_is_not_fake_intrabar(self):
        st, _ = armed()
        M.closed_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:55:01'))
        self.assertEqual([e['kind'] for e in st['events']], ['CLOSE_ONLY'])

    def test_no_lookahead_or_old_running_bar(self):
        st, _ = armed()
        original = copy.deepcopy(st)
        b = bar('09:50', h=112, l=108, c=111)
        M.closed_bar(st, 'AXISBANK', b, at('09:52'))
        M.running_bar(st, 'AXISBANK', b, at('09:55:01'))
        self.assertEqual(st, original)

    def test_same_bar_peak_touch_not_armed(self):
        st, key = armed()
        s = st['setups'][key]
        s['phase'] = 'rally'
        M.closed_bar(st, 'AXISBANK', bar('09:50', h=112, l=107, c=111), at('09:55:01'))
        self.assertEqual(s['phase'], 'rally')
        self.assertEqual(s['peak'], 112)

    def test_time_cutoffs_and_all_ex(self):
        for code in (80, 101, 110, 111, 112, 201, 219, 220, 280):
            st = M.fresh_state(DAY)
            b = bar('10:50')
            self.assertIsNotNone(M.seed(st, 'A', code, 'EX', b, pd.DataFrame([b])))
        for code in (90, 290, 0, 300):
            st = M.fresh_state(DAY)
            b = bar('10:50')
            self.assertIsNone(M.seed(st, 'A', code, 'PREVIEW', b, pd.DataFrame([b])))
        b = bar('10:55')  # confirmed at 11:00, not BEFORE 11:00
        self.assertIsNone(M.seed(M.fresh_state(DAY), 'A', 111, 'EX', b, pd.DataFrame([b])))
        st, key = armed()
        M.running_bar(st, 'AXISBANK', bar('12:25', h=112, l=108, c=111), at('12:27'))
        self.assertFalse(st['events'])  # would close at 12:30, outside confirmation window
        M.expire(st, at('12:30'))
        self.assertEqual(st['setups'][key]['phase'], 'expired')

    def test_historical_close_never_alerts(self):
        st, _ = armed()
        M.closed_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('10:10'))
        self.assertEqual(st['events'][-1]['kind'], 'CLOSE_ONLY')
        self.assertFalse(st['events'][-1]['live'])
        self.assertFalse(st['outbox'])

    def test_missing_trigger_close_not_confirmed_later(self):
        st, key = armed()
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:52'))
        M.closed_bar(st, 'AXISBANK', bar('09:55', h=112, l=108, c=111), at('10:00:01'))
        self.assertEqual(st['events'][-1]['kind'], 'CLOSE_UNAVAILABLE')
        self.assertEqual(st['setups'][key]['phase'], 'failed')


class DirectOriginalBOSTests(unittest.TestCase):
    def pattern(self, sell=False):
        rows = [bar('09:25', h=105, l=100, c=104),
                bar('09:30', o=104, h=107, l=104, c=106.5, e9=105.5, e10=105),
                bar('09:35', o=106, h=110, l=105, c=109, e9=107.5, e10=107),
                bar('09:40', o=109, h=109, l=107, c=108, e9=108, e10=107.8),
                bar('09:45', o=108, h=112, l=108, c=111, e9=109, e10=108.7)]
        return list(map(invert, rows)) if sell else rows

    def test_original_signal_first_appears_on_bos_buy_and_sell(self):
        for sell in (False, True):
            rows = self.pattern(sell)
            st = M.fresh_state(DAY)
            key = M.seed(st, 'A', 212 if sell else 110, 'SELL-EX11' if sell else 'BUY-EX11', rows[-1], pd.DataFrame(rows))
            self.assertTrue(M.direct_original_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:01')))
            self.assertEqual(st['setups'][key]['phase'], 'confirmed')
            self.assertEqual(st['events'][0]['kind'], 'DIRECT_BOS_CONFIRMED')
            self.assertEqual(st['events'][0]['seed'], rows[-1]['dt'])
            self.assertEqual(st['events'][0]['bos'], 90 if sell else 110)
            self.assertEqual(len(st['outbox']), 1)
            self.assertFalse(M.direct_original_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:02')))
            self.assertEqual(len(st['events']), 1)

    def test_no_pullback_or_no_breakout_not_direct(self):
        rows = self.pattern()
        rows[3].update(open=109.1, high=109.9, low=109, close=109.5, ema9=108, ema10=107.8)
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'EX', rows[-1], pd.DataFrame(rows))
        self.assertFalse(M.direct_original_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:01')))
        rows = self.pattern()
        rows[-1]['close'] = 109.5
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'EX', rows[-1], pd.DataFrame(rows))
        self.assertFalse(M.direct_original_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:01')))

    def test_ema_violation_rejects_direct_and_replay_never_alerts(self):
        rows = self.pattern()
        rows[3]['ema9'] = 111.0     # a real break, not pullback noise
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'EX', rows[-1], pd.DataFrame(rows))
        self.assertFalse(M.direct_original_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:01')))
        rows = self.pattern()
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'EX', rows[-1], pd.DataFrame(rows))
        self.assertTrue(M.direct_original_bos(st, key, rows[-1], pd.DataFrame(rows), at('10:00')))
        self.assertFalse(st['outbox'])
        self.assertFalse(st['events'][0]['live'])

    def test_existing_continuation_close_is_not_alerted_again(self):
        rows = self.pattern()
        st = M.fresh_state(DAY)
        first = M.seed(st, 'A', 101, 'BUY-EX', rows[0], pd.DataFrame(rows[:1]))
        for b in rows[1:]:
            M.closed_bar(st, 'A', b, M.stamp(b['dt'])+pd.Timedelta(minutes=5,seconds=1))
        self.assertEqual(st['setups'][first]['phase'], 'confirmed')
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[-1], pd.DataFrame(rows))
        self.assertTrue(M.direct_original_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:01')))
        self.assertEqual(len(st['events']), 1)
        self.assertEqual(len(st['outbox']), 1)
        self.assertIn('coincident_original_signals', st['events'][0])

    def test_apply_integration_and_incomplete_or_future_context(self):
        rows = self.pattern()
        st = M.fresh_state(DAY)
        R.apply(st, 'A', [(rows[-1],110,'BUY-EX11',pd.DataFrame(rows).to_dict('list'))], at('09:50:01'))
        self.assertEqual(st['events'][0]['kind'], 'DIRECT_BOS_CONFIRMED')
        self.assertIn('directly on BOS', st['signal_audit'][0]['reason'])
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A',110,'EX',rows[-1],pd.DataFrame(rows))
        self.assertFalse(M.direct_original_bos(st,key,rows[-1],pd.DataFrame(rows),at('09:48')))
        self.assertFalse(M.direct_original_bos(st,key,rows[-1],pd.DataFrame(rows[-3:]),at('09:50:01')))
        self.assertFalse(M.direct_original_bos(st,key,rows[-1],pd.DataFrame({'low':[100]}),at('09:50:01')))


class SwingWatchTests(unittest.TestCase):
    """A label whose close fell short of its level keeps that level under watch.

    POWERINDIA, 01-Dec: the 09:45 BUY-EX closed 32,345 against a 32,350 swing high
    (0.015% short) and cleared it at 10:05. `momentum_bos` runs once, on the label
    candle, so the engine then waited for a new peak and a pullback and alerted at
    11:55 - two hours late and 1.02% worse than the label close.
    """

    def rows(self):
        """A swing high at 105, then a label candle that only wicks through it."""
        out = [bar('09:10', h=101, l=99, c=100), bar('09:15', h=103, l=100, c=102),
               bar('09:20', h=105, l=102, c=104), bar('09:25', h=104, l=102, c=103),
               bar('09:30', h=104, l=102, c=103), bar('09:35', h=104, l=102, c=103),
               bar('09:40', h=104, l=102, c=103, e9=103, e10=103)]
        out.append(bar('09:45', o=103, h=107, l=103, c=104.9, e9=103, e10=103))
        return out

    def seeded(self):
        rows = self.rows()
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX', rows[-1], pd.DataFrame(rows))
        return st, key, rows

    def late_rows(self):
        """The same shape as `rows()`, shifted so the label lands on 10:50.

        BAJAJ-AUTO, 15-Dec: the 10:50 BUY-EX closed just under its swing high
        and the level was cleared by the NEXT candle, 10:55 - the last candle
        that starts before 11:00.
        """
        return [dict(b, dt=(pd.Timestamp(b['dt']) + pd.Timedelta(minutes=65)).isoformat())
                for b in self.rows()]

    def test_missed_label_level_is_watched_until_a_close_clears_it(self):
        st, key, rows = self.seeded()
        self.assertFalse(M.direct_original_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:01')))
        self.assertEqual(M.arm_swing_watch(st, key, rows[-1], pd.DataFrame(rows)), 105)
        self.assertEqual(st['setups'][key]['swing_watch']['level'], 105)
        below = rows + [bar('09:50', o=104.9, h=105, l=103, c=104.2, e9=103, e10=103)]
        self.assertFalse(M.watch_swing_bos(st, 'A', below[-1], pd.DataFrame(below), at('09:55:01')))
        self.assertFalse(st['events'])
        clears = below + [bar('09:55', o=104.3, h=105.6, l=104.2, c=105.4, e9=104, e10=103.8)]
        self.assertTrue(M.watch_swing_bos(st, 'A', clears[-1], pd.DataFrame(clears), at('10:00:01')))
        self.assertEqual(st['setups'][key]['phase'], 'confirmed')
        self.assertEqual(st['setups'][key]['direct_kind'], 'SWING_BOS_WATCH')
        self.assertEqual(len(st['events']), 1)
        event = st['events'][0]
        self.assertEqual(event['kind'], 'DIRECT_BOS_CONFIRMED')
        self.assertEqual(event['bos'], 105)
        self.assertEqual(event['price'], 105.4)
        self.assertEqual(event['seed'], rows[-1]['dt'])   # still the original label
        self.assertIn('level cleared 10 min after the 09:45 label', R.alert_text(event))
        # One alert per level, never two.
        later = clears + [bar('10:00', o=105.4, h=106, l=105, c=105.8, e9=105, e10=104.5)]
        self.assertFalse(M.watch_swing_bos(st, 'A', later[-1], pd.DataFrame(later), at('10:05:01')))
        self.assertEqual(len(st['events']), 1)

    def test_watch_never_fires_on_the_label_candle_itself(self):
        st, key, rows = self.seeded()
        M.arm_swing_watch(st, key, rows[-1], pd.DataFrame(rows))
        self.assertFalse(M.watch_swing_bos(st, 'A', rows[-1], pd.DataFrame(rows), at('09:50:01')))
        self.assertEqual(st['setups'][key]['phase'], 'rally')
        self.assertFalse(st['events'])

    def test_continuation_after_an_earlier_clear_is_not_the_first_break(self):
        st, key, rows = self.seeded()
        M.arm_swing_watch(st, key, rows[-1], pd.DataFrame(rows))
        bars = rows + [bar('09:50', o=105, h=106, l=104.9, c=105.5, e9=104, e10=103.9),
                       bar('09:55', o=105.5, h=106.2, l=105.4, c=106, e9=105, e10=104.4)]
        self.assertFalse(M.watch_swing_bos(st, 'A', bars[-1], pd.DataFrame(bars), at('10:00:01')))
        self.assertEqual(st['setups'][key]['phase'], 'rally')

    def test_watch_can_confirm_on_the_last_morning_candle(self):
        # BAJAJ-AUTO, 15-Dec: a 10:50 label's only clearing candle is 10:55,
        # which starts before 11:00 but closes exactly at 11:00. The boundary
        # judges candles by their START, so the clear is no longer stranded.
        rows = self.late_rows()
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX', rows[-1], pd.DataFrame(rows))
        self.assertEqual(st['setups'][key]['signal_bar'][11:16], '10:50')
        self.assertEqual(M.arm_swing_watch(st, key, rows[-1], pd.DataFrame(rows)), 105)
        clears = rows + [bar('10:55', o=104.9, h=105.6, l=104.2, c=105.4, e9=104, e10=103.8)]
        self.assertTrue(M.watch_swing_bos(st, 'A', clears[-1], pd.DataFrame(clears), at('11:00:05')))
        self.assertEqual(st['setups'][key]['phase'], 'confirmed')
        self.assertEqual(st['setups'][key]['direct_kind'], 'SWING_BOS_WATCH')
        self.assertEqual(len(st['events']), 1)
        event = st['events'][0]
        self.assertEqual(event['kind'], 'DIRECT_BOS_CONFIRMED')
        self.assertEqual(event['bos'], 105)
        self.assertEqual(event['price'], 105.4)

    def test_watch_still_refuses_candles_at_or_after_eleven(self):
        # The morning boundary itself stays: an 11:00-starting candle can
        # never confirm, even when close, EMA and first-clear all pass.
        rows = self.late_rows()
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX', rows[-1], pd.DataFrame(rows))
        M.arm_swing_watch(st, key, rows[-1], pd.DataFrame(rows))
        late = rows + [bar('11:00', o=104.9, h=105.6, l=104.2, c=105.4, e9=104, e10=103.8)]
        self.assertFalse(M.watch_swing_bos(st, 'A', late[-1], pd.DataFrame(late), at('11:05:05')))
        self.assertFalse(st['events'])

    def test_watch_expires_after_an_hour(self):
        st, key, rows = self.seeded()
        M.arm_swing_watch(st, key, rows[-1], pd.DataFrame(rows))
        # 09:45 + 60 min covers the 09:50..10:45 candles (twelve of them); 10:50 is outside.
        stale = rows + [bar('10:50', o=105, h=105.2, l=104.8, c=105.1, e9=104, e10=104)]
        self.assertFalse(M.watch_swing_bos(st, 'A', stale[-1], pd.DataFrame(stale), at('10:55:01')))
        self.assertFalse(st['events'])

    def test_a_label_that_cleared_its_level_is_not_watched(self):
        rows = self.rows()
        rows[-1]['close'] = 105.6       # closed beyond the level: momentum_bos owns it
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX', rows[-1], pd.DataFrame(rows))
        self.assertTrue(M.direct_original_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:01')))
        self.assertIsNone(M.arm_swing_watch(st, key, rows[-1], pd.DataFrame(rows)))
        self.assertNotIn('swing_watch', st['setups'][key])

    def test_runner_watches_the_level_after_a_missed_label(self):
        rows = self.rows()
        st = M.fresh_state(DAY)
        context = lambda: pd.DataFrame(rows).to_dict('list')
        R.apply(st, 'A', [(rows[-1], 110, 'BUY-EX', context())], at('09:50:01'))
        self.assertFalse(st['events'])
        self.assertEqual(st['setups'][list(st['setups'])[0]]['swing_watch']['level'], 105)
        for candle in (bar('09:50', o=104.9, h=105, l=103, c=104.2, e9=103, e10=103),
                       bar('09:55', o=104.3, h=105.6, l=104.2, c=105.4, e9=104, e10=103.8)):
            rows.append(candle)
            R.apply(st, 'A', [(candle, None, None, context())],
                    at(M.stamp(candle['dt']) + pd.Timedelta(minutes=5, seconds=1)))
        self.assertEqual([e['kind'] for e in st['events']], ['DIRECT_BOS_CONFIRMED'])
        self.assertEqual(st['events'][0]['direct_kind'], 'SWING_BOS_WATCH')
        self.assertEqual(st['events'][0]['bar'], rows[-1]['dt'])
        self.assertEqual(len(st['outbox']), 1)


class FirstSwingBreakTests(unittest.TestCase):
    """A label that lands on the FIRST break of its swing alerts there.

    2026-11-30 charts: the engine seeded these labels correctly but only alerted
    on the SECOND break - BDL 1,101.05 then 1,113.95, HAL 5,167.30 then 5,232.20,
    MAZDOCK 1,906.80 then 1,924.00, MOTHERSON 163.31 then 164.44, PARAS 1,345.00
    then 1,378.00. `momentum_bos` alerts the label's own candle instead.
    """

    def trend(self, break_close=111.0, prev_close=106.6):
        rows = [bar('09:15', o=100, h=101, l=99.5, c=100.5, e9=100, e10=100),
                bar('09:20', o=100.5, h=102, l=100.4, c=101.8, e9=100.6, e10=100.3),
                bar('09:25', o=101.8, h=104, l=101.5, c=103.8, e9=101.5, e10=100.9),
                bar('09:30', o=103.8, h=110, l=103.6, c=109.5, e9=103.9, e10=102.6),
                bar('09:35', o=109.5, h=109.6, l=106.5, c=107.0, e9=105.6, e10=104.3),
                bar('09:40', o=107, h=107.8, l=105.8, c=prev_close, e9=106.2, e10=105.3),
                bar('09:45', o=107.8, h=111.5, l=107.4, c=break_close, e9=107.4, e10=106.0)]
        return rows

    def test_buy_first_break_freezes_the_swing_high_as_bos(self):
        rows = self.trend()
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[-1], pd.DataFrame(rows))
        self.assertTrue(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))
        setup, event = st['setups'][key], st['events'][0]
        self.assertEqual(setup['phase'], 'confirmed')
        self.assertEqual(setup['bos'], 110.0)            # the chart's line, not a later peak
        self.assertEqual(setup['direct_kind'], 'SWING_BOS')
        self.assertIsNone(setup['pullback'])
        self.assertEqual(event['kind'], 'DIRECT_BOS_CONFIRMED')
        self.assertEqual(event['bos'], 110.0)
        self.assertEqual(event['direct_kind'], 'SWING_BOS')
        self.assertTrue(event['live'])
        self.assertEqual(len(st['outbox']), 1)
        self.assertFalse(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:20')))
        self.assertEqual(len(st['events']), 1)

    def test_sell_first_break_freezes_the_swing_low_as_bos(self):
        rows = list(map(invert, self.trend()))
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 210, 'SELL-EX10', rows[-1], pd.DataFrame(rows))
        self.assertTrue(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))
        self.assertEqual(st['setups'][key]['bos'], 90.0)
        self.assertEqual(st['events'][0]['side'], 'SELL')

    def test_already_broken_swing_is_a_continuation_not_a_first_bos(self):
        rows = self.trend(break_close=111.5, prev_close=110.6)
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[-1], pd.DataFrame(rows))
        self.assertFalse(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))
        self.assertFalse(st['events'])

    def test_short_context_and_ema_violation_do_not_fire(self):
        rows = self.trend()
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[-1], pd.DataFrame(rows))
        self.assertFalse(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows[-6:]), at('09:50:10')))
        rows[-1]['ema9'] = 112.0                      # close under EMA9
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[-1], pd.DataFrame(rows))
        self.assertFalse(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))

    def test_an_older_seed_that_already_alerted_the_break_is_annotated_not_duplicated(self):
        rows = self.trend()
        st = M.fresh_state(DAY)
        st['events'].append(dict(id='older', symbol='A', side='BUY', kind='CLOSE_ONLY',
                                 bar=M.stamp(rows[-1]['dt']).isoformat(), bos=110.0))
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[-1], pd.DataFrame(rows))
        self.assertTrue(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))
        self.assertEqual(len(st['events']), 1)
        self.assertEqual(st['events'][0]['coincident_original_signals'][0]['setup'], key)
        self.assertEqual(st['setups'][key]['direct_bos_event'], 'older')

    def test_swing_entry_renders_without_a_pullback(self):
        rows = self.trend()
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[-1], pd.DataFrame(rows))
        self.assertTrue(M.momentum_bos(st, key, rows[-1], pd.DataFrame(rows), at('09:50:10')))
        text = R.alert_text(st['events'][0])
        self.assertIn('BOS 110.00 · first swing break, no pullback · BUY-EX11', text)
        self.assertNotIn('None', text)
        sections = '\n'.join('\n'.join(lines) for name, lines in __import__('m16_audit').sections(st))
        self.assertIn('Pullback not required', sections)
        self.assertNotIn('Pullback None', sections)


class SecondBosTests(unittest.TestCase):
    """Ruled 2026-12-15: 'allow second bos only if DIRECT_BOS_CONFIRMED fired
    before 09:46 (09:40-09:45 candle) ... intact all other as it is'.

    First break on the 09:40 candle (ends 09:45, before 09:46), then a later
    close beyond the NEXT swing extreme - MPHASIS, 15-Dec: first direct at
    09:35, second break on the 10:50 candle (close 2,503.5 over the 2,499.1
    window high).
    """

    def trend(self):
        rows = [bar('09:10', o=100, h=101, l=99.5, c=100.5, e9=100, e10=100),
                bar('09:15', o=100.5, h=102, l=100.4, c=101.8, e9=100.6, e10=100.3),
                bar('09:20', o=101.8, h=104, l=101.5, c=103.0, e9=101.5, e10=100.9),
                bar('09:25', o=103.0, h=104.5, l=102.8, c=103.5, e9=102.6, e10=101.8),
                bar('09:30', o=103.5, h=104.8, l=103.2, c=103.8, e9=103.2, e10=102.5),
                bar('09:35', o=103.8, h=105.0, l=103.6, c=104.2, e9=103.6, e10=102.9),
                bar('09:40', o=104.2, h=106.0, l=104.0, c=105.5, e9=104.0, e10=103.3),
                bar('10:00', o=105.5, h=106.2, l=105.0, c=105.8, e9=104.6, e10=104.0),
                bar('10:05', o=105.8, h=106.4, l=105.4, c=106.0, e9=105.0, e10=104.4),
                bar('10:10', o=106.0, h=106.6, l=105.6, c=106.2, e9=105.4, e10=104.8),
                bar('10:15', o=106.2, h=107.0, l=105.8, c=105.9, e9=105.7, e10=105.1),
                bar('10:20', o=105.9, h=106.5, l=105.5, c=106.1, e9=105.9, e10=105.4),
                bar('10:25', o=106.1, h=106.6, l=105.7, c=106.2, e9=106.0, e10=105.6),
                bar('10:30', o=106.2, h=106.7, l=105.8, c=106.0, e9=106.1, e10=105.8),
                bar('10:35', o=106.0, h=106.5, l=105.6, c=105.9, e9=106.0, e10=105.8),
                bar('10:40', o=105.9, h=106.4, l=105.5, c=106.2, e9=106.0, e10=105.9),
                bar('10:45', o=106.2, h=107.8, l=106.0, c=107.5, e9=106.1, e10=106.0)]
        return rows

    def started(self):
        """Seed at 09:40, first DIRECT_BOS_CONFIRMED on that early candle."""
        rows = self.trend()
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[6], pd.DataFrame(rows[:7]))
        self.assertTrue(M.momentum_bos(st, key, rows[6], pd.DataFrame(rows[:7]), at('09:45:05')))
        self.assertEqual(st['events'][0]['bar'], rows[6]['dt'])
        self.assertEqual(st['setups'][key]['phase'], 'confirmed')
        return st, key, rows

    def test_early_first_direct_allows_exactly_one_second_bos(self):
        st, key, rows = self.started()
        self.assertTrue(M.second_bos(st, 'A', rows[-1], pd.DataFrame(rows), at('10:50:05')))
        self.assertEqual(len(st['events']), 2)
        second = st['events'][-1]
        self.assertEqual(second['kind'], 'DIRECT_BOS_CONFIRMED')
        self.assertEqual(second['bar'], rows[-1]['dt'])
        self.assertEqual(second['bos'], 107.0)          # the NEXT window extreme
        self.assertEqual(second['price'], 107.5)
        setup = st['setups'][key]
        self.assertEqual(setup['phase'], 'confirmed')
        self.assertTrue(setup['second_bos_done'])
        self.assertEqual(setup['bos'], 107.0)
        # ...and no third: the flag closes the gate for good.
        self.assertFalse(M.second_bos(st, 'A', rows[-1], pd.DataFrame(rows), at('10:51:00')))
        self.assertEqual(len(st['events']), 2)

    def test_first_direct_on_the_0945_candle_is_too_late(self):
        st, key, rows = self.started()
        # Same setup, but the first direct landed on the 09:45 candle: it ends
        # 09:50, not before 09:46 -> no second BOS ever.
        st['events'][0]['bar'] = at('09:45').isoformat()
        self.assertFalse(M.second_bos(st, 'A', rows[-1], pd.DataFrame(rows), at('10:50:05')))
        self.assertEqual(len(st['events']), 1)
        self.assertNotIn('second_bos_done', st['setups'][key])

    def test_no_second_without_the_first_direct_event(self):
        st, key, rows = self.started()
        st['events'] = []                # confirmed without a DIRECT_BOS_CONFIRMED
        self.assertFalse(M.second_bos(st, 'A', rows[-1], pd.DataFrame(rows), at('10:50:05')))
        self.assertEqual(st['events'], [])

    def test_a_rally_setup_is_not_a_second_bos_candidate(self):
        rows = self.trend()
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX11', rows[6], pd.DataFrame(rows[:7]))
        self.assertEqual(st['setups'][key]['phase'], 'rally')
        self.assertFalse(M.second_bos(st, 'A', rows[-1], pd.DataFrame(rows), at('10:50:05')))
        self.assertEqual(st['events'], [])

    def test_runner_asks_the_second_bos_on_an_unlabeled_candle(self):
        # The 10:50 candle carries no new indicator code: the runner still has
        # to ask - second_bos runs beside watch_swing_bos on every close.
        st, key, rows = self.started()
        context = [dict(r) for r in rows]
        R.apply(st, 'A', [(rows[-1], None, None, context)], at('10:50:05'))
        self.assertEqual(len(st['events']), 2)
        self.assertEqual(st['events'][-1]['kind'], 'DIRECT_BOS_CONFIRMED')
        self.assertEqual(st['events'][-1]['bar'], rows[-1]['dt'])
        self.assertTrue(st['setups'][key]['second_bos_done'])


class ShallowPullbackArmTests(unittest.TestCase):
    """A fast leader pulls back less than 23.6% of its leg before breaking out.

    KALYANKJIL, 01-Dec: label 09:30 @ 681.45, peak 693.50 at 09:45, pullback only to
    688.70 (0.153 of the 662.05-693.50 leg) and then a close at 695.00 on the 10:20
    candle. The 0.236 floor never armed, the EMA9/10 touch was 7 points below the bar
    range, so the seed expired unused at 12:30 and the day's first BOS was never
    alerted. The band floor is 0.15.
    """

    def trend(self, pull_low=108.0, pull_high=109.5, pull_close=109.0):
        return [bar('09:15', o=100, h=101, l=99, c=100, e9=99.5, e10=99.4),
                bar('09:20', o=100, h=103, l=100, c=102, e9=100.5, e10=100.3),
                bar('09:25', o=102, h=105, l=102, c=104, e9=101.8, e10=101.5),
                bar('09:30', o=104, h=107, l=104, c=106, e9=103.2, e10=102.8),
                bar('09:35', o=106, h=110, l=106, c=109, e9=104.9, e10=104.2),
                bar('09:40', o=109, h=pull_high, l=pull_low, c=pull_close, e9=106.2, e10=105.6)]

    def primed(self, **kwargs):
        rows = self.trend(**kwargs)
        st = M.fresh_state(DAY)
        key = M.seed(st, 'A', 110, 'BUY-EX', rows[3], pd.DataFrame(rows[:4]))
        for candle in rows[4:]:
            M.closed_bar(st, 'A', candle, M.stamp(candle['dt']) + pd.Timedelta(minutes=5, seconds=1))
        return st, key, rows

    def test_depth_between_the_old_floor_and_the_new_one_arms(self):
        st, key, rows = self.primed()               # leg 11.0, depth (110-108)/11 = 0.182
        setup = st['setups'][key]
        self.assertEqual(setup['phase'], 'armed')
        self.assertEqual(setup['bos'], 110.0)
        self.assertEqual(setup['pullback'], 'FIB_0.150_0.382')
        breakout = bar('09:45', o=109, h=111, l=109, c=110.6, e9=107, e10=106)
        M.closed_bar(st, 'A', breakout, M.stamp(breakout['dt']) + pd.Timedelta(minutes=5, seconds=1))
        self.assertEqual(setup['phase'], 'confirmed')
        self.assertEqual([(e['kind'], e['price'], e['bos']) for e in st['events']],
                         [('CLOSE_ONLY', 110.6, 110.0)])
        self.assertEqual(len(st['outbox']), 1)

    def test_a_flatter_pullback_still_does_not_arm(self):
        for low, high, close in ((108.6, 109.6, 109.2), (109.4, 109.9, 109.6)):
            st, key, _ = self.primed(pull_low=low, pull_high=high, pull_close=close)
            setup = st['setups'][key]
            self.assertEqual(setup['phase'], 'rally', low)      # 0.127 and 0.055 of the leg
            self.assertNotIn('pullback', setup)
        breakout = bar('09:45', o=109, h=111, l=109, c=110.6, e9=107, e10=106)
        M.closed_bar(st, 'A', breakout, M.stamp(breakout['dt']) + pd.Timedelta(minutes=5, seconds=1))
        self.assertFalse(st['events'])

    def test_a_deep_pullback_is_still_invalidated(self):
        # Close stays above EMA9/10 (106.2/105.6) so the depth rule is what speaks:
        # low 104.0 against a leg of 11.0 is a 0.545 retracement.
        st, key, _ = self.primed(pull_low=104.0, pull_high=106.9, pull_close=106.7)
        self.assertEqual(st['setups'][key]['phase'], 'invalid')
        self.assertIn('50%', st['setups'][key]['invalid_reason'])


class RunnerTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_dedicated_credentials_only(self):
        with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': 'shared', 'TELEGRAM_CHAT_ID': 'shared'}, clear=True):
            with self.assertRaises(RuntimeError):
                R.credentials()
        with patch.dict(os.environ, {'M16_BOT_TOKEN': 'own', 'M16_CHAT_ID': 'ownchat'}, clear=True):
            self.assertEqual(R.credentials(), ('own', 'ownchat'))

    def test_delivery_restart_dedupe_failure_and_state_isolation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(R, 'STATE', Path(tmp)/'state16.json'), patch.dict(
            os.environ, {'M16_BOT_TOKEN': 'own', 'M16_CHAT_ID': 'ownchat'}, clear=True):
            st, _ = armed()
            M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:52'))
            R.save(st)
            st = R.load(DAY)
            with patch.object(R.tg, 'send_message_to', return_value=True) as send:
                R.flush(st, at('09:52:01'))
                R.flush(st, at('09:52:02'))
                self.assertEqual(send.call_count, 1)
                self.assertEqual(send.call_args.args[:2], ('own', 'ownchat'))
            self.assertEqual(list(Path(tmp).iterdir()), [Path(tmp)/'state16.json'])
            self.assertFalse(R.load('2026-11-23')['setups'])
            R.STATE.write_text('{broken')
            with self.assertRaises(json.JSONDecodeError):
                R.load(DAY)

    def test_failed_send_retry_and_stale_expiry(self):
        st, _ = armed()
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:52'))
        with patch.object(R, 'save'), patch.object(R, 'credentials', return_value=('own', 'chat')), patch.object(
            R.tg, 'send_message_to', side_effect=[False, True]) as send:
            R.flush(st, at('09:52:01'))
            R.flush(st, at('09:52:05'))
            self.assertEqual(send.call_count, 2)
        list(st['outbox'].values())[0]['status'] = 'pending'
        with patch.object(R.tg, 'send_message_to') as send:
            R.flush(st, at('09:56'))
            send.assert_not_called()
        self.assertEqual(list(st['outbox'].values())[0]['status'], 'expired_unsent')

    def event(self, price=111.5, kind='CLOSE_CONFIRMED', bos=111.):
        return dict(id='E1', symbol='AXISBANK', side='BUY', kind=kind,
                    bar=at('09:50').isoformat(), observed=at('09:55:03').isoformat(),
                    price=price, bos=bos, pullback='FIB_0.236_0.382',
                    seed=at('09:45').isoformat(), signal='BUY-EX',
                    sector_gate={},
                    movers_gate=dict(mode='gate', action='pass', status='OK', on_list=True,
                                     rank=1, of=1, list='gainers', category='F&O',
                                     source='NSE', reason='synthetic test pass'))

    def board_state(self, event, observed='09:55:22'):
        st = M.fresh_state(DAY)
        st['sector_gate_required'] = True
        st['sector_snapshots'] = [dict(close=at('09:55').isoformat(),
                                       observed=at(observed).isoformat(),
                                       sectors={'BANK': dict(persist_bull=90., persist_bear=10.)},
                                       complete=True, missing_sectors=[], missing_members=[])]
        st['outbox']['E1'] = dict(event=event, status='pending', awaiting_sector=True)
        return st

    def test_board_publication_wait_extends_only_the_close_window(self):
        event = self.event()
        self.assertTrue(R.event_fresh(event, at('09:55:25')))
        self.assertFalse(R.event_fresh(event, at('09:55:35')))
        event['board_wait'] = 22.
        self.assertTrue(R.event_fresh(event, at('09:55:45')))
        self.assertFalse(R.event_fresh(event, at('09:56:00')))
        future = self.event()
        future['observed'] = at('09:55:30').isoformat()
        self.assertFalse(R.event_fresh(future, at('09:55:25')))  # observation cannot be from the future

    def test_close_window_matches_the_models_live_tolerance(self):
        # 2026-12-16: delivery expired at close+30s while the model stamped
        # live at close+120s (FRESH_TOLERANCE_SECONDS) and 13 alerts died in
        # the gap. A candle discovered inside the model's tolerance must be
        # sendable; the send itself stays capped at 30s after the observation.
        event = self.event()                              # bar 09:50, close 09:55
        event['observed'] = at('09:56:30').isoformat()    # discovered 90s after the close
        self.assertTrue(R.event_fresh(event, at('09:56:35')))   # age 5s, close+95s
        self.assertFalse(R.event_fresh(event, at('09:57:10')))  # age 40s: observation gone stale
        event['observed'] = at('09:57:30').isoformat()    # discovered 150s after the close
        self.assertFalse(R.event_fresh(event, at('09:57:32')))  # past the model's own tolerance

    def test_awaiting_board_is_not_expired_inside_the_wait_cap(self):
        event = self.event()
        st = self.board_state(event, observed='09:50')
        with gate_mode(), patch.object(R.m16_sector, 'decision', return_value={
                'status': 'unknown', 'reason': 'sector board unavailable'}), patch.object(
                R, 'save'), patch.object(R, 'telegram_targets', return_value=[('t', 'c')]), patch.object(
                R.tg, 'send_message_to') as send:
            R.flush(st, at('09:55:50'))
            send.assert_not_called()
        self.assertEqual(st['outbox']['E1']['status'], 'pending')

    def test_advisory_mode_never_waits_for_the_board(self):
        event = self.event()
        st = self.board_state(event, observed='09:50')
        with patch.object(R.m16_sector, 'decision', return_value={
                'status': 'unknown', 'reason': 'sector board stale'}), patch.object(
                R, 'save'), patch.object(R, 'telegram_targets', return_value=[('t', 'c')]), patch.object(
                R.tg, 'send_message_to', return_value=True) as send:
            R.flush(st, at('09:55:10'))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(st['outbox']['E1']['status'], 'sent')
        self.assertEqual(st['outbox']['E1']['event']['sector_gate_at_send']['status'], 'unknown')
        self.assertIn('sector unverified', send.call_args.args[2])

    def test_board_publication_wait_promotes_and_sends(self):
        event = self.event(price=111.5)
        st = self.board_state(event)
        with gate_mode(), patch.object(R.m16_sector, 'decision', return_value={
                'status': 'pass', 'sector': 'BANK', 'score': 90., 'close': at('09:55').isoformat(),
                'observed': at('09:55:22').isoformat(), 'top3': ['BANK'],
                'known_rank': 1, 'worst_rank': 1, 'missing_sectors': []}), patch.object(
                R, 'save'), patch.object(R, 'telegram_targets', return_value=[('t', 'c')]), patch.object(
                R.tg, 'send_message_to', return_value=True) as send:
            R.flush(st, at('09:55:48'))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(st['outbox']['E1']['status'], 'sent')
        self.assertAlmostEqual(st['outbox']['E1']['event']['board_wait'], 22., places=1)

    def test_extended_window_still_rejects_a_price_that_left_the_level(self):
        event = self.event(price=113.)          # +1.8% beyond a 111 BOS
        st = self.board_state(event)
        with patch.object(R.m16_sector, 'decision', return_value={
                'status': 'pass', 'sector': 'BANK', 'score': 90., 'close': at('09:55').isoformat(),
                'observed': at('09:55:22').isoformat(), 'top3': ['BANK'],
                'known_rank': 1, 'worst_rank': 1, 'missing_sectors': []}), patch.object(
                R, 'save'), patch.object(R, 'telegram_targets', return_value=[('t', 'c')]), patch.object(
                R.tg, 'send_message_to') as send:
            R.flush(st, at('09:55:48'))
            send.assert_not_called()
        self.assertEqual(st['outbox']['E1']['status'], 'expired_unsent')

    def test_expired_close_does_not_reach_the_delayed_path(self):
        # All delayed alerts are blocked permanently.
        st = M.fresh_state(DAY)
        st['sector_gate_required'] = True
        event = self.event(price=111.4)
        event['live'] = False
        st['events'].append(event)
        st['outbox']['E1'] = dict(event=event, status='expired_unsent')
        rows = [(dict(close=111.4), None, '', {})]
        with patch.object(R.m16_sector, 'decision', return_value={
                'status': 'pass', 'sector': 'BANK', 'score': 90., 'close': at('09:55').isoformat()}):
            R.queue_late_entries(st, 'AXISBANK', rows, at('10:05'))
        self.assertEqual(st['outbox']['E1']['status'], 'expired_unsent')
        self.assertNotIn('late', st['outbox']['E1']['event'])

    def test_sent_close_is_never_requeued_by_the_delayed_path(self):
        st = M.fresh_state(DAY)
        st['sector_gate_required'] = True
        event = self.event(price=111.4)
        event['live'] = True
        st['events'].append(event)
        st['outbox']['E1'] = dict(event=event, status='sent')
        rows = [(dict(close=111.4), None, '', {})]
        with patch.object(R.m16_sector, 'decision', return_value={
                'status': 'pass', 'sector': 'BANK', 'score': 90., 'close': at('09:55').isoformat()}):
            R.queue_late_entries(st, 'AXISBANK', rows, at('10:05'))
        self.assertEqual(st['outbox']['E1']['status'], 'sent')
        self.assertNotIn('late', st['outbox']['E1']['event'])

    def test_non_fno_stock_is_not_requeued_by_the_delayed_path(self):
        """The delayed-alert path must respect the non-F&O block.

        emit() correctly keeps a non-F&O event out of the outbox, but
        queue_late_entries() scans st['events'] directly and re-queues delayed
        alerts without checking the block. This test pins the fix: a non-F&O
        stock whose close expired must NOT be re-queued as a delayed alert.
        """
        st = M.fresh_state(DAY)
        st['sector_gate_required'] = True
        event = self.event(price=111.4)
        event['symbol'] = 'ESCORTS'          # a genuine non-F&O extra
        event['live'] = False
        st['events'].append(event)
        st['outbox']['E1'] = dict(event=event, status='expired_unsent')
        rows = [(dict(close=111.4), None, '', {})]
        with patch.object(R.m16_sector, 'decision', return_value={
                'status': 'pass', 'sector': 'BANK', 'score': 90., 'close': at('09:55').isoformat()}), \
                patch.object(M.m16_movers, 'group_of', return_value="NON-F&O"):
            R.queue_late_entries(st, 'ESCORTS', rows, at('10:05'))
        # Still expired: the delayed path did not re-queue it.
        self.assertEqual(st['outbox']['E1']['status'], 'expired_unsent')
        self.assertNotIn('late', st['outbox']['E1']['event'])

    def test_non_fno_block_is_rechecked_in_flush_before_send(self):
        """flush() is the final choke point: a non-F&O entry in the outbox must
        be suppressed before Telegram, even if it slipped past emit()."""
        st = M.fresh_state(DAY)
        st['sector_gate_required'] = True
        event = self.event(price=111.4)
        event['symbol'] = 'ESCORTS'
        event['sector_gate'] = {'status': 'pass'}
        st['events'].append(event)
        st['outbox']['E1'] = dict(event=event, status='pending')
        with patch.object(R.m16_sector, 'decision', return_value={
                'status': 'pass', 'sector': 'BANK', 'score': 90., 'close': at('09:55').isoformat()}), \
                patch.object(M.m16_movers, 'group_of', return_value="NON-F&O"), \
                patch.object(R, 'deliver_targets', return_value=True) as deliver:
            R.flush(st, at('09:55:20'))
        self.assertEqual(st['outbox']['E1']['status'], 'non_fno_blocked')
        deliver.assert_not_called()

    def test_non_fno_risk_update_still_flushes_past_the_block(self):
        """Risk updates about an already-sent non-F&O alert are exempt from the
        flush-time non-F&O check, matching emit()."""
        st = M.fresh_state(DAY)
        st['sector_gate_required'] = True
        event = self.event(price=109.0, kind='CLOSE_FAILED')
        event['symbol'] = 'ESCORTS'
        st['events'].append(event)
        st['outbox']['E1'] = dict(event=event, status='pending')
        with patch.object(R.m16_sector, 'decision', return_value={
                'status': 'pass', 'sector': 'BANK', 'score': 90., 'close': at('09:55').isoformat()}), \
                patch.object(M.m16_movers, 'group_of', return_value="NON-F&O"), \
                patch.object(R, 'deliver_targets', return_value=True) as deliver:
            R.flush(st, at('09:55:20'))
        self.assertIn(st['outbox']['E1']['status'], {'sent', 'failed'})
        deliver.assert_called_once()

    def test_board_publication_lag_is_credited_at_detection(self):
        with gate_mode():
            self._board_publication_lag_is_credited_at_detection()

    def _board_publication_lag_is_credited_at_detection(self):
        import contextlib, io
        st, _ = armed()
        st['sector_gate_required'] = True
        st['sector_snapshots'] = [dict(close=at('09:55').isoformat(),
                                       observed=at('09:55:22').isoformat(),
                                       sectors={'BANK': dict(persist_bull=90., persist_bear=10.)},
                                       complete=True, missing_sectors=[], missing_members=[])]
        R.apply(st, 'AXISBANK', [(bar('09:50', h=111, l=108, c=110.5, e9=109, e10=108), None, '', [])],
                at('09:55:33'))          # 33s after the close, board took 22s of it
        event = st['events'][0]
        self.assertTrue(event['live'])
        self.assertAlmostEqual(event['board_wait'], 22., places=1)
        self.assertEqual(len(st['outbox']), 1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            R.flush(st, at('09:55:33'), True)
        self.assertIn('CANDLE CLOSE', out.getvalue())
        self.assertNotIn('DELAYED', out.getvalue())

    def test_dry_run_no_writes_or_sends(self):
        st, _ = armed()
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:52'))
        with tempfile.TemporaryDirectory() as tmp, patch.object(R, 'STATE', Path(tmp)/'state16.json'), patch.object(
            R.tg, 'send_message_to') as send, patch.object(R.tg, 'send_document_to') as doc:
            R.save(st, True)
            R.flush(st, at('09:52:01'), True)
            R.finish(st, True)
            self.assertFalse(list(Path(tmp).iterdir()))
            send.assert_not_called()
            doc.assert_not_called()

    def test_running_send_is_expired_at_exact_candle_close(self):
        st, _ = armed()
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:54:59'))
        event = st['events'][-1]
        self.assertTrue(R.event_fresh(event, at('09:54:59')))
        self.assertFalse(R.event_fresh(event, at('09:55:00')))
        self.assertFalse(R.event_fresh(event, at('09:55:01')))
        with patch.object(R.tg, 'send_message_to') as send:
            R.flush(st, at('09:55:00'))
            send.assert_not_called()

    def test_prior_close_must_be_processed_before_forming_break(self):
        st, _ = armed()
        st['cursors']['AXISBANK'] = at('09:45').isoformat()
        current = R.normalize(pd.DataFrame([bar('09:55', o=111, h=112, l=110, c=111)]), DAY)
        R.observe_running(st, 'AXISBANK', current, at('09:56'))
        self.assertFalse(st['events'])
        # Once the actual previous candle is processed, it is a close-only
        # event, not a later fictitious running crossing in the next candle.
        prior = bar('09:50', o=108, h=112, l=108, c=111)
        R.apply(st, 'AXISBANK', [(prior, None, '', {})], at('09:55:01'))
        R.observe_running(st, 'AXISBANK', current, at('09:56'))
        self.assertEqual([e['kind'] for e in st['events']], ['CLOSE_ONLY'])

    def test_all_ex_enabled_and_causal_seed_worker(self):
        rows = pd.DataFrame([bar('09:30'), bar('09:35'), bar('11:00')])
        rows = R.normalize(rows, DAY)
        prefixes = []
        def engine(frame, params):
            self.assertTrue(params.enable_buy_ex10)
            self.assertTrue(params.enable_buy_ex11)
            prefixes.append(frame.index[-1])
            return pd.DataFrame({'scan_code': [111], 'scan_name': ['BUY-EX11']}, index=[frame.index[-1]])
        with patch.object(R.scanner, 'run_symbol', side_effect=engine):
            sym, output = R.analyze(('A', rows, {'ok': True, 'eng_hist': None}, None, at('11:05:01')))
        self.assertEqual(len(prefixes), 2)
        self.assertEqual(len(output), 3)
        self.assertIsNone(output[-1][1])
        st = M.fresh_state(DAY)
        R.apply(st, sym, output, at('11:05:01'))
        self.assertEqual(len(st['setups']), 2)
        R.apply(st, sym, output, at('11:05:01'))
        self.assertEqual(len(st['setups']), 2)

    def test_axisbank_reference_offline_replay(self):
        # data/history is no longer tracked (workflow 2 re-downloads it), so the
        # reference day ships as a 74-candle fixture of its own. The replay reads
        # `shared.L.HIST`, which is the same directory the live runner seeds from.
        fixture = Path(__file__).parent / 'tests' / 'fixtures' / 'history'
        with patch.object(R.tg, 'send_message_to') as msg, patch.object(R.shared, 'fetch_symbols') as feed, \
                patch.object(R.shared.L, 'HIST', fixture):
            result = R.replay(DAY, ['AXISBANK'])
            msg.assert_not_called()
            feed.assert_not_called()
        seeds = list(result['setups'].values())
        self.assertTrue(any('09:30:00' in s['signal_bar'] for s in seeds))
        event = next(e for e in result['events'] if e['kind'] == 'CLOSE_ONLY')
        self.assertIn('10:35:00', event['bar'])
        self.assertAlmostEqual(event['bos'], 1394., places=1)
        self.assertFalse(result['outbox'])

    def run_snapshot_session(self, refresh_after_close):
        from concurrent.futures import Future
        class ImmediateExecutor:
            def __init__(self, **kw):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def submit(self, fn, *args):
                f = Future()
                try:
                    f.set_result(fn(*args))
                except Exception as exc:
                    f.set_exception(exc)
                return f
        st, _ = armed()
        st['cursors']['AXISBANK'] = at('09:45').isoformat()
        clock, elapsed = [at('09:52')], [0.]
        steps = iter([at('09:55:01'), at('09:55:02'), at('09:55:03'), at('15:31:01')])
        candle = bar('09:50', o=108, h=112, l=108, c=111)
        frame = R.normalize(pd.DataFrame([bar('09:45', o=108, h=109, l=107, c=108), candle]), DAY)
        def fetch(sym):
            if not refresh_after_close and clock[0] >= at('09:55'):
                raise RuntimeError('fresh feed unavailable after close')
            return frame, clock[0]
        def analyze(job):
            self.assertGreaterEqual(M.stamp(job[-1]), at('09:55'))
            return job[0], [(candle, None, '', {})]
        def sleep(_):
            clock[0] = next(steps)
            elapsed[0] += 2.
        with patch.object(R.m16_sector, 'warm', return_value=(64,19)), patch.object(R.m16_sector, 'refresh', side_effect=ValueError('offline test')), patch.object(R.m16_sector, 'decision', return_value={'status': 'pass', 'sector': 'BANK', 'score': 75., 'close': at('09:50').isoformat()}), patch.object(R, 'ThreadPoolExecutor', ImmediateExecutor), patch.object(R, 'ProcessPoolExecutor', ImmediateExecutor), patch.object(
            R.shared, 'now_ist', side_effect=lambda: clock[0]), patch.object(R, 'timed_fetch', side_effect=fetch), patch.object(
            R, 'analyze', side_effect=analyze), patch.object(R.shared.L, 'SYMS', ['AXISBANK']), patch.object(
            R.time, 'sleep', side_effect=sleep), patch.object(R.time, 'monotonic', side_effect=lambda: elapsed[0]), patch.object(R, 'save'):
            R.live_session(st, {'AXISBANK': {'ok': True}}, 1, dry_run=True)
        return st

    def test_live_workers_use_spawn_instead_of_forking_fetch_threads(self):
        with patch.object(R.multiprocessing, 'get_context', wraps=R.multiprocessing.get_context) as context:
            self.run_snapshot_session(refresh_after_close=True)
        self.assertEqual([call.args for call in context.call_args_list], [('spawn',), ('spawn',), ('spawn',)])

    def test_live_session_monitors_and_confirms_without_batch_wait(self):
        st = self.run_snapshot_session(refresh_after_close=True)
        self.assertEqual([e['kind'] for e in st['events']], ['RUNNING_BREAK', 'CLOSE_CONFIRMED'])

    def test_request_started_before_close_is_not_final_when_response_returns_later(self):
        frame = R.normalize(pd.DataFrame([bar('09:45'), bar('09:50')]), DAY)
        with patch.object(R.shared, 'now_ist', side_effect=[at('09:54:59'), at('09:55:03')]), patch.object(
            R.m16_feed, 'fetch', return_value=(frame, {'provider': 'test'})):
            bars, watermark = R.timed_fetch('AXISBANK')
        self.assertEqual(watermark, at('09:54:59'))
        closed = R.shared._closed_bars(bars, watermark)
        self.assertEqual(closed.iloc[-1]['t'], '09:45')

    def test_discovery_retries_cached_preclose_snapshot_after_close(self):
        frame = R.normalize(pd.DataFrame([bar('09:45'), bar('09:50')]), DAY)
        cached = (frame, at('09:54:59'))
        self.assertTrue(R.needs_discovery_refresh(cached, at('09:50')))
        self.assertFalse(R.needs_discovery_refresh((frame, at('09:55:01')), at('09:50')))
        self.assertTrue(R.needs_discovery_refresh(None, at('09:50')))

    def test_slow_first_event_does_not_refresh_age_of_second_event(self):
        st, _ = armed()
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:52'))
        first = next(iter(st['outbox'].values()))
        second = copy.deepcopy(first)
        second['event']['id'] += ':second'
        st['outbox']['second'] = second
        elapsed = [0.]
        def send(*args):
            elapsed[0] += 40.
            return True
        with patch.object(R, 'save'), patch.object(R, 'telegram_targets', return_value=[('own', 'chat')]), patch.object(
                R.time, 'monotonic', side_effect=lambda: elapsed[0]), patch.object(
                R.tg, 'send_message_to', side_effect=send) as sender:
            R.flush(st, at('09:52:01'))
        self.assertEqual(sender.call_count, 1)
        self.assertEqual(second['status'], 'expired_unsent')

    def test_cached_forming_snapshot_cannot_be_promoted_to_closed(self):
        st = self.run_snapshot_session(refresh_after_close=False)
        self.assertEqual([e['kind'] for e in st['events']], ['RUNNING_BREAK'])
        self.assertEqual(st['cursors']['AXISBANK'], at('09:45').isoformat())
        self.assertTrue(any('fresh feed unavailable' in d.get('reason', '') for d in st['diagnostics']))

    def test_a_failed_movers_tape_keeps_the_day_open_for_the_retry(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(R, 'STATE', Path(tmp)/'state16.json'), patch.object(
            R, 'credentials', return_value=('own', 'chat')), patch.object(
            R.tg, 'send_document_to', return_value=True), patch.object(
            R.tg, 'send_message_to') as msg, patch.object(
            R, 'deliver_movers_report', return_value=False) as tape:
            st, _ = armed()
            R.finish(st)
        self.assertTrue(tape.called)
        self.assertFalse(st['eod_done'])
        # The healthy destination is told the day is incomplete, once.
        self.assertEqual(msg.call_count, 1)
        self.assertIn('M16 EOD delivery incomplete', msg.call_args.args[2])

    def test_eod_txt_and_pdf_attachments_only(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(R, 'STATE', Path(tmp)/'state16.json'), patch.object(
            R, 'credentials', return_value=('own', 'chat')), patch.object(R, 'deliver_movers_report', return_value=True), patch.object(
            R.tg, 'send_message_to') as msg, patch.object(
            R.tg, 'send_document_to', return_value=True) as doc:
            st, _ = armed()
            R.finish(st)
            R.finish(st)
            msg.assert_not_called()
            self.assertEqual(doc.call_count, 2)
            self.assertTrue((Path(tmp)/'reports'/'M16'/f'audit_M16_{DAY}.pdf').read_bytes().startswith(b'%PDF-'))
            content = (Path(tmp)/'reports'/'M16'/f'activity_M16_{DAY}.txt').read_text()
            self.assertIn('AXISBANK', content)
            self.assertTrue(st['eod_done'])


class EodReportTruthTests(unittest.TestCase):
    """The delivered files must not contradict each other about one day.

    2026-12-28: `telemetry_M16_2026-12-28_*.json` said `alerts: 104` next to an
    EOD comparison that said 13 delivered, `symbols_with_feed: 0` next to 350
    symbols, and `movers.ok: false / fetched: false` next to a movers tape with
    62 exchange buckets. Each of those is a field a reader (or a later model)
    would take as fact.
    """

    def test_symbols_with_feed_counts_the_field_the_runner_writes(self):
        st = M.fresh_state(DAY)
        st["feed_health"] = {"AXISBANK": dict(last_success=at("10:00").isoformat(), ok=True),
                             "TCS": dict(last_success=None, ok=False)}
        audit = R.telemetry_audit_block(st)
        # `record_feed_success` writes last_success/ok; nothing writes last_ok,
        # which is what the counter used to read (0 in every shipped file).
        self.assertEqual(audit["symbols_with_feed"], 1)
        self.assertEqual(audit["symbols"], 2)

    def test_the_json_and_the_txt_agree_on_what_was_delivered(self):
        import m16_audit
        st = M.fresh_state(DAY)
        delivered = dict(id="a", symbol="AXISBANK", side="BUY", kind="DIRECT_BOS_CONFIRMED",
                         bar=at("09:50").isoformat(), price=100.0, live=True)
        historical = dict(id="b", symbol="TCS", side="SELL", kind="CLOSE_CONFIRMED",
                          bar=at("10:00").isoformat(), price=200.0, live=False)
        duplicate = dict(historical, id="c", duplicate_of="b")
        st["events"] = [delivered, historical, duplicate]
        st["outbox"] = {"a": dict(event=delivered, status="sent"),
                        "b": dict(event=historical, status="expired_unsent"),
                        "c": dict(event=duplicate, status="duplicate_suppressed")}
        audit = R.telemetry_audit_block(st)
        counts = m16_audit.delivery_counts(st)
        self.assertEqual(audit["delivery"], counts)
        self.assertEqual((counts["recorded_events"], counts["delivered"]), (3, 1))
        self.assertEqual(counts["duplicate_suppressed"], 1)
        self.assertEqual(counts["historical_only"], 1)
        # `alerts` is every recorded observation, and says so.
        self.assertEqual(audit["alerts"], 3)
        self.assertIn("delivery.delivered", audit["counts_note"])

    def test_a_post_session_review_reports_the_tape_not_an_empty_live_view(self):
        audit = dict(movers=dict(ok=False, source=None,
                                 exchange=dict(fetched=False), own_bars=dict(available=False)))
        coverage = dict(candles_with_list=62, candles_expected=62, pct=100.0,
                        sources={"NSE": 62}, list_status={"OK": 62})
        R.attach_movers_day_tape(audit, coverage)
        self.assertTrue(audit["movers"]["ok"])
        self.assertEqual(audit["movers"]["source"], "exchange tape (recorded during the session)")
        self.assertEqual(audit["movers"]["day_tape"]["candles_with_list"], 62)
        self.assertFalse(audit["movers"]["ok_at_review"])
        self.assertIn("note", audit["movers"])

    def test_a_live_review_keeps_its_own_verdict(self):
        audit = dict(movers=dict(ok=True, source="NSE", exchange=dict(fetched=True)))
        before = json.loads(json.dumps(audit))
        R.attach_movers_day_tape(audit, dict(candles_with_list=72, pct=100.0, sources={"NSE": 72}))
        self.assertEqual(audit["movers"]["source"], before["movers"]["source"])
        self.assertNotIn("day_tape", audit["movers"])

    def test_an_empty_tape_leaves_the_honest_failure_alone(self):
        audit = dict(movers=dict(ok=False, source=None))
        R.attach_movers_day_tape(audit, dict(candles_with_list=0, pct=0.0, sources={}))
        self.assertFalse(audit["movers"]["ok"])
        self.assertEqual(audit["movers"]["source"], None)


class EodReviewCatchUpTests(unittest.TestCase):
    """The EOD bundle must survive a shift that died before its own review.

    2026-12-28: the shift failed the pre-session gate, so nothing after it ran —
    no comparison, no movers tape, no edge report, no audit PDF, no telemetry
    JSON, and nothing sent. The 15:35 retry cron was the only fallback and it is
    handed over late on most days (16:12 on 2026-12-24, 16:19 on 12-22), so the
    workflow's 15:40 gate rejected it too. `--eod-review` rebuilds the same
    documents from committed state, and the gate now routes a late run to it.
    """

    def state(self, day=DAY, **blob):
        state = M.fresh_state(day)
        state["events"] = [dict(id="e1", symbol="AXISBANK", side="BUY",
                                kind="DIRECT_BOS_CONFIRMED", bar=at("09:50").isoformat(),
                                observed=at("09:52").isoformat(), price=100.0, live=True)]
        state["setups"] = {"k": dict(symbol="AXISBANK", side="BUY")}
        state.update(blob)
        return state

    def run_review(self, state_file, finish=None, clock="16:05"):
        """Call `eod_review` at 16:05 IST — an hour past the workflow's gate."""
        calls = []

        def fake_finish(st, dry_run=False):
            calls.append(dry_run)
            if finish is not None:
                finish(st)

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(R, "STATE", Path(tmp) / "state16.json"), \
                patch.object(R.shared, "now_ist", return_value=at(clock)), \
                patch.object(R, "finish", side_effect=fake_finish), \
                patch.object(R, "credentials", return_value=("own", "chat")), \
                patch.object(R, "announce_delivery_health"):
            if state_file is not None:
                R.STATE.write_text(json.dumps(state_file))
            return R.eod_review(), calls

    def test_a_day_whose_review_never_ran_is_rebuilt_and_sent(self):
        ok, calls = self.run_review(self.state(), finish=lambda st: st.update(eod_done=True))
        self.assertTrue(ok)
        self.assertEqual(calls, [False])

    def test_an_incomplete_delivery_is_reported_as_failed_not_done(self):
        # finish() leaves eod_done False when any document failed to go out; the
        # retry must stay available instead of reporting a green day.
        ok, calls = self.run_review(self.state())
        self.assertFalse(ok)
        self.assertEqual(calls, [False])

    def test_a_day_that_was_already_delivered_is_left_alone(self):
        ok, calls = self.run_review(self.state(eod_done=True))
        self.assertTrue(ok)
        self.assertEqual(calls, [])

    def test_another_days_state_is_not_reported_as_todays(self):
        ok, calls = self.run_review(self.state(day="2026-11-19"))
        self.assertTrue(ok)
        self.assertEqual(calls, [])
        self.assertEqual(R.load(DAY)["date"], DAY)      # the file was not rewritten

    def test_an_empty_day_and_a_missing_state_are_idle_not_failures(self):
        ok, calls = self.run_review(self.state(events=[], setups={}))
        self.assertTrue(ok)
        self.assertEqual(calls, [])
        ok, calls = self.run_review(None)
        self.assertTrue(ok)
        self.assertEqual(calls, [])

    def test_the_cli_flag_routes_to_the_review(self):
        with patch.object(sys, "argv", ["m16_runner.py", "--eod-review"]), \
                patch.object(R, "eod_review", return_value=True) as review:
            import m16_transport
            with patch.object(m16_transport, "install"), patch.object(R, "install_extra_universe"):
                with self.assertRaises(SystemExit) as exit_code:
                    R.main()
        self.assertTrue(review.called)
        # A delivered bundle exits 0; an incomplete one keeps the run red so the
        # next retry is visible instead of a green no-op.
        self.assertEqual(exit_code.exception.code, 0)

    def test_the_gate_and_the_handoff_carry_the_catch_up(self):
        workflow = (Path(__file__).parent / ".github" / "workflows" / "16_live_m16.yml").read_text()
        self.assertIn("--eod-review", workflow)
        self.assertIn("EOD_ONLY", workflow)
        self.assertIn("eod_only", workflow)
        handoff = next(s for s in workflow.split("\n      - name: ") if s.startswith("Hand off"))
        self.assertIn("eod_only != 'true'", handoff)

    def test_readiness_flags_a_workflow_that_lost_the_catch_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".github/workflows").mkdir(parents=True)
            real = (Path(__file__).parent / ".github/workflows/16_live_m16.yml").read_text()
            drifted = real.replace("python -u m16_runner.py --eod-review", "").replace("eod_only", "late")
            (root / ".github/workflows/16_live_m16.yml").write_text(drifted)
            state = root / "state16.json"
            state.write_text(json.dumps(dict(M.fresh_state("2026-11-26"), eod_done=True)))
            captured = {}
            with patch.object(R, "ROOT", root), patch.object(R, "STATE", state), patch.object(
                    R.shared.L, "SYMS", ["AXISBANK"]), patch.object(
                    R.shared, "MEMBERS", {"BANK": ["AXISBANK"]}), patch.object(
                    R.shared, "symbol_history", return_value={"ok": True, "last_day": "2026-11-26"}), patch(
                    "builtins.print", side_effect=lambda *a, **k: captured.setdefault("out", a[0] if a else "")):
                self.assertFalse(R.readiness_check("2026-11-27", probe_movers=False))
            issues = " ".join(json.loads(captured["out"])["workflow"]["issues"])
            self.assertIn("--eod-review", issues)
            self.assertIn("eod_only", issues)


class ExtraUniverseCoverageTests(unittest.TestCase):
    """The extras must reach both the telemetry block and the own-bars ranking.

    Regression for 2026-12-02: `telemetry_M16_2026-12-02_stocks.json` carries 63
    F&O series and zero of the 139 scanned extras, and the same 63-symbol set fed
    the own-bars ranking. `universe_extras()` is the additive fix.
    """

    def frame(self, closes):
        idx = pd.date_range('2026-11-20 09:15', periods=len(closes), freq='5min',
                            tz='Asia/Kolkata')
        # `universe_extras` reads the normalized frame (a `dt` column, not the index).
        return pd.DataFrame(dict(dt=idx, open=closes, high=[c * 1.01 for c in closes],
                                 low=[c * 0.99 for c in closes], close=closes,
                                 volume=100., ema9=closes, ema10=closes))

    def test_extra_names_get_a_telemetry_row_from_their_own_bars(self):
        now = at('10:45')
        closes = [100. + i * 0.5 for i in range(18)]
        latest = {'URBANCO': (self.frame(closes), now), 'MOTHERSON': (self.frame(closes), now)}
        cache = {'URBANCO': dict(prev_close=100.), 'MOTHERSON': dict(prev_close=100.)}
        with patch.object(R.shared.L, 'SYMS', ['URBANCO', 'MOTHERSON']), patch.object(
                R.shared, 'SECTOR_OF', {'MOTHERSON': 'AUTO'}):
            rows = R.universe_extras({}, latest, cache, now)
        self.assertIn('URBANCO', rows)
        self.assertEqual(rows['URBANCO']['group'] if 'group' in rows['URBANCO'] else 'NON-F&O',
                         'NON-F&O')
        self.assertGreater(rows['URBANCO']['chg_pct'], 0)

    def test_a_name_without_a_previous_close_is_not_invented(self):
        now = at('10:45')
        latest = {'URBANCO': (self.frame([100. + i for i in range(18)]), now)}
        with patch.object(R.shared.L, 'SYMS', ['URBANCO']):
            rows = R.universe_extras({}, latest, {'URBANCO': {}}, now)
        self.assertEqual(rows, {})

    def test_the_board_result_and_extra_quotes_merge_into_one_ranking(self):
        import m16_movers
        m16_movers.set_snapshot(None)
        m16_movers.set_derived(None)
        self.addCleanup(m16_movers.set_snapshot, None)
        self.addCleanup(m16_movers.set_derived, None)
        result = {'close': '2026-11-20T10:45:00+05:30', 'sectors': {},
                  'own_quotes': {'AXISBANK': (111., 108.)}}
        used = R.install_own_movers(result, {'URBANCO': (109.1, 100.0)})
        self.assertEqual(used, 2)
        self.assertNotIn('own_quotes', result)          # never persists 352 pairs
        snap = m16_movers.derived_snapshot()
        self.assertEqual(snap['quotes'], 2)
        self.assertEqual(m16_movers.decision('URBANCO', 'BUY', at=at('10:46'))['action'], 'pass')


class MoversSendGateTests(unittest.TestCase):
    """The 2026-12-01/02 delivery defects, one test per failure mode.

    These deliberately restore the real `m16_movers.decision` (the module-wide
    synthetic pass is for the unrelated state-machine fixtures) and control the
    verdict instead, so the assertions are about the actual gate arithmetic.
    """

    def setUp(self):
        import m16_movers
        self.movers = m16_movers
        env = patch.dict(os.environ, {'M16_MOVERS': '1', 'M16_MOVERS_GATE': 'gate',
                                      'M16_MOVERS_GATE_UNAVAILABLE': 'block'})
        env.start()
        self.addCleanup(env.stop)
        real = patch.object(m16_movers, 'decision', _REAL_MOVERS_DECISION)
        real.start()
        self.addCleanup(real.stop)
        # setUpModule also pins gate_mode() to a passing synthetic default; this
        # class must see the real "gate" setting or the mirror check is skipped.
        real_mode = patch.object(m16_movers, 'gate_mode', lambda: 'gate')
        real_mode.start()
        self.addCleanup(real_mode.stop)

    @staticmethod
    def verdict(status='OK', on_list=True, rank=3, side='gainers'):
        return dict(status=status, side=side, category='F&O', list=side, source='NSE',
                    on_list=on_list, rank=rank, of=20, per_change=4.2,
                    as_of='2026-11-20T09:51:00+05:30')

    def event(self):
        st, _ = armed()
        with patch.object(self.movers, 'verdict', return_value=self.verdict()):
            M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:52'))
        item = next(iter(st['outbox'].values()))
        item['event']['movers_gate'] = dict(mode='gate', action='pass', status='OK',
                                            on_list=True, rank=3, of=20, list='gainers',
                                            category='F&O', source='NSE')
        item['status'] = 'pending'
        return st

    def flush_with(self, st, values, when='09:52:01'):
        values = list(values)
        import m16_movers
        def current(*args, **kwargs):
            return dict(values.pop(0) if len(values) > 1 else values[0])
        with patch.object(m16_movers, 'verdict', side_effect=current), \
                patch.object(R, 'save'), patch.object(R, 'telegram_targets', return_value=[('t', 'c')]), \
                patch.object(R.tg, 'send_message_to', return_value=True) as send:
            R.flush(st, at(when))
        return send

    def test_a_list_that_moved_off_the_stock_before_the_send_never_goes_out(self):
        st = self.event()
        send = self.flush_with(st, [self.verdict(on_list=False, rank=None)])
        send.assert_not_called()
        item = next(iter(st['outbox'].values()))
        self.assertEqual(item['status'], 'movers_rejected')
        self.assertEqual(item['event']['movers_gate_at_send']['action'], 'block')
        self.assertTrue(any('movers gate blocked at send' in d['reason']
                            for d in st['diagnostics']))

    def test_a_list_that_disappeared_before_the_send_never_goes_out(self):
        st = self.event()
        send = self.flush_with(st, [self.verdict(status='unavailable', on_list=None, rank=None)])
        send.assert_not_called()
        item = next(iter(st['outbox'].values()))
        self.assertEqual(item['status'], 'movers_rejected')
        self.assertEqual(item['event']['movers_gate_at_send']['action'], 'block_unchecked')

    def test_an_entry_that_passed_at_detection_still_sends_while_it_stays_listed(self):
        st = self.event()
        send = self.flush_with(st, [self.verdict()])
        self.assertEqual(send.call_count, 1)
        self.assertEqual(next(iter(st['outbox'].values()))['status'], 'sent')

    def test_a_rejected_entry_is_terminal_and_never_reflushed(self):
        st = self.event()
        self.flush_with(st, [self.verdict(on_list=False, rank=None)])
        self.flush_with(st, [self.verdict()])       # the list comes back later
        item = next(iter(st['outbox'].values()))
        self.assertEqual(item['status'], 'movers_rejected')
        self.assertNotIn('deliveries', item)

    def test_a_slow_first_destination_cannot_send_to_the_mirror_after_a_block(self):
        import m16_movers
        st = self.event()
        # gate check -> pass, primary can_send -> pass, mirror can_send -> block
        values = [self.verdict(), self.verdict(), self.verdict(on_list=False, rank=None)]

        def current(*args, **kwargs):
            return dict(values.pop(0) if len(values) > 1 else values[0])

        with patch.dict(os.environ, dict(M16_BOT_TOKEN='primary-secret',
                                         M16_CHAT_ID='primary-chat',
                                         M16_BOT_TOKEN_2='mirror-secret',
                                         M16_CHAT_ID_2='mirror-chat')), \
                patch.object(m16_movers, 'verdict', side_effect=current), \
                patch.object(R, 'save'), patch.object(
                    R.tg, 'send_message_to', return_value=True) as send:
            R.flush(st, at('09:52:01'))
        self.assertEqual([c.args[0] for c in send.call_args_list], ['primary-secret'])
        item = next(iter(st['outbox'].values()))
        self.assertEqual(item['status'], 'movers_rejected')
        self.assertEqual(item['deliveries'][R.target_id('mirror-secret', 'mirror-chat')],
                         'expired_unsent')

    def test_the_delayed_path_is_blocked_permanently(self):
        # All delayed alerts are blocked — no re-queue regardless of
        # movers list status at requeue time.
        st, _ = armed()
        st['sector_gate_required'] = False
        event = dict(id='E1', symbol='AXISBANK', side='BUY', kind='CLOSE_CONFIRMED',
                     bar=at('09:50').isoformat(), observed=at('09:55:03').isoformat(),
                     price=111.4, bos=111., pullback='FIB', seed=at('09:45').isoformat(),
                     signal='BUY-EX', sector_gate=dict(status='disabled'), live=False,
                     movers_gate=dict(mode='gate', action='block', status='OK',
                                      on_list=False, rank=None, of=20, list='gainers',
                                      category='F&O', source='NSE'))
        st['events'].append(event)
        rows = [(dict(close=111.4), None, '', {})]
        import m16_movers
        with patch.object(m16_movers, 'verdict',
                          return_value=self.verdict(on_list=False, rank=None)), \
                patch.object(R.m16_sector, 'decision', return_value=dict(
                    status='pass', sector='BANK', score=90., close=at('09:55').isoformat())):
            R.queue_late_entries(st, 'AXISBANK', rows, at('10:00'))
        self.assertNotIn('E1', st['outbox'])          # no delayed re-queue at all

    def test_a_delayed_requeue_is_blocked_so_it_stays_expired(self):
        # All delayed alerts are blocked permanently. An event that was
        # born expired must stay expired — never re-queued as a delayed alert.
        st, _ = armed()
        st['sector_gate_required'] = False
        event = dict(id='E1', symbol='AXISBANK', side='BUY', kind='CLOSE_CONFIRMED',
                     bar=at('09:50').isoformat(), observed=at('09:52').isoformat(),
                     price=111.4, bos=111., pullback='FIB', seed=at('09:45').isoformat(),
                     signal='BUY-EX', sector_gate=dict(status='disabled'), live=False)
        st['events'].append(event)
        st['outbox']['E1'] = dict(event=event, status='expired_unsent')
        rows = [(dict(close=111.4), None, '', {})]
        import m16_movers
        with patch.object(m16_movers, 'verdict', return_value=self.verdict()), \
                patch.object(R.m16_sector, 'decision', return_value=dict(
                    status='pass', sector='BANK', score=90., close=at('09:55').isoformat())):
            R.queue_late_entries(st, 'AXISBANK', rows, at('10:00'))
        item = st['outbox']['E1']
        self.assertEqual(item['status'], 'expired_unsent')
        self.assertEqual(item['event']['observed'], at('09:52').isoformat())

    def test_advisory_mode_never_suppresses_at_send_time(self):
        # The live workflow runs advisory: a list miss must annotate, not drop.
        import m16_movers
        st = self.event()
        with patch.object(m16_movers, 'gate_mode', return_value='advisory'), \
                patch.object(m16_movers, 'verdict',
                             return_value=self.verdict(on_list=False, rank=None)), \
                patch.object(R, 'save'), patch.object(
                    R, 'telegram_targets', return_value=[('t', 'c')]), patch.object(
                    R.tg, 'send_message_to', return_value=True) as send:
            R.flush(st, at('09:52:01'))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(next(iter(st['outbox'].values()))['status'], 'sent')

    def test_a_between_send_freshness_stop_is_not_called_a_movers_rejection(self):
        # The mirror can be refused by the candle window rather than by the list;
        # the two must stay distinguishable in the audit.
        import m16_movers
        st = self.event()
        # event_fresh(grace) and the first destination both read the clock; the
        # mirror check is the one that must land 40s past the close.
        clock = iter([0., 0., 0., 40.])
        with patch.dict(os.environ, dict(M16_BOT_TOKEN='primary-secret',
                                         M16_CHAT_ID='primary-chat',
                                         M16_BOT_TOKEN_2='mirror-secret',
                                         M16_CHAT_ID_2='mirror-chat')), \
                patch.object(m16_movers, 'verdict', return_value=self.verdict()), \
                patch.object(R.time, 'monotonic', side_effect=lambda: next(clock)), \
                patch.object(R, 'save'), patch.object(
                    R.tg, 'send_message_to', return_value=True) as send:
            R.flush(st, at('09:52:01'))
        self.assertEqual([c.args[0] for c in send.call_args_list], ['primary-secret'])
        item = next(iter(st['outbox'].values()))
        self.assertEqual(item['status'], 'partial')    # not movers_rejected, not retryable
        reasons = " ".join(d.get('reason', '') for d in st['diagnostics'])
        self.assertIn('delivery stopped between destinations', reasons)
        self.assertNotIn('movers gate blocked', reasons)

    def test_a_rejected_twin_does_not_promote_its_duplicate_forever(self):
        st = self.event()
        twin = next(iter(st['outbox'].values()))
        duplicate = copy.deepcopy(twin)
        duplicate['event']['id'] += ':dup'
        duplicate['status'] = 'duplicate_suppressed'
        duplicate['suppresses'] = twin['event']['id']
        st['outbox']['dup'] = duplicate
        twin['status'] = 'movers_rejected'
        R.promote_stranded_duplicates(st)
        self.assertEqual(st['outbox']['dup']['status'], 'movers_rejected')


class BotProbeTests(unittest.TestCase):
    """--probe-bots is the only way to prove a scoped bot really delivers.

    The self-test deliberately stays on the primary and mirror, so nothing else
    can tell an operator whether a BOS/pullback-only chat id works before the
    first live entry of the day.
    """

    def configure(self, **extra):
        env = dict(M16_BOT_TOKEN='primary-secret', M16_CHAT_ID='primary-chat')
        env.update(extra)
        patcher = patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_probe_reaches_every_configured_destination_once(self):
        self.configure(M16_BOT_TOKEN_2='mirror-secret', M16_CHAT_ID_2='mirror-chat',
                       M16_PULLBACK_BOT_TOKEN='pullback-secret',
                       M16_PULLBACK_CHAT_ID='pullback-chat',
                       M16_BOS_BOT_TOKEN='bos-secret', M16_BOS_CHAT_ID='bos-chat')
        with patch.object(R.tg, 'send_message_to', return_value=True) as send:
            self.assertTrue(R.probe_bots())
        self.assertEqual([c.args[0] for c in send.call_args_list],
                         ['primary-secret', 'mirror-secret', 'pullback-secret', 'bos-secret'])
        texts = {c.args[0]: c.args[2] for c in send.call_args_list}
        # Each message says which scope that chat is being verified for, so an
        # operator who configured the wrong chat can tell from the message.
        self.assertIn('PULLBACK_* re-entries only', texts['pullback-secret'])
        self.assertIn('RUNNING_BREAK', texts['bos-secret'])
        self.assertIn('DIRECT_BOS_CONFIRMED', texts['bos-secret'])
        self.assertIn('not a signal', texts['bos-secret'])
        self.assertIn('everything', texts['primary-secret'])

    def test_absent_scoped_bots_are_simply_not_probed(self):
        self.configure()
        with patch.object(R.tg, 'send_message_to', return_value=True) as send:
            self.assertTrue(R.probe_bots())
        self.assertEqual([c.args[0] for c in send.call_args_list], ['primary-secret'])

    def test_half_configured_scoped_bot_is_skipped_with_a_warning(self):
        self.configure(M16_BOS_BOT_TOKEN='bos-secret')
        with patch.object(R.tg, 'send_message_to', return_value=True) as send,                 patch('builtins.print') as output:
            self.assertTrue(R.probe_bots())
        self.assertEqual([c.args[0] for c in send.call_args_list], ['primary-secret'])
        self.assertIn('M16 BOS bot incomplete',
                      '\n'.join(str(c.args[0]) for c in output.call_args_list))

    def test_a_repeated_destination_is_probed_once(self):
        self.configure(M16_BOS_BOT_TOKEN='primary-secret', M16_BOS_CHAT_ID='primary-chat')
        with patch.object(R.tg, 'send_message_to', return_value=True) as send:
            self.assertTrue(R.probe_bots())
        self.assertEqual([c.args[0] for c in send.call_args_list], ['primary-secret'])

    def test_a_failing_destination_is_named_and_fails_the_probe(self):
        self.configure(M16_BOS_BOT_TOKEN='bos-secret', M16_BOS_CHAT_ID='bos-chat')

        def send(token, chat, text, silent=False):
            return token != 'bos-secret'

        with patch.object(R.tg, 'send_message_to', side_effect=send), \
                patch.object(R.tg, 'last_fail',
                             return_value='sendMessage HTTP 404 \u2014 Not Found'), \
                patch('builtins.print') as output:
            self.assertFalse(R.probe_bots())
        printed = '\n'.join(str(c.args[0]) for c in output.call_args_list)
        self.assertIn('BOS bot', printed)
        self.assertIn('FAILED', printed)
        self.assertIn('HTTP 404', printed)

    def test_dry_run_touches_no_destination(self):
        self.configure(M16_BOS_BOT_TOKEN='bos-secret', M16_BOS_CHAT_ID='bos-chat')
        with patch.object(R.tg, 'send_message_to') as send:
            self.assertTrue(R.probe_bots(dry_run=True))
        send.assert_not_called()


class MirrorTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, dict(M16_BOT_TOKEN='primary-secret', M16_CHAT_ID='primary-chat',
                                         M16_BOT_TOKEN_2='mirror-secret', M16_CHAT_ID_2='mirror-chat'), clear=True)
        env.start()
        self.addCleanup(env.stop)

    def event_state(self):
        st, _ = armed()
        M.running_bar(st, 'AXISBANK', bar('09:50', h=112, l=108, c=111), at('09:52'))
        return st

    def test_optional_config_and_duplicate_targets(self):
        self.assertEqual(len(R.telegram_targets()), 2)
        with patch.dict(os.environ, {'M16_CHAT_ID_2': ''}):
            self.assertEqual(len(R.telegram_targets()), 1)
        with patch.dict(os.environ, {'M16_BOT_TOKEN_2': 'primary-secret', 'M16_CHAT_ID_2': 'primary-chat'}):
            self.assertEqual(len(R.telegram_targets()), 1)
        with patch.dict(os.environ, {'M16_BOT_TOKEN': ''}):
            with self.assertRaises(RuntimeError):
                R.telegram_targets()

    def test_pullback_destination_configuration_is_scoped(self):
        existing = [('primary-secret', 'primary-chat'),
                    ('mirror-secret', 'mirror-chat')]
        with patch.dict(os.environ, {
                'M16_PULLBACK_BOT_TOKEN': 'pullback-secret',
                'M16_PULLBACK_CHAT_ID': 'pullback-chat'}):
            # Reports, health notices, self-tests and non-pullback alerts use
            # the original destination list even when the new bot is configured.
            self.assertEqual(R.telegram_targets(), existing)
            self.assertEqual(R.telegram_targets(event_kind='CLOSE_CONFIRMED'), existing)
            self.assertEqual(
                R.telegram_targets(event_kind=M.PULLBACK_RECLAIM_KIND),
                existing + [('pullback-secret', 'pullback-chat')])
            # A bot that duplicates an existing destination must not duplicate
            # the Telegram send.
            with patch.dict(os.environ, {'M16_PULLBACK_BOT_TOKEN': 'primary-secret',
                                         'M16_PULLBACK_CHAT_ID': 'primary-chat'}):
                self.assertEqual(
                    R.telegram_targets(event_kind=M.PULLBACK_RECLAIM_KIND), existing)
            # Partial optional configuration never disables the existing bots.
            with patch.dict(os.environ, {'M16_PULLBACK_CHAT_ID': ''}), \
                    patch('builtins.print') as output:
                self.assertEqual(
                    R.telegram_targets(event_kind=M.PULLBACK_RECLAIM_KIND), existing)
                self.assertIn('M16 pullback bot incomplete',
                              '\n'.join(str(call.args[0]) for call in output.call_args_list))

    def test_only_pullback_entry_alert_reaches_additional_bot(self):
        with patch.dict(os.environ, {
                'M16_PULLBACK_BOT_TOKEN': 'pullback-secret',
                'M16_PULLBACK_CHAT_ID': 'pullback-chat'}):
            for kind in ('CLOSE_CONFIRMED', 'DIRECT_BOS_CONFIRMED',
                         'RUNNING_BREAK', 'CLOSE_FAILED'):
                with self.subTest(kind=kind):
                    st = self.event_state()
                    event = next(iter(st['outbox'].values()))['event']
                    event['kind'] = kind
                    when = at('09:52:01')
                    if kind != 'RUNNING_BREAK':
                        # A close-based event is observed after the 09:50 bar
                        # closes; the fixture above starts as a running break.
                        event['observed'] = at('09:55:00').isoformat()
                        when = at('09:55:01')
                    with patch.object(R, 'save'), patch.object(
                            R, 'alert_text', return_value='alert'), patch.object(
                            R.tg, 'send_message_to', return_value=True) as send:
                        R.flush(st, when)
                    self.assertEqual([call.args[0] for call in send.call_args_list],
                                     ['primary-secret', 'mirror-secret'])

            st = self.event_state()
            event = next(iter(st['outbox'].values()))['event']
            event['kind'] = M.PULLBACK_RECLAIM_KIND
            event['observed'] = at('09:55:00').isoformat()
            with patch.object(R, 'save'), patch.object(
                    R, 'alert_text', return_value='alert'), patch.object(
                    R.tg, 'send_message_to', return_value=True) as send:
                R.flush(st, at('09:55:01'))
            self.assertEqual([call.args[0] for call in send.call_args_list],
                             ['primary-secret', 'mirror-secret', 'pullback-secret'])

    def test_bos_destination_configuration_is_scoped(self):
        existing = [('primary-secret', 'primary-chat'),
                    ('mirror-secret', 'mirror-chat')]
        bos_kinds = ('RUNNING_BREAK', 'CLOSE_CONFIRMED', 'CLOSE_ONLY',
                     'CLOSE_FAILED', 'CLOSE_UNAVAILABLE', M.BOS_ENTRY_KIND)
        with patch.dict(os.environ, {
                'M16_BOS_BOT_TOKEN': 'bos-secret',
                'M16_BOS_CHAT_ID': 'bos-chat'}):
            # Reports, health notices, self-tests and pullback re-entries keep
            # the original destination list even when the BOS bot is configured.
            self.assertEqual(R.telegram_targets(), existing)
            self.assertEqual(R.telegram_targets(event_kind=M.PULLBACK_RECLAIM_KIND), existing)
            # Every kind the BOS engine alerts reaches the BOS bot: the running
            # break, the close outcomes and the failure notices, not the direct
            # confirmation alone.
            for kind in bos_kinds:
                with self.subTest(kind=kind):
                    self.assertEqual(R.telegram_targets(event_kind=kind),
                                     existing + [('bos-secret', 'bos-chat')])
            # A bot that repeats an existing destination must not duplicate the
            # Telegram send.
            with patch.dict(os.environ, {'M16_BOS_BOT_TOKEN': 'primary-secret',
                                         'M16_BOS_CHAT_ID': 'primary-chat'}):
                self.assertEqual(
                    R.telegram_targets(event_kind=M.BOS_ENTRY_KIND), existing)
            # Partial optional configuration is a warning, never a fatal error,
            # and never disables the existing bots.
            with patch.dict(os.environ, {'M16_BOS_CHAT_ID': ''}), \
                    patch('builtins.print') as output:
                self.assertEqual(
                    R.telegram_targets(event_kind=M.BOS_ENTRY_KIND), existing)
                self.assertIn('M16 BOS bot incomplete',
                              '\n'.join(str(call.args[0]) for call in output.call_args_list))

    def test_every_bos_alert_reaches_the_bos_bot(self):
        with patch.dict(os.environ, {
                'M16_BOS_BOT_TOKEN': 'bos-secret',
                'M16_BOS_CHAT_ID': 'bos-chat'}):
            for kind in ('RUNNING_BREAK', 'CLOSE_CONFIRMED', 'CLOSE_ONLY',
                         'CLOSE_FAILED', 'CLOSE_UNAVAILABLE', M.BOS_ENTRY_KIND):
                with self.subTest(kind=kind):
                    st = self.event_state()
                    event = next(iter(st['outbox'].values()))['event']
                    event['kind'] = kind
                    when = at('09:52:01')
                    if kind != 'RUNNING_BREAK':
                        # A close-based event is observed after the 09:50 bar
                        # closes; the fixture above starts as a running break.
                        event['observed'] = at('09:55:00').isoformat()
                        when = at('09:55:01')
                    with patch.object(R, 'save'), patch.object(
                            R, 'alert_text', return_value='alert'), patch.object(
                            R.tg, 'send_message_to', return_value=True) as send:
                        R.flush(st, when)
                    # The primary and the mirror still receive it exactly as
                    # before; the BOS bot is an additional copy, not a
                    # replacement.
                    self.assertEqual([call.args[0] for call in send.call_args_list],
                                     ['primary-secret', 'mirror-secret', 'bos-secret'])

            # A pullback re-entry is not a BOS alert: the BOS bot stays silent.
            st = self.event_state()
            event = next(iter(st['outbox'].values()))['event']
            event['kind'] = M.PULLBACK_RECLAIM_KIND
            event['observed'] = at('09:55:00').isoformat()
            with patch.object(R, 'save'), patch.object(
                    R, 'alert_text', return_value='alert'), patch.object(
                    R.tg, 'send_message_to', return_value=True) as send:
                R.flush(st, at('09:55:01'))
            self.assertEqual([call.args[0] for call in send.call_args_list],
                             ['primary-secret', 'mirror-secret'])

    def test_the_bos_bot_never_receives_a_pullback_alert(self):
        # The requirement in one place: the BOS bot follows BOS structure only.
        # The two kind sets must stay disjoint, so no future entry kind (or an
        # "just add it to ENTRY_KINDS" edit) can quietly let a pullback
        # re-entry through to the BOS bot.
        self.assertEqual(M.BOS_ALERT_KINDS & M.PULLBACK_ALERT_KINDS, set())
        self.assertEqual(M.SCOPED_ALERT_KINDS,
                         M.BOS_ALERT_KINDS | M.PULLBACK_ALERT_KINDS)
        with patch.dict(os.environ, {'M16_BOS_BOT_TOKEN': 'bos-secret',
                                     'M16_BOS_CHAT_ID': 'bos-chat'}):
            for kind in sorted(M.PULLBACK_ALERT_KINDS):
                with self.subTest(kind=kind):
                    self.assertNotIn(('bos-secret', 'bos-chat'),
                                     R.telegram_targets(event_kind=kind))
                    st = self.event_state()
                    event = next(iter(st['outbox'].values()))['event']
                    event['kind'] = kind
                    event['observed'] = at('09:55:00').isoformat()
                    with patch.object(R, 'save'), patch.object(
                            R, 'alert_text', return_value='alert'), patch.object(
                            R.tg, 'send_message_to', return_value=True) as send:
                        R.flush(st, at('09:55:01'))
                    # The 3-dip sector entry can be held back by its own
                    # sector contract, so only the destination is asserted:
                    # whatever this alert does, it never reaches the BOS bot.
                    sent = [c.args[0] for c in send.call_args_list]
                    self.assertNotIn('bos-secret', sent)
                    self.assertEqual(set(sent) - {'primary-secret', 'mirror-secret'}, set())

    def test_end_of_day_reports_never_reach_a_scoped_bot(self):
        # The scoped bots are alert channels. An EOD document that went to a
        # chat nobody watches would also mean a bad BOS/pullback chat id could
        # hold eod_done open, exactly like the dead mirror did.
        with patch.dict(os.environ, {
                'M16_BOS_BOT_TOKEN': 'bos-secret', 'M16_BOS_CHAT_ID': 'bos-chat',
                'M16_PULLBACK_BOT_TOKEN': 'pullback-secret',
                'M16_PULLBACK_CHAT_ID': 'pullback-chat'}):
            with tempfile.TemporaryDirectory() as tmp, patch.object(
                    R, 'STATE', Path(tmp)/'state16.json'), patch.object(
                    R, 'deliver_movers_report', return_value=True), patch.object(
                    R.time, 'sleep'), patch.object(
                    R.tg, 'send_document_to', return_value=True) as doc:
                st = self.event_state()
                R.finish(st)
                self.assertTrue(st['eod_done'])
                self.assertEqual({call.args[0] for call in doc.call_args_list},
                                 {'primary-secret', 'mirror-secret'})

    def test_a_failing_bos_bot_cannot_block_the_day(self):
        # A wrong/blocked BOS chat id must cost only the BOS copies: the
        # primary and mirror still deliver, and the EOD bundle is unaffected.
        def send(token, chat, text, silent=False):
            if token == 'bos-secret':
                raise RuntimeError('Forbidden: bot was blocked by the user')
            return True
        with patch.dict(os.environ, {'M16_BOS_BOT_TOKEN': 'bos-secret',
                                     'M16_BOS_CHAT_ID': 'bos-chat'}):
            st = self.event_state()
            with patch.object(R, 'save'), patch.object(R.tg, 'send_message_to', side_effect=send):
                R.flush(st, at('09:52:01'))
            deliveries = next(iter(st['outbox'].values()))['deliveries']
            self.assertEqual(deliveries[R.target_id('primary-secret', 'primary-chat')], 'sent')
            self.assertEqual(deliveries[R.target_id('mirror-secret', 'mirror-chat')], 'sent')
            self.assertEqual(deliveries[R.target_id('bos-secret', 'bos-chat')], 'failed')
            with tempfile.TemporaryDirectory() as tmp, patch.object(
                    R, 'STATE', Path(tmp)/'state16.json'), patch.object(
                    R, 'deliver_movers_report', return_value=True), patch.object(
                    R.time, 'sleep'), patch.object(
                    R.tg, 'send_document_to', return_value=True):
                R.finish(st)
                self.assertTrue(st['eod_done'])

    def test_the_two_scoped_bots_are_independent(self):
        existing = [('primary-secret', 'primary-chat'),
                    ('mirror-secret', 'mirror-chat')]
        with patch.dict(os.environ, {
                'M16_BOS_BOT_TOKEN': 'bos-secret', 'M16_BOS_CHAT_ID': 'bos-chat',
                'M16_PULLBACK_BOT_TOKEN': 'pullback-secret',
                'M16_PULLBACK_CHAT_ID': 'pullback-chat'}):
            self.assertEqual(R.telegram_targets(), existing)
            for kind in ('RUNNING_BREAK', 'CLOSE_CONFIRMED', 'CLOSE_ONLY',
                         'CLOSE_FAILED', 'CLOSE_UNAVAILABLE', M.BOS_ENTRY_KIND):
                with self.subTest(kind=kind):
                    self.assertEqual(R.telegram_targets(event_kind=kind),
                                     existing + [('bos-secret', 'bos-chat')])
            for kind in (M.PULLBACK_RECLAIM_KIND, M.OPT_PULLBACK_KIND,
                         M.PULLBACK_3DIP_SECTOR_KIND):
                with self.subTest(kind=kind):
                    self.assertEqual(R.telegram_targets(event_kind=kind),
                                     existing + [('pullback-secret', 'pullback-chat')])

    def test_alert_both_targets_and_failed_mirror_only_retry(self):
        st = self.event_state()
        with patch.object(R, 'save'), patch.object(R.tg, 'send_message_to', side_effect=[True, False, True]) as send:
            R.flush(st, at('09:52:01'))
            self.assertEqual(send.call_count, 2)
            R.flush(st, at('09:52:05'))
            R.flush(st, at('09:52:06'))
            self.assertEqual([c.args[0] for c in send.call_args_list], ['primary-secret', 'mirror-secret', 'mirror-secret'])
        self.assertEqual(next(iter(st['outbox'].values()))['status'], 'sent')
        serialized = json.dumps(st)
        for secret in ('primary-secret', 'mirror-secret', 'primary-chat', 'mirror-chat'):
            self.assertNotIn(secret, serialized)

    def test_primary_exception_still_delivers_mirror(self):
        st = self.event_state()
        with patch.object(R, 'save'), patch.object(R.tg, 'send_message_to', side_effect=[RuntimeError('failure'), True]) as send:
            R.flush(st, at('09:52:01'))
            self.assertEqual(send.call_count, 2)
        deliveries = next(iter(st['outbox'].values()))['deliveries']
        self.assertEqual(deliveries[R.target_id('mirror-secret', 'mirror-chat')], 'sent')

    def test_uncertain_destination_does_not_block_other_target(self):
        st = self.event_state()
        item = next(iter(st['outbox'].values()))
        item['deliveries'] = {R.target_id('primary-secret', 'primary-chat'): 'sending'}
        with patch.object(R, 'save'), patch.object(R.tg, 'send_message_to', return_value=True) as send:
            R.flush(st, at('09:52:01'))
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.args[0], 'mirror-secret')

    def test_txt_pdf_both_targets_without_duplicate_on_retry(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(R, 'STATE', Path(tmp)/'state16.json'), patch.object(
            R, 'deliver_movers_report', return_value=True), patch.object(R.time, 'sleep'), patch.object(
            R, 'announce_eod_failure') as notice, patch.object(
            R.tg, 'send_document_to', side_effect=[True, False, False, True, True, True]) as doc:
            st = self.event_state()
            R.finish(st)
            # The mirror fails its first TXT attempt and the in-call retry
            # (retry_pause) fails too, so the day stays open and the incomplete
            # EOD is announced exactly once.
            self.assertFalse(st['eod_done'])
            notice.assert_called_once()
            R.finish(st)
            R.finish(st)
            self.assertTrue(st['eod_done'])
            self.assertEqual([c.args[0] for c in doc.call_args_list],
                             ['primary-secret', 'mirror-secret', 'mirror-secret',
                              'primary-secret', 'mirror-secret', 'mirror-secret'])
            notice.assert_called_once()  # a completed retry must not repeat the notice

    def test_deliver_targets_records_and_clears_the_failure_reason(self):
        st = self.event_state()
        ledger = {}
        tok, chat = R.telegram_targets()[0]
        key = R.target_id(tok, chat)
        with patch.object(R, 'save'), patch.object(R.tg, 'send_message_to', return_value=False), \
             patch.object(R.tg, 'last_fail', return_value='sendMessage HTTP 404 — Not Found'):
            self.assertFalse(R.deliver_targets(st, ledger, lambda t, c: R.tg.send_message_to(t, c)))
        self.assertEqual(ledger[key], 'failed')
        self.assertEqual(st['delivery_fail_reasons'][key], 'sendMessage HTTP 404 — Not Found')
        serialized = json.dumps(st)
        self.assertNotIn('primary-secret', serialized)
        with patch.object(R, 'save'), patch.object(R.tg, 'send_message_to', return_value=True):
            self.assertTrue(R.deliver_targets(st, ledger, lambda t, c: R.tg.send_message_to(t, c)))
        self.assertEqual(set(ledger.values()), {'sent'})
        self.assertEqual(st.get('delivery_fail_reasons', {}), {})

    def test_eod_retry_pause_re_attempts_a_transient_failure_in_the_same_call(self):
        st = self.event_state()
        ledger = {}
        with patch.object(R, 'save'), patch.object(R.time, 'sleep') as sleep, \
             patch.object(R.tg, 'send_message_to', side_effect=[False, True, True]) as send:
            self.assertTrue(R.deliver_targets(st, ledger,
                                              lambda t, c: R.tg.send_message_to(t, c),
                                              retry_pause=5))
        self.assertEqual(send.call_count, 3)
        sleep.assert_called_once_with(5)
        self.assertEqual(set(ledger.values()), {'sent'})
        self.assertEqual(st.get('delivery_fail_reasons', {}), {})

    def test_eod_failure_notice_goes_to_the_healthy_destination_once(self):
        primary = R.target_id('primary-secret', 'primary-chat')
        mirror = R.target_id('mirror-secret', 'mirror-chat')
        st = dict(date=DAY,
                  eod_deliveries={primary: 'sent', mirror: 'failed'},
                  eod_pdf_deliveries={primary: 'sent', mirror: 'failed'},
                  delivery_fail_reasons={mirror: 'sendDocument HTTP 404 — Not Found'})
        with patch.object(R, 'save'), patch.object(R.tg, 'send_message_to', return_value=True) as msg:
            self.assertTrue(R.announce_eod_failure(st))
            self.assertFalse(R.announce_eod_failure(st))
        self.assertEqual(msg.call_count, 1)
        tok, chat, text = msg.call_args.args[:3]
        self.assertEqual((tok, chat), ('primary-secret', 'primary-chat'))
        self.assertIn('M16 EOD delivery incomplete', text)
        self.assertIn('sendDocument HTTP 404 — Not Found', text)
        self.assertIn('2 document(s) failed', text)
        self.assertIn('pdf, txt', text)
        self.assertIn('M16_BOT_TOKEN_2', text)
        self.assertEqual(st['eod_failure_notice'], DAY)

    def test_slow_primary_cannot_send_expired_running_alert_to_mirror(self):
        st = self.event_state()
        with patch.object(R, 'save'), patch.object(R.time, 'monotonic', side_effect=[0.,0.,0.,40.]), patch.object(
            R.tg, 'send_message_to', return_value=True) as send:
            R.flush(st, at('09:52:01'))
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.args[0], 'primary-secret')
        ledger = next(iter(st['outbox'].values()))['deliveries']
        self.assertEqual(ledger[R.target_id('mirror-secret', 'mirror-chat')], 'expired_unsent')

    def test_self_test_checks_both_and_reports_any_failure(self):
        # Each destination gets a ping + a sample, so any failed send fails the run.
        with patch.object(R.tg, 'send_message_to', side_effect=[True, True, True, False]) as send:
            self.assertFalse(R.test_alert())
            self.assertEqual(send.call_count, 4)
        with patch.object(R.tg, 'send_message_to', return_value=True) as send:
            self.assertTrue(R.test_alert())
            self.assertEqual(send.call_count, 4)
        with patch.object(R.tg, 'send_message_to') as send:
            self.assertTrue(R.test_alert(dry_run=True))
            send.assert_not_called()

    def test_zero_scan_code_not_logged_and_dormant_excluded_from_health(self):
        rows = R.normalize(pd.DataFrame([bar('09:30'), bar('09:35')]), DAY)
        codes = iter([0, 111])
        def engine(frame, params):
            c = next(codes)
            return pd.DataFrame({'scan_code': [c], 'scan_name': ['NONE' if c == 0 else 'BUY-EX11']}, index=[frame.index[-1]])
        with patch.object(R.scanner, 'run_symbol', side_effect=engine):
            sym, output = R.analyze(('A', rows, {'ok': True, 'eng_hist': None}, None, at('09:40:01')))
        self.assertIsNone(output[0][1])
        self.assertEqual(output[1][1], 111)
        st = M.fresh_state(DAY)
        R.apply(st, sym, output, at('09:40:01'))
        self.assertEqual(len(st['signal_audit']), 1)
        self.assertEqual(st['signal_audit'][0]['code'], 111)
        st['inactive_symbols'] = ['ICICIPRULI']
        st['feed_health'] = {'A': dict(ok=True, at=at('09:40:01').isoformat(), latest=at('09:35').isoformat())}
        with patch.object(R.shared.L, 'SYMS', ['A', 'ICICIPRULI']):
            R.notify_health(st, at('09:40:01'), dry_run=True)
        self.assertEqual(st['health_notice']['status'], 'healthy')

    def test_partial_sector_board_retries_and_upgrades_in_place(self):
        from concurrent.futures import Future
        class ImmediateExecutor:
            def __init__(self, **kw):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def submit(self, fn, *args):
                f = Future()
                try:
                    f.set_result(fn(*args))
                except Exception as exc:
                    f.set_exception(exc)
                return f
        st = M.fresh_state(DAY)
        clock, elapsed = [at('09:55:02')], [0.]
        steps = iter([at('09:55:05'), at('09:55:08'), at('15:31:01')])
        partial = dict(close=at('09:55').isoformat(), observed=at('09:55:02').isoformat(),
                       sectors={'A': dict(persist_bull=90, persist_bear=10)},
                       complete=False, missing_sectors=['CEMENT'], missing_members=['SHREECEM'])
        complete = dict(close=at('09:55').isoformat(), observed=at('09:55:05').isoformat(),
                        sectors={'A': dict(persist_bull=90, persist_bear=10),
                                 'CEMENT': dict(persist_bull=75, persist_bear=25)},
                        complete=True, missing_sectors=[], missing_members=[])
        def sleep(_):
            clock[0] = next(steps)
            elapsed[0] += 3.
        with patch.object(R.m16_sector, 'warm', return_value=(63, 19)), patch.object(
                R.m16_sector, 'refresh', side_effect=[partial, complete]) as ref, patch.object(
                R, 'ThreadPoolExecutor', ImmediateExecutor), patch.object(
                R, 'ProcessPoolExecutor', ImmediateExecutor), patch.object(
                R.shared, 'now_ist', side_effect=lambda: clock[0]), patch.object(
                R.shared.L, 'SYMS', []), patch.object(
                R.time, 'sleep', side_effect=sleep), patch.object(
                R.time, 'monotonic', side_effect=lambda: elapsed[0]), patch.object(R, 'save'):
            R.live_session(st, {}, 1, dry_run=True)
        self.assertEqual(ref.call_count, 2)
        self.assertEqual(len(st['sector_snapshots']), 1)
        self.assertTrue(st['sector_snapshots'][0]['complete'])
        self.assertEqual(len(st['sector_snapshots'][0]['sectors']), 2)

    def test_closing_gap_audit_throttle_and_eod_final_bar_grace(self):
        from concurrent.futures import Future
        class ImmediateExecutor:
            def __init__(self, **kw):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def submit(self, fn, *args):
                f = Future()
                try:
                    f.set_result(fn(*args))
                except Exception as exc:
                    f.set_exception(exc)
                return f
        bars_1510 = R.normalize(pd.DataFrame([bar('15:10')]), DAY)
        bars_1525 = R.normalize(pd.DataFrame([bar('15:10'), bar('15:25')]), DAY)
        # Once checked after 35s into 15:20 or 15:25 bucket, omitted 15:15/15:20
        # must not spin-poll every 5s, while 15:30:01 resumes polling for 15:25.
        self.assertTrue(R.needs_audit_refresh((bars_1510, at('15:20:05')), at('15:15'), at('15:20:10')))
        self.assertFalse(R.needs_audit_refresh((bars_1510, at('15:20:40')), at('15:15'), at('15:22:00')))
        self.assertFalse(R.needs_audit_refresh((bars_1510, at('15:25:40')), at('15:20'), at('15:28:00')))
        self.assertTrue(R.needs_audit_refresh((bars_1510, at('15:25:40')), at('15:25'), at('15:30:05')))
        # Live session waits past 15:31:00 (up to 15:32:30) for slow-publishing
        # 15:25 closing bars before writing the EOD report, and marks post-cutoff
        # sector_health inactive rather than echoing stale pre-cutoff errors.
        st, _ = armed()
        st['setups'][next(iter(st['setups']))]['phase'] = 'expired'
        st['cursors']['AXISBANK'] = at('15:10').isoformat()
        st['sector_health'] = dict(ok=False, reason='stale error at 12:35')
        clock, elapsed = [at('15:31:05')], [0.]
        steps = iter([at('15:31:20'), at('15:31:25')])
        def fetch(sym):
            if clock[0] < at('15:31:15'):
                raise ValueError('15:25 not published yet')
            return bars_1525, clock[0]
        def analyze(job):
            return job[0], [(bar('15:25'), None, '', {})]
        def sleep(_):
            clock[0] = next(steps)
            elapsed[0] += 6.
        finished_cursors = {}
        def record_finish(state, dry_run=False):
            finished_cursors.update(state['cursors'])
            state['eod_done'] = True
        with patch.object(R.m16_sector, 'warm', return_value=(63, 19)), patch.object(
                R, 'ThreadPoolExecutor', ImmediateExecutor), patch.object(
                R, 'ProcessPoolExecutor', ImmediateExecutor), patch.object(
                R.shared, 'now_ist', side_effect=lambda: clock[0]), patch.object(
                R.shared.L, 'SYMS', ['AXISBANK']), patch.object(
                R, 'timed_fetch', side_effect=fetch), patch.object(
                R, 'analyze', side_effect=analyze), patch.object(
                R, 'notify_health'), patch.object(
                R, 'finish', side_effect=record_finish) as fin, patch.object(
                R.time, 'sleep', side_effect=sleep), patch.object(
                R.time, 'monotonic', side_effect=lambda: elapsed[0]), patch.object(R, 'save'):
            R.live_session(st, {'AXISBANK': {'ok': True}}, 5, dry_run=False)
        fin.assert_called_once()
        self.assertEqual(finished_cursors['AXISBANK'], at('15:25').isoformat())
        self.assertIn(at('15:25').isoformat(), st['audit_bars']['AXISBANK'])
        self.assertEqual(st['sector_health']['phase'], 'post_cutoff')
        self.assertFalse(st['sector_health']['active'])

    def test_startup_in_flight_wave_defers_false_degraded_notice(self):
        from concurrent.futures import Future
        pending_fetches = []
        class DeferredFetchPool:
            def __init__(self, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def submit(self, fn, *args):
                f = Future()
                pending_fetches.append((f, fn, args))
                return f
        class ImmediatePool:
            def __init__(self, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def submit(self, fn, *args):
                f = Future()
                f.set_result(fn(*args))
                return f
        st = M.fresh_state(DAY)
        st['history_health'] = {'AXISBANK': True}
        clock, elapsed = [at('09:46:14')], [0.]
        candle = bar('09:40')
        frame = R.normalize(pd.DataFrame([candle]), DAY)
        frame.attrs['m16_feed'] = dict(latest=candle['dt'])
        def fetch(sym):
            return frame, clock[0]
        def analyze(job):
            return job[0], [(candle, None, '', {})]
        def sleep(_):
            while pending_fetches:
                f, fn, args = pending_fetches.pop(0)
                f.set_result(fn(*args))
            elapsed[0] += 3.
            if elapsed[0] >= 9.:
                elapsed[0] = 70.
        board = dict(close=at('09:45').isoformat(), observed=at('09:46:14').isoformat(),
                     sectors={'BANK': dict(persist_bull=80., persist_bear=20.)},
                     meta='ok', complete=True, missing_sectors=[])
        with patch.object(R.m16_sector, 'warm', return_value=(63, 19)), patch.object(
                R.m16_sector, 'refresh', return_value=board), patch.object(
                R.m16_sector, 'decision', return_value={'status': 'pass', 'sector': 'BANK', 'score': 80., 'close': at('09:45').isoformat()}), patch.object(
                R, 'ThreadPoolExecutor', DeferredFetchPool), patch.object(
                R, 'ProcessPoolExecutor', ImmediatePool), patch.object(
                R.shared, 'now_ist', side_effect=lambda: clock[0]), patch.object(
                R.shared.L, 'SYMS', ['AXISBANK']), patch.object(
                R, 'timed_fetch', side_effect=fetch), patch.object(
                R, 'analyze', side_effect=analyze), patch.object(
                R.time, 'sleep', side_effect=sleep), patch.object(
                R.time, 'monotonic', side_effect=lambda: elapsed[0]), patch.object(R, 'save'):
            R.live_session(st, {'AXISBANK': {'ok': True}}, 1, dry_run=True)
        self.assertNotIn('degraded', st.get('health_notices', {}))
        self.assertEqual(st['health_notice']['status'], 'healthy')

    def test_runtime_expiry_during_eod_grace_still_finishes_report(self):
        from concurrent.futures import Future
        class ImmediateExecutor:
            def __init__(self, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def submit(self, fn, *args):
                f = Future()
                f.set_result(fn(*args))
                return f
        st, _ = armed()
        st['cursors']['AXISBANK'] = at('15:10').isoformat()
        clock, elapsed = [at('15:31:10')], [0.]
        only_1510 = R.normalize(pd.DataFrame([bar('15:10')]), DAY)
        def sleep(_):
            # Simulate max_minutes expiring at 15:31:20 before 15:32:30 deadline
            clock[0] = at('15:31:20')
            elapsed[0] = 400.
        with patch.object(R.m16_sector, 'warm', return_value=(63, 19)), patch.object(
                R, 'ThreadPoolExecutor', ImmediateExecutor), patch.object(
                R, 'ProcessPoolExecutor', ImmediateExecutor), patch.object(
                R.shared, 'now_ist', side_effect=lambda: clock[0]), patch.object(
                R.shared.L, 'SYMS', ['AXISBANK']), patch.object(
                R, 'timed_fetch', return_value=(only_1510, at('15:31:10'))), patch.object(
                R, 'notify_health'), patch.object(
                R, 'finish') as fin, patch.object(
                R.time, 'sleep', side_effect=sleep), patch.object(
                R.time, 'monotonic', side_effect=lambda: elapsed[0]), patch.object(R, 'save'):
            R.live_session(st, {'AXISBANK': {'ok': True}}, 1, dry_run=False)
        fin.assert_called_once_with(st, False)

    def test_opening_bell_waits_for_0920_first_close_without_false_outages(self):
        from concurrent.futures import Future
        class ImmediateExecutor:
            def __init__(self, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def submit(self, fn, *args):
                f = Future()
                try:
                    f.set_result(fn(*args))
                except Exception as exc:
                    f.set_exception(exc)
                return f
        st = M.fresh_state(DAY)
        clock, elapsed = [at('09:15:01')], [0.]
        steps = iter([at('09:17:00'), at('09:19:58'), at('09:20:02'), at('15:31:01')])
        phases_seen = []
        fetch_times = []
        first_bar = R.normalize(pd.DataFrame([bar('09:15')]), DAY)
        board = dict(close=at('09:20').isoformat(), observed=at('09:20:02').isoformat(),
                     sectors={'A': dict(persist_bull=90, persist_bear=10)},
                     complete=True, missing_sectors=[], missing_members=[])
        def sleep(_):
            phases_seen.append((clock[0].strftime('%H:%M:%S'), st.get('sector_health', {}).get('phase'), len(fetch_times)))
            clock[0] = next(steps)
            elapsed[0] += 6.
        def fake_fetch(sym):
            fetch_times.append((sym, clock[0].strftime('%H:%M:%S')))
            return first_bar, clock[0]
        with patch.object(R.m16_sector, 'warm', return_value=(63, 19)), patch.object(
                R.m16_sector, 'refresh', return_value=board) as ref, patch.object(
                R, 'ThreadPoolExecutor', ImmediateExecutor), patch.object(
                R, 'ProcessPoolExecutor', ImmediateExecutor), patch.object(
                R.shared, 'now_ist', side_effect=lambda: clock[0]), patch.object(
                R.shared.L, 'SYMS', ['AXISBANK']), patch.object(
                R, 'timed_fetch', side_effect=fake_fetch), patch.object(
                R, 'analyze', return_value=('AXISBANK', [])), patch.object(
                R.time, 'sleep', side_effect=sleep), patch.object(
                R.time, 'monotonic', side_effect=lambda: elapsed[0]), patch.object(R, 'save'):
            R.live_session(st, {'AXISBANK': {'ok': True}}, 1, dry_run=True)
        # Zero fetches and zero sector refreshes during 09:15:01..09:19:58
        self.assertEqual(phases_seen[:3], [
            ('09:15:01', 'awaiting_first_close', 0),
            ('09:17:00', 'awaiting_first_close', 0),
            ('09:19:58', 'awaiting_first_close', 0),
        ])
        self.assertEqual(fetch_times, [('AXISBANK', '09:20:02')])
        ref.assert_called_once()
        self.assertEqual(st.get('feed_outages', {}), {})

    def test_discovery_rotation_covers_the_universe_every_three_buckets(self):
        syms = [f"S{i}" for i in range(9)]
        picked = [R.discovery_slice(syms, at(t), 3) for t in ('09:20', '09:25', '09:30')]
        self.assertEqual([len(p) for p in picked], [3, 3, 3])
        self.assertEqual(set().union(*picked), set(syms))
        self.assertEqual(sum(len(p) for p in picked), len(syms))
        self.assertEqual(R.discovery_slice(syms, at('09:35'), 3), picked[0])
        self.assertEqual(R.discovery_slice(syms, at('09:20'), 1), set(syms))
        self.assertEqual(R.discovery_slice(['A', 'B'], at('09:20'), 3), {'A', 'B'})

    def test_symbols_outside_the_slice_wait_for_their_turn(self):
        now = at('09:30:30')
        latest = {'A': (R.normalize(pd.DataFrame([bar('09:20')]), DAY), at('09:20:05'))}
        # No rotation (historical behaviour): everything stale is retried.
        self.assertEqual(R.discovery_retries(['A', 'B'], latest, now), {'A', 'B'})
        # Rotating: the due slice is retried, never-seen symbols wait their turn,
        # but a symbol that failed after being attempted is recovered at once.
        self.assertEqual(R.discovery_retries(['A', 'B'], latest, now, due={'A'}), {'A'})
        self.assertEqual(R.discovery_retries(['A', 'B'], latest, now, due=set()), set())
        self.assertEqual(R.discovery_retries(['A', 'B'], latest, now, due=set(),
                                             attempted={'B'}), {'B'})
        self.assertEqual(R.discovery_retries(['A', 'B'], latest, now, due={'C'},
                                             attempted={'B'}), {'B'})
        # A symbol holding usable-but-older bars waits for its slice: its closed
        # candles are analysed then, so nothing is lost and nothing floods.
        preclose = {'A': (R.normalize(pd.DataFrame([bar('09:45')]), DAY), at('09:54:59'))}
        self.assertEqual(R.discovery_retries(['A'], preclose, at('09:55:30'), due=set(),
                                             attempted={'A'}), set())
        self.assertEqual(R.discovery_retries(['A'], preclose, at('09:55:30'), due={'A'},
                                             attempted={'A'}), {'A'})

    def test_discovery_is_held_only_while_a_board_refresh_is_pending(self):
        with gate_mode(), patch.dict(os.environ, {'M16_SECTOR_RUNWAY_SECONDS': '20'}):
            self.assertTrue(R.discovery_hold(at('09:25:05'), 5, False, True, True))
            self.assertFalse(R.discovery_hold(at('09:25:05'), 5, True, True, True))
            self.assertFalse(R.discovery_hold(at('09:25:05'), 5, False, False, True))
            self.assertFalse(R.discovery_hold(at('09:25:05'), 5, False, True, False))
            self.assertFalse(R.discovery_hold(at('09:25:25'), 25, False, True, True))
            self.assertFalse(R.discovery_hold(at('12:40:05'), 5, False, True, True))

    def test_advisory_mode_keeps_the_board_courtesy_window_short(self):
        with patch.dict(os.environ, {'M16_SECTOR_RUNWAY_SECONDS': '20',
                                     'M16_SECTOR_RUNWAY_ADVISORY_SECONDS': '6'}):
            self.assertTrue(R.discovery_hold(at('09:25:04'), 4, False, True, True))
            self.assertFalse(R.discovery_hold(at('09:25:07'), 7, False, True, True))

    def test_rotation_is_not_reported_as_a_feed_outage(self):
        syms = ['A', 'B', 'C', 'D', 'E', 'F']
        now = at('09:55:30')
        due = {'A', 'B'}

        def build(current, trail):
            st = M.fresh_state(DAY)
            st['feed_health'] = {sym: dict(ok=True, at=at('09:55:00').isoformat(),
                                           latest=at(current if sym in due else trail).isoformat())
                                 for sym in syms}
            st['history_health'] = {sym: True for sym in syms}
            st['cursors'] = {sym: at(current if sym in due else trail).isoformat()
                             for sym in syms}
            return st

        st = build('09:55', '09:45')          # due symbols current, others one rotation behind
        with patch.object(R.shared.L, 'SYMS', syms), patch.dict(
                os.environ, {'M16_DISCOVERY_SLICES': '3'}):
            R.notify_health(st, now, True, due=due)
        self.assertEqual(st['health_notice']['status'], 'healthy',
                         dict(st['monitoring_health']['details']))

        st = build('09:30', '09:45')          # a due symbol falls behind
        with patch.object(R.shared.L, 'SYMS', syms), patch.dict(
                os.environ, {'M16_DISCOVERY_SLICES': '3'}):
            R.notify_health(st, now, True, due=due)
        self.assertEqual(st['health_notice']['status'], 'degraded')
        self.assertEqual(st['monitoring_health']['affected'], ['A', 'B'])

    def test_symbols_waiting_for_their_slice_are_not_flagged(self):
        syms = ['A', 'B', 'C', 'D', 'E', 'F']
        st = M.fresh_state(DAY)
        st['feed_health'] = {'A': dict(ok=True, at=at('09:25:00').isoformat(),
                                       latest=at('09:20').isoformat())}
        st['history_health'] = {'A': True}
        st['cursors'] = {'A': at('09:20').isoformat()}
        with patch.object(R.shared.L, 'SYMS', syms), patch.dict(
                os.environ, {'M16_DISCOVERY_SLICES': '3'}):
            R.notify_health(st, at('09:25:30'), True, due={'A'})
        # B..F have never been fetched yet and are simply not their turn.
        self.assertEqual(st['health_notice']['status'], 'healthy',
                         dict(st['monitoring_health']['details']))
        self.assertEqual(st['monitoring_health']['affected'], [])

    def test_first_bucket_discovers_one_rotation_slice(self):
        from concurrent.futures import Future

        class ImmediateExecutor:
            def __init__(self, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def submit(self, fn, *args):
                f = Future()
                try:
                    f.set_result(fn(*args))
                except Exception as exc:
                    f.set_exception(exc)
                return f

        syms = [f"S{i}" for i in range(9)]
        st = M.fresh_state(DAY)
        clock, elapsed = [at('09:20:00')], [0.]
        fetched = []
        frame = R.normalize(pd.DataFrame([bar('09:20')]), DAY)

        def fake_fetch(sym):
            fetched.append((sym, clock[0].strftime('%H:%M:%S')))
            return frame, clock[0]

        def sleep(_):
            clock[0] = clock[0] + pd.Timedelta(seconds=1)
            elapsed[0] += 1.

        with patch.dict(os.environ, {'M16_DISCOVERY_SLICES': '3'}), patch.object(
                R.m16_sector, 'warm', return_value=(3, 19)), patch.object(
                R.m16_sector, 'refresh', side_effect=ValueError('offline test')), patch.object(
                R, 'ThreadPoolExecutor', ImmediateExecutor), patch.object(
                R, 'ProcessPoolExecutor', ImmediateExecutor), patch.object(
                R.shared, 'now_ist', side_effect=lambda: clock[0]), patch.object(
                R.shared.L, 'SYMS', syms), patch.object(
                R, 'timed_fetch', side_effect=fake_fetch), patch.object(
                R, 'analyze', return_value=('S0', [])), patch.object(
                R.time, 'sleep', side_effect=sleep), patch.object(
                R.time, 'monotonic', side_effect=lambda: elapsed[0]), patch.object(R, 'save'):
            R.live_session(st, {s: {'ok': True} for s in syms}, 1, dry_run=True)

        first_bucket = {s for s, t in fetched if t < '09:25:00'}
        self.assertEqual(len(first_bucket), 3, sorted(first_bucket))
        self.assertTrue(first_bucket.issubset(set(syms)))
        self.assertEqual(len(first_bucket | R.discovery_slice(syms, at('09:25'), 3)), 6)

    def test_readiness_check_verifies_next_session_without_mutating_state(self):
        import tempfile
        from pathlib import Path
        self.assertEqual(R.next_regular_session_day(pd.Timestamp('2026-11-26 18:10:00', tz='Asia/Kolkata')), '2026-11-27')
        self.assertEqual(R.next_regular_session_day(pd.Timestamp('2026-11-27 18:10:00', tz='Asia/Kolkata')), '2026-11-30')
        self.assertEqual(R.previous_regular_session_day('2026-11-27'), '2026-11-26')
        with tempfile.TemporaryDirectory() as tmp:
            fake_state = Path(tmp) / 'state16.json'
            prior = dict(M.fresh_state('2026-11-26'), eod_done=True, session_starts=21, automatic_session_starts=14)
            original_bytes = json.dumps(prior).encode()
            fake_state.write_bytes(original_bytes)
            with patch.object(R, 'STATE', fake_state), patch.object(
                    R.shared.L, 'SYMS', ['AXISBANK', 'ICICIPRULI']), patch.object(
                    R.shared, 'MEMBERS', {'BANK': ['AXISBANK'], 'INSURANCE': ['AXISBANK', 'ICICIPRULI']}), patch.object(
                    R.shared, 'symbol_history', side_effect=lambda sym, day: (
                        {'ok': True, 'last_day': '2026-10-22'} if sym == 'ICICIPRULI'
                        else {'ok': True, 'last_day': '2026-11-26'}
                    )):
                ok = R.readiness_check('2026-11-27', probe_movers=False)
            self.assertTrue(ok)
            self.assertEqual(fake_state.read_bytes(), original_bytes)

    def test_readiness_reports_the_nse_movers_probe_without_gating_on_it(self):
        import contextlib
        import io
        import tempfile
        from pathlib import Path
        self.addCleanup(setattr, R, 'STATE', R.STATE)
        with tempfile.TemporaryDirectory() as tmp:
            fake_state = Path(tmp) / 'state16.json'
            fake_state.write_bytes(json.dumps(dict(M.fresh_state('2026-11-26'), eod_done=True)).encode())
            refused = dict(ok=False, seconds=0.4, trace=[dict(transport="curl_cffi",
                                                              host="https://www.nseindia.com",
                                                              url="/api/live-analysis-variations?index=gainers",
                                                              error="SSLError: TLS closed")])
            buffer = io.StringIO()
            with patch.object(R, 'STATE', fake_state), \
                    patch.object(R.shared.L, 'SYMS', ['AXISBANK']), \
                    patch.object(R.shared, 'MEMBERS', {'BANK': ['AXISBANK']}), \
                    patch.object(R.shared, 'symbol_history',
                                 side_effect=lambda sym, day: {'ok': True, 'last_day': '2026-11-26'}), \
                    patch('m16_movers.probe', return_value=refused), \
                    contextlib.redirect_stdout(buffer):
                ok = R.readiness_check('2026-11-27')
            report = json.loads(buffer.getvalue()[buffer.getvalue().index('{'):])
        self.assertTrue(ok)                       # unreachable NSE never blocks readiness
        self.assertEqual(report['nse_movers']['ok'], False)
        self.assertIn('NSE movers unreachable', buffer.getvalue())
        self.assertIn('Movers (own bars)', buffer.getvalue())

    def test_only_provider_rate_limit_failures_trigger_the_global_pause(self):
        for reason in ("no usable M16 feed: yahoo: HTTP 429 shared cooldown",
                       "no usable M16 feed: yahoo: empty response; host rate_limited",
                       "HTTP 429 too many requests"):
            self.assertTrue(R.provider_throttled(reason), reason)
        for reason in ("stale/missing completed candle expected=2026-11-26T09:25:00+05:30",
                       "no current-session candles", "empty response", ""):
            self.assertFalse(R.provider_throttled(reason), reason)

    def test_provider_cooldown_pauses_the_wave_instead_of_forcing_restarts(self):
        from concurrent.futures import Future
        class ImmediateExecutor:
            def __init__(self, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def submit(self, fn, *args):
                f = Future()
                try:
                    f.set_result(fn(*args))
                except Exception as exc:
                    f.set_exception(exc)
                return f

        syms = ["AXISBANK", "HDFCBANK", "ICICIBANK"]
        st = M.fresh_state(DAY)
        clock, elapsed = [at("09:25:00")], [0.]
        attempts = []

        def fake_fetch(sym):
            attempts.append((sym, elapsed[0]))
            raise ValueError("no usable M16 feed: yahoo: HTTP 429 shared cooldown")

        def sleep(_):
            elapsed[0] += 1.

        def advance(*_args):
            # One virtual second of market clock per loop iteration.
            clock[0] = clock[0] + pd.Timedelta(seconds=1)
            return clock[0]

        board = dict(close=at("09:25:00").isoformat(), observed=at("09:25:02").isoformat(),
                     sectors={"BANK": dict(persist_bull=90, persist_bear=10)},
                     complete=True, missing_sectors=[], missing_members=[])
        with patch.dict(os.environ, {"M16_PROVIDER_PAUSE_SECONDS": "10",
                                     "M16_PROVIDER_MAX_PAUSE_SECONDS": "120",
                                     "M16_UNHEALTHY_EXIT_SECONDS": "1"}), patch.object(
                R.m16_sector, "warm", return_value=(3, 19)), patch.object(
                R.m16_sector, "refresh", return_value=board), patch.object(
                R, "ThreadPoolExecutor", ImmediateExecutor), patch.object(
                R, "ProcessPoolExecutor", ImmediateExecutor), patch.object(
                R.shared, "now_ist", side_effect=advance), patch.object(
                R.shared.L, "SYMS", syms), patch.object(
                R, "timed_fetch", side_effect=fake_fetch), patch.object(
                R, "analyze", return_value=("AXISBANK", [])), patch.object(
                R.time, "sleep", side_effect=sleep), patch.object(
                R.time, "monotonic", side_effect=lambda: elapsed[0]), patch.object(R, "save"):
            # 1 virtual second per iteration for 60 iterations.
            R.live_session(st, {s: {"ok": True} for s in syms}, 1, dry_run=True)

        throttle = st.get("provider_throttle") or {}
        self.assertGreaterEqual(throttle.get("streak", 0), 2)
        self.assertEqual(throttle.get("pause_seconds"), 40.0)
        self.assertTrue(st.get("monitoring_health", {}).get("provider_throttled"))
        # Per-symbol backoff alone would retry each symbol at 0/2/6/14/30/60s.
        self.assertLessEqual(len(attempts), 12)
        self.assertGreaterEqual(len(attempts), 6)
        # Every admission happens only after the previous pause expired.
        self.assertEqual([t for _, t in attempts], sorted(t for _, t in attempts))
        self.assertLessEqual(len({t for _, t in attempts}), 4)

    def test_session_recovers_after_the_provider_cooldown_ends(self):
        from concurrent.futures import Future
        class ImmediateExecutor:
            def __init__(self, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def submit(self, fn, *args):
                f = Future()
                try:
                    f.set_result(fn(*args))
                except Exception as exc:
                    f.set_exception(exc)
                return f

        syms = ["AXISBANK", "HDFCBANK", "ICICIBANK"]
        st = M.fresh_state(DAY)
        clock, elapsed, attempts = [at("09:25:00")], [0.], []
        frames = R.normalize(pd.DataFrame([bar("09:15"), bar("09:20")]), DAY)

        def fake_fetch(sym):
            elapsed[0] += 0.01
            attempts.append((sym, elapsed[0]))
            if len(attempts) <= 3:
                raise ValueError("no usable M16 feed: yahoo: HTTP 429 shared cooldown")
            return frames.copy(), clock[0]

        def sleep(_):
            elapsed[0] += 1.

        def advance(*_args):
            clock[0] = clock[0] + pd.Timedelta(seconds=1)
            return clock[0]

        board = dict(close=at("09:25:00").isoformat(), observed=at("09:25:02").isoformat(),
                     sectors={"BANK": dict(persist_bull=90, persist_bear=10)},
                     complete=True, missing_sectors=[], missing_members=[])
        with patch.dict(os.environ, {"M16_PROVIDER_PAUSE_SECONDS": "10",
                                     "M16_UNHEALTHY_EXIT_SECONDS": "1"}), patch.object(
                R.m16_sector, "warm", return_value=(3, 19)), patch.object(
                R.m16_sector, "refresh", return_value=board), patch.object(
                R, "ThreadPoolExecutor", ImmediateExecutor), patch.object(
                R, "ProcessPoolExecutor", ImmediateExecutor), patch.object(
                R.shared, "now_ist", side_effect=advance), patch.object(
                R.shared.L, "SYMS", syms), patch.object(
                R, "timed_fetch", side_effect=fake_fetch), patch.object(
                R, "analyze", return_value=("AXISBANK", [])), patch.object(
                R.time, "sleep", side_effect=sleep), patch.object(
                R.time, "monotonic", side_effect=lambda: elapsed[0]), patch.object(R, "save"):
            R.live_session(st, {s: {"ok": True} for s in syms}, 1, dry_run=True)

        # Cooldown was respected, then the session resumed and recorded success.
        self.assertGreaterEqual(st["provider_throttle"]["streak"], 1)
        self.assertTrue(st["feed_health"]["AXISBANK"]["ok"])
        self.assertGreater(len(attempts), 6)


class AlertLatencyTests(unittest.TestCase):
    """The post-close sweep: a live setup must not wait for its discovery slice."""

    def test_a_live_setup_is_swept_once_per_candle_after_the_close(self):
        setups = {'A': {'symbol': 'A', 'phase': 'rally'},
                  'B': {'symbol': 'B', 'phase': 'armed'},
                  'C': {'symbol': 'C', 'phase': 'confirmed'},   # terminal: no sweep
                  'D': {'symbol': 'D', 'phase': 'invalid'}}
        now = pd.Timestamp('2026-11-26 09:55:02', tz='Asia/Kolkata')
        due, key, live = R.candle_sweep(setups, now, 2.0, {}, (2., 120.))
        self.assertEqual(due, {'A', 'B', 'C', 'D'})           # every tracked setup, once
        self.assertEqual(live, {'A', 'B'})                    # non-terminal first
        self.assertEqual(key.strftime('%H:%M'), '09:50')      # the candle that closed
        again, _, again_live = R.candle_sweep(setups, now, 2.0, {k: key for k in due}, (2., 120.))
        self.assertEqual((again, again_live), (set(), set()))  # never twice per candle

    def test_the_sweep_waits_for_the_candle_to_be_published(self):
        setups = {'A': {'symbol': 'A', 'phase': 'rally'}}
        now = pd.Timestamp('2026-11-26 09:55:00.400', tz='Asia/Kolkata')
        self.assertEqual(R.candle_sweep(setups, now, 0.4, {}, (2., 120.))[0], set())  # too early
        later = pd.Timestamp('2026-11-26 09:57:30', tz='Asia/Kolkata')
        self.assertEqual(R.candle_sweep(setups, later, 150., {}, (2., 120.))[0], set())  # window shut

    def test_the_next_candle_sweeps_again(self):
        setups = {'A': {'symbol': 'A', 'phase': 'rally'}}
        first = pd.Timestamp('2026-11-26 09:55:02', tz='Asia/Kolkata')
        second = pd.Timestamp('2026-11-26 10:00:02', tz='Asia/Kolkata')
        _, key1, _ = R.candle_sweep(setups, first, 2.0, {}, (2., 120.))
        due, key2, _ = R.candle_sweep(setups, second, 2.0, {'A': key1}, (2., 120.))
        self.assertEqual(due, {'A'})
        self.assertNotEqual(key1, key2)

    def test_fast_poll_and_board_refresh_defaults_are_provider_safe(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('M16_FAST_POLL_SECONDS', None)
            os.environ.pop('M16_SECTOR_REFRESH_SECONDS', None)
            self.assertEqual(R.fast_poll_seconds(), 3.0)          # was 1s: 429 fuel
            self.assertEqual(R.sector_gap_seconds(True), 30.0)     # advisory board
            self.assertEqual(R.sector_gap_seconds(False), 2.5)     # gate mode keeps up
        with patch.dict(os.environ, {'M16_FAST_POLL_SECONDS': '2', 'M16_SECTOR_REFRESH_SECONDS': '45'}):
            self.assertEqual(R.fast_poll_seconds(), 2.0)
            self.assertEqual(R.sector_gap_seconds(True), 45.0)

    def test_a_tracked_symbol_outside_the_slice_is_fetched_right_after_the_close(self):
        from concurrent.futures import Future
        class ImmediateExecutor:
            def __init__(self, **kw):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def submit(self, fn, *args):
                f = Future()
                try:
                    f.set_result(fn(*args))
                except Exception as exc:
                    f.set_exception(exc)
                return f
        syms = [f'S{i}' for i in range(9)]
        st = M.fresh_state(DAY)
        # S2 is in neither the 09:45 nor the 09:50 discovery slice, so only the
        # post-close sweep can fetch it.
        st['setups']['S2:2026-11-26T09:45:00+05:30:1'] = dict(
            id='S2:2026-11-26T09:45:00+05:30:1', symbol='S2', side='BUY', signal='BUY-EX3',
            signal_bar=at('09:45').isoformat(), signal_price=100., anchor=99., peak=101.,
            peak_bar=at('09:45').isoformat(), phase='rally', bos=None,
            rally_evidence={'ready': True, 'bars': 6, 'progress_pct': .4, 'efficiency': .8,
                            'directional_steps': 4, 'ema_slopes_ok': True})
        clock, elapsed = [at('09:55:02')], [0.]      # the 09:50 candle just closed
        fetched = []
        steps = iter([at('09:55:03'), at('15:31:01')])
        frame = R.normalize(pd.DataFrame([bar('09:45'), bar('09:50')]), DAY)
        def fetch(sym):
            fetched.append((sym, clock[0]))
            return frame, clock[0]
        def sleep(_):
            clock[0] = next(steps)
            elapsed[0] += 2.
        with patch.object(R.m16_sector, 'warm', return_value=(64, 19)), patch.object(
                R.m16_sector, 'refresh', side_effect=ValueError('offline test')), patch.object(
                R, 'ThreadPoolExecutor', ImmediateExecutor), patch.object(
                R, 'ProcessPoolExecutor', ImmediateExecutor), patch.object(
                R.shared, 'now_ist', side_effect=lambda: clock[0]), patch.object(
                R, 'timed_fetch', side_effect=fetch), patch.object(
                R, 'analyze', side_effect=lambda job: (job[0], [])), patch.object(
                R.shared.L, 'SYMS', syms), patch.object(R.time, 'sleep', side_effect=sleep), patch.object(
                R.time, 'monotonic', side_effect=lambda: elapsed[0]), patch.object(R, 'save'):
            R.live_session(st, {sym: {'ok': True} for sym in syms}, 1, dry_run=True)
        swept = [t for sym, t in fetched if sym == 'S2']
        self.assertTrue(swept, fetched)
        self.assertGreaterEqual(swept[0], at('09:55:02'))
        self.assertGreater(st.get('sweep_reads', 0), 0)

class LateDiscoveryTests(unittest.TestCase):
    """A BOS found minutes late still alerts, priced at discovery, clearly labelled."""

    GATE_PASS = dict(status='pass', sector='BANK', score=90.0, known_rank=1, worst_rank=1,
                     missing_sectors=[], close='2026-11-20T09:55:00+05:30')
    GATE_BLOCK = dict(status='block', sector='BANK', score=40.0, known_rank=9, worst_rank=10,
                      missing_sectors=[], close='2026-11-20T09:55:00+05:30')
    GATE_UNKNOWN = dict(status='unknown', reason='sector board unavailable')

    def run_late(self, discovery_close, observed, gate=None):
        st, key = armed()
        st['sector_gate_required'] = True
        b = bar("09:50", o=108, h=max(111, discovery_close), l=108, c=discovery_close)
        rows = [dict(b, close=discovery_close, high=max(111, discovery_close))]
        with patch.object(R.m16_sector, 'decision', return_value=gate or dict(self.GATE_PASS)):
            R.apply(st, 'AXISBANK', [(rows[-1], 111, 'BUY-EX11', pd.DataFrame(rows))], at(observed))
        return st

    def test_under_two_minute_late_bos_alert_is_timely(self):
        # Option B: a 2-min delay is within the 120s freshness tolerance, so
        # the alert is timely (live=True), not delayed.
        st = self.run_late(110.5, "09:57:00")
        self.assertEqual(len(st['outbox']), 1)
        event = next(iter(st['outbox'].values()))['event']
        self.assertEqual(event['kind'], 'CLOSE_ONLY')
        self.assertTrue(event['live'])
        self.assertNotIn('late', event)
        text = R.alert_text(event)
        self.assertNotIn('DELAYED', text)

    def test_five_minute_late_bos_alert_is_blocked(self):
        # All delayed alerts are blocked permanently — beyond the 120s
        # freshness tolerance, the alert is suppressed, never delivered.
        st = self.run_late(110.5, "10:00:00")
        self.assertEqual(st['outbox'], {})

    def test_price_already_away_from_the_level_is_not_a_late_entry(self):
        for px in (112.0, 109.5):  # +1.8% (chased) and -0.45% (failed through BOS)
            st = self.run_late(px, "10:00:00")
            self.assertEqual(st['outbox'], {}, px)
            self.assertFalse(any(e.get('late') for e in st['events']))

    def test_late_window_and_cutoff_are_enforced(self):
        self.assertEqual(self.run_late(110.5, "10:20:00")['outbox'], {})  # 25 min late
        st, key = armed()
        st['sector_gate_required'] = True
        b = bar("12:26", o=108, h=111, l=108, c=110.5)
        with patch.object(R.m16_sector, 'decision', return_value=dict(self.GATE_PASS)):
            R.apply(st, 'AXISBANK', [(b, 111, 'BUY-EX11', pd.DataFrame([b]))], at("12:33:00"))
        self.assertEqual(st['outbox'], {})

    def test_late_entry_requires_a_validating_sector_board(self):
        with gate_mode():
            for gate in (self.GATE_BLOCK, self.GATE_UNKNOWN):
                self.assertEqual(self.run_late(110.5, "10:00:00", gate=gate)['outbox'], {}, gate['status'])

    def test_late_entry_is_blocked_in_advisory_mode(self):
        # All delayed alerts are blocked permanently — advisory mode does
        # not exempt the delayed path from the block.
        for gate in (self.GATE_BLOCK, self.GATE_UNKNOWN):
            st = self.run_late(110.5, "10:00:00", gate=gate)
            self.assertEqual(st['outbox'], {}, gate['status'])

    def test_disabled_late_alerts_and_replay_never_queue(self):
        st, key = armed()
        st['sector_gate_required'] = True
        b = bar("09:50", o=108, h=111, l=108, c=110.5)
        with patch.dict(os.environ, {'M16_LATE_ALERTS': '0'}), patch.object(
                R.m16_sector, 'decision', return_value=dict(self.GATE_PASS)):
            R.apply(st, 'AXISBANK', [(b, 111, 'BUY-EX11', pd.DataFrame([b]))], at("09:57:00"))
        self.assertEqual(st['outbox'], {})
        st2, _ = armed()
        st2['mode'] = 'offline_replay'
        with patch.object(R.m16_sector, 'decision', return_value=dict(self.GATE_PASS)):
            R.apply(st2, 'AXISBANK', [(b, 111, 'BUY-EX11', pd.DataFrame([b]))], at("09:57:00"))
        self.assertEqual(st2['outbox'], {})

    def test_running_break_is_never_reissued_as_a_delayed_alert(self):
        st, key = armed()
        st['sector_gate_required'] = True
        st['events'].append(dict(id='RUN:1', symbol='AXISBANK', side='BUY', kind='RUNNING_BREAK',
                                 bar=at('09:50').isoformat(), observed=at('09:52').isoformat(),
                                 price=110.5, bos=110.0, pullback='FIB', seed=at('09:30').isoformat(),
                                 signal='BUY-EX11', live=False, sector_gate={'status': 'unknown'}))
        b = bar("09:50", o=108, h=111, l=108, c=110.5)
        with patch.object(R.m16_sector, 'decision', return_value=dict(self.GATE_PASS)):
            R.apply(st, 'AXISBANK', [(b, 111, 'BUY-EX11', pd.DataFrame([b]))], at("09:58:00"))
        kinds = [item['event']['kind'] for item in st['outbox'].values()]
        self.assertNotIn('RUNNING_BREAK', kinds)

    def test_delayed_alert_freshness_runs_from_discovery_not_the_bos_bar(self):
        late = dict(delay_minutes=2.0, extension_pct=0.45, discovery_price=110.5, original_price=110.0)
        e = dict(kind='CLOSE_CONFIRMED', bar=at('09:50').isoformat(),
                 observed=at('09:57').isoformat(), late=late)
        self.assertTrue(R.event_fresh(e, at('09:57:20')))
        self.assertFalse(R.event_fresh(e, at('09:58:00')))


class OperationalHygieneTests(unittest.TestCase):
    def test_sector_pool_has_a_spare_worker_so_warmup_cannot_block_the_board(self):
        from concurrent.futures import Future
        seen = []

        class ImmediateExecutor:
            def __init__(self, **kw):
                seen.append(kw.get('max_workers'))
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def submit(self, fn, *args):
                f = Future()
                try:
                    f.set_result(fn(*args))
                except Exception as exc:
                    f.set_exception(exc)
                return f

        st = M.fresh_state(DAY)
        elapsed = [0.]
        board = dict(close=at("09:25:00").isoformat(), observed=at("09:25:02").isoformat(),
                     sectors={"BANK": dict(persist_bull=90, persist_bear=10)},
                     complete=True, missing_sectors=[], missing_members=[])
        with patch.dict(os.environ, {"M16_SECTOR_WORKERS": "2"}), patch.object(
                R.m16_sector, "warm", return_value=(1, 19)), patch.object(
                R.m16_sector, "refresh", return_value=board), patch.object(
                R, "ThreadPoolExecutor", ImmediateExecutor), patch.object(
                R, "ProcessPoolExecutor", ImmediateExecutor), patch.object(
                R.shared, "now_ist", return_value=at("09:25:00")), patch.object(
                R.shared.L, "SYMS", ["AXISBANK"]), patch.object(
                R, "timed_fetch", return_value=(R.normalize(pd.DataFrame([bar("09:15")]), DAY), at("09:25:00"))), patch.object(
                R, "analyze", return_value=("AXISBANK", [])), patch.object(
                R.time, "sleep", side_effect=lambda _: elapsed.__setitem__(0, elapsed[0] + 0.5)), patch.object(
                R.time, "monotonic", side_effect=lambda: elapsed[0]), patch.object(R, "save"):
            R.live_session(st, {"AXISBANK": {"ok": True}}, 0.02, dry_run=True)
        self.assertIn(2, seen)
        self.assertNotIn(1, seen)

    def test_health_notice_names_the_provider_throttle(self):
        st = M.fresh_state(DAY)
        st["provider_throttle"] = dict(at=at("09:59:00").isoformat(), streak=2, pause_seconds=20,
                                       reason="no usable M16 feed: yahoo: HTTP 429 shared cooldown")
        st["feed_health"] = {"AXISBANK": dict(ok=False, at=at("09:59:30").isoformat(),
                                              first_failure=at("09:59:00").isoformat(),
                                              failure_count=4, reason="HTTP 429 shared cooldown")}
        captured = {}

        def capture(token, chat, text):
            captured["text"] = text
            return True

        with patch.object(R, "telegram_targets", return_value=[("token", "chat")]), patch.object(
                R.tg, "send_message_to", side_effect=capture), patch.object(R, "save"):
            R.notify_health(st, at("10:00:00"), dry_run=False)
        self.assertIn("Provider rate limit", captured["text"])
        self.assertTrue(captured["text"].startswith("M16 FEED DEGRADED"))

    def test_an_extra_universe_gap_never_degrades_the_feed_notice(self):
        core = [sym for sym in R.shared.L.SYMS if sym not in {x for x, _ in R.extra_universe()}]
        st = M.fresh_state(DAY)
        st["feed_health"] = {sym: dict(ok=True, at=at("10:00:00").isoformat(),
                                       latest=at("09:55:00").isoformat()) for sym in core}
        st["feed_health"]["GRSE"] = dict(ok=False, at=at("09:58:00").isoformat(),
                                         first_failure=at("09:58:00").isoformat(),
                                         failure_count=3, reason="HTTP 404 no data")
        st["cursors"] = {sym: at("09:55:00").isoformat() for sym in core}
        captured = {}

        def capture(token, chat, text):
            captured["text"] = text
            return True

        with patch.object(R, "telegram_targets", return_value=[("token", "chat")]), patch.object(
                R.tg, "send_message_to", side_effect=capture), patch.object(R, "save"):
            R.notify_health(st, at("10:00:00"), dry_run=False)
        self.assertEqual(st["monitoring_health"]["affected"], [])
        self.assertNotIn("GRSE", st["monitoring_health"]["details"])
        self.assertFalse(str(captured.get("text", "")).startswith("M16 FEED DEGRADED"))

        # The same gap on a core F&O name does degrade the notice.
        st2 = M.fresh_state(DAY)
        st2["feed_health"] = {sym: dict(ok=True, at=at("10:00:00").isoformat(),
                                        latest=at("09:55:00").isoformat()) for sym in core}
        st2["feed_health"]["SBIN"] = dict(ok=False, at=at("09:58:00").isoformat(),
                                          first_failure=at("09:58:00").isoformat(), failure_count=3,
                                          reason="HTTP 500")
        st2["cursors"] = {sym: at("09:55:00").isoformat() for sym in core}
        with patch.object(R, "telegram_targets", return_value=[("token", "chat")]), patch.object(
                R.tg, "send_message_to", side_effect=capture), patch.object(R, "save"):
            R.notify_health(st2, at("10:00:00"), dry_run=False)
        self.assertIn("SBIN", st2["monitoring_health"]["affected"])

    def test_the_live_regression_step_calls_the_one_shared_script(self):
        # 2026-12-02: the live step carried its own command line, and a change
        # to it (M16_MOVERS_FETCH=0) failed only in CI and blocked every start
        # until 11:34. The step must now call the script a PR also runs.
        root = Path(__file__).parent
        wf = (root / ".github/workflows/16_live_m16.yml").read_text()
        step = wf.split("M16 offline regressions", 1)[1].split("M16 pre-session readiness", 1)[0]
        commands = [line for line in step.splitlines() if line.strip()
                    and not line.strip().startswith("#")]
        self.assertTrue(any("./m16_regressions.sh" in line for line in commands), commands)
        self.assertFalse(any("python -m unittest" in line for line in commands), commands)
        self.assertFalse(any("M16_MOVERS_FETCH=0" in line for line in commands), commands)

    def test_a_pull_request_runs_the_same_suite(self):
        # Nothing ran these tests on a PR, which is why the break merged. The
        # PR workflow must call the same script, so "green on the PR" means
        # "green at 08:55".
        root = Path(__file__).parent
        pr_path = root / ".github/workflows/16_m16_checks.yml"
        self.assertTrue(pr_path.exists(), "the pull-request check workflow is missing")
        pr = pr_path.read_text()
        self.assertIn("./m16_regressions.sh", pr)
        self.assertIn("pull_request", pr)
        # No second copy of the suite. The drift-guard step mentions the string
        # inside a Python assertion, so only look at lines that would run it.
        runs = [line for line in pr.splitlines() if line.strip()
                and not line.strip().startswith("#") and "assert" not in line]
        self.assertFalse(any("python -m unittest" in line for line in runs), runs)

    def test_the_shared_script_pins_the_environment_the_suite_needs(self):
        # The three CI-only failures came from an inherited M16_MOVERS_FETCH=0.
        # The script must unset it (and the gate switches) before running, so a
        # caller cannot change the result. This fails if someone "simplifies"
        # the env block away.
        script = (Path(__file__).parent / "m16_regressions.sh").read_text()
        for cleared in ("-u M16_MOVERS_FETCH", "-u M16_MOVERS_GATE",
                        "-u M16_MOVERS_GATE_UNAVAILABLE", "-u M16_SECTOR_MODE",
                        "-u M16_PULLBACK_BOT_TOKEN", "-u M16_PULLBACK_CHAT_ID",
                        "-u M16_BOS_BOT_TOKEN", "-u M16_BOS_CHAT_ID"):
            self.assertIn(cleared, script)
        self.assertIn("M16_MOVERS_GATE=gate", script)
        self.assertIn("M16_MOVERS_GATE_UNAVAILABLE=block", script)
        self.assertIn("M16_PULLBACK_BOT_TOKEN= ", script)
        self.assertIn("M16_PULLBACK_CHAT_ID= ", script)
        # The BOS-only bot must be blank for the suite too: a developer with it
        # exported would otherwise change which destinations the tests observe.
        self.assertIn("M16_BOS_BOT_TOKEN= ", script)
        self.assertIn("M16_BOS_CHAT_ID= ", script)
        self.assertIn("test_m16_movers", script)

    def test_pullback_bot_workflow_wiring_is_offline_safe(self):
        root = Path(__file__).parent
        live = (root / ".github/workflows/16_live_m16.yml").read_text()
        self.assertIn("M16_PULLBACK_BOT_TOKEN: ${{ secrets.M16_PULLBACK_BOT_TOKEN }}", live)
        self.assertIn("M16_PULLBACK_CHAT_ID: ${{ secrets.M16_PULLBACK_CHAT_ID }}", live)
        offline = live.split("M16 offline regressions", 1)[1]
        self.assertIn('M16_PULLBACK_BOT_TOKEN: ""', offline)
        self.assertIn('M16_PULLBACK_CHAT_ID: ""', offline)
        pr = (root / ".github/workflows/16_m16_checks.yml").read_text()
        self.assertIn('M16_PULLBACK_BOT_TOKEN: ""', pr)
        self.assertIn('M16_PULLBACK_CHAT_ID: ""', pr)

    def test_bot_probe_workflow_mode_is_wired(self):
        # --probe-bots is the only way to prove a scoped bot delivers before its
        # first live entry, so the manual mode must exist in the dispatch list,
        # run on any day, and stay out of the session and EOD steps.
        import yaml
        root = Path(__file__).parent
        workflow = yaml.safe_load((root / ".github/workflows/16_live_m16.yml").read_text())
        triggers = workflow.get("on") or workflow.get(True)
        self.assertIn("probe-bots",
                      triggers["workflow_dispatch"]["inputs"]["mode"]["options"])
        steps = workflow["jobs"]["continuation"]["steps"]
        market = next(s for s in steps if s.get("id") == "market")
        self.assertIn('"probe-bots"', market["run"])
        session = next(s for s in steps if "M16 dedicated session" in s.get("name", ""))
        self.assertIn("probe-bots) python -u m16_runner.py --probe-bots", session["run"])
        for name in ("Preserve M16 state and review", "Hand off supervised shift"):
            step = next(s for s in steps if name in s.get("name", ""))
            self.assertIn("inputs.mode != 'probe-bots'", step["if"])

    def test_bos_bot_workflow_wiring_is_offline_safe(self):
        # Same contract as the pullback bot: the live job may pass the real
        # secrets, but every offline step must blank them so the suite never
        # observes a configured scoped destination.
        root = Path(__file__).parent
        live = (root / ".github/workflows/16_live_m16.yml").read_text()
        self.assertIn("M16_BOS_BOT_TOKEN: ${{ secrets.M16_BOS_BOT_TOKEN }}", live)
        self.assertIn("M16_BOS_CHAT_ID: ${{ secrets.M16_BOS_CHAT_ID }}", live)
        offline = live.split("M16 offline regressions", 1)[1]
        self.assertIn('M16_BOS_BOT_TOKEN: ""', offline)
        self.assertIn('M16_BOS_CHAT_ID: ""', offline)
        pr = (root / ".github/workflows/16_m16_checks.yml").read_text()
        self.assertIn('M16_BOS_BOT_TOKEN: ""', pr)
        self.assertIn('M16_BOS_CHAT_ID: ""', pr)

    def test_the_pull_request_gate_covers_every_module_the_suite_imports(self):
        # A paths filter is a promise that the gate runs whenever the suite
        # could break. The suite reaches feeds/live_runner/trader/report/flow_map
        # through m6_runner but none of those match "m16_*.py" or "movers_*.py",
        # so a refactor there could break a test and merge unvalidated -- the
        # 2026-12-02 failure arriving through a different filename.
        #
        # This walks the real import graph from the suite's entry modules and
        # fails if any reachable local module is neither matched by the gate's
        # globs nor listed explicitly.
        #
        # The entry list is read from m16_regressions.sh, never hardcoded here:
        # a second copy would let someone add a test module to the suite while
        # this walker kept looking at the old set. That is the same duplicate
        # source of truth this whole change exists to remove.
        import fnmatch
        import ast

        root = Path(__file__).parent
        pr = (root / ".github/workflows/16_m16_checks.yml").read_text()
        block = pr.split("pull_request:", 1)[1].split("push:", 1)[0]
        globs = [line.strip().strip('-').strip().strip('"')
                 for line in block.splitlines() if line.strip().startswith("- ")]

        script = (root / "m16_regressions.sh").read_text(encoding="utf-8")
        suite = script.split('MODULES="', 1)[1].split('"', 1)[0]
        entry = suite.replace("\\\n", " ").split()
        self.assertTrue(entry, "could not read the module list from m16_regressions.sh")

        # Every M16 test file on disk must be in that list. Without this, a new
        # test_m16_*.py is simply never executed -- green locally by omission,
        # and the thing it guards breaks in production unannounced.
        on_disk = sorted(p.stem for p in root.glob("test_m16_*.py"))
        self.assertEqual(sorted(set(on_disk) - set(entry)), [], (
            "these test files exist but m16_regressions.sh never runs them: "
            f"{on_disk} vs {entry}"))

        seen, queue = set(), list(entry)
        while queue:
            mod = queue.pop()
            if mod in seen or not (root / f"{mod}.py").exists():
                continue
            seen.add(mod)
            tree = ast.parse((root / f"{mod}.py").read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module.split(".")[0]]
                else:
                    continue
                queue.extend(n for n in names if (root / f"{n}.py").exists())

        uncovered = sorted(
            mod for mod in seen
            if not any(fnmatch.fnmatch(f"{mod}.py", g) for g in globs)
        )
        self.assertEqual(uncovered, [], (
            "these modules are reachable from the regression suite but no change "
            f"to them would run the pull-request gate (globs: {globs})"))

    def test_readiness_check_flags_schedule_and_gate_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".github/workflows").mkdir(parents=True)
            real = (Path(__file__).parent / ".github/workflows/16_live_m16.yml").read_text()
            drifted = real.replace('cron: "25 3 * * 1-5"', 'cron: "30 3 * * 1-5"').replace(
                'hhmm < "08:55"', 'hhmm < "09:00"')
            (root / ".github/workflows/16_live_m16.yml").write_text(drifted)
            state = root / "state16.json"
            state.write_text(json.dumps(dict(M.fresh_state("2026-11-26"), eod_done=True)))
            captured = {}
            with patch.object(R, "ROOT", root), patch.object(R, "STATE", state), patch.object(
                    R.shared.L, "SYMS", ["AXISBANK"]), patch.object(
                    R.shared, "MEMBERS", {"BANK": ["AXISBANK"]}), patch.object(
                    R.shared, "symbol_history", return_value={"ok": True, "last_day": "2026-11-26"}), patch(
                    "builtins.print", side_effect=lambda *a, **k: captured.setdefault("out", a[0] if a else "")):
                self.assertFalse(R.readiness_check("2026-11-27", probe_movers=False))
            report = json.loads(captured["out"])
            issues = " ".join(report["workflow"]["issues"])
            self.assertIn("cron", issues)
            self.assertIn("08:55-15:40", issues)

    def test_readiness_flags_an_unpinned_or_disarmed_movers_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".github/workflows").mkdir(parents=True)
            real = (Path(__file__).parent / ".github/workflows/16_live_m16.yml").read_text()
            drifted = (real.replace('M16_MOVERS_GATE: "gate"', 'M16_MOVERS_GATE: "off"')
                           .replace('M16_MOVERS_GATE_UNAVAILABLE: "block"', ""))
            (root / ".github/workflows/16_live_m16.yml").write_text(drifted)
            state = root / "state16.json"
            state.write_text(json.dumps(dict(M.fresh_state("2026-11-26"), eod_done=True)))
            captured = {}
            with patch.object(R, "ROOT", root), patch.object(R, "STATE", state), patch.object(
                    R.shared.L, "SYMS", ["AXISBANK"]), patch.object(
                    R.shared, "MEMBERS", {"BANK": ["AXISBANK"]}), patch.object(
                    R.shared, "symbol_history", return_value={"ok": True, "last_day": "2026-11-26"}), patch(
                    "builtins.print", side_effect=lambda *a, **k: captured.setdefault("out", a[0] if a else "")):
                self.assertFalse(R.readiness_check("2026-11-27", probe_movers=False))
            report = json.loads(captured["out"])
            issues = " ".join(report["workflow"]["issues"])
            self.assertIn("pinned to mode gate", issues)
            self.assertIn("pinned to block", issues)
            self.assertIn("movers_gate", report)
            self.assertIn("opening_note", report["movers_gate"])

    def test_readiness_notices_a_module_leaving_the_regression_suite(self):
        # Readiness used to validate a hardcoded subset of five module names, so
        # dropping test_m16_audit (or telemetry/front/calendar) from the script
        # was invisible: the suite silently shrank and the start still looked
        # clean. It now reads the script's MODULES and counts them.
        real_script = (Path(__file__).parent / "m16_regressions.sh").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".github/workflows").mkdir(parents=True)
            live = (Path(__file__).parent / ".github/workflows/16_live_m16.yml").read_text()
            (root / ".github/workflows/16_live_m16.yml").write_text(live)
            (root / ".github/workflows/16_m16_checks.yml").write_text(
                (Path(__file__).parent / ".github/workflows/16_m16_checks.yml").read_text())
            # One module short, everything else intact.
            (root / "m16_regressions.sh").write_text(
                real_script.replace("test_m16_audit ", "", 1))
            # Every module the script names, so the only complaint is the count:
            # the point of this test is the shrink, not a missing file.
            for module in real_script.split('MODULES="', 1)[1].split('"', 1)[0].replace(
                    "\\\n", " ").split():
                (root / f"{module}.py").write_text("")
            state = root / "state16.json"
            state.write_text(json.dumps(dict(M.fresh_state("2026-11-26"), eod_done=True)))
            captured = {}
            with patch.object(R, "ROOT", root), patch.object(R, "STATE", state), patch.object(
                    R.shared.L, "SYMS", ["AXISBANK"]), patch.object(
                    R.shared, "MEMBERS", {"BANK": ["AXISBANK"]}), patch.object(
                    R.shared, "symbol_history", return_value={"ok": True, "last_day": "2026-11-26"}), patch(
                    "builtins.print", side_effect=lambda *a, **k: captured.setdefault("out", a[0] if a else "")):
                self.assertFalse(R.readiness_check("2026-11-27", probe_movers=False))
            issues = " ".join(json.loads(captured["out"])["workflow"]["issues"])
            # One module short of the suite on disk, whatever that number is:
            # the guard derives it rather than pinning it, so this test names
            # the count instead of a literal that goes stale on every addition.
            expected = len(list(Path(__file__).parent.glob("test_m16_*.py")))
            self.assertIn(f"runs only {expected - 1} modules", issues)
            self.assertIn("m16_regressions.sh", issues)


class HistoryTransportTests(unittest.TestCase):
    """data/history is git-ignored, so it can only arrive by the cache ladder.

    2026-12-10: `data/history/*.csv` was purged from git, `git add data/` in
    workflow 2 silently skipped it, and every live run started with 0 of 217
    histories - no seeds, no sector board, five restarts, zero alerts. These
    tests fail if that transport is removed again.
    """

    def setUp(self):
        self.root = Path(__file__).parent
        self.helper = self.root / "m16_history_cache.sh"

    def test_helper_exists_and_is_executable(self):
        self.assertTrue(self.helper.exists(), "m16_history_cache.sh is the only save/restore key source")
        self.assertTrue(os.access(self.helper, os.X_OK), "m16_history_cache.sh must be executable")

    def test_bootstrap_saves_and_live_workflows_restore(self):
        boot = (self.root / ".github/workflows/2_bootstrap.yml").read_text()
        self.assertIn("actions/cache/save@", boot)
        self.assertIn("m16_history_cache.sh save", boot)
        # A static key can only ever be written once; the run id keeps it re-savable.
        self.assertIn("${{ github.run_id }}", boot)
        for name in ("16_live_m16.yml", "6_live_m6.yml", "15_live_m15.yml",
                     "3_live.yml", "4_live_m2.yml", "5_live_m5.yml"):
            text = (self.root / ".github/workflows" / name).read_text()
            self.assertIn("actions/cache/restore@", text, f"{name} does not restore data/history")
            self.assertIn("m16-history-", text, f"{name} restores the wrong key prefix")
            self.assertIn("m16_history_cache.sh verify", text,
                          f"{name} would start blind instead of failing fast")

    def test_m6_window_guard_precedes_steps_that_use_its_output(self):
        """The M6 job must define `win` before any step reads its output."""
        import yaml
        path = self.root / ".github/workflows/6_live_m6.yml"
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        steps = [st for job in doc["jobs"].values()
                 for st in (job.get("steps") or [])]
        guard = next(i for i, st in enumerate(steps) if st.get("id") == "win")
        consumers = [i for i, st in enumerate(steps)
                     if "steps.win.outputs.run" in str(st.get("if", ""))]
        self.assertTrue(consumers, "the window guard has no gated steps")
        for i in consumers:
            self.assertLess(guard, i, f"step {steps[i].get('name')} uses win before it runs")

        regression = next(st for st in steps
                          if st.get("name") == "M6 regression suite (offline)")
        self.assertIn("python -u test_m6_runner.py", regression["run"])
        self.assertIn("python -u test_m6_choch.py", regression["run"])

    def test_history_stays_out_of_git_but_the_transport_is_documented(self):
        ignore = (self.root / ".gitignore").read_text()
        self.assertIn("data/history/*.csv", ignore)
        # The purge's own comment has to say where the history goes instead, or the
        # next person re-adds `git add -f` and re-inflates the snapshot.
        self.assertIn("actions/cache", ignore)
        self.assertIn("2_bootstrap.yml", ignore)

    def test_status_reports_an_empty_checkout_as_not_ready(self):
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, M16_HISTORY_DIR=os.path.join(tmp, "history"),
                       M16_HISTORY_STRICT="0")
            proc = subprocess.run([str(self.helper), "status"], cwd=tmp, env=env,
                                  capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("EMPTY", proc.stdout)

    def test_verify_is_fatal_inside_the_session_and_soft_outside_it(self):
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            base = dict(os.environ, M16_HISTORY_DIR=os.path.join(tmp, "history"))
            hard = subprocess.run([str(self.helper), "verify"], cwd=tmp,
                                  env=dict(base, M16_HISTORY_STRICT="1"),
                                  capture_output=True, text=True)
            soft = subprocess.run([str(self.helper), "verify"], cwd=tmp,
                                  env=dict(base, M16_HISTORY_STRICT="0"),
                                  capture_output=True, text=True)
        self.assertEqual(hard.returncode, 1)
        self.assertIn("::error title=M16 history missing", hard.stdout)
        self.assertEqual(soft.returncode, 0)
        self.assertIn("::warning title=M16 history missing", soft.stdout)

    def test_status_rejects_a_checkout_missing_fno_names(self):
        """Files present is not enough: a partial history is just as blind."""
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "history"
            hist.mkdir()
            (Path(tmp) / "fno_universe.csv").write_text("symbol,name\nAXISBANK,x\nRELIANCE,y\n")
            (hist / "AXISBANK.csv").write_text("dt,open,high,low,close,volume\n")
            env = dict(os.environ, M16_HISTORY_DIR=str(hist))
            proc = subprocess.run([str(self.helper), "status"], cwd=tmp, env=env,
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("MISSING RELIANCE", proc.stdout)
            self.assertIn("1/2 file(s) present", proc.stdout)
            (hist / "RELIANCE.csv").write_text("dt,open,high,low,close,volume\n")
            proc = subprocess.run([str(self.helper), "status"], cwd=tmp, env=env,
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0)

    def test_bootstrap_publishes_history_before_it_can_be_slow(self):
        """The save must not sit behind label_learn/commit/verify/readiness.

        2026-12-10: bootstrap starts 08:45 IST and takes ~11 min; the M16 shift
        starts 08:55. With the save at the END of the job, the live restore ran
        ten minutes before the key existed, the strict guard fired, and the day
        was lost. The CSVs are whole when the download returns.
        """
        text = (self.root / ".github/workflows/2_bootstrap.yml").read_text()
        save_at = text.index("id: hist_save")
        download_at = text.index("download history for the whole scan universe")
        self.assertLess(download_at, save_at, "save must follow the download")
        for later in ("label_learn.py", "commit data safely against moving main",
                      "verify the F&O universe has yesterday's history"):
            self.assertLess(save_at, text.index(later),
                            f"the history save must run before {later!r}")

    def test_bootstrap_starts_well_before_the_earliest_live_shift(self):
        """08:45 + 11 min finished AFTER the 08:55 runner had already restored."""
        import re as _re
        boot = (self.root / ".github/workflows/2_bootstrap.yml").read_text()
        live = (self.root / ".github/workflows/16_live_m16.yml").read_text()
        boot_h, boot_m = map(int, _re.search(r'cron: "(\d+) (\d+)', boot).groups()[:2][::-1])
        live_h, live_m = map(int, _re.search(r'cron: "(\d+) (\d+)', live).groups()[:2][::-1])
        boot_min, live_min = boot_h * 60 + boot_m, live_h * 60 + live_m
        # A measured refresh is 10-11 minutes; demand at least 25 minutes of slack.
        self.assertGreaterEqual(live_min - boot_min, 25,
                                "bootstrap needs >=25 min of slack before the first live shift")

    def test_a_cold_cache_self_heals_instead_of_killing_the_session(self):
        """A cache miss must cost minutes, not the whole day."""
        text = (self.root / ".github/workflows/16_live_m16.yml").read_text()
        self.assertIn("Seed history directly when the cache was cold", text)
        self.assertIn("./m16_history_cache.sh seed-if-cold", text)
        # The self-heal must be bounded and non-fatal, and the strict guard must
        # still come last so a genuinely empty history still fails loudly.
        heal = text.index("Seed history directly when the cache was cold")
        guard = text.index("History must be present before the session can seed")
        self.assertLess(heal, guard)
        self.assertIn("continue-on-error: true", text[heal:guard])

    def test_emergency_seed_is_scoped_to_the_fno_universe(self):
        """224 names seed in minutes; 361 would not finish before the session."""
        import subprocess as sp, os as _os
        env = dict(_os.environ, M16_BOOTSTRAP_ONLY_FNO="1", M16_EXTRA_UNIVERSE="1")
        out = sp.run([_os.sys.executable, "-c",
                      "import live_runner as L; print(len(L.bootstrap_symbols()))"],
                     cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "224", out.stderr[-400:])
        env.pop("M16_BOOTSTRAP_ONLY_FNO")
        full = sp.run([_os.sys.executable, "-c",
                       "import live_runner as L; print(len(L.bootstrap_symbols()))"],
                      cwd=self.root, env=env, capture_output=True, text=True)
        self.assertGreater(int(full.stdout.strip()), 224, "the scheduled bootstrap keeps the full universe")

    def test_every_live_workflow_self_heals_before_it_fails(self):
        """Six models share one cache; a cold one must cost minutes, not a day.

        2026-12-10: M6 died on the history guard on four consecutive ticks
        (runs 2634-2637) and only recovered when a bootstrap finally published
        the cache. Each workflow must therefore recover on its own.
        """
        import yaml
        live = ("16_live_m16.yml", "6_live_m6.yml", "15_live_m15.yml",
                "3_live.yml", "4_live_m2.yml", "5_live_m5.yml")
        for name in live:
            path = self.root / ".github/workflows" / name
            doc = yaml.safe_load(path.read_text())
            steps = [st for job in doc["jobs"].values() for st in (job.get("steps") or [])]
            names = [st.get("name") or st.get("uses") or st.get("run", "") for st in steps]
            self.assertIn("Seed history directly when the cache was cold", names,
                          f"{name} cannot recover from a cold cache")
            heal = names.index("Seed history directly when the cache was cold")
            guard = names.index("History must be present before the session can seed")
            self.assertLess(heal, guard, f"{name} fails before it tries to heal")
            # The seed runs python: it cannot precede setup-python/pip install.
            pip = next(i for i, n in enumerate(names) if "pip install -r requirements" in str(n))
            self.assertLess(pip, heal, f"{name} seeds before its dependencies exist")
            # And it must never be fatal: the strict guard is the judge.
            self.assertTrue(steps[heal].get("continue-on-error"), f"{name} seed is fatal")

    def test_all_live_workflows_share_one_seed_implementation(self):
        """The behaviour lives in the script, not copied into six workflows."""
        script = (self.root / "m16_history_cache.sh").read_text()
        self.assertIn("seed-if-cold)", script)
        self.assertIn("M16_BOOTSTRAP_ONLY_FNO=1", script)
        for name in ("16_live_m16.yml", "6_live_m6.yml", "15_live_m15.yml",
                     "3_live.yml", "4_live_m2.yml", "5_live_m5.yml"):
            text = (self.root / ".github/workflows" / name).read_text()
            self.assertIn("./m16_history_cache.sh seed-if-cold", text, name)
            # No workflow may call live_runner --bootstrap directly any more.
            self.assertNotIn("live_runner.py --bootstrap", text,
                             f"{name} reimplements the seed instead of using the helper")

    # ---------------------------------------------------------- dormant exemption
    # 2026-12-10: ICICIPRULI (Yahoo series ended years ago) made the guard report
    # "216 present, 1 missing" for ever, so every live workflow refused to start.
    # The fix must excuse ONLY names with evidence, never merely-absent ones.

    def _staged_history(self, tmp, days_old=0, skip=(), extra_stale=()):
        import datetime
        hist = Path(tmp) / "history"
        hist.mkdir()
        day = (datetime.date.today() - datetime.timedelta(days=days_old)).isoformat()
        for sym in ("AXISBANK", "RELIANCE", "SBIN"):
            if sym in skip:
                continue
            stamp = day
            if sym in extra_stale:
                stamp = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
            (hist / f"{sym}.csv").write_text(
                f"dt,open,high,low,close,volume\n{stamp} 15:25:00+05:30,1,1,1,1,0\n")
        (Path(tmp) / "fno_universe.csv").write_text(
            "symbol,name\n" + "".join(f"{s},x\n" for s in
                                       ("AXISBANK", "RELIANCE", "SBIN", "ICICIPRULI")))
        return hist

    def test_a_retired_name_does_not_block_a_healthy_checkout(self):
        """ICICIPRULI absent, everything else fresh -> ready, exit 0."""
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            hist = self._staged_history(tmp)
            proc = subprocess.run([str(self.helper), "status"], cwd=tmp,
                                  env=dict(os.environ, M16_HISTORY_DIR=str(hist)),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.assertIn("dormant (not polled): ICICIPRULI", proc.stdout)

    def test_a_deleted_live_name_still_fails(self):
        """The trap that nearly shipped: absence alone must never be excused.

        A blanket "absent therefore dormant" rule excused a deleted RELIANCE in
        testing, which would have let the session run blind on a live name.
        """
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            hist = self._staged_history(tmp, skip=("RELIANCE",))
            proc = subprocess.run([str(self.helper), "status"], cwd=tmp,
                                  env=dict(os.environ, M16_HISTORY_DIR=str(hist)),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1, proc.stdout)
            self.assertIn("MISSING RELIANCE", proc.stdout)
            self.assertNotIn("MISSING ICICIPRULI", proc.stdout)

    def test_the_exemption_is_a_curated_list_not_a_rule(self):
        import m16_history_dormant as D
        self.assertIn("ICICIPRULI", D.curated())
        # Never a live index/frontline name, or the guard would be decorative.
        for live in ("RELIANCE", "SBIN", "AXISBANK", "HDFCBANK"):
            self.assertNotIn(live, D.curated())

    def test_every_series_stale_excuses_nothing(self):
        """A restored-from-old-cache checkout must not excuse a live name."""
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            hist = self._staged_history(tmp, days_old=30, skip=("RELIANCE",))
            proc = subprocess.run([str(self.helper), "status"], cwd=tmp,
                                  env=dict(os.environ, M16_HISTORY_DIR=str(hist)),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1, proc.stdout)
            self.assertIn("MISSING RELIANCE", proc.stdout)

    def test_no_workflow_has_a_duplicate_yaml_key(self):
        """GitHub rejects a file with a repeated key; PyYAML silently keeps the
        last one, so a normal parse() cannot catch it.

        2026-12-10: an edit that added `if:` to the M6 seed step left the old
        `if:` line above it. The file still parsed locally, tests stayed green,
        and main went red on every M6 tick with the workflow named by its PATH -
        the signature of an invalid workflow file.
        """
        import yaml, glob

        def strict(loader, node, deep=False):
            seen = {}
            for key_node, value_node in node.value:
                key = loader.construct_object(key_node, deep=deep)
                if key in seen:
                    raise AssertionError(
                        f"duplicate key {key!r} at line {key_node.start_mark.line + 1}")
                seen[key] = loader.construct_object(value_node, deep=deep)
            return seen

        loader_cls = type("StrictLoader", (yaml.SafeLoader,), {})
        loader_cls.add_constructor(
            yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, strict)
        for path in sorted(glob.glob(str(self.root / ".github/workflows/*.yml"))):
            with open(path, encoding="utf-8") as fh:
                try:
                    yaml.load(fh, Loader=loader_cls)
                except AssertionError as exc:
                    self.fail(f"{path}: {exc}")

    def test_seed_if_cold_is_a_no_op_when_history_exists(self):
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "history"
            hist.mkdir()
            (hist / "AXISBANK.csv").write_text("dt,open\n")
            proc = subprocess.run([str(self.helper), "seed-if-cold"], cwd=tmp,
                                  env=dict(os.environ, M16_HISTORY_DIR=str(hist)),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("no direct seed needed", proc.stdout)

    def test_bootstrap_fails_when_it_publishes_no_cache(self):
        text = (self.root / ".github/workflows/2_bootstrap.yml").read_text()
        self.assertIn("The published cache must actually exist", text)
        self.assertIn("no history cache was published by this run", text)

    def test_readiness_flags_a_live_workflow_without_the_history_transport(self):
        """The 08:45 bootstrap readiness run must catch a removed restore step."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".github/workflows").mkdir(parents=True)
            live = (self.root / ".github/workflows/16_live_m16.yml").read_text()
            boot = (self.root / ".github/workflows/2_bootstrap.yml").read_text()
            (root / ".github/workflows/16_live_m16.yml").write_text(
                live.replace("uses: actions/cache/restore@v4", "uses: actions/upload-artifact@v7")
                    .replace("m16_history_cache.sh verify", "true"))
            (root / ".github/workflows/2_bootstrap.yml").write_text(
                boot.replace("actions/cache/save@v4", "actions/upload-artifact@v7"))
            (root / ".github/workflows/16_m16_checks.yml").write_text(
                (self.root / ".github/workflows/16_m16_checks.yml").read_text())
            real_script = (self.root / "m16_regressions.sh").read_text()
            (root / "m16_regressions.sh").write_text(real_script)
            # Every module the script names, so the only complaint is the count:
            # the point of this test is the shrink, not a missing file.
            for module in real_script.split('MODULES="', 1)[1].split('"', 1)[0].replace(
                    "\\\n", " ").split():
                (root / f"{module}.py").write_text("")
            state = root / "state16.json"
            state.write_text(json.dumps(dict(M.fresh_state("2026-11-26"), eod_done=True)))
            captured = {}
            with patch.object(R, "ROOT", root), patch.object(R, "STATE", state), patch.object(
                    R.shared.L, "SYMS", ["AXISBANK"]), patch.object(
                    R.shared, "MEMBERS", {"BANK": ["AXISBANK"]}), patch.object(
                    R.shared, "symbol_history", return_value={"ok": True, "last_day": "2026-11-26"}), patch(
                    "builtins.print", side_effect=lambda *a, **k: captured.setdefault("out", a[0] if a else "")):
                self.assertFalse(R.readiness_check("2026-11-27", probe_movers=False))
            issues = " ".join(json.loads(captured["out"])["workflow"]["issues"])
            self.assertIn("m16_history_cache.sh verify", issues)
            self.assertIn("restore data/history", issues)
            self.assertIn("bootstrap does not save", issues)


class DeliveryHealthNoticeTests(unittest.TestCase):
    """A configured-but-404 mirror must announce itself, not just log a TG_FAIL.

    2026-12-10: the second destination answered 404 on every send while the
    primary worked. Nine EOD files recorded the mirror as `failed`, nothing was
    surfaced, and the first anyone heard of it was an uploaded log.
    """

    def _notice(self, ledger, targets):
        out = []
        with patch.object(R, "telegram_targets", return_value=targets), patch(
                "builtins.print", side_effect=lambda *a, **k: out.append(str(a[0]) if a else "")):
            R.announce_delivery_health({"eod_deliveries": ledger})
        return " ".join(out)

    def test_failed_mirror_is_annotated(self):
        targets = [("tok-a", "chat-a"), ("tok-b", "chat-b")]
        mirror = R.target_id(*targets[1])
        text = self._notice({R.target_id(*targets[0]): "sent", mirror: "failed"}, targets)
        self.assertIn("::warning title=M16 mirror Telegram unreachable::", text)
        self.assertIn(mirror, text)

    def test_healthy_or_single_destination_stays_quiet(self):
        targets = [("tok-a", "chat-a"), ("tok-b", "chat-b")]
        healthy = {R.target_id(*t): "sent" for t in targets}
        self.assertNotIn("::warning", self._notice(healthy, targets))
        self.assertNotIn("::warning", self._notice({}, targets[:1]))

    def test_notice_never_sends_and_never_touches_the_ledger(self):
        targets = [("tok-a", "chat-a"), ("tok-b", "chat-b")]
        st = {"eod_deliveries": {R.target_id(*targets[1]): "failed"}}
        with patch.object(R, "telegram_targets", return_value=targets), patch(
                "builtins.print"), patch.object(R, "save") as save:
            R.announce_delivery_health(st)
        save.assert_not_called()
        self.assertEqual(list(st["eod_deliveries"].values()), ["failed"])

    def test_annotation_is_emitted_once_per_state(self):
        """A five-minute loop runs 75 times a day; the warning must not spam."""
        targets = [("tok-a", "chat-a"), ("tok-b", "chat-b")]
        st = {"eod_deliveries": {R.target_id(*targets[1]): "failed"}}
        out = []
        with patch.object(R, "telegram_targets", return_value=targets), patch(
                "builtins.print", side_effect=lambda *a, **k: out.append(str(a[0]))):
            for _ in range(5):
                R.announce_delivery_health(st)
        self.assertEqual(sum("::warning title=M16 mirror" in line for line in out), 1)
        self.assertEqual(st["delivery_alerts"], [R.target_id(*targets[1])])


class HistoryProvenanceTests(unittest.TestCase):
    """A history file that parses but ends on the wrong day must be visible.

    2026-12-11 SWIGGY produced no chart label all session and the report carried
    no `prev_close`, so the cause could not be proven after the fact. `ok` only
    means "a CSV parsed"; a file that skips the last session is neither dormant
    (7-day filter) nor unhealthy. These are the report-only instruments that make
    it loud without touching the alert path.
    """

    def test_prev_close_contradictions_names_a_mid_session_move(self):
        """The 09:15 gap close and the end-of-day provenance close must agree.

        2026-12-21: JUBLFOOD 434.3 (gap_sensitivity) vs 429.4
        (history_provenance), 348/350 symbols apart, because a mid-session
        history refresh moved the prior-day tail under the running session.
        """
        gap = {"JUBLFOOD": dict(prev_close=434.3),
               "COFORGE": dict(prev_close=2277.7),
               "STABLE": dict(prev_close=100.0)}
        prov = {"JUBLFOOD": dict(prev_close=429.4),
                "COFORGE": dict(prev_close=2330.0),
                "STABLE": dict(prev_close=100.0),
                "NOGAP": dict(prev_close=50.0)}
        out = R.prev_close_contradictions(gap, prov)
        self.assertEqual(sorted(out), ["COFORGE", "JUBLFOOD"])
        self.assertIn("gap=434.3", out["JUBLFOOD"])
        self.assertIn("prov=429.4", out["JUBLFOOD"])
        # Only float noise is not a contradiction.
        self.assertEqual(R.prev_close_contradictions(
            {"S": dict(prev_close=100.0)}, {"S": dict(prev_close=100.0001)}), {})
        # Missing/None values never produce a false positive.
        self.assertEqual(R.prev_close_contradictions(
            {"S": dict(prev_close=None), "T": dict()}, {"S": dict(prev_close=1.0)}), {})

    def test_expected_prior_session_skips_the_weekend(self):
        self.assertEqual(R.expected_prior_session("2026-12-14"), "2026-12-11")
        self.assertEqual(R.expected_prior_session("2026-12-11"), "2026-12-10")

    def test_stale_is_distinct_from_missing(self):
        prov = {"FRESH": dict(last_day="2026-12-10", prev_close=1.0, eng_bars=75),
                "STALE": dict(last_day="2026-12-08", prev_close=1.0, eng_bars=75)}
        self.assertEqual(R.history_provenance_warnings(prov, "2026-12-11"), ["STALE"])
        prov["NOHIST"] = dict(last_day=None, prev_close=None, eng_bars=0)
        self.assertEqual(R.history_provenance_warnings(prov, "2026-12-11"), ["STALE"])

    def test_fresh_history_is_silent(self):
        prov = {s: dict(last_day="2026-12-10", prev_close=100.0, eng_bars=75)
                for s in ("A", "B", "C")}
        self.assertEqual(R.history_provenance_warnings(prov, "2026-12-11"), [])
        rep = R.history_freshness_report(
            {s: dict(ok=True, last_day="2026-12-10", prev_close=100.0, eng_hist=[]) for s in prov},
            list(prov), set(), today="2026-12-11")
        self.assertEqual(rep["stale_count"], 0)
        # A fully fresh set is the ONLY case where the note may claim freshness.
        self.assertEqual(rep["state"], "fresh")
        self.assertEqual(rep["fresh_count"], 3)

    def test_cold_cache_is_never_reported_as_fresh(self):
        """The 2026-12-10 outage shape must not read as a healthy history.

        Every symbol had no history at all, so `history_provenance_warnings`
        returned [] (it skips a null `last_day` by design, because a parsed file
        ending on the wrong day is a different fault). The summary then counted
        zero warnings and printed "every recorded history ends on the expected
        prior session" - a freshness claim built on an empty sample, on exactly
        the day that lost its session to a cold cache.
        """
        cold = {s: dict(ok=False, last_day=None, prev_close=None, eng_hist=None)
                for s in ("A", "B", "C")}
        rep = R.history_freshness_report(cold, list(cold), set(), today="2026-12-10")
        self.assertEqual(rep["state"], "missing")
        self.assertEqual(rep["fresh_count"], 0)
        self.assertEqual(rep["missing_count"], 3)
        self.assertEqual(rep["missing_symbols"], ["A", "B", "C"])
        self.assertNotIn("ends on the expected prior session", rep["note"])
        self.assertIn("no history is fresh", rep["note"])

    def test_a_stale_print_is_not_counted_as_missing_or_fresh(self):
        mixed = {"FRESH": dict(ok=True, last_day="2026-12-09", prev_close=100.0, eng_hist=[]),
                 "STALE": dict(ok=True, last_day="2026-12-05", prev_close=100.0, eng_hist=[]),
                 "NONE": dict(ok=False, last_day=None, prev_close=None, eng_hist=None)}
        rep = R.history_freshness_report(mixed, list(mixed), set(), today="2026-12-10")
        self.assertEqual(rep["state"], "partial")
        self.assertEqual((rep["fresh_count"], rep["stale_count"], rep["missing_count"]), (1, 1, 1))
        self.assertEqual(rep["stale_symbols"], ["STALE"])
        self.assertEqual(rep["missing_symbols"], ["NONE"])
        self.assertIn("1 of 3", rep["note"])

    def test_an_empty_universe_makes_no_claim_either_way(self):
        rep = R.history_freshness_report({}, [], set(), today="2026-12-10")
        self.assertEqual(rep["state"], "no symbols")
        self.assertEqual(rep["checked"], 0)
        self.assertNotIn("ends on the expected prior session", rep["note"])

    def test_history_freshness_never_changes_readiness(self):
        """Report-only, as Task 19 promised: `ready` is computed from other fields.

        The cold-cache case already fails readiness through `missing_history`;
        this asserts the summary's own state cannot become a second, drifting
        gate - it is not read by the `ready` expression at all.
        """
        import inspect
        source = inspect.getsource(R.readiness_check)
        self.assertIn("history_freshness=history_freshness_report(", source)
        ready_expr = source[source.index("ready = bool("):source.index("report = dict(")]
        self.assertNotIn("history_freshness", ready_expr)

    def test_gap_sensitivity_uses_the_previous_close(self):
        """cond19 is measured against prev_close, so a wrong close flips it.

        Real SWIGGY 2026-12-11 numbers: a 192.00-197.25 first bar against the
        correct 193.58 close is 2.71% (pass); against a stale 183.00 it is 7.79%
        (fail), which suppresses every exception entry for the whole session.
        """
        bar = dict(high=197.25, low=192.00)
        fresh = R.gap_sensitive_symbols({"S": dict(prev_close=193.58)}, {"S": bar})[0]
        self.assertEqual(fresh["cond19"], "pass")
        self.assertAlmostEqual(fresh["first5m_size_pct"], 2.712, places=3)
        stale = R.gap_sensitive_symbols({"S": dict(prev_close=183.00)}, {"S": bar})[0]
        self.assertEqual(stale["cond19"], "fail")
        self.assertLess(stale["margin_pct"], 0)

    def test_annotation_is_cached_and_never_touches_the_alert_state(self):
        st = {"history_provenance": {"S": dict(prev_close=183.00)}}
        bar = {"dt": "2026-12-11T09:15:00+05:30", "high": 197.25, "low": 192.00}
        R.annotate_gap_sensitivity(st, "S", bar)
        self.assertEqual(st["gap_sensitivity"]["S"]["cond19"], "fail")
        # Idempotent: a repeat call must not overwrite the 09:15 measurement.
        R.annotate_gap_sensitivity(st, "S", dict(bar, high=999.0))
        self.assertEqual(st["gap_sensitivity"]["S"]["first5m_size_pct"], 7.787)
        # Reporting only.
        for key in ("setups", "events", "outbox", "cursors"):
            self.assertNotIn(key, st)

    def test_annotation_is_noop_without_provenance_or_on_later_bars(self):
        st = {}
        R.annotate_gap_sensitivity(st, "S", {"dt": "2026-12-11T09:15:00+05:30",
                                             "high": 1.0, "low": 1.0})
        self.assertEqual(st.get("gap_sensitivity", {}), {})
        st2 = {"history_provenance": {"S": dict(prev_close=100.0)}}
        R.annotate_gap_sensitivity(st2, "S", {"dt": "2026-12-11T10:00:00+05:30",
                                              "high": 1.0, "low": 1.0})
        self.assertEqual(st2.get("gap_sensitivity", {}), {})



class PaintedLabelSeedTests(unittest.TestCase):
    """A seeded label must sit on the candle the chart paints it on.

    `scan_code` is the scanner TABLE cell: exactly one code per bar, picked by
    the engine's own evaluation order. A chart paints EVERY label whose
    condition fired. On 2026-12-24 TRENT's chart stacks BUY-REVERSAL2 +
    BUY-REVERSAL3 + BUY-EX10 + BUY-EX11 on one candle, while the tape kept a
    single BUY-EX11 on the 09:40 candle - the day's only setup, expired. NESTLEIND
    was the same shape on the SELL side (chart SELL-EX5, tape SELL-EX1).
    Seeding the painted set is what m6_runner._choch_painted_seeds does for CHoCH.
    """

    TRENT = ("BUY-REVERSAL2,BUY-REVERSAL3,BUY-EX10,BUY-EX11",
             [(104, 'BUY-REVERSAL2'), (106, 'BUY-REVERSAL3'),
              (109, 'BUY-EX10'), (110, 'BUY-EX11')])

    def row(self, code, name, labels):
        return dict(scan_code=code, scan_name=name, scan_labels=labels)

    def pattern(self):
        return [bar('09:25', h=105, l=100, c=104),
                bar('09:30', o=104, h=107, l=104, c=106.5, e9=105.5, e10=105),
                bar('09:35', o=106, h=110, l=105, c=109, e9=107.5, e10=107),
                bar('09:40', o=109, h=109, l=107, c=108, e9=108, e10=107.8),
                bar('09:45', o=108, h=112, l=108, c=111, e9=109, e10=108.7)]

    def test_every_painted_label_is_returned_in_plotshape_order(self):
        text, expected = self.TRENT
        code, name, painted = R.painted_label_set(self.row(109, 'BUY-EX10', text))
        self.assertEqual((code, name), (109, 'BUY-EX10'))
        self.assertEqual(painted, expected)

    def test_a_sell_bar_keeps_the_label_the_chart_shows(self):
        # NESTLEIND 2026-12-24: the table carried SELL-EX1, the chart painted
        # SELL-EX5 as well. Both are seeded, each with its own code.
        _, _, painted = R.painted_label_set(
            self.row(201, 'SELL-EX1', 'SELL-EX1,SELL-EX5'))
        self.assertEqual(painted, [(201, 'SELL-EX1'), (205, 'SELL-EX5')])

    def test_frames_without_scan_labels_keep_the_cell_behaviour(self):
        code, name, painted = R.painted_label_set(dict(scan_code=110, scan_name='BUY-EX11'))
        self.assertEqual((code, name), (110, 'BUY-EX11'))
        self.assertIsNone(painted)

    def test_an_unlabelled_bar_falls_back_to_its_cell(self):
        for cell in (dict(scan_code=0, scan_name='', scan_labels=''),
                     dict(scan_code=None, scan_name='', scan_labels=None),
                     dict(scan_code=0, scan_name='', scan_labels=None)):
            self.assertEqual(R.painted_label_set(cell)[2], [])
        # A measurement-only preview code is never painted, so it stays a
        # single entry that m16_model.seed() rejects - unchanged.
        self.assertEqual(R.painted_label_set(self.row(90, 'ENTRY BUY', ''))[2],
                         [(90, 'ENTRY BUY')])

    def test_apply_seeds_one_setup_per_painted_label_on_that_candle(self):
        rows = self.pattern()
        context = lambda: pd.DataFrame(rows).to_dict('list')
        st = M.fresh_state(DAY)
        text, painted = self.TRENT
        R.apply(st, 'A', [(rows[-1], 109, 'BUY-EX10', context(), painted)],
                at('09:50:01'))
        keys = list(st['setups'])
        self.assertEqual(sorted(st['setups'][k]['signal'] for k in keys),
                         sorted(name for _, name in painted))
        for k in keys:
            self.assertEqual(st['setups'][k]['signal_bar'], rows[-1]['dt'])
        self.assertEqual([r['code'] for r in st['signal_audit']], [c for c, _ in painted])
        self.assertEqual([r['signal'] for r in st['signal_audit']], [n for _, n in painted])
        # All four labels break the same level on the same candle; the model
        # tracks every seed but notifies once (m16_model.emit contract).
        self.assertEqual(len(st['events']), 1)
        self.assertEqual(len(st['outbox']), 1)

    def test_the_chart_label_is_not_pushed_to_a_later_candle(self):
        # Regression: BUY-EX11 painted at 09:35 must be seeded at 09:35 even
        # though the table cell that bar says BUY-EX10.
        rows = self.pattern()[:3]
        context = lambda: pd.DataFrame(rows).to_dict('list')
        st = M.fresh_state(DAY)
        text, painted = self.TRENT
        R.apply(st, 'A', [(rows[-1], 109, 'BUY-EX10', context(), painted)],
                at('09:40:01'))
        ex11 = [s for s in st['setups'].values() if s['signal'] == 'BUY-EX11']
        self.assertEqual(len(ex11), 1)
        self.assertEqual(ex11[0]['signal_bar'], rows[-1]['dt'])
        self.assertEqual(ex11[0]['signal_bar'][11:16], '09:35')

    def test_a_four_field_row_keeps_its_single_label(self):
        rows = self.pattern()
        st = M.fresh_state(DAY)
        R.apply(st, 'A', [(rows[-1], 110, 'BUY-EX11', pd.DataFrame(rows).to_dict('list'))],
                at('09:50:01'))
        self.assertEqual([(r['code'], r['signal']) for r in st['signal_audit']],
                         [(110, 'BUY-EX11')])
        self.assertEqual(len(st['setups']), 1)

    def test_a_preview_cell_is_recorded_but_never_seeded(self):
        rows = self.pattern()
        st = M.fresh_state(DAY)
        R.apply(st, 'A', [(rows[-1], 90, 'ENTRY BUY', pd.DataFrame(rows).to_dict('list'),
                           [(90, 'ENTRY BUY')])], at('09:50:01'))
        self.assertEqual(st['setups'], {})
        self.assertEqual(len(st['signal_audit']), 1)
        self.assertIn('preview/unsupported', st['signal_audit'][0]['reason'])


if __name__ == '__main__':
    unittest.main()
