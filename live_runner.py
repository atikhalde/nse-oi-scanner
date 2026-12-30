#!/usr/bin/env python3
"""Forward paper-test runner — MASTER SECTOR BATCH SCANNER (100% intact engine)
+ TOP-30 strong OI-spurt gate + ₹50k paper sizing + Telegram alerts.

Modes:
  --test                connectivity/self test (secrets, feeds, engine, telegram)
  --bootstrap           download ~90d history for the whole scan universe (F&O +
                        the extra/mapped names) -> data/history/
                        (+ prev-day combined OI base via NSE fo bhavcopy, best effort)
  --live                one cycle: fetch today's bars, run engine, gate, trade, alert
  --live --loop N       N consecutive cycles (~4 min apart) — cron-robust coverage
  --replay YYYY-MM-DD   offline validation with cached bars + an entry CSV
                        (columns: time,symbol,side,entry[,signal]) — no engine rerun.

State lives in state.json (committed back to the repo by the workflow).
Env: DHAN_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (all optional).
"""
import argparse
import csv
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))  # flat layout: all modules at repo root


def _load_dotenv():
    """VM mode: read KEY=VALUE pairs from .env next to this file (if present).
    No dependency, never overrides real environment variables."""
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()

import master_scanner as ms
import costs, feeds, gate, trader, report, telegram_bot as tg
import learn_log

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
STATE = ROOT / "state.json"
HIST = ROOT / "data" / "history"
MASTER_CODES = set(range(101, 113)) | set(range(201, 221)) | {80, 90, 280, 290}
# B2 quality filter (approved 23-Jul review, 2-day evidence): trade only chart
# signals EX1-EX8 + NORMAL; EX9+ weak variants blocked all day; fresh EX1/EX2
# at the open (razor-edge class, EICHERMOT-type Dhan/TV tick flips, net loser
# group) blocked until EX_OPEN_FROM.
# Buy codes are offset vs Pine text: 101=BUY-EX(base) 102=BUY-EX17
# 103=BUY-REVERSAL1(ex4) 104=BUY-REVERSAL2(ex5) 105=BUY-EX6
# 106=BUY-REVERSAL3(ex7) 107=BUY-EX8 108=BUY-REVERSAL9(ex9) 109..112=BUY-EX10..EX13
# Sell codes match names: 201=SELL-EX1 ... 220=SELL-EX19 (206=SELL-EX5S)
# NOTE: this set is keyed on CODE, so the 103/104/106/108 label rename does not
# move any routing. 108 stays weak (BUY-REVERSAL9 == the old BUY-EX9) exactly as
# before; that is deliberate, not an oversight.
EX_WEAK_CODES = {102} | set(range(108, 113)) | set(range(210, 221))  # buy EX17/REVERSAL9/EX10-EX13, sell EX9-EX19
EX_RAZOR_CODES = {101, 201, 202}                               # strictest class: BUY-EX base / SELL-EX1 / SELL-EX2
EX_OPEN_FROM = "09:45"
# GHOST SHADOW (user, 24-Jul: "Choose A"): the weak family STAYS BLOCKED live —
# releasing it with prev-candle SL lost Rs1,592 in the 3-day A/B — but every
# blocked weak chart signal is also paper-evaluated after the close in BOTH stop
# styles (structure SL and prev-candle low/high ∓0.02%, the user's release spec)
# with full costs+slippage. Zero exposure, no intraday alerts; the EOD report
# carries a GHOST section and the release decision is revisited on ~10 sessions
# of side-by-side evidence instead of one disaster day.
# TradingView chart truth: nothing fires before the (9,26) window, so the first
# tradeable 5-min bar is 09:30. Signals at 09:15/09:20/09:25 are logged + skipped
# (chart-window rule, user-confirmed 23-Jul-2026).
CHART_MIN_TIME = "09:26"

import dhan_ids

UNI = pd.read_csv(ROOT / "fno_universe.csv", dtype=str, keep_default_na=False)
SYMS = UNI["symbol"].tolist()
# fno_universe.csv ids always win; dhan_security_ids.csv (refreshed best-effort by
# the 08:45 bootstrap) fills in the extra/mapped names, which have no id here and
# otherwise get neither a Dhan candle fallback nor a pinned TradingCharts link.
# A blank F&O id (a stock added to the F&O list before its Dhan id is known) is
# not a real id: it must not clobber a dhan_security_ids.csv entry, and the symbol
# still needs a SID key so the scan loop's SID[sym] never raises - Yahoo primary
# feeds it regardless, and the Dhan fallback simply stays unused.
FNO_SID = {sym: (int(sid) if str(sid).strip().isdigit() else "")
           for sym, sid in zip(UNI["symbol"], UNI["securityId"])}
