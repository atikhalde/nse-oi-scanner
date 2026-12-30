#!/usr/bin/env python3
"""M6 independent CHoCH entry path (CHOCH) — regression suite (offline).

Pins, against the SUNPHARMA 2026-12-14..18 reference frame:

  * the reference seed — BUY 2026-12-18 09:40 (BUY-EX11) is a clean pass with
    the exact EMA9/EMA15/session-VWAP/first-15-min-high values from the chart;
  * the window — no same-bar CHoCH at 09:35/09:45 and no SELL event at 09:40;
  * the internal-layer matrix — 5-bar (reference, 4 events), 10-bar and
    50-bar structure on the same frame;
  * Pine parity — na confluence on the raw short frame and layer-specific
    previous levels on a synthetic 55-row warm-up (reference rows unchanged);
  * the SELL mirror on a price-mirrored frame;
  * the gap guard — a truncated previous session or a seed session missing a
    5-minute bar must be stage=gap (never evaluated on corrupt leg windows),
    and Yahoo's missing 15:20 bar is NOT a gap;
  * the runner hook — same-bar engine seed + CHoCH -> kept gates (CHART_MIN_
    TIME / freshness / SQOFF / trader.evaluate) -> shared ledger + CHOCH
    alert, engine results shared with the score path, CHOCH_PATH=0 disables.

Run: python test_m6_choch.py
"""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import m6_runner as M
import m6_choch as C

FIXTURE = (Path(__file__).parent / "tests" / "fixtures"
           / "choch_SUNPHARMA_20261214-18_5m.csv")
DAY = "2026-12-18"
FRAME_CACHE = {}


def ok(name, cond, extra=""):
    if not cond:
        raise AssertionError(f"{name}{(' — ' + extra) if extra else ''}")
    print(f"PASS {name}")


def _frame(warmup=True):
    """Reference bars, optionally with synthetic swing-layer warm-up.

    The CSV starts on 2026-12-14, too early for the 50-bar swing layer to have
    registered a high.  Repeating its first 55 rows seven days earlier gives
    that layer a causal warm-up without changing any 2026-12-14..18 row or the
    yesterday+today entry filters.  ``warmup=False`` retains the raw CSV for
    the explicit na-confluence regression below.
    """
    key = "f_warmup" if warmup else "f_raw"
    if key not in FRAME_CACHE:
        df = pd.read_csv(FIXTURE)
        df["dt"] = pd.to_datetime(df["dt"], utc=True).dt.tz_convert("Asia/Kolkata")
        if warmup:
            prior = df.iloc[:55].copy()
            prior["dt"] = prior["dt"] - pd.Timedelta(days=7)
            df = pd.concat([prior, df], ignore_index=True).sort_values("dt")
        FRAME_CACHE[key] = df.reset_index(drop=True)
    return FRAME_CACHE[key]


def _day(df, day=DAY):
    return df[df["dt"].dt.strftime("%Y-%m-%d") == day].reset_index(drop=True)


def _hist(df):
    """Rows strictly before DAY with dt as the index (the runner's eng_hist).

    m6_runner.symbol_history() sets index.name = None on the tail, so the
    fixture mirrors that: the CHoCH frame builder must not depend on the
    history index being pre-named.
    """
    h = df[df["dt"].dt.strftime("%Y-%m-%d") < DAY].copy()
    tail = h.set_index("dt")[["open", "high", "low", "close", "volume"]]
    tail.index.name = None
    return tail


# ------------------------------------------------------------------ reference
def test_reference_buy_0940():
    f = _frame()
    v = C.check("BUY", "09:40", f, DAY)
    ok("reference: SUNPHARMA 18-Dec 09:40 BUY is a clean pass",
       v["stage"] == C.STAGE_OK and v["ok"], str(v))
    ev = v["event"]
    ok("reference event: internal CHoCH+ at level 2090.40 off the 17-Dec 15:05 pivot",
       ev is not None and ev["layer"] == "internal" and ev["tag"] == "CHoCH"
       and ev["dir"] == 1 and abs(ev["level"] - 2090.40) < 0.01
       and str(ev["pivot_bar"]) == "2026-12-17 15:05:00+05:30", str(ev))
    ok("reference filters: EMA9 2085.12 / EMA15 2085.09",
       abs(v["ema9"] - 2085.12) < 0.01 and abs(v["ema15"] - 2085.09) < 0.01,
       f"ema9={v['ema9']} ema15={v['ema15']}")
    ok("reference filters: session VWAP 2081.77 / first-15-min high 2086.20",
       abs(v["vwap"] - 2081.77) < 0.01 and abs(v["orh15"] - 2086.20) < 0.01,
       f"vwap={v['vwap']} orh15={v['orh15']}")
    day = _day(f)
    close = float(day.loc[day["dt"].dt.strftime("%H:%M") == "09:40",
                          "close"].iloc[0])
    ok("reference seed-bar close 2091.90", abs(close - 2091.90) < 0.01, str(close))

    ok("window: 09:45 has no same-bar CHoCH",
       C.check("BUY", "09:45", f, DAY)["stage"] == C.STAGE_NO_EVENT)
    ok("window: 09:35 has no same-bar CHoCH",
       C.check("BUY", "09:35", f, DAY)["stage"] == C.STAGE_NO_EVENT)
    ok("window: SELL at 09:40 finds no bearish event",
       C.check("SELL", "09:40", f, DAY)["stage"] == C.STAGE_NO_EVENT)


