"""TOP-30 strong OI-spurt gate (live).

Returns (ranks: dict symbol->int rank by %OI rise desc, meta: dict status/source/count).
Strict rule: a symbol passes iff ranks[symbol] <= 30. If no feed is reachable, meta
status = 'OFFLINE' and NOTHING passes (strict mode, user choice).

Feed ladder for TODAY's spurt %s:
  1. NSE live OI-spurts API via curl_cffi (real Chrome TLS fingerprint — plain
     requests gets blocked/hangs from datacenter IPs).
  2. Same API via plain requests (works on some IPs).
  3. Dhan futures intraday OI vs previous-day bhavcopy total (approximation, flagged).
"""
import os
import time
import requests
import pandas as pd

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
      "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9"}
TRY_URLS = [
    "https://www.nseindia.com/api/live-analysis-oi-spurts-underlyings",
    "https://www.nseindia.com/api/oi-spurts-underlyings",
    "https://www.nseindia.com/api/live-analysis-oi-spurts-underlyings?type=rise_in_oi",
]
PRIME_URL = "https://www.nseindia.com/market-data/oi-spurts"

_CC = None  # lazy curl_cffi session


def _curlcffi_session():
    global _CC
    if _CC is None:
        from curl_cffi import requests as cr
        _CC = cr.Session(impersonate="chrome")
        try:
            _CC.get(PRIME_URL, timeout=20)          # cookie prime
        except Exception:
            pass
    return _CC


def _items(j):
    items = j.get("data") or j.get("underlying") or j
    return items if isinstance(items, list) else None


def _rank_from_rows(items, allowed,
                    pct_keys=("avgInOI", "pChangeinOI", "pchange_in_oi", "perChangeInOI", "pct", "pctChangeInOI"),
                    sym_keys=("symbol", "Symbol")):
    rows = []
    for it in items:
        sym, pct = None, None
        for k in sym_keys:
            if k in it:
                sym = str(it[k]).strip().upper()
        for k in pct_keys:
            if k in it:
                try:
                    pct = float(it[k])
                except (TypeError, ValueError):
                    pass
        if pct is None and it.get("changeInOI") is not None and it.get("prevOI") not in (None, 0):
            try:
                pct = float(it["changeInOI"]) / float(it["prevOI"]) * 100.0
            except Exception:
                pass
        if sym and pct is not None and sym in allowed:
            rows.append((sym, pct))
    rows.sort(key=lambda x: -x[1])
    return {sym: i + 1 for i, (sym, _) in enumerate(rows)}


def nse_live(universe):
    allowed = set(universe)
    # 1) curl_cffi — real browser TLS fingerprint; the only thing that passes some IPs
    try:
        s = _curlcffi_session()
        for u in TRY_URLS:
            for _ in range(3):
                try:
                    r = s.get(u, timeout=15)
                    if r.status_code != 200:
                        time.sleep(1.5); continue
                    items = _items(r.json())
                    if items:
                        ranks = _rank_from_rows(items, allowed)
                        if ranks:
                            return ranks, {"status": "OK", "source": u + " (curl-cffi)", "count": len(ranks)}
                except Exception:
                    time.sleep(1.5)
    except Exception:
        pass
    # 2) plain requests fallback
    s = requests.Session()
    s.headers.update(UA)
    try:
        s.get("https://www.nseindia.com/api/allIndices", timeout=15)  # cookie prime
    except Exception:
        pass
    for u in TRY_URLS:
        for _ in range(2):
            try:
                r = s.get(u, headers={"Referer": PRIME_URL}, timeout=20)
                if not r.ok:
                    continue
                items = _items(r.json())
                if items:
                    ranks = _rank_from_rows(items, allowed)
                    if ranks:
                        return ranks, {"status": "OK", "source": u, "count": len(ranks)}
            except Exception:
                time.sleep(2)
    return {}, {"status": "OFFLINE", "source": "nse-live", "count": 0}