_SID_DHAN = dhan_ids.load(ROOT / dhan_ids.MAP_FILE)
SID = dict(_SID_DHAN)
for _sym, _sid in FNO_SID.items():
    if _sid:                       # a real F&O id always wins
        SID[_sym] = _sid
    elif _sym not in SID:         # blank F&O id, no dhan id: Yahoo primary only
        SID[_sym] = ""
# Snapshot of the F&O universe. M16 appends its scan-only extras to SYMS in
# place when both run in one process, so the extras helper must not rely on the
# live list to tell the two apart.
FNO_SYMBOLS = frozenset(SYMS)


def now_ist():
    return dt.datetime.now(dt.timezone.utc).astimezone(IST)


def load_state(today):
    if STATE.exists():
        st = json.loads(STATE.read_text())
        if st.get("date") == today:
            return st
    return {"date": today, "signals": {}, "trades": {}, "alerts": [], "gate": {},
            "gate_rank": {}, "eod_done": False, "cycles": 0}


def save_state(st):
    STATE.write_text(json.dumps(st, indent=1))


def fmt_raw_signal(sym, side, name, etime, entry, rank, gate_ok):
    """Telegram text for a master signal that did NOT become a paper trade
    (outside the TOP-30 OI-spurt gate). Sent once per signal; info-only."""
    head = (f"📡 <b>MASTER SIGNAL — {sym} {side}</b>\n"
            f"{name} @ {etime} · ₹{entry:,.2f}")
    if not gate_ok:
        why = "⚠️ OI-spurt gate offline — ungated signal (strict mode: no trade)"
    elif rank is None:
        why = "🚫 Not on NSE OI-spurt list today — no trade"
    else:
        why = f"🚫 OI-spurt rank #{rank} (outside TOP-30) — no trade"
    return head + "\n" + why


def sym_has_open(st, sym):
    """1-OPEN-TRADE-PER-STOCK rule (user): True while ANY paper trade on sym is
    still open. Trades are re-evaluated deterministically every cycle, so
    'closed' reflects the newest bars — a SL/target that printed on a bar frees
    the stock for a signal evaluated on that very bar (same-bar flip allowed)."""
    for k, t in st["trades"].items():
        if k.split("#")[0] == sym and "symbol" in t and not t.get("closed"):
            return True
    return False


def fmt_skipped(sym, side, name, etime, entry, tag="", why=None):
    """Alert for a master signal that is logged but NOT traded (policy rule).
    Sent once per signal; info-only."""
    why = why or f"{sym} trade already open — 1-open-trade-per-stock rule"
    return (f"{tag}⏭️ <b>NO NEW TRADE — {sym} {side}</b>\n"
            f"{name} @ {etime} · ₹{entry:,.2f}\n"
            f"🚦 {why}")


def run_ghosts(st, today, bars_map):
    """GHOST shadow eval (EOD only, user 24-Jul): every weak-EX signal that was
    BLOCKED live is paper-traded after the close in BOTH stop styles —
    structure SL and prev-candle low/high ∓0.02% — with full costs+slippage.
    Pure shadow: no orders, no intraday alerts, EOD-report evidence only."""
    out, seen = [], set()
    for g in st.get("ghosts", []):
        key = (g["symbol"], g["side"], g["time"], g["signal"])
        if key in seen:
            continue
        seen.add(key)
        row = dict(g)
        tbars = bars_map.get(g["symbol"])
        for mode in ("structure", "prevbar"):
            row[f"net_{mode}"] = row[f"exit_{mode}"] = row[f"r_{mode}"] = None
            if tbars is None:
                continue
            try:
                tr = trader.evaluate(g["symbol"], g["side"], g["time"], float(g["entry"]), g["signal"],
                                     tbars, warmup=trader.load_warmup(HIST / f"{g['symbol']}.csv", today),
                                     sl_mode=mode)
                if "error" in tr:
                    row[f"exit_{mode}"] = f"n/a ({tr['error']})"
                    continue
                row[f"net_{mode}"] = costs.trade_costs(tr)["net"]
                row[f"exit_{mode}"] = tr["exit_text"]
                row[f"r_{mode}"] = tr["r_total"]
            except Exception as e:
                print(f"  ghost {g['symbol']} {mode}: {type(e).__name__}: {e}")
        out.append(row)
    return out


