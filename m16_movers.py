"""NSE top movers (gainers / losers) — the list a stock has to be on to be a mover.

Reads the same JSON the NSE "Top Gainers / Losers" page reads
(https://www.nseindia.com/market-data/top-gainers-losers):

    live-analysis-variations?index=gainers   -> {"FOSec": {...}, "allSec": {...}, ...}
    live-analysis-variations?index=loosers

`FOSec` is the F&O securities list, `allSec` is all securities — 20 published rows
each, ordered by the exchange. A symbol is "on the list" when it appears there.

This module only *reports*: it stamps every M16 alert and every telemetry row with
the stock's position on the list, and never suppresses anything on its own. The
blocking decision lives in the alert path so it can be switched on, off and
audited in one place.
"""
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import requests

IST = timezone(timedelta(hours=5, minutes=30))
URL = "https://www.nseindia.com/api/live-analysis-variations"
HOSTS = ("https://www.nseindia.com", "https://www.nseindia.in")
PAGE = "/market-data/top-gainers-losers"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9"}
SIDES = {"BUY": "gainers", "SELL": "losers"}
INDEX = {"gainers": "gainers", "losers": "loosers"}   # NSE's own spelling
CATEGORY = {"F&O": "FOSec", "NON-F&O": "allSec", "ALL": "allSec"}
MAX_AGE = 900.0                                        # a 15-minute-old list is not "now"

_lock = threading.Lock()
_snapshot = None
_thread = None


def enabled():
    """`M16_MOVERS=0` stops the fetches and the stamping entirely."""
    return os.getenv("M16_MOVERS", "1") != "0"


def interval_seconds():
    return max(60., float(os.getenv("M16_MOVERS_SECONDS", "300")))


def max_age_seconds():
    return max(60., float(os.getenv("M16_MOVERS_MAX_AGE", str(MAX_AGE))))


def now_ist():
    return datetime.now(IST)


NSE_TS = ("%d-%b-%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S")


def parse_nse_ts(text):
    """The exchange's own update time ("30-Nov-2026 16:00:00"), or None."""
    for pattern in NSE_TS:
        try:
            return datetime.strptime(str(text).strip(), pattern).replace(tzinfo=IST)
        except (TypeError, ValueError):
            continue
    return None


def data_age(snap, block=None, at=None):
    """Seconds since the *exchange* last updated the list, not since we fetched it.

    A fresh fetch of yesterday's close snapshot is still a stale list, and 09:15
    is exactly when that happens.
    """
    at = stamp(at or now_ist())
    stamp_text = (block or {}).get("nse_ts") or (snap or {}).get("nse_ts")
    moment = parse_nse_ts(stamp_text) or (stamp(snap["as_of"]) if snap and snap.get("as_of") else None)
    if moment is None:
        return None
    return max(0.0, (at - moment).total_seconds())


def stamp(value):
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return moment.astimezone(IST) if moment.tzinfo else moment.replace(tzinfo=IST)


# ---------------------------------------------------------------- parsing
def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def rows(payload, key):
    """The published rows of one category, in the exchange's own order."""
    block = (payload or {}).get(key)
    if isinstance(block, dict):
        data = block.get("data")
        return data if isinstance(data, list) else []
    return data if isinstance(block, list) else []