# --------------------------------------------------------------- layer matrix
def test_layer_matrix():
    f = _frame()
    ev5 = [e for e in C.structure_events(f, internal_size=5, strict_na=True)
           if pd.Timestamp(e["bar"]).strftime("%Y-%m-%d") == DAY]
    want5 = [("09:40", "CHoCH", +1, 2090.40), ("11:55", "BOS", +1, 2156.00),
             ("13:40", "CHoCH", -1, 2162.00), ("15:00", "CHoCH", +1, 2166.70)]
    got5 = [(pd.Timestamp(e["bar"]).strftime("%H:%M"), e["tag"], e["dir"],
             round(float(e["level"]), 2)) for e in ev5]
    ok("internal size 5 = the four reference events of 18-Dec",
       got5 == want5, str(got5))
    ev10 = [e for e in C.structure_events(f, internal_size=10, strict_na=True)
            if pd.Timestamp(e["bar"]).strftime("%Y-%m-%d") == DAY]
    got10 = [(pd.Timestamp(e["bar"]).strftime("%H:%M"), e["tag"], e["dir"],
              round(float(e["level"]), 2)) for e in ev10]
    ok("internal size 10 = a single BOS+ at 09:45 / 2095.20",
       got10 == [("09:45", "BOS", +1, 2095.20)], str(got10))
    ev50 = [e for e in C.structure_events(f, internal_size=50, strict_na=True)
            if pd.Timestamp(e["bar"]).strftime("%Y-%m-%d") == DAY]
    ok("internal size 50 = no internal events on 18-Dec", ev50 == [], str(ev50))


def test_pine_na_confluence_and_layer_history():
    """Pin the two Pine details that the original port got wrong.

    On the raw, short CSV the swing high is still na.  Pine's internal `!=`
    confluence expression therefore does not pass, leaving only these three
    bearish BOS events.  With causal warm-up, the swing BOS must use the swing
    layer's previous level (12:50), not the internal layer's snapshot (which
    postponed it to 13:20).
    """
    raw_events = [e for e in C.structure_events(_frame(warmup=False), strict_na=True)
                  if e["layer"] == "internal"]
    got = [(pd.Timestamp(e["bar"]).strftime("%Y-%m-%d %H:%M"),
            e["tag"], e["dir"]) for e in raw_events]
    want = [("2026-12-17 11:00", "BOS", -1),
            ("2026-12-17 15:20", "BOS", -1),
            ("2026-12-18 13:40", "BOS", -1)]
    ok("Pine na confluence: raw short frame has only three bearish BOS events",
       got == want, str(got))
    ok("Pine na confluence: no bullish internal CHoCH at the raw 09:40 seed",
       all(not (e["bar"].strftime("%Y-%m-%d %H:%M") == "2026-12-18 09:40"
                and e["dir"] == 1) for e in raw_events), str(raw_events))
    raw_check = C.check("BUY", "09:40", _frame(warmup=False), DAY)
    ok("M6 check enables Pine na confluence on the raw short frame",
       raw_check["stage"] == C.STAGE_NO_EVENT and raw_check["event"] is None,
       str(raw_check))

    swings = [e for e in C.structure_events(_frame(), strict_na=True)
              if e["layer"] == "swing"]
    got = [(pd.Timestamp(e["bar"]).strftime("%Y-%m-%d %H:%M"),
            e["tag"], e["dir"], round(float(e["level"]), 2)) for e in swings]
    ok("Pine layer history: swing BOS uses its own previous level at 12:50",
       got == [("2026-12-15 12:50", "BOS", +1, 2008.10)], str(got))


# ------------------------------------------------------------- SELL side mirror
def test_sell_mirror():
    f = _frame().copy()
    k = 5000.0
    o, h, l, c = (f["open"].copy(), f["high"].copy(),
                  f["low"].copy(), f["close"].copy())
    f["open"], f["high"], f["low"], f["close"] = k - o, k - l, k - h, k - c
    v = C.check("SELL", "09:40", f, DAY)
    ok("SELL mirror: price-mirrored 09:40 passes the mirrored filters",
       v["stage"] == C.STAGE_OK and v["ok"], str(v))
    ev = v["event"]
    ok("SELL mirror: internal CHoCH- at the mirrored level 2909.60",
       ev is not None and ev["tag"] == "CHoCH" and ev["dir"] == -1
       and abs(ev["level"] - (k - 2090.40)) < 0.01, str(ev))
    ok("SELL mirror: BUY on the mirrored frame finds no bullish event",
       C.check("BUY", "09:40", f, DAY)["stage"] == C.STAGE_NO_EVENT)