def engine_frame(hist_csv, today_bars, today):
    """hist_csv path + today's bars (RangeIndex, has 'dt','t') -> engine-ready df."""
    df = today_bars.set_index("dt")[["open", "high", "low", "close", "volume"]]
    if hist_csv.exists():
        h = pd.read_csv(hist_csv, parse_dates=["dt"])
        h["dt"] = pd.to_datetime(h["dt"], utc=True).dt.tz_convert("Asia/Kolkata") \
            if h["dt"].dt.tz is None else h["dt"]
        h = h[h["dt"].dt.strftime("%Y-%m-%d") != today].set_index("dt")
        df = pd.concat([h[["open", "high", "low", "close", "volume"]], df])
    df = df.sort_index()
    # Canonical tz-aware DatetimeIndex: CSV re-parse yields UTC+05:30 while live
    # feeds yield Asia/Kolkata — concat of differing tz dtypes becomes a plain
    # object Index (no .hour) and the engine crashes. Normalize via UTC.
    df.index = pd.to_datetime(df.index, utc=True).tz_convert("Asia/Kolkata")
    df.index.name = None
    return df


# ---------------------------------------------------------------- test
def mode_test():
    ok = True
    print("== secrets ==")
    for k in ("DHAN_TOKEN", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        print(f"  {k}: {'set' if os.environ.get(k) else 'MISSING'}")
    print("== engine self-test ==")
    r = subprocess.run([sys.executable, str(ROOT / "test_master_scanner.py")],
                       capture_output=True, text=True, cwd=ROOT)
    print("  engine:", "PASS" if "ALL CHECKS PASSED" in r.stdout else f"FAIL\n{r.stdout[-400:]}{r.stderr[-400:]}")
    ok &= "ALL CHECKS PASSED" in r.stdout
    print("== feeds ==")
    df = feeds.fetch_bars_yahoo("RELIANCE", "5d")
    print("  yahoo RELIANCE 5m bars:", 0 if df is None else len(df))
    ok &= df is not None and len(df) > 0
    if os.environ.get("DHAN_TOKEN"):
        try:
            dd = feeds.fetch_bars_dhan(SID["RELIANCE"],
                                       (now_ist() - dt.timedelta(days=3)).strftime("%Y-%m-%d 09:15:00"),
                                       now_ist().strftime("%Y-%m-%d %H:%M:%S"))
            print("  dhan RELIANCE bars:", 0 if dd is None else len(dd))
            ok &= dd is not None and len(dd) > 0
        except Exception as e:
            print("  dhan FAIL:", e)
            ok = False
    print("== end-to-end live path (history CSV + today's bars -> engine) ==")
    try:
        now = now_ist(); today = now.strftime("%Y-%m-%d")
        tb, tsrc = feeds.fetch_today("RELIANCE", SID["RELIANCE"], now)
        if tb is None or tb.empty:
            print("  skipped (no bars yet today — pre-market, OK)")
        else:
            tb = tb.sort_values("dt").drop_duplicates("dt").reset_index(drop=True)
            tb["t"] = tb["dt"].dt.strftime("%H:%M")
            dfe = engine_frame(HIST / "RELIANCE.csv", tb, today)
            res = ms.run_symbol(dfe, ms.Params(enable_buy_ex10=False, enable_buy_ex11=False))
            todays = res[res.index.strftime("%Y-%m-%d") == today]
            n_master = todays["scan_code"].dropna().astype(int).isin(MASTER_CODES).sum()
            print(f"  ok: {len(dfe)} bars ({len(todays)} today, src={tsrc}), master signals today: {n_master}")
    except Exception as e:
        print(f"  FAIL: {type(e).__name__}: {e}")
        ok = False
    print("== oi gate probe (nse live) ==")
    _, meta = gate.nse_live(SYMS)
    print(" ", meta)
    print("== telegram ==")
    tg_ok = tg.test()
    if not tg_ok:
        print("  telegram FAIL — alerts cannot arrive; see TG_FAIL line above")
    ok = tg_ok and ok
    print("RESULT:", "PASS ✅" if ok else "FAIL ❌ (see above)")
    return 0 if ok else 1


# ---------------------------------------------------------------- bootstrap
def prev_oi_base(today_str):
    import io, zipfile, csv as _csv
    import requests
    out = {}
    try:
        d = dt.date.fromisoformat(today_str) - dt.timedelta(days=1)
        while d.weekday() >= 5:
            d -= dt.timedelta(days=1)
        url = f"https://archives.nseindia.com/archives/fo/mkt/fo{d.strftime('%d%m%Y')}.zip"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=90)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        fut = [n for n in z.namelist() if n.startswith("fo") and n.endswith(".csv")][0]
        opt = [n for n in z.namelist() if n.startswith("op") and n.endswith(".csv")][0]
        for name, idx, inst in ((fut, 7, "FUTSTK"), (opt, 9, "OPTSTK")):
            for row in _csv.reader(io.TextIOWrapper(z.open(name))):
                if len(row) > idx and row[0].strip() == inst:
                    try:
                        out[row[1].strip()] = out.get(row[1].strip(), 0.0) + float(row[idx])
                    except ValueError:
                        pass
        pd.DataFrame([{"symbol": k, "oi_prev": v} for k, v in out.items()]).to_csv(
            ROOT / "data" / "oi_prev.csv", index=False)
        print(f"prev-day OI base: {len(out)} underlyings ({d})")
    except Exception as e:
        print("oi_prev fetch failed (non-fatal, gate uses nse-live):", e)