def parse_side(payload, side=None, nse_ts=None):
    """One gainers/losers payload -> {"F&O": {...}, "ALL": {...}} with ranks.

    Rank is the position on the published list, so "#4 of 20" is what the page
    shows. `rows` keeps every published line; `ranks` only counts ordinary,
    right-way rows: BE/BZ/trade-for-trade names are not tradable members here,
    and a stale change on the wrong side is a corporate-action artifact (TECHM
    sat in the F&O *gainers* list at -47.6 % after a 1:1 bonus on 30-Nov).
    """
    out = {}
    for name, key in (("F&O", "FOSec"), ("ALL", "allSec")):
        block = (payload or {}).get(key) or {}
        entries, ranks, changes, non_eq, excluded, listed = [], {}, {}, [], [], []
        for position, row in enumerate(rows(payload, key), 1):
            symbol = str(row.get("symbol") or "").strip().upper()
            if not symbol:
                continue
            try:
                change = float(row.get("perChange"))
            except (TypeError, ValueError):
                change = None
            # The published board is kept exactly as the exchange shows it, so the
            # telemetry report can be read against the page months later. Only
            # *membership* is restricted to ordinary, right-way rows.
            listed.append(dict(symbol=symbol, rank=position, series=row.get("series"),
                               ltp=_num(row.get("ltp")), prev_close=_num(row.get("prev_price")),
                               per_change=change,
                               turnover=row.get("turnover"), volume=row.get("trade_quantity")))
            if row.get("series") not in (None, "", "EQ"):
                non_eq.append(symbol)
                continue
            # A stale change on the wrong side is a corporate-action artifact.
            if change is not None and side in ("gainers", "losers"):
                if (side == "gainers" and change <= 0) or (side == "losers" and change >= 0):
                    excluded.append(symbol)
                    continue
            entries.append(symbol)
            ranks[symbol] = position
            if change is not None:
                changes[symbol] = change
        out[name] = dict(ranks=ranks, changes=changes, count=len(set(entries)),
                         rows=listed, published=len(rows(payload, key)),
                         non_eq=non_eq, excluded=excluded,
                         nse_ts=(block.get("timestamp") if isinstance(block, dict) else None) or nse_ts)
    return out


def parse(payloads, at=None):
    """{"gainers": payload, "losers": payload} -> the snapshot kept in memory."""
    at = stamp(at or now_ist())
    lists = {}
    for side, payload in payloads.items():
        if payload:
            lists[side] = parse_side(payload, side)
    if not lists:
        return None
    return dict(as_of=at.isoformat(), lists=lists, host=None,
                nse_ts=next((v.get("nse_ts") for side in lists.values()
                             for v in side.values() if v.get("nse_ts")), None))


# ---------------------------------------------------------------- fetching
_session = None


def _session_for(host):
    """Chrome-fingerprinted session (plain requests is blocked from datacenters)."""
    global _session
    if _session is None:
        try:
            from curl_cffi import requests as browser
            _session = browser.Session(impersonate="chrome")
        except Exception:
            _session = requests.Session()
            _session.headers.update(UA)
        try:
            _session.get(host + PAGE, timeout=20)
        except Exception:
            pass
    return _session


def fetch(side, timeout=15):
    """One list, first host that answers with rows. Returns (payload, host)."""
    index = INDEX[side]
    for host in HOSTS:
        for attempt in range(2):
            try:
                session = _session_for(host)
                response = session.get(f"{host}{URL}?index={index}", timeout=timeout,
                                       headers={"Referer": host + PAGE, **UA})
                if response.status_code != 200:
                    time.sleep(1.0)
                    continue
                payload = response.json()
                if any(rows(payload, key) for key in ("FOSec", "allSec")):
                    return payload, host
            except Exception:
                time.sleep(1.0)
    return None, None


def refresh(at=None):
    """Fetch both lists and store them. Never raises; returns the snapshot."""
    global _snapshot, _session
    payloads, host = {}, None
    for side in ("gainers", "losers"):
        payload, where = fetch(side)
        if payload:
            payloads[side] = payload
            host = where
        else:
            _session = None          # rebuild the cookie jar on the next try
    fresh = parse(payloads, at=at)
    with _lock:
        if fresh is None:
            return _snapshot
        if _snapshot and _snapshot.get("lists"):
            # Keep an older side rather than dropping half the picture.
            for side, value in _snapshot["lists"].items():
                fresh["lists"].setdefault(side, value)
        fresh["host"] = host
        _snapshot = fresh
        return _snapshot


def snapshot():
    with _lock:
        return _snapshot


def set_snapshot(value):
    """Tests and replay: install a snapshot as if it had just been fetched."""
    global _snapshot
    with _lock:
        _snapshot = value