# ----------------------------------------------------------------- gap guard
def test_gap_guard():
    f = _frame()
    ok("intact reference frame passes the integrity check",
       C.frame_complete(f, DAY, "09:40") == (True, ""))

    trunc = f[~((f["dt"].dt.strftime("%Y-%m-%d") == "2026-12-17")
                & (f["dt"].dt.strftime("%H:%M") > "10:50"))].reset_index(drop=True)
    v = C.check("BUY", "09:40", trunc, DAY)
    ok("truncated previous session -> stage=gap, never evaluated",
       v["stage"] == C.STAGE_GAP and "previous session 2026-12-17 incomplete"
       in v["why"] and "10:50" in v["why"], str(v))

    hole = f[~((f["dt"].dt.strftime("%Y-%m-%d") == DAY)
               & (f["dt"].dt.strftime("%H:%M") == "09:25"))].reset_index(drop=True)
    v = C.check("BUY", "09:40", hole, DAY)
    ok("seed session missing a 5-min bar -> stage=gap",
       v["stage"] == C.STAGE_GAP and "seed session gap" in v["why"], str(v))

    only_today = _day(f)
    v = C.check("BUY", "09:40", only_today, DAY)
    ok("a frame without a prior session is not a gap", v["stage"] != C.STAGE_GAP,
       str(v))

    no_sq = f[f["dt"].dt.strftime("%H:%M") != "15:20"].reset_index(drop=True)
    ok("Yahoo's missing 15:20 bar does NOT count as a gap",
       C.frame_complete(no_sq, DAY, "09:40") == (True, ""),
       str(C.frame_complete(no_sq, DAY, "09:40")))

    # 2026-12-22: the stored history session ends with Yahoo's synthetic 15:30
    # close bar. Every prior session in data/history/*.csv gained it, and the
    # exact 09:15..15:25 check rejected every frame ("previous session
    # 2026-12-21 incomplete (15:30 of 15:25)") -> 101 evaluated, 0 passed, no
    # CHoCH alert all day. A trailing 15:30 is complete; a real hole is not.
    tail = f["dt"].iloc[-1].normalize() + pd.Timedelta(hours=15, minutes=30)
    yh = pd.concat([f, pd.DataFrame([{**f.iloc[-1].to_dict(), "dt": tail}])],
                   ignore_index=True)
    ok("Yahoo's trailing synthetic 15:30 bar is NOT an incomplete session",
       C.frame_complete(yh, DAY, "09:40") == (True, ""),
       str(C.frame_complete(yh, DAY, "09:40")))
    yh_hole = yh[~((yh["dt"].dt.strftime("%Y-%m-%d") == "2026-12-17")
                   & (yh["dt"].dt.strftime("%H:%M") == "14:00"))].reset_index(drop=True)
    ok("a real hole in the prior session is still a gap (with or without 15:30)",
       C.frame_complete(yh_hole, DAY, "09:40")[0] is False,
       str(C.frame_complete(yh_hole, DAY, "09:40")))


# --------------------------------------------------------------- runner hook
def _res(code=110, name="BUY-EX11", etime="09:40", labels=None):
    painted = name if labels is None else labels
    if code in (90, 290) and labels is None:
        painted = ""                 # previews are measurement codes, not Pine labels
    return pd.DataFrame({"scan_code": [code], "scan_name": [name],
                         "scan_labels": [painted]},
                        index=pd.DatetimeIndex(
                            [pd.Timestamp(f"{DAY} {etime}", tz=M.IST)]))


def _run_scan(*, now_t="09:45:01", code=110, name="BUY-EX11", st=None,
              gap_frame=False, board=None, choch_path=1, pre_trades=None,
              etime="09:40", close_t="09:45", labels=None, send_observer=None,
              send_result=True):
    """Drive M.scan_entries on the SUNPHARMA reference with every seam faked."""
    f = _frame()
    bars = M._prep(_day(f))
    hist = _hist(f)
    if gap_frame:
        hist = hist[~((hist.index.strftime("%Y-%m-%d") == "2026-12-17")
                      & (hist.index.strftime("%H:%M") > "10:50"))]
    cache = {"ok": True, "warmup": None, "prev_close": 2080.0,
             "eng_hist": hist, "yd": None, "prev2_close": None}
    res = _res(code, name, etime, labels=labels) if code is not None else _res(110, name).head(0)
    sent, order, engine_calls = [], [], []

    def fake_engine(jobs, on_result=None):
        engine_calls.append([s for s, _ in jobs])
        out = {s: res for s, _ in jobs}
        if on_result:
            for s in out:
                on_result(s, out[s])
        return out

    st = st or M.fresh_state(DAY)
    if pre_trades:
        st["trades"].update(pre_trades)
    old = (M.ALLOW_NETWORK, M.CHOCH_PATH, M.STATE6, M.send, M.save_state,
           M.fetch_symbols, M.symbol_history, M.run_engine_jobs)
    M.ALLOW_NETWORK = False
    M.CHOCH_PATH = choch_path
    M.STATE6 = Path(tempfile.mkdtemp()) / "state6.json"
    def fake_send(text, silent=False, dry_run=False):
        if send_observer is not None:
            send_observer(M._CHOCH_SEND.get())
        order.append("send")
        sent.append(text)
        return send_result

    M.send = fake_send
    M.save_state = lambda s, dry_run=False: order.append("save")
    M.fetch_symbols = lambda symbols, now=None, workers=None: {}
    M.symbol_history = lambda s, d: cache if s == "SUNPHARMA" else {"ok": False}
    M.run_engine_jobs = fake_engine
    try:
        close_ts = pd.Timestamp(f"{DAY} {close_t}", tz=M.IST).to_pydatetime()
        now = pd.Timestamp(f"{DAY} {now_t}", tz=M.IST).to_pydatetime()
        stats = M.scan_entries(st, DAY, close_ts, now, board,
                               {"SUNPHARMA": bars}, {"SUNPHARMA": cache},
                               dry_run=False, fetch_missing=False)
    finally:
        (M.ALLOW_NETWORK, M.CHOCH_PATH, M.STATE6, M.send, M.save_state,
         M.fetch_symbols, M.symbol_history, M.run_engine_jobs) = old
    return stats, sent, st, order, engine_calls