def extra_universe_symbols():
    """Scan-only names M16 adds beyond the F&O universe (no securityId of their own)."""
    fp = ROOT / "m16_extra_universe.csv"
    if os.environ.get("M16_EXTRA_UNIVERSE", "1") == "0" or not fp.exists():
        return []
    out = []
    for line in fp.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.lower().startswith("symbol"):
            continue
        sym = line.split(",")[0].strip().upper()
        if sym and sym not in FNO_SYMBOLS and sym not in out:
            out.append(sym)
    return out


def sector_map_symbols():
    """Every symbol fno_sector_map.csv groups, in file order."""
    fp = ROOT / "fno_sector_map.csv"
    if not fp.exists():
        return []
    return [row["symbol"].strip().upper() for row in csv.DictReader(fp.open())
            if (row.get("symbol") or "").strip()]


def bootstrap_symbols():
    """History to keep warm: the F&O universe plus every extra/mapped name.

    The sector map is included so a name added to the grouping can never be
    silently missing its history: mapping a symbol is enough for the bootstrap to
    fetch it, even before it reaches m16_extra_universe.csv.
    """
    if os.environ.get("M16_BOOTSTRAP_ONLY_FNO", "0") == "1":
        # Emergency mid-session seed: the F&O universe is what the sector baskets
        # and every validated seed need, and 224 names fit in a fraction of the
        # time 361 do. The extras get their history from the next full bootstrap.
        return list(SYMS)
    out = list(dict.fromkeys(list(SYMS) + extra_universe_symbols()))
    for sym in sector_map_symbols():
        if sym not in out:
            out.append(sym)
    return out


def _bootstrap_one(sym, since, to):
    """Yahoo, one retry, then the Dhan fallback. None when nothing usable."""
    for attempt in range(2):
        df = feeds.fetch_bars_yahoo(sym, "60d")
        if df is not None and not df.empty:
            time.sleep(1.2)
            return df
        if attempt == 0:
            time.sleep(1.5)          # transient 429/empty body: one more try
    if os.environ.get("DHAN_TOKEN") and SID.get(sym):
        try:
            df = feeds.fetch_bars_dhan(SID[sym], since, to)
            if df is not None and not df.empty:
                time.sleep(0.6)
                return df
        except Exception as e:
            print(f"  dhan fallback {sym}: {e}")
    return None