def health(at=None):
    at = stamp(at or now_ist())
    snap = snapshot()
    if not snap:
        return dict(ok=False, reason="no NSE movers list fetched yet", at=at.isoformat())
    age = data_age(snap, None, at)
    return dict(ok=age is not None and age <= max_age_seconds(),
                age_seconds=None if age is None else round(age), as_of=snap["as_of"],
                nse_ts=snap.get("nse_ts"), host=snap.get("host"),
                lists={side: {name: {"count": v["count"], "published": v["published"],
                                     "non_eq": len(v["non_eq"]),
                                     "excluded": len(v["excluded"]),
                                     "nse_ts": v.get("nse_ts")}
                              for name, v in cats.items()}
                       for side, cats in snap["lists"].items()},
                max_age_seconds=max_age_seconds())


# ---------------------------------------------------------------- universe split
_EXTRA = None


def extra_universe():
    """Names with no F&O contract (same file the runner splits trade tables with)."""
    global _EXTRA
    if _EXTRA is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "m16_extra_universe.csv")
        seen = set()
        try:
            with open(path, encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line or line.startswith("#") or line.lower().startswith("symbol,"):
                        continue
                    parts = [x.strip() for x in line.split(",")]
                    if len(parts) >= 2 and parts[0] and parts[1]:
                        seen.add(parts[0].upper())
        except OSError:
            pass
        _EXTRA = seen
    return _EXTRA


def group_of(symbol):
    return "NON-F&O" if str(symbol or "").strip().upper() in extra_universe() else "F&O"


# ---------------------------------------------------------------- telemetry block
LISTS = ("gainers", "losers")
CATS = ("F&O", "ALL")


def block(at=None):
    """The four published lists, as they stand now, for one telemetry candle.

    Compact on purpose: it is appended to the candle trail every five minutes
    (four lists x 20 rows), and only the fields a reader needs later.
    """
    at = stamp(at or now_ist())
    snap = snapshot()
    if not snap:
        return dict(status="unavailable", at=at.isoformat())
    age = data_age(snap, None, at)
    if age is None or age > max_age_seconds():
        return dict(status="stale", at=at.isoformat(), as_of=snap.get("as_of"),
                    nse_ts=snap.get("nse_ts"),
                    age_seconds=None if age is None else round(age))
    out = dict(status="OK", at=at.isoformat(), as_of=snap.get("as_of"),
               nse_ts=snap.get("nse_ts"), age_seconds=round(age))
    for cat in CATS:
        out[cat] = {}
        for side in LISTS:
            values = (snap.get("lists") or {}).get(side, {}).get(cat) or {}
            out[cat][side] = [{k: v for k, v in row.items() if v is not None}
                              for row in values.get("rows", [])]
    return out


# ---------------------------------------------------------------- verdicts
def category(group):
    return "F&O" if str(group or "").upper() in {"F&O", "FNO"} else "ALL"


def verdict(symbol, side, group, at=None):
    """Where this stock stands on the list that matters for its side.

    status: OK       — the list is fresh and the answer is definitive
            stale    — a list exists but is older than M16_MOVERS_MAX_AGE
            unavailable — no list at all
    """
    at = stamp(at or now_ist())
    symbol = str(symbol or "").strip().upper()
    want = SIDES.get(str(side or "").upper())
    cat = category(group)
    out = dict(status="unavailable", side=side, category=cat, list=want,
               on_list=None, rank=None, of=None, per_change=None, as_of=None, nse_ts=None)
    snap = snapshot()
    if not snap or not want:
        return out
    out["as_of"], out["nse_ts"] = snap.get("as_of"), snap.get("nse_ts")
    block = (snap.get("lists") or {}).get(want, {}).get(cat)
    if not block:
        return out
    age = data_age(snap, block, at)
    if age is None or age > max_age_seconds():
        out.update(status="stale", age_seconds=None if age is None else round(age))
        return out
    out.update(status="OK", age_seconds=round(age), of=block["count"],
               rank=block["ranks"].get(symbol), per_change=block["changes"].get(symbol),
               nse_ts=block.get("nse_ts") or out["nse_ts"],
               non_eq=symbol in block["non_eq"])
    out["on_list"] = symbol in block["ranks"]
    return out


def line(value, at=None):
    """The one line an alert or an audit row carries. Empty when unchecked."""
    if not value:
        return ""
    label = {"F&O": "F&O", "ALL": "all-securities"}[value.get("category", "ALL")]
    what = {"gainers": "gainers", "losers": "losers"}.get(value.get("list"), "movers")
    when = ""
    if value.get("status") == "OK" and value.get("as_of"):
        when = f" at {stamp(value['as_of']).strftime('%H:%M')}"
    if value.get("status") == "OK":
        if value.get("on_list"):
            change = value.get("per_change")
            change = f", day {float(change):+.2f}%" if change is not None else ""
            return (f"NSE movers: #{value.get('rank')} of {value.get('of')} {label} {what}"
                    f"{when}{change}")
        return f"NSE movers: not on the {label} {what} top-{value.get('of') or 20}{when}"
    if value.get("status") == "stale":
        minutes = max(1, round((value.get("age_seconds") or 0) / 60))
        return f"NSE movers: unchecked (list {minutes} min old)"
    return "NSE movers: unchecked (NSE list unavailable)"


def ranks_for(symbol, group, at=None):
    """Both list positions for one telemetry cell, or empty when unverified."""
    at = stamp(at or now_ist())
    out = {}
    snap = snapshot()
    if not snap:
        return out
    rank_age = data_age(snap, None, at)
    if rank_age is None or rank_age > max_age_seconds():
        return out
    cat = category(group)
    symbol = str(symbol or "").upper()
    for side, tag in (("gainers", "gain"), ("losers", "lose")):
        block = (snap.get("lists") or {}).get(side, {}).get(cat)
        if not block:
            continue
        rank = block["ranks"].get(symbol)
        out[f"nse_{tag}_rank"] = rank or None
        out[f"nse_{tag}_of"] = block["count"] if rank else None
    return {k: v for k, v in out.items() if v is not None}


# ---------------------------------------------------------------- background loop
def start(log=None, at=None):
    """Keep the snapshot fresh in a daemon thread. Idempotent, never raises."""
    global _thread
    if not enabled():
        return None
    with _lock:
        if _thread is not None and _thread.is_alive():
            return _thread
        stop_at = stamp(at or now_ist()).replace(hour=15, minute=35, second=0, microsecond=0)

        def loop():
            while now_ist() < stop_at:
                try:
                    snap = refresh()
                    if log and snap:
                        log("m16 movers: " + json.dumps(
                            {side: {name: v["count"] for name, v in cats.items()}
                             for side, cats in (snap.get("lists") or {}).items()}))
                except Exception:
                    pass
                time.sleep(interval_seconds())

        _thread = threading.Thread(target=loop, name="m16-movers", daemon=True)
        _thread.start()
        return _thread


def stop():
    global _thread
    with _lock:
        thread, _thread = _thread, None
    if thread is not None:
        thread.join(timeout=0.1)


def main(argv=None):
    """Probe the exchange's lists from wherever this runs.

        python m16_movers.py            # both lists, both categories
        python m16_movers.py MOTHERSON  # that symbol's verdict on each side
    """
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    snap = refresh()
    if not snap:
        print("NSE movers: no list reachable (the alert path treats this as unchecked)")
        return 1
    print(f"fetched {snap['as_of']} host {snap.get('host')} exchange timestamp {snap.get('nse_ts')}")
    for side, cats in snap["lists"].items():
        for name, values in cats.items():
            print(f"  {side:8s} {name:4s} {values['count']} rows "
                  f"(published {values['published']}, non-EQ {len(values['non_eq'])}, "
                  f"wrong-way dropped {len(values['excluded'])})")
    if argv:
        symbol = argv[0].upper()
        for side in ("BUY", "SELL"):
            print(f"{symbol} {side}: " + line(verdict(symbol, side, group_of(symbol))))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