def test_hook_entry_fires():
    stats, sent, st, order, calls = _run_scan()
    ok("hook: same-bar seed+CHoCH counts one evaluation/event/pass/entry",
       stats["choch_eval"] == 1 and stats["choch_event"] == 1
       and stats["choch_pass"] == 1 and stats["choch_entries"] == 1, str(stats))
    ok("hook: score-path counters stay zero (independent path)",
       stats["entries"] == 0 and stats["signals"] == 0, str(stats))
    ok("hook: the trade joins the shared ledger tagged path=choch",
       "SUNPHARMA" in st["trades"]
       and st["trades"]["SUNPHARMA"]["path"] == "choch"
       and st["trades"]["SUNPHARMA"]["side"] == "BUY"
       and st["trades"]["SUNPHARMA"]["signal"] == "BUY-EX11"
       and abs(float(st["trades"]["SUNPHARMA"]["entry"]) - 2091.90) < 0.01,
       str(st["trades"]))
    ok("hook: pending state saved BEFORE the alert and delivery result saved after",
       order == ["save", "send", "save"], str(order))
    a = sent[0] if sent else ""
    ok("hook: BOS-style CHoCH notice has setup, structure, and no trade-entry block",
       "M6 CHoCH BUY" in a and "Setup: <b>CHoCH Breakout</b>" in a
       and "CHoCH BULLISH" in a and "level 2090.40" in a and "BUY-EX11" in a
       and "🚨 ENTRY" not in a and "SL ₹" not in a, a)
    ok("hook: alert prints EMA9/EMA15/VWAP/ORH15 and the independence note",
       "EMA9 2085.12" in a and "EMA15 2085.09" in a and "VWAP 2081.77" in a
       and "ORH15 2086.20" in a
       and "independent CHoCH path — sector gate not applied" in a, a)
    ok("hook: alert shows observed send time without entry-latency suffix",
       "observed 09:45:01 IST" in a and "(+1.0s)" not in a,
       a.splitlines()[-1] if a else "")
    rich = M._choch_alert_text(
        "SUNPHARMA", "BUY", 2091.90, "BUY-EX11", "09:40", "09:40",
        "2026-12-18T09:45:01+05:30", {"level": 2090.40, "dir": 1},
        {"ema9": 2085.12, "ema15": 2085.09, "vwap": 2081.77, "orh15": 2086.20},
        _frame(), oi_data={"pct_oi": 2.5, "direction": "rise", "change_oi": 250},
        close_ts="2026-12-18T09:45:00+05:30")
    ok("alert context: real OI change and computed conviction/combo scores render",
       "OI +2.5%" in rich and "Conviction 0." in rich and "Combo 0." in rich
       and "rank not available" in rich, rich)
    import m16_movers
    old_derived = m16_movers.derived_snapshot()
    try:
        snap = m16_movers.derive({"SUNPHARMA": (120.0, 100.0), "AXISBANK": (101.0, 100.0)},
                                 at="2026-12-18T09:45:00+05:30")
        m16_movers.set_derived(snap)
        ranked = M._choch_alert_text(
            "SUNPHARMA", "BUY", 2091.90, "BUY-EX11", "09:40", "09:40",
            "2026-12-18T09:45:01+05:30", {"level": 2090.40, "dir": 1},
            {"ema9": 2085.12, "ema15": 2085.09, "vwap": 2081.77, "orh15": 2086.20},
            _frame(), oi_data={"pct_oi": 2.5, "direction": "rise"},
            close_ts="2026-12-18T09:45:00+05:30")
        ok("alert context: mover rank is a real own-bars rank and labelled by source",
           "Movers (own bars): #1 of 2 F&O gainers" in ranked, ranked)
    finally:
        m16_movers.set_derived(old_derived)
    ok("hook: day counters accumulate for the EOD activity line",
       st["choch_day"]["entries"] == 1 and st["choch_day"]["event"] == 1,
       str(st.get("choch_day")))
    ok("hook: engine ran exactly once for the symbol (shared results)",
       calls == [["SUNPHARMA"]], str(calls))


def test_choch_entry_uses_scoped_delivery():
    scopes = []
    _run_scan(send_observer=scopes.append)
    ok("hook: the real CHoCH entry send enters the dedicated-bot-only scope",
       scopes == [True], str(scopes))


def test_choch_entry_persists_delivery_results():
    """The report's delivery evidence must survive the actual runner hook."""
    env = {"M6_CHOCH_BOT_TOKEN": "t3", "M6_CHOCH_CHAT_ID": "c3"}
    with patch.dict(os.environ, env, clear=False):
        _stats, _sent, st, _order, _calls = _run_scan()
    item = st["outbox"]["M6:SUNPHARMA:ENTRY"]
    result = item["deliveries"]["M6 CHoCH"]
    ok("hook: a successful CHoCH send is persisted as per-destination sent evidence",
       item["status"] == "sent" and result["status"] == "sent"
       and bool(result.get("target_id")), str(item))
    serialized = json.dumps(st["outbox"])
    ok("hook: delivery audit never stores the bot token or raw chat id",
       "t3" not in serialized and "c3" not in serialized, serialized)

    with patch.dict(os.environ, env, clear=False):
        _stats, _sent, st, _order, _calls = _run_scan(send_result=False)
    result = st["outbox"]["M6:SUNPHARMA:ENTRY"]["deliveries"]["M6 CHoCH"]
    ok("hook: a failed CHoCH send is recorded as failed, never as sent",
       result["status"] == "failed" and bool(result.get("error")), str(result))

    with patch.dict(os.environ, {"M6_CHOCH_BOT_TOKEN": "", "M6_CHOCH_CHAT_ID": ""},
                    clear=False):
        _stats, _sent, st, _order, _calls = _run_scan()
    item = st["outbox"]["M6:SUNPHARMA:ENTRY"]
    ok("hook: an unconfigured dedicated bot is explicit non-delivery, not a sent claim",
       item["status"] == "not_configured"
       and item["deliveries"]["M6 CHoCH"]["status"] == "not_configured", str(item))

    old_state6 = M.STATE6
    try:
        M.STATE6 = Path(tempfile.mkdtemp()) / "state6.json"
        st = M.fresh_state(DAY)
        st["trades"]["SUNPHARMA"] = {
            "symbol": "SUNPHARMA", "side": "BUY", "time": "09:40", "entry": 2091.9}
        M._choch_outbox_event(st, "SUNPHARMA")
        ok("hook: pending outbox state is created before delivery",
           st["outbox"]["M6:SUNPHARMA:ENTRY"]["status"] == "pending")
        M._record_choch_delivery(
            st, "SUNPHARMA", [("t3", "c3")], ["M6 CHoCH"], True)
        back = M.load_state(DAY)
        ok("hook: delivery evidence survives the state save/load round trip",
           back["outbox"]["M6:SUNPHARMA:ENTRY"]["deliveries"]["M6 CHoCH"]["status"]
           == "sent", str(back.get("outbox")))
    finally:
        M.STATE6 = old_state6