def mode_refresh_dhan_ids():
    """Best-effort: refresh dhan_security_ids.csv from Dhan's instrument master.

    Never fatal — a failure leaves the previous map (or no map) in place and only
    prints a warning line the workflow surfaces.
    """
    import dhan_ids as ids
    try:
        text, url = ids.fetch_text()
        parsed = ids.parse_master(text)
    except Exception as e:
        print(f"DHAN IDS FAILED: {e}")
        return False
    # Names the detailed master does not carry get one more chance in Dhan's
    # other master files before we call them unresolved.
    still = [s for s in bootstrap_symbols() if s not in parsed]
    fallback_seen, tried = {}, []
    if still:
        extra, fallback_seen, tried = ids.resolve_from_masters(
            still, [u for u in ids.MASTER_URLS if u != url])
        if extra:
            parsed.update(extra)
            print(f"DHAN IDS fallback={sorted(extra)} source={tried}")
    ok, agreed, checked = ids.validate(parsed, FNO_SID)
    if not ok:
        print(f"DHAN IDS REJECTED: parsed {len(parsed)} NSE equities but agreed "
              f"{agreed}/{checked} with fno_universe.csv — map not written ({url})")
        return False
    diff = ids.disagreements(parsed, FNO_SID)
    # The map file must never carry an id that contradicts fno_universe.csv: an
    # F&O name's trusted id wins here too (SID already prefers it at runtime), so
    # a master quirk cannot leave a wrong id lying in the committed map. A BLANK
    # F&O id is not a trusted id, though: it must not clobber the id the master
    # just resolved for that name (the SID construction at import follows the
    # same rule), or ACUTAAS-style blanks would be re-written blank forever.
    parsed.update({s: FNO_SID[s] for s in parsed
                   if str(FNO_SID.get(s, "")).isdigit()})
    written = ids.save(parsed, bootstrap_symbols(), ROOT / ids.MAP_FILE)
    missing = [s for s in bootstrap_symbols() if s not in parsed]
    print(f"DHAN IDS ok={written} agreed={agreed}/{checked} source={url} "
          f"unresolved={missing}")
    if diff:
        # Name the symbol: "agreed=208/209" on its own hid a bad MOTHERSON id.
        print(f"DHAN IDS disagreements={diff} (fno_universe.csv ids stay authoritative)")
    if missing:
        # Tell "listed under another exchange/series" apart from "not in the master
        # at all" — the first is fixable in parse_master, the second needs the ticker
        # dropped from the universe.
        detail = ids.parse_master(text, watch=missing)[1]
        for sym, where in fallback_seen.items():
            if sym in missing:
                detail.setdefault(sym, where)
        shown = {s: detail.get(s, "NOT LISTED") for s in missing[:25]}
        extra = f" (+{len(missing) - 25} more)" if len(missing) > 25 else ""
        print(f"DHAN IDS unresolved_detail={shown}{extra}")
    return written > 0


def mode_bootstrap(kind="full"):
    now = now_ist()
    since = (now - dt.timedelta(days=95)).strftime("%Y-%m-%d 09:15:00")
    if kind == "refresh-60d":
        since = (now - dt.timedelta(days=63)).strftime("%Y-%m-%d 09:15:00")
    to = now.strftime("%Y-%m-%d %H:%M:%S")
    HIST.mkdir(parents=True, exist_ok=True)
    syms = bootstrap_symbols()
    fno = set(SYMS)
    extra = [s for s in syms if s not in fno]
    print(f"bootstrap: {len(syms)} symbols ({len(fno)} F&O + {len(extra)} extra/mapped)")
    n_ok, failed_fno, failed_extra = 0, [], []
    for sym in syms:
        df = _bootstrap_one(sym, since, to)
        if df is None or df.empty:
            print(f"  !! {sym}: no data")
            (failed_fno if sym in fno else failed_extra).append(sym)
            continue
        df[["dt", "open", "high", "low", "close", "volume"]].to_csv(HIST / f"{sym}.csv", index=False)
        n_ok += 1
        if n_ok % 25 == 0:
            print(f"  {n_ok}/{len(syms)} written")
    prev_oi_base(now.strftime("%Y-%m-%d"))
    print(f"bootstrap done: {n_ok}/{len(syms)} symbols")
    # One machine-readable line the workflow turns into a warning/annotation.
    # A missing extra is a gap to fix in the universe file; a missing F&O name is
    # a broken session (every model needs that history), so they are reported apart.
    print(f"BOOTSTRAP RESULT ok={n_ok} total={len(syms)} "
          f"missing_fno={failed_fno} missing_extra={failed_extra}")
    return dict(ok=n_ok, total=len(syms), failed_fno=failed_fno, failed_extra=failed_extra)