def nse_oi_data(universe):
    """Full per-symbol OI data from NSE's live OI-spurts API (no Dhan).

    Returns ``(data, meta)`` where ``data`` is
    ``{symbol: {change_oi, prev_oi, pct_oi, direction}}``. This reuses the same
    curl_cffi session and URL ladder as ``nse_live()`` but returns the raw OI
    values rather than a rank, so callers can compute OI-direction alignment
    without a Dhan futures contract.

    ``direction`` is 'rise' (pct_oi > 0), 'fall' (pct_oi < 0) or 'flat'.
    If no feed is reachable, returns ``({}, meta)`` with meta status 'OFFLINE'
    — callers treat a missing symbol as no-OI-signal, never as a failure.
    """
    allowed = set(universe)
    # 1) curl_cffi — real browser TLS fingerprint; the only thing that passes some IPs
    try:
        s = _curlcffi_session()
        for u in TRY_URLS:
            for _ in range(3):
                try:
                    r = s.get(u, timeout=15)
                    if r.status_code != 200:
                        time.sleep(1.5)
                        continue
                    items = _items(r.json())
                    if not items:
                        continue
                    data = _oi_rows(items, allowed)
                    if data:
                        return data, {"status": "OK", "source": u + " (curl-cffi)",
                                      "count": len(data)}
                except Exception:
                    time.sleep(1.5)
    except Exception:
        pass
    # 2) plain requests fallback
    s = requests.Session()
    s.headers.update(UA)
    try:
        s.get("https://www.nseindia.com/api/allIndices", timeout=15)  # cookie prime
    except Exception:
        pass
    for u in TRY_URLS:
        for _ in range(2):
            try:
                r = s.get(u, headers={"Referer": PRIME_URL}, timeout=20)
                if not r.ok:
                    continue
                items = _items(r.json())
                if not items:
                    continue
                data = _oi_rows(items, allowed)
                if data:
                    return data, {"status": "OK", "source": u, "count": len(data)}
            except Exception:
                time.sleep(2)
    return {}, {"status": "OFFLINE", "source": "nse-live", "count": 0}


def _oi_rows(items, allowed):
    """Parse full OI rows (symbol, change_oi, prev_oi, pct_oi, direction).

    Mirrors the field keys ``_rank_from_rows`` already tolerates, but keeps the
    absolute values so callers can compute direction alignment.
    """
    out = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        sym = None
        for k in ("symbol", "Symbol"):
            if k in it:
                sym = str(it[k]).strip().upper()
        if not sym or sym not in allowed:
            continue
        change_oi = prev_oi = pct_oi = None
        for k in ("changeInOI", "change_in_oi", "changeOI"):
            if k in it and it[k] is not None:
                try:
                    change_oi = float(it[k])
                except (TypeError, ValueError):
                    pass
        for k in ("prevOI", "prev_oi", "previousOI"):
            if k in it and it[k] not in (None, 0):
                try:
                    prev_oi = float(it[k])
                except (TypeError, ValueError):
                    pass
        for k in ("pChangeinOI", "pchange_in_oi", "perChangeInOI", "pct",
                  "pctChangeInOI", "avgInOI"):
            if k in it and it[k] is not None:
                try:
                    pct_oi = float(it[k])
                except (TypeError, ValueError):
                    pass
        # Derive pct from absolute values when the % field is missing.
        if pct_oi is None and change_oi is not None and prev_oi not in (None, 0):
            try:
                pct_oi = change_oi / prev_oi * 100.0
            except (TypeError, ValueError, ZeroDivisionError):
                pass
        if pct_oi is None:
            continue
        if change_oi is None and prev_oi:
            change_oi = prev_oi * pct_oi / 100.0
        direction = "rise" if pct_oi > 0 else ("fall" if pct_oi < 0 else "flat")
        out[sym] = dict(change_oi=change_oi, prev_oi=prev_oi,
                        pct_oi=round(pct_oi, 3), direction=direction)
    return out


def dhan_fut(universe, futmap, prev_oi, fetch_fut_fn, now_ist):
    """Approximate: near-month futures OI today vs prev-day total OI (fut+opt) from bhavcopy."""
    frm = now_ist.strftime("%Y-%m-%d 09:15:00")
    to = now_ist.strftime("%Y-%m-%d %H:%M:%S")
    pcts = []
    for sym in universe:
        fid = futmap.get(sym)
        base = prev_oi.get(sym)
        if not fid or not base:
            continue
        try:
            df = fetch_fut_fn(fid, frm, to)
            if df is None or df.empty or pd.isna(df["oi"].iloc[-1]):
                continue
            pct = (float(df["oi"].iloc[-1]) - float(base)) / float(base) * 100
            pcts.append((sym, pct))
        except Exception:
            pass
        time.sleep(0.6)
    if not pcts:
        return {}, {"status": "OFFLINE", "source": "dhan-futures", "count": 0}
    pcts.sort(key=lambda x: -x[1])
    return {sym: i + 1 for i, (sym, _) in pcts}, \
           {"status": "OK-APPROX", "source": "dhan-futures(fut-only vs prev fut+opt)", "count": len(pcts)}