def test_hook_kept_gates():
    # stale: bar closed at 09:45:00, evaluated at 09:47:01 -> 121 s > 120 s
    stats, sent, st, _order, _calls = _run_scan(now_t="09:47:01")
    ok("gates: a 121 s-old bar is found (event) but never alerted",
       stats["choch_event"] == 1 and stats["choch_entries"] == 0 and sent == [],
       str(stats))
    ok("gates: the stale rejection is recorded for the audit trail",
       any("stale at send (121s)" in s["why"] for s in st["skipped"]),
       str(st["skipped"]))

    stats, sent, st, _o, _c = _run_scan(now_t="09:45:01", choch_path=0)
    ok("flag: M6_CHOCH_PATH=0 disables the whole path (no stats, no alert)",
       stats["choch_eval"] == 0 and stats["choch_entries"] == 0
       and sent == [] and st["trades"] == {}, str(stats))


def test_hook_seed_gate_and_preview():
    # no engine seed on the bar -> the CHoCH alone never fires
    stats, sent, st, _o, _c = _run_scan(code=None)
    ok("seed gate: a CHoCH without an engine seed stays silent",
       stats["choch_eval"] == 0 and stats["choch_event"] == 0
       and sent == [] and st["trades"] == {}, str(stats))
    # 90/290 previews count as seeds (code < 200 -> BUY)
    stats, sent, st, _o, _c = _run_scan(code=90, name="BUY-PREVIEW")
    ok("preview: engine code 90 fires the path as a BUY",
       stats["choch_entries"] == 1 and sent and "BUY-PREVIEW" in sent[0],
       str(stats))


def test_hook_min_time_gate():
    # user rule: CHoCH entries only after 09:40 — a 09:35 seed never evaluates
    stats, sent, st, _o, _c = _run_scan(etime="09:35")
    ok("min-time gate: a 09:35 seed is never evaluated or alerted",
       stats["choch_eval"] == 0 and stats["choch_event"] == 0
       and stats["choch_entries"] == 0 and sent == [] and st["trades"] == {},
       str(stats))
    # 09:40 itself stays allowed (SUNPHARMA reference seed is at 09:40)
    stats, sent, _st, _o, _c = _run_scan(etime="09:40")
    ok("min-time gate: the 09:40 boundary seed still fires",
       stats["choch_entries"] == 1 and sent, str(stats))


def test_hook_max_time_gate():
    # user rule: entry end time 11:35 — a seed past the window never
    # evaluates (11:55 carries a real structure event in the fixture, so
    # this would evaluate without the gate)
    stats, sent, st, _o, _c = _run_scan(etime="11:55", now_t="12:00:01",
                                        close_t="12:00")
    ok("max-time gate: an 11:55 seed is never evaluated or alerted",
       stats["choch_eval"] == 0 and stats["choch_event"] == 0
       and stats["choch_entries"] == 0 and sent == [] and st["trades"] == {},
       str(stats))
    # 11:35 itself is inside the window: the bar evaluates (the fixture has
    # no CHoCH event on that exact bar, so eval — not entry — is the proof
    # the boundary passes the gate)
    stats, sent, _st, _o, _c = _run_scan(etime="11:35", now_t="11:40:01",
                                         close_t="11:40")
    ok("max-time gate: the 11:35 boundary bar passes the window",
       stats["choch_eval"] == 1, str(stats))


def test_hook_one_bar_seed_grace():
    # user rule 2026-12-19 (ZYDUSLIFE 12-17: seed 10:10, CHoCH 10:15): a
    # seed whose own bar shows no CHoCH stays eligible for exactly the next
    # bar. Here the fixture event sits on 09:45 while the seed is 09:40.
    calls = []
    real = M.m6_choch.check

    def fake(side, etime, frame, day, **kw):
        calls.append(etime)
        if etime == "09:40":
            return {"stage": M.m6_choch.STAGE_NO_EVENT,
                    "why": "no internal CHoCH on seed bar"}
        return real(side, "09:40", frame, day)   # the fixture's genuine ok row

    M.m6_choch.check = fake
    try:
        stats, sent, st, _o, _c = _run_scan(etime="09:40", now_t="09:50:01",
                                            close_t="09:50")
    finally:
        M.m6_choch.check = real
    ok("seed grace: no CHoCH on the seed bar fires on the next bar",
       stats["choch_eval"] == 2 and stats["choch_entries"] == 1 and sent
       and st["trades"], str(stats))
    ok("seed grace: evaluated the seed bar then the next bar — no third look",
       calls == ["09:40", "09:45"], str(calls))