# ---------------------------------------------------------------- live cycle
def mode_live():
    """Runs one scan cycle. Returns True if a cycle ran, False if idle (pre-market/EOD)."""
    now = now_ist()
    today = now.strftime("%Y-%m-%d")
    st = load_state(today)
    alerts_before = len(st["alerts"])
    hhmm = now.strftime("%H:%M")
    if st["eod_done"]:
        print("EOD done — idle.")
        save_state(st)          # still write state so the commit step has a file
        return False
    if hhmm < "09:16":
        print("pre-market — idle.")
        save_state(st)          # still write state so the commit step has a file
        return False

    ranks, meta = gate.nse_live(SYMS)
    st["gate"] = meta
    st["gate_rank"] = {k: int(v) for k, v in ranks.items()}
    gate_ok = bool(ranks)
    print(f"gate: {meta}")

    # --- fetch today's bars once per symbol (one bad feed must never kill the cycle)
    bars_map = {}
    for sym in SYMS:
        try:
            b, src = feeds.fetch_today(sym, SID[sym], now)
            if b is not None and not b.empty:
                b = b.sort_values("dt").drop_duplicates("dt").reset_index(drop=True)
                b["t"] = b["dt"].dt.strftime("%H:%M")
                bars_map[sym] = b
        except Exception as e:
            print(f"  feed {sym}: {type(e).__name__}: {e}")
        time.sleep(0.15)
    if not bars_map:
        print("  WARNING: no feeds returned bars this cycle (dhan+yahoo both down?)")

    # --- manage open trades FIRST (deterministic re-eval; alert only NEW events).
    # Must run BEFORE the signal scan: with the 1-open-trade rule the scanner
    # needs 'closed' computed against the newest bars of this same cycle, so a
    # stop/target that printed on a bar frees the stock for a signal on that bar.
    for tkey in list(st["trades"].keys()):
        sym = tkey.split("#")[0]
        tbars = bars_map.get(sym)
        if tbars is None:
            continue
        tr = st["trades"][tkey]
        try:
            new_tr = trader.evaluate(sym, tr["side"], tr["time"], float(tr["entry"]), tr["signal"], tbars, warmup=trader.load_warmup(HIST / f"{sym}.csv", today), sl_mode=tr.get("sl_mode", "structure"))
            new_tr["gate_rank"] = tr.get("gate_rank")
            st["trades"][tkey] = new_tr
            for ev in new_tr["events"]:
                key = f"{tkey}:{ev['key']}"
                if ev["key"] != "ENTRY" and key not in st["alerts"]:
                    st["alerts"].append(key)
                    save_state(st)          # registry + state saved BEFORE send (no-dup hardening 03-Aug): crash/resume can never re-send
                    tg.send_message(trader.fmt_alert(new_tr, ev["key"]))
        except Exception as e:
            print(f"  manage {sym}: {type(e).__name__}: {e}")

    # --- engine -> new master signals -> gate -> paper entry
    # CAUSAL evaluation (TradingView once-per-bar-close truth): every pending
    # today-bar is evaluated ONLY against data up to that bar's own close, i.e.
    # the engine is re-run on a frame truncated at the bar being evaluated.
    # Evaluating old rows on a grown dataset contaminates them with FUTURE
    # values (today's forming day-high/low, the still-filling 15-min bucket,
    # confirmed-vs-forming daily close) -> false signals + timing shifts.
    raw_new = 0
    skipped_open = 0
    skipped_early = 0
    skipped_table = 0
    skipped_quality = 0
    params = ms.Params(enable_buy_ex10=False, enable_buy_ex11=False)  # user's chart toggles
    for sym, tbars in bars_map.items():
        n_today = len(tbars)
        known = int(st["signals"].get(sym, {}).get("nbars", 0))
        if known > n_today:
            known = 0                                # feed shape changed - rescan today
        for j in range(known, n_today):
            t_bar = tbars["dt"].iloc[j]
            try:
                tk = pd.Timestamp(t_bar)                      # forming-bar guard: evaluate
                if tk.tzinfo is None:                         # only CLOSED bars
                    tk = tk.tz_localize(now.tz)
                if tk + pd.Timedelta(minutes=5) > pd.Timestamp(now):
                    break
                df = engine_frame(HIST / f"{sym}.csv", tbars.iloc[: j + 1], today)
                res = ms.run_symbol(df, params)
                row = res.iloc[-1]
            except Exception as e:
                print(f"  engine {sym}: {e}")
                break                                   # keep pointer, retry next cycle
            try:
                code = row.get("scan_code")
                if not pd.isna(code) and int(code) in MASTER_CODES:
                    side = "BUY" if int(code) < 200 else "SELL"
                    etime = tk.strftime("%H:%M")
                    entry = float(tbars["close"].iloc[j])     # signal-bar close = chart truth
                    rank = ranks.get(sym)
                    if int(code) in (90, 290):
                        print(f"  {sym} {side} @ {etime} — SKIPPED: scanner-table preview 90/290 (no chart label)")
                        # (telegram skip-alert removed 25-Jul: only paper-trade alerts stay loud;
                        #  full skip detail remains in Actions logs + EOD xlsx + state/learn logs)
                        st.setdefault("skipped", []).append(
                            {"symbol": sym, "side": side, "signal": str(row.get("scan_name", code)),
                             "time": etime, "entry": round(entry, 2), "rank": (int(rank) if rank is not None else None), "why": "scanner-table preview signal (90/290) — no TradingView chart label, blocked"})
                        skipped_table += 1
                        time.sleep(0.5)
                    elif int(code) in EX_WEAK_CODES:
                        print(f"  {sym} {side} @ {etime} — SKIPPED: weak EX variant (EX9+) quality filter")
                        st.setdefault("skipped", []).append(
                            {"symbol": sym, "side": side, "signal": str(row.get("scan_name", code)),
                             "time": etime, "entry": round(entry, 2), "rank": (int(rank) if rank is not None else None), "why": "weak EX variant (EX9+) blocked — B2 quality filter"})
                        if etime >= CHART_MIN_TIME:      # ghost: shadow the release candidate
                            st.setdefault("ghosts", []).append(
                                {"symbol": sym, "side": side, "signal": str(row.get("scan_name", code)),
                                 "code": int(code), "time": etime, "entry": round(entry, 2),
                                 "rank": (int(rank) if rank is not None else None),
                                 "grp": ("EX9" if int(code) == 108 else "R")})
                        skipped_quality += 1
                        time.sleep(0.5)
                    elif int(code) in EX_RAZOR_CODES and etime < EX_OPEN_FROM:
                        print(f"  {sym} {side} @ {etime} — SKIPPED: EX1/EX2 at open (razor class, allowed from {EX_OPEN_FROM})")
                        st.setdefault("skipped", []).append(
                            {"symbol": sym, "side": side, "signal": str(row.get("scan_name", code)),
                             "time": etime, "entry": round(entry, 2), "rank": (int(rank) if rank is not None else None), "why": f"EX1/EX2 before {EX_OPEN_FROM} blocked — razor-edge class (B2)"})
                        skipped_quality += 1
                        time.sleep(0.5)
                    elif etime < CHART_MIN_TIME:
                        print(f"  {sym} {side} @ {etime} — SKIPPED: chart window (<{CHART_MIN_TIME})")
                        st.setdefault("skipped", []).append(
                            {"symbol": sym, "side": side, "signal": str(row.get("scan_name", code)),
                             "time": etime, "entry": round(entry, 2), "rank": (int(rank) if rank is not None else None), "why": f"signal before {CHART_MIN_TIME} chart window (not on TradingView)"})
                        skipped_early += 1
                        time.sleep(0.5)
                    elif not gate_ok:
                        print(f"  {sym} {side} @ {etime} — GATE OFFLINE: logged, no trade (strict)")
                        raw_new += 1
                        time.sleep(0.5)
                    elif rank is None or rank > 30:
                        print(f"  {sym} {side} @ {etime} — spurt rank {rank}, filtered")
                        raw_new += 1
                        time.sleep(0.5)
                    elif sym_has_open(st, sym):
                        print(f"  {sym} {side} @ {etime} — SKIPPED: {sym} trade already open (1-open-trade rule)")
                        st.setdefault("skipped", []).append(
                            {"symbol": sym, "side": side, "signal": str(row.get("scan_name", code)),
                             "time": etime, "entry": round(entry, 2), "rank": (int(rank) if rank is not None else None), "why": "open position already on stock (1-open-trade rule)"})
                        skipped_open += 1
                        time.sleep(0.5)
                    else:
                        tr = trader.evaluate(sym, side, etime, entry, str(row.get("scan_name", code)), tbars, warmup=trader.load_warmup(HIST / f"{sym}.csv", today))
                        if "error" in tr:
                            print(f"  {sym} {side} @ {etime} — trader rejected: {tr.get('error')}")
                        else:
                            tr["gate_rank"] = int(rank)
                            tkey, k = sym, 2
                            while tkey in st["trades"]:       # one paper trade per signal,
                                tkey = f"{sym}#{k}"; k += 1   # keyed like the chart's labels
                            st["trades"][tkey] = tr
                            st["alerts"].append(f"{tkey}:ENTRY")
                            save_state(st)          # persist alert registry instantly (no-repeat guarantee)
                            suffix = f" · #{k-1} on {sym}" if tkey != sym else ""
                            tg.send_message(trader.fmt_alert(tr, "ENTRY") +
                                            f"\n🏆 NSE OI-spurt rank #{rank}{suffix}")
                            print(f"  >>> ENTRY {tkey} {side} @ {entry} (rank {rank})")
            except Exception as e:
                print(f"  signals {sym}: {type(e).__name__}: {e}")
            st["signals"][sym] = st["signals"].get(sym, {})
            st["signals"][sym]["nbars"] = j + 1

    # --- EOD report at/after 15:25
    if hhmm >= "15:25":
        try:
            done = [t for t in st["trades"].values() if "symbol" in t]
            dlbl = now.strftime("%d-%b-%Y")
            sk = {}
            for it in st.get("skipped", []):
                sk.setdefault(it["why"], []).append([it["symbol"], it["side"], it["signal"], it["time"], it["entry"]])
            gh = run_ghosts(st, today, bars_map)
            learn_log.harvest("M1", today, st, gh, bars_map)
            out = report.build(done, dlbl, st["gate"], str(ROOT / "reports" / f"paper_test_{today}.xlsx"), skipped=sk or None, ghosts=gh or None)
            st["eod_done"] = True
            save_state(st)          # EOD done + state saved BEFORE send (no-dup hardening 03-Aug): report can never double-send
            tg.send_message(report.summary_text(done, dlbl, st["gate"], ghosts=gh or None))
            tg.send_document(out, caption=f"📄 Paper test report {today}")
        except Exception as e:
            print(f"  EOD report: {type(e).__name__}: {e}")

    # --- per-cycle silent status line: opening Telegram always shows when the
    #     engine last ran (no sound/notification). Real alerts stay loud.
    new_tg = (len(st["alerts"]) - alerts_before) + raw_new
    if "09:20" <= hhmm < "15:26" and hhmm.endswith(":15"):   # hourly only (alert-noise rule, 03-Aug)
        tg.send_message(f"💓 {hhmm} IST · {len(st['trades'])} trades · alerts {len(st['alerts'])} · "
                        f"+{new_tg} this cycle · gate {'OK' if gate_ok else 'OFFLINE'}", silent=True)

    st["cycles"] += 1
    save_state(st)
    print(f"cycle done: {len(st['trades'])} trades · {len(bars_map)} symbols fed · "
          f"TG alerts today: {len(st['alerts'])} (+{len(st['alerts']) - alerts_before}, raw +{raw_new}, "
          f"skipped-open +{skipped_open}, skip-<09:26 +{skipped_early}, skip-table +{skipped_table}, skip-qual +{skipped_quality}) · gate {'OK' if gate_ok else 'OFFLINE'}")
    return True