def evaluate(universe, now_ist, futmap=None, prev_oi=None, fetch_fut_fn=None):
    """-> (ranks, meta). Strict callers: pass only iff ranks[sym] <= 30 and meta OK."""
    ranks, meta = nse_live(universe)
    if ranks:
        return ranks, meta
    if futmap and prev_oi and fetch_fut_fn and os.environ.get("DHAN_TOKEN"):
        return dhan_fut(universe, futmap, prev_oi, fetch_fut_fn, now_ist)
    return {}, meta


# ---------------------------------------------------------------- M9 gainers gate
# M9 cash data-farm entry gate (user pick A, 29-Jul-2026): a BUY master signal
# may enter ONLY while the stock sits on NSE's live "top gainers — ALL
# SECURITIES" list (nseindia.com/market-data/top-gainers-losers), top-20 by
# % change vs previous close. Direction-aligned movers gate, like M2's BUY side.
# Strict mode: an unreachable feed passes NOTHING that cycle (logged, retried).
GAINERS_URLS = [
    "https://www.nseindia.com/api/live-analysis-variations?index=gainers",
    "https://www.nseindia.com/api/live-analysis-gainers",
    "https://www.nseindia.com/api/live-analysis-gainers?type=equity",
]
GAINERS_PRIME = "https://www.nseindia.com/market-data/top-gainers-losers"

_GSYM = ("symbol", "Symbol", "SYMBOL", "tradingSymbol", "trading_symbol")
_GPCT = ("per_change", "perChange", "pChange", "pchange", "pctChange", "pct_change",
         "changePct", "change_pct")


def _sym_pct_lists(node, out):
    """Recursively collect lists-of-dicts that look like symbol/pct-change rows."""
    if isinstance(node, dict):
        for v in node.values():
            _sym_pct_lists(v, out)
    elif isinstance(node, list):
        if node and all(isinstance(x, dict) for x in node):
            if any(any(k in x for k in _GSYM) for x in node) and \
               any(any(k in x for k in _GPCT) for x in node):
                out.append(node)
        for v in node:
            _sym_pct_lists(v, out)


def _gainers_from_json(j, top_n):
    """Any NSE gainers payload -> (top-N symbol set, total rows parsed). The
    all-securities category is always the LARGEST symbol/pct list in the payload."""
    lists = []
    _sym_pct_lists(j, lists)
    if not lists:
        return None, 0
    items = max(lists, key=len)
    rows = []
    for it in items:
        sym = pct = None
        for k in _GSYM:
            if k in it:
                sym = str(it[k]).strip().upper()
        for k in _GPCT:
            if k in it:
                try:
                    pct = float(it[k])
                except (TypeError, ValueError):
                    pass
        if sym and pct is not None:
            rows.append((sym, pct))
    if not rows:
        return None, 0
    rows.sort(key=lambda x: -x[1])
    return {s for s, _ in rows[:top_n]}, len(rows)


def nse_movers_gainers(top_n=20):
    """Live NSE top-gainers (all-securities) snapshot -> (top-N set, meta).
    STRICT: an empty set means the feed is offline — nothing passes."""
    # 1) curl_cffi — real browser TLS fingerprint (same ladder as the OI gate)
    try:
        s = _curlcffi_session()
        try:
            s.get(GAINERS_PRIME, timeout=20)      # cookie prime for the page
        except Exception:
            pass
        for u in GAINERS_URLS:
            for _ in range(3):
                try:
                    r = s.get(u, timeout=15)
                    if r.status_code != 200:
                        time.sleep(1.5); continue
                    syms, n_all = _gainers_from_json(r.json(), top_n)
                    if syms:
                        return syms, {"status": "OK", "source": u + " (curl-cffi)",
                                      "count": n_all, "top_n": top_n}
                except Exception:
                    time.sleep(1.5)
    except Exception:
        pass
    # 2) plain requests fallback
    s = requests.Session()
    s.headers.update(UA)
    try:
        s.get("https://www.nseindia.com/api/allIndices", timeout=15)   # cookie prime
    except Exception:
        pass
    for u in GAINERS_URLS:
        for _ in range(2):
            try:
                r = s.get(u, headers={"Referer": GAINERS_PRIME}, timeout=20)
                if not r.ok:
                    continue
                syms, n_all = _gainers_from_json(r.json(), top_n)
                if syms:
                    return syms, {"status": "OK", "source": u,
                                  "count": n_all, "top_n": top_n}
            except Exception:
                time.sleep(2)
    return set(), {"status": "OFFLINE", "source": "nse top-gainers (all-sec)",
                   "count": 0, "top_n": top_n}