def test_hook_seed_grace_never_double_fires():
    # A seed that already fired on its own bar is consumed: the next bar
    # must not evaluate it again (no #2 position from one seed).
    calls = []
    real = M.m6_choch.check

    def fake(side, etime, frame, day, **kw):
        calls.append(etime)
        return real(side, "09:40", frame, day)   # ok on every bar

    M.m6_choch.check = fake
    try:
        stats, sent, st, _o, _c = _run_scan(etime="09:40", now_t="09:45:01",
                                            close_t="09:50")
    finally:
        M.m6_choch.check = real
    ok("seed grace: a seed that fired is consumed — exactly one entry",
       stats["choch_entries"] == 1 and len(sent) == 1, str(stats))
    ok("seed grace: the consumed seed is not re-evaluated next bar",
       calls == ["09:40"], str(calls))


def test_hook_dedupe_and_shared_ledger():
    pre = {"SUNPHARMA": {"symbol": "SUNPHARMA", "side": "BUY", "path": "score"}}
    stats, sent, st, _o, _c = _run_scan(pre_trades=pre)
    ok("dedupe: an existing score-path position allows SUNPHARMA#2 (independent)",
       "SUNPHARMA#2" in st["trades"]
       and st["trades"]["SUNPHARMA#2"]["path"] == "choch"
       and st["trades"]["SUNPHARMA"]["path"] == "score", str(st["trades"]))
    ok("dedupe: the alert announces the second-position suffix",
       sent and "#2 on SUNPHARMA" in sent[0], sent[0] if sent else "")


def test_hook_gap_and_board_offline():
    stats, sent, st, _o, _c = _run_scan(gap_frame=True)
    ok("gap: a truncated previous session is skipped, never alerted",
       stats["choch_event"] == 1 and stats["choch_entries"] == 0
       and sent == [] and any("incomplete bar history" in s["why"]
                              for s in st["skipped"]), str(stats))

    stats, sent, st, _o, _c = _run_scan(board=None)
    ok("board offline: the CHoCH path still runs and alerts",
       stats["choch_entries"] == 1 and len(sent) == 1
       and stats["entries"] == 0, str(stats))


def test_hook_error_is_counted():
    """Regression 2026-12-21: a crash inside the CHoCH check must surface as
    an error — never as a clean 'no CHoCH today' evaluation."""
    real = M.m6_choch.check

    def boom(side, etime, frame, day, **kw):
        raise TypeError("'<' not supported between instances of 'float' and 'str'")

    M.m6_choch.check = boom
    try:
        stats, sent, st, _o, _c = _run_scan()
    finally:
        M.m6_choch.check = real
    ok("errors: a crashing check is counted, not hidden as no-event",
       stats["choch_eval"] == 0 and stats["choch_event"] == 0
       and stats["choch_errors"] == 1 and stats["choch_entries"] == 0
       and st["choch_day"]["errors"] == 1 and st["choch_day"]["eval"] == 0
       and sent == [] and st["trades"] == {},
       f"{stats} {st.get('choch_day')}")


def test_real_symbol_history_shape():
    """Regression 2026-12-21: the real symbol_history() record (index name
    None) must still fire a CHoCH entry through choch_scan()."""
    f = _frame()
    tmp = Path(tempfile.mkdtemp())
    f[["dt", "open", "high", "low", "close", "volume"]].to_csv(
        tmp / "SUNPHARMA.csv", index=False)
    old_hist = M.L.HIST
    M.L.HIST = tmp
    M._SYM_CACHE.clear()
    try:
        cache = M.symbol_history("SUNPHARMA", DAY)
    finally:
        M.L.HIST = old_hist
        M._SYM_CACHE.clear()
    ok("live frame: symbol_history leaves eng_hist's index unnamed",
       cache.get("ok") and cache["eng_hist"].index.name is None,
       repr(cache.get("eng_hist").index.name if cache.get("eng_hist") is not None else None))

    bars = M._prep(_day(f))
    res = _res(110, "BUY-EX11", "09:40")
    st = M.fresh_state(DAY)
    sent = []
    old = (M.ALLOW_NETWORK, M.STATE6, M.send, M.save_state, M.fetch_symbols,
           M.symbol_history, M.run_engine_jobs)
    M.ALLOW_NETWORK = False
    M.STATE6 = Path(tempfile.mkdtemp()) / "state6.json"
    M.send = lambda text, silent=False, dry_run=False: (sent.append(text), True)[-1]
    M.save_state = lambda s, dry_run=False: None
    M.fetch_symbols = lambda symbols, now=None, workers=None: {}
    M.symbol_history = lambda s, d: cache if s == "SUNPHARMA" else {"ok": False}
    M.run_engine_jobs = lambda jobs, on_result=None: {s: res for s, _ in jobs}
    try:
        close_ts = pd.Timestamp(f"{DAY} 09:45", tz=M.IST).to_pydatetime()
        now = pd.Timestamp(f"{DAY} 09:45:01", tz=M.IST).to_pydatetime()
        stats = M.choch_scan(st, DAY, close_ts, now, {"SUNPHARMA": bars},
                             {"SUNPHARMA": cache}, dry_run=False,
                             fetch_missing=False)
    finally:
        (M.ALLOW_NETWORK, M.STATE6, M.send, M.save_state, M.fetch_symbols,
         M.symbol_history, M.run_engine_jobs) = old
    ok("live frame: the real symbol_history record fires the CHoCH entry",
       stats["choch_eval"] == 1 and stats["choch_event"] == 1
       and stats["choch_entries"] == 1 and stats["choch_errors"] == 0
       and sent and "M6 CHoCH" in sent[0] and "SUNPHARMA" in st["trades"],
       f"{stats} {sent} {list(st['trades'])}")