# ---------------------------------------------------------------- replay
def mode_replay(date, trade_csv):
    trades = []
    for _, r in pd.read_csv(trade_csv).iterrows():
        sym = r["symbol"]
        fp = HIST / f"{sym}.csv"
        if not fp.exists():
            print("missing bars", sym); continue
        b = pd.read_csv(fp, parse_dates=["dt"])
        b["dt"] = pd.to_datetime(b["dt"], utc=True).dt.tz_convert("Asia/Kolkata") if b["dt"].dt.tz is None else b["dt"]
        b = b[b["dt"].dt.strftime("%Y-%m-%d") == date].reset_index(drop=True)
        b["t"] = b["dt"].dt.strftime("%H:%M")
        tr = trader.evaluate(sym, r["side"], r["time"], float(r["entry"]), r.get("signal", ""), b,
                         warmup=trader.load_warmup(fp, date),
                         sl_mode=(str(r["sl_mode"]) if "sl_mode" in r and pd.notna(r["sl_mode"]) else "structure"))
        tr["gate_rank"] = int(r["spurt_rank"]) if "spurt_rank" in r and pd.notna(r["spurt_rank"]) else "-"
        trades.append(tr)
        for ev in tr["events"]:
            print("  ALERT:", trader.fmt_alert(tr, ev["key"]).replace("<b>", "").replace("</b>", ""))
    if trades:
        out = report.build(trades, date, {"status": "REPLAY", "source": "cached"}, str(ROOT / "replay_report.xlsx"))
        print("\n" + report.summary_text(trades, date, {"status": "REPLAY", "source": "cached"}))
        print("report:", out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--bootstrap", nargs="?", const="full", choices=["full", "refresh-60d"])
    ap.add_argument("--refresh-dhan-ids", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--loop", type=int, default=1, help="run N consecutive live cycles (~4 min apart)")
    ap.add_argument("--replay")
    ap.add_argument("--trades-csv", default="replay_trades.csv")
    a = ap.parse_args()
    if a.test:
        sys.exit(mode_test())
    elif a.refresh_dhan_ids:
        sys.exit(0 if mode_refresh_dhan_ids() else 1)
    elif a.bootstrap:
        mode_bootstrap(a.bootstrap)
    elif a.live:
        for i in range(max(1, a.loop)):
            active = mode_live()
            if not active:
                break
            if i < a.loop - 1:
                print(f"--- loop: cycle {i + 2} of {a.loop} in ~240s ---")
                time.sleep(240)
    elif a.replay:
        mode_replay(a.replay, a.trades_csv)
    else:
        ap.print_help()