def test_hook_with_score_path():
    """Score + CHoCH share one engine run; both positions register."""
    sym = "SUNPHARMA"
    sec = M.SECTOR_OF[sym]

    class FakeBoard:
        sectors = {sec: {"day_ret": -5.0}}
        bull_q, bear_q, persist_bull, persist_bear = [], [], [], []
        net_tilt, tilt_label = 0.0, "NEUTRAL"
        bull_top2, bear_top2, held_bull, held_bear = [], [], [], []
        hold_mode = "off"

        def entry_ok(self, side, sec_):
            return True, f"{sec_} gate open"

    f = _frame()
    bars = M._prep(_day(f))
    cache = {"ok": True, "warmup": None, "prev_close": 2080.0,
             "eng_hist": _hist(f), "yd": None, "prev2_close": None}
    res = _res(110, "BUY-EX11")
    sent, engine_calls = [], []

    def fake_engine(jobs, on_result=None):
        engine_calls.append([s for s, _ in jobs])
        out = {s: res for s, _ in jobs}
        if on_result:
            for s in out:
                on_result(s, out[s])
        return out

    st = M.fresh_state(DAY)
    st["signals"][sym] = {"last_bar": "09:35", "nbars": 75}
    old = (M.ALLOW_NETWORK, M.CHOCH_PATH, M.STATE6, M.send, M.save_state,
           M.fetch_symbols, M.symbol_history, M.run_engine_jobs)
    M.ALLOW_NETWORK = False
    M.CHOCH_PATH = 1
    M.STATE6 = Path(tempfile.mkdtemp()) / "state6.json"
    M.send = lambda text, silent=False, dry_run=False: sent.append(text) or True
    M.save_state = lambda s, dry_run=False: None
    M.fetch_symbols = lambda symbols, now=None, workers=None: {}
    M.symbol_history = lambda s, d: cache if s == sym else {"ok": False}
    M.run_engine_jobs = fake_engine
    try:
        close_ts = pd.Timestamp(f"{DAY} 09:45", tz=M.IST).to_pydatetime()
        now = pd.Timestamp(f"{DAY} 09:45:01", tz=M.IST).to_pydatetime()
        stats = M.scan_entries(st, DAY, close_ts, now, FakeBoard(),
                               {sym: bars}, {sym: cache},
                               dry_run=False, fetch_missing=False)
    finally:
        (M.ALLOW_NETWORK, M.CHOCH_PATH, M.STATE6, M.send, M.save_state,
         M.fetch_symbols, M.symbol_history, M.run_engine_jobs) = old
    ok("shared engine: the symbol is run exactly once across both paths",
       engine_calls == [[sym]], str(engine_calls))
    ok("shared ledger: score entry + independent CHoCH#2 both register",
       stats["entries"] == 1 and stats["choch_entries"] == 1
       and sym in st["trades"] and f"{sym}#2" in st["trades"]
       and st["trades"][sym]["path"] == "score"
       and st["trades"][f"{sym}#2"]["path"] == "choch",
       f"{stats} {list(st['trades'])}")
    ok("both alerts go out, the second tagged CHOCH",
       len(sent) == 2 and sum("M6 CHoCH" in t for t in sent) == 1, str(sent))


def test_choch_alert_chart_markup():
    """The CHoCH symbol label must contain one anchor, not a nested anchor."""
    import m16_runner as M16

    old_app_link_enabled = M.tg.app_link_enabled
    M.tg.app_link_enabled = lambda: True
    try:
        _stats, sent, _st, _order, _calls = _run_scan()
    finally:
        M.tg.app_link_enabled = old_app_link_enabled
    first_line = sent[0].splitlines()[0] if sent else ""
    expected = M.tg.chart_link("SUNPHARMA", M16.security_id("SUNPHARMA"))
    ok("hook: CHoCH symbol label is exactly one chart anchor",
       expected in first_line and first_line.count("<a ") == 1
       and first_line.count("</a>") == 1, first_line)
    ok("hook: CHoCH chart markup survives HTML healing unchanged",
       M.tg._heal_html(first_line) == first_line, first_line)


# ------------------------------------------------------- chart-table seed gate
def test_choch_table_seeds():
    """The scanner TABLE label (first exception, rank-upgrade only) is the
    seed — the per-bar stack produced the 21/12 phantom CHoCH seeds.

    Reproduces the per-bar stacks of the four flagged symbols from the
    2026-12-21 audit bars; only the table pick may seed a CHoCH entry.
    """
    def res_of(rows):
        idx = pd.DatetimeIndex([pd.Timestamp(f"{DAY} {t}", tz=M.IST) for t, _ in rows])
        return pd.DataFrame({"scan_code": [c for _, c in rows],
                             "scan_name": [f"L{c}" for _, c in rows]}, index=idx)

    # JUBLFOOD: 09:20 ENTRY 90 (wiped >= 09:45, EX2 10:20 outranks a new 101)
    t = M._choch_table_seeds(res_of([("09:20", 90), ("10:20", 202),
                                     ("10:50", 101)]), DAY)
    ok("table seed: JUBLFOOD 10:50 BUY-EX is not a table label (10:20 SELL-EX2 holds)",
       "10:50" not in t and t.get("10:20") == (202, "L202"), str(t))
    # SUNPHARMA: 09:25 ENTRY 290 (preview) then 10:00 BUY-EX — the 290 is wiped
    t = M._choch_table_seeds(res_of([("09:25", 290), ("10:00", 101)]), DAY)
    ok("table seed: SUNPHARMA 10:00 BUY-EX IS the table label",
       t.get("10:00") == (101, "L101") and "09:25" in t, str(t))
    # ATHERENERG: 09:30 SELL-EX8 (rank 3) holds; 09:55 BUY-REVERSAL1 is not painted
    t = M._choch_table_seeds(res_of([("09:25", 290), ("09:30", 209),
                                     ("09:55", 103)]), DAY)
    ok("table seed: ATHERENERG 09:55 REVERSAL1 is not a table label (09:30 EX8 holds)",
       "09:55" not in t and t.get("09:30") == (209, "L209"), str(t))
    # Replacement needs a strictly HIGHER rank: 101 -> 102 is the same rank, so
    # the earlier code stays; 101 -> 105 (rank 3 vs 2 for 101? both 3 here) is
    # also not an upgrade — only the first exception keeps the cell.
    t = M._choch_table_seeds(res_of([("09:50", 101), ("10:35", 104)]), DAY)
    ok("table seed: the first exception holds until a strictly higher rank prints",
       t == {"09:50": (101, "L101")}, str(t))
    # ENTRY previews (rank 1) are wiped at 09:45 and never stored after it
    t = M._choch_table_seeds(res_of([("09:20", 90), ("09:50", 290)]), DAY)
    ok("table seed: 90/290 previews are wiped at 09:45 and not stored after",
       t == {"09:20": (90, "L90")}, str(t))


def test_choch_painted_seeds():
    """Painted labels, not the single scanner-table cell, gate CHoCH seeds."""
    times = ["09:30", "09:40", "09:50", "10:30", "10:35", "10:40"]
    idx = pd.DatetimeIndex([pd.Timestamp(f"{DAY} {t}", tz=M.IST) for t in times])
    # The first two rows reproduce the important MANAPPURAM distinction: a
    # same-rank earlier exception used to hide the later painted 10:30 label.
    res = pd.DataFrame({
        "scan_code": [205, 90, 290, 106, 101, 101],
        "scan_name": ["SELL-EX5", "ENTRY BUY", "ENTRY SELL",
                      "BUY-REVERSAL3", "BUY-EX", "BUY-EX"],
        "scan_labels": ["SELL-EX5", "", "", "BUY-REVERSAL3,BUY-EX12", "",
                        "BUY-REVERSAL3,BUY-EX12"],
    }, index=idx)
    got = M._choch_painted_seeds(res, DAY)
    legacy = M._choch_table_seeds(res, DAY)
    ok("painted seed: the old table selector suppressed the later same-rank row",
       "10:30" not in legacy and legacy.get("09:30") == (205, "SELL-EX5"), str(legacy))
    ok("painted seed: MANAPPURAM 10:30 BUY-REVERSAL3 survives an earlier same-rank row",
       got.get("10:30") == (106, "BUY-REVERSAL3"), str(got))
    ok("painted seed: an unpainted primary label is rejected",
       "10:35" not in got, str(got))
    ok("painted seed: a conflicting primary falls back to a painted label",
       got.get("10:40") == (106, "BUY-REVERSAL3"), str(got))
    ok("painted seed: the pre-09:45 preview rule is unchanged",
       got.get("09:40") == (90, "ENTRY BUY") and "09:50" not in got, str(got))

    # Exercise the real hook with a simultaneous-label result, not just the
    # selector.  The reference frame has a genuine CHoCH on this bar.
    stats, sent, st, _order, _calls = _run_scan(
        code=106, name="BUY-REVERSAL3", labels="BUY-REVERSAL3,BUY-EX12")
    ok("painted seed: the simultaneous-label row reaches the CHoCH alert path",
       stats["choch_eval"] == 1 and stats["choch_entries"] == 1 and sent
       and "BUY-REVERSAL3" in sent[0] and st["trades"]["SUNPHARMA"]["signal"] == "BUY-REVERSAL3",
       f"{stats} {sent}")


# ------------------------------------------------------------------ main
def main():
    print(f"M6 CHoCH path tests · fixture={FIXTURE.name}")
    test_reference_buy_0940()
    test_layer_matrix()
    test_pine_na_confluence_and_layer_history()
    test_sell_mirror()
    test_gap_guard()
    test_hook_entry_fires()
    test_choch_entry_uses_scoped_delivery()
    test_choch_entry_persists_delivery_results()
    test_hook_kept_gates()
    test_hook_seed_gate_and_preview()
    test_hook_min_time_gate()
    test_hook_max_time_gate()
    test_hook_one_bar_seed_grace()
    test_hook_seed_grace_never_double_fires()
    test_hook_dedupe_and_shared_ledger()
    test_hook_gap_and_board_offline()
    test_hook_error_is_counted()
    test_real_symbol_history_shape()
    test_hook_with_score_path()
    test_choch_alert_chart_markup()
    test_choch_table_seeds()
    test_choch_painted_seeds()
    print("ALL M6 CHoCH TESTS PASSED")


if __name__ == "__main__":
    main()
