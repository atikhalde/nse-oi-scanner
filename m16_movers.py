"""NSE top movers (gainers / losers) — the list a stock has to be on to be a mover.

Two sources, in this order:

1. **The exchange's own lists.** Reads the JSON the NSE "Top Gainers / Losers"
   page reads (https://www.nseindia.com/market-data/top-gainers-losers):

       live-analysis-variations?index=gainers   -> {"FOSec": {...}, "allSec": {...}, ...}
       live-analysis-variations?index=loosers

   `FOSec` is the F&O securities list, `allSec` is all securities — 20 published
   rows each, ordered by the exchange. The ladder is the one the M9 gate and M2
   used in production: a Chrome-fingerprinted curl_cffi session (plain requests
   gets blocked or reset from datacenter IPs), the page primed for cookies, two
   hosts and two endpoint spellings, then a plain `requests` fallback.

2. **Our own bars (the M2 reference).** NSE refuses a lot of cloud ranges
   outright — TLS reset, no status code, nothing to parse. M2 never depended on
   it: it ranked its own universe by % change against the previous close and
   called the top 20 each side the movers. M16 now does the same as a *fallback*:
   `note_quotes()` takes the last trade and previous close of every tracked symbol
   (the board refresh already has them), `derive()` ranks them, and every line
   says so — `Movers (own bars)` — so an own-bars answer is never mistaken for an
   exchange answer. `M16_MOVERS_DERIVED=0` turns the fallback off.

Two jobs, and they are deliberately separate:

* **Stamp** every M16 alert and every telemetry row with the stock's position on
  the list (this has always been on).
* **Gate** the entry, from 2026-12-02: `decision()` is the one place that answers
  "may this entry be delivered?", and `m16_model.emit` applies it. `M16_MOVERS_GATE`
  is `gate` (default), `advisory` (annotate only) or `off` (stamp only). A stale or
  missing list blocks by default (`M16_MOVERS_GATE_UNAVAILABLE=block`): the alert
  contract is list membership, and the old `pass` default quietly disabled the
  gate whenever the exchange was unreachable. The block still leaves one line in
  the alert/audit explaining exactly why. The exchange's market-wide
  `allSec` board is context only - non-F&O names are gated on a like-for-like
  reference ranked from our own bars over the scanned extra universe; once a
  session has any live extras the reference always exists, and if it is missing the entry blocks.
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
TOP_N = 20                                             # the page publishes 20 rows
EXCHANGE, OWN = "NSE", "own-bars"

_lock = threading.Lock()
_snapshot = None        # the exchange's lists
_derived = None         # the same shape, ranked from our own bars
_thread = None
_sessions = {}          # (transport, host) -> warm session
_trace = []             # every fetch attempt this process made, newest last


def enabled():
    """`M16_MOVERS=0` stops the fetches and the stamping entirely."""
    return os.getenv("M16_MOVERS", "1") != "0"


def fetch_enabled():
    """`M16_MOVERS_FETCH=0` keeps the exchange out of this process.

    The regression suite runs while the market is open. On a runner that *can*
    reach NSE — GitHub's, unlike the rest of our tooling — `start()` would fill
    the snapshot mid-test and the gate would start suppressing the synthetic
    fixtures, so the same suite would pass offline and fail online. This switch
    says "no fetch" without touching the gate: everything downstream then
    reports the list as unavailable or stale, exactly as it does behind a
    blocked network. `probe()` deliberately ignores it — it exists to answer
    "can this machine reach the exchange?".
    """
    return os.getenv("M16_MOVERS_FETCH", "1") != "0"


def derived_enabled():
    """`M16_MOVERS_DERIVED=0` keeps the own-bars fallback off (exchange only)."""
    return enabled() and os.getenv("M16_MOVERS_DERIVED", "1") != "0"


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
    is exactly when that happens. The own-bars fallback has no exchange timestamp,
    so its age is simply how long ago we ranked our bars.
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
    return block if isinstance(block, list) else []


def candidate_lists(payload, depth=0):
    """Every list of quote rows anywhere in a payload, biggest first.

    The exchange has renamed its category keys before (`FOSec`/`allSec` today,
    `data`/`underlying` in other endpoints). Rather than fail on a rename, fall
    back to the shape of the rows.
    """
    found = []

    def walk(node, level):
        if level > 6:
            return
        if isinstance(node, dict):
            for value in node.values():
                walk(value, level + 1)
        elif isinstance(node, list):
            if node and all(isinstance(x, dict) for x in node) and \
                    any(str(x.get("symbol") or "").strip() for x in node):
                found.append(node)
            for value in node:
                walk(value, level + 1)

    walk(payload, depth)
    return sorted(found, key=len, reverse=True)


def _block(raw, side, nse_ts, derived_from=None):
    """One category -> ranks, changes, the published board and the member count."""
    entries, ranks, changes, non_eq, excluded, listed = [], {}, {}, [], [], []
    non_eq_ranks = {}
    for position, row in enumerate(raw or [], 1):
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
            non_eq_ranks[symbol] = position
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
    out = dict(ranks=ranks, changes=changes, count=len(set(entries)),
               rows=listed, published=len(raw or []),
               non_eq=non_eq, non_eq_ranks=non_eq_ranks,
               excluded=excluded, nse_ts=nse_ts)
    if derived_from:
        out["derived_from"] = derived_from
    return out


def parse_side(payload, side=None, nse_ts=None):
    """One gainers/losers payload -> {"F&O": {...}, "ALL": {...}} with ranks.

    Rank is the position on the published list, so "#4 of 20" is what the page
    shows. `rows` keeps every published line; `ranks` only counts ordinary,
    right-way rows: BE/BZ/trade-for-trade names are not tradable members here,
    and a stale change on the wrong side is a corporate-action artifact (TECHM
    sat in the F&O *gainers* list at -47.6 % after a 1:1 bonus on 30-Nov).

    If the payload has no F&O category (a rename, or an endpoint that only
    publishes all securities), the F&O view is rebuilt from the all-securities
    rows that are F&O names in our own universe — same 20 rows, same order.
    """
    out = {}
    all_rows = rows(payload, "allSec")
    fo_rows = rows(payload, "FOSec")
    if not all_rows and not ("allSec" in (payload or {}) or "FOSec" in (payload or {})):
        # Neither key is there: the endpoint renamed them. Use the row shape.
        candidates = candidate_lists(payload)
        if candidates:
            all_rows = candidates[0]
            if len(candidates) > 1:
                fo_rows = candidates[1]
    if not fo_rows and all_rows:
        known = fno_universe()
        fo_rows = [row for row in all_rows
                   if str(row.get("symbol") or "").strip().upper() in known] if known else []
        derived_from = "allSec" if fo_rows else None
    else:
        derived_from = None
    for name, raw, extra in (("F&O", fo_rows, derived_from), ("ALL", all_rows, None)):
        block = (payload or {}).get(CATEGORY[name]) or {}
        out[name] = _block(raw, side,
                           (block.get("timestamp") if isinstance(block, dict) else None) or nse_ts,
                           derived_from=extra)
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
    return dict(as_of=at.isoformat(), lists=lists, host=None, source=EXCHANGE,
                nse_ts=next((v.get("nse_ts") for side in lists.values()
                             for v in side.values() if v.get("nse_ts")), None))


# ---------------------------------------------------------------- fetching
def _note(transport, host, url, **detail):
    """Remember one attempt; the probe and the health block print these."""
    with _lock:
        _trace.append(dict(at=now_ist().strftime("%H:%M:%S"), transport=transport,
                           host=host, url=url, **detail))
        del _trace[:-40]


def fetch_trace(limit=6):
    with _lock:
        return list(_trace[-limit:])


def trace_text(limit=3):
    parts = []
    for item in fetch_trace(limit):
        what = item.get("error") or (f"HTTP {item['status']}" if item.get("status") else
                                     item.get("note") or "ok")
        parts.append(f"{item['transport']} {item['host'].split('//')[-1]} {item['url']}"
                     f" -> {what}")
    return "; ".join(parts) or "no attempt recorded"


def _session_for(transport, host, timeout=20):
    """A warm session per (transport, host): page primed, cookies kept."""
    key = (transport, host)
    session = _sessions.get(key)
    if session is not None:
        return session
    if transport == "curl_cffi":
        from curl_cffi import requests as browser
        session = browser.Session(impersonate="chrome")
    else:
        session = requests.Session()
        session.headers.update(UA)
    try:
        session.get(host + PAGE, timeout=timeout)     # cookie prime for the page
    except Exception as exc:
        _note(transport, host, PAGE, note=f"prime {type(exc).__name__}")
    _sessions[key] = session
    return session


def _drop_session(transport, host):
    _sessions.pop((transport, host), None)


def _urls(side):
    """The endpoint spellings NSE has served this data under."""
    index = INDEX[side]
    plain = "live-analysis-gainers" if side == "gainers" else "live-analysis-loosers"
    return [f"/api/live-analysis-variations?index={index}", f"/api/{plain}"]


def _payload_rows(payload):
    return any(rows(payload, key) for key in ("FOSec", "allSec")) or bool(candidate_lists(payload))


def fetch(side, timeout=12):
    """One list, first transport/host/endpoint that answers with rows.

    The ladder walks browsers first (curl_cffi keeps a real TLS fingerprint, the
    only thing some edges accept), then plain requests; for each it tries both
    hosts and both endpoint spellings. A transport-level failure (TLS reset, DNS)
    drops that host for the rest of the call instead of being retried: when NSE
    refuses a cloud range it refuses it every time.

    Never raises: every attempt lands in `_trace`, so a runner that is refused can
    say *why* instead of "unavailable".
    """
    if not fetch_enabled():
        _note("offline", "-", f"index={INDEX[side]}", note="M16_MOVERS_FETCH=0")
        return None, None
    for transport in ("curl_cffi", "requests"):
        if transport == "curl_cffi":
            try:
                import curl_cffi  # noqa: F401
            except Exception:
                continue
        for host in HOSTS:
            unreachable = False
            for url in _urls(side):
                discarding = False
                for _attempt in (1, 2):
                    try:
                        session = _session_for(transport, host)
                        response = session.get(host + url, timeout=timeout,
                                               headers={"Referer": host + PAGE, **UA})
                    except Exception as exc:
                        _note(transport, host, url,
                              error=f"{type(exc).__name__}: {exc}"[:100])
                        unreachable = True
                        break
                    if response.status_code != 200:
                        _note(transport, host, url, status=response.status_code)
                        if response.status_code in (401, 403, 429):
                            _drop_session(transport, host)   # stale cookies
                            discarding = True
                        break
                    try:
                        payload = response.json()
                    except ValueError:                       # 200 with an HTML body
                        _note(transport, host, url, status=200, note="not JSON")
                        _drop_session(transport, host)
                        break
                    if _payload_rows(payload):
                        _note(transport, host, url, status=200, note="ok")
                        return payload, f"{host} ({transport})"
                    _note(transport, host, url, status=200, note="unrecognised payload")
                    break
                if unreachable:
                    break
                if discarding:
                    continue
            # next host
    return None, None


def probe(side="gainers", timeout=4.0, deadline=12.0):
    """Can *this machine* reach the exchange's API at all? Bounded, never raises.

    One endpoint per host, one attempt, no retries and a wall-clock deadline: a
    pre-session check has to answer quickly, not exhaustively. Everything it tried
    lands in the fetch trace.
    """
    started = time.time()
    for transport in ("curl_cffi", "requests"):
        if transport == "curl_cffi":
            try:
                import curl_cffi  # noqa: F401
            except Exception:
                continue
        for host in HOSTS:
            if time.time() - started > deadline:
                return dict(ok=False, timeout=True, seconds=round(time.time() - started, 1),
                            trace=fetch_trace(2))
            url = _urls(side)[0]
            try:
                session = _session_for(transport, host, timeout=timeout)
                response = session.get(host + url, timeout=timeout,
                                       headers={"Referer": host + PAGE, **UA})
            except Exception as exc:
                _note(transport, host, url, error=f"{type(exc).__name__}: {exc}"[:100])
                continue
            if response.status_code != 200:
                _note(transport, host, url, status=response.status_code)
                continue
            try:
                payload = response.json()
            except ValueError:
                _note(transport, host, url, status=200, note="not JSON")
                continue
            if not _payload_rows(payload):
                _note(transport, host, url, status=200, note="unrecognised payload")
                continue
            _note(transport, host, url, status=200, note="ok")
            block = payload.get("allSec") if isinstance(payload.get("allSec"), dict) else {}
            return dict(ok=True, host=f"{host} ({transport})",
                        rows={key: len(rows(payload, key)) for key in ("FOSec", "allSec")},
                        nse_ts=(block or {}).get("timestamp"),
                        seconds=round(time.time() - started, 1), trace=fetch_trace(2))
    return dict(ok=False, seconds=round(time.time() - started, 1), trace=fetch_trace(3))


def describe_probe(result):
    """One readable line for a probe result (readiness log, workflow log)."""
    result = result or {}
    if result.get("ok"):
        counts = result.get("rows") or {}
        return (f"NSE movers reachable: {result.get('host')} "
                f"(FOSec {counts.get('FOSec', 0)} rows, allSec {counts.get('allSec', 0)} rows, "
                f"exchange stamp {result.get('nse_ts')}; own-bars fallback stays armed)")
    if result.get("timeout"):
        return "NSE movers unreachable before the deadline (own-bars fallback armed)"
    detail = "; ".join(
        f"{item.get('transport')} {str(item.get('host', '')).split('//')[-1]} {item.get('url')}"
        f" -> {item.get('error') or item.get('note') or item.get('status')}"
        for item in (result.get("trace") or []))
    return ("NSE movers unreachable"
            + (f": {detail}" if detail else " (no attempt recorded)")
            + " - alerts will say 'Movers (own bars)' and the alert path still works")


def refresh(at=None):
    """Fetch both lists and store them. Never raises; returns the snapshot."""
    global _snapshot
    payloads, host = {}, None
    for side in ("gainers", "losers"):
        payload, where = fetch(side)
        if payload:
            payloads[side] = payload
            host = where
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


# ---------------------------------------------------------------- the own-bars fallback
_EXTRA = None
_FNO = None


def _symbols_from(path):
    seen = set()
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or line.lower().startswith("symbol,"):
                    continue
                parts = [x.strip() for x in line.split(",")]
                if parts and parts[0]:
                    seen.add(parts[0].upper())
    except OSError:
        pass
    return seen


def _root():
    return os.path.dirname(os.path.abspath(__file__))


def extra_universe():
    """Names with no F&O contract (same file the runner splits trade tables with)."""
    global _EXTRA
    if _EXTRA is None:
        _EXTRA = _symbols_from(os.path.join(_root(), "m16_extra_universe.csv"))
    return _EXTRA


def fno_universe():
    """The F&O names the exchange publishes on its own `FOSec` list."""
    global _FNO
    if _FNO is None:
        _FNO = _symbols_from(os.path.join(_root(), "fno_universe.csv"))
    return _FNO


def group_of(symbol):
    return "NON-F&O" if str(symbol or "").strip().upper() in extra_universe() else "F&O"


def derive(quotes, at=None, top_n=TOP_N):
    """{symbol: (last, prev_close)} -> a movers snapshot ranked from our own bars.

    This is the M2 rule (rank the universe by % change against the previous close,
    top 20 each side), in the same shape as the exchange snapshot so every reader
    downstream keeps working. It is labelled `own-bars` everywhere: it is a
    reference, not the exchange's published list.
    """
    at = stamp(at or now_ist())
    changes = {}
    for symbol, pair in (quotes or {}).items():
        try:
            last, prev = float(pair[0]), float(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if not prev or prev <= 0 or last <= 0:
            continue
        changes[str(symbol).strip().upper()] = dict(last=last, prev=prev,
                                                    change=(last / prev - 1) * 100.0)
    if not changes:
        return None
    fno = fno_universe()

    def board(members, top):
        """The top-N gainers and top-N losers, ranked 1..N like the page.

        Same sign rule as the exchange lists: a gainer is up on the day, a loser
        is down. Top-20 of a falling market is not a gainers list.
        """
        out = {}
        rising = sorted(members, key=lambda s: -changes[s]["change"])
        falling = sorted(members, key=lambda s: changes[s]["change"])
        for side, ordered in (("gainers", [s for s in rising if changes[s]["change"] > 0]),
                              ("losers", [s for s in falling if changes[s]["change"] < 0])):
            picked = ordered[:top]
            listed = []
            for position, symbol in enumerate(picked, 1):
                value = changes[symbol]
                listed.append(dict(symbol=symbol, rank=position, series="EQ",
                                   ltp=round(value["last"], 2),
                                   prev_close=round(value["prev"], 2),
                                   per_change=round(value["change"], 2)))
            out[side] = dict(ranks={row["symbol"]: row["rank"] for row in listed},
                             changes={row["symbol"]: row["per_change"] for row in listed},
                             count=len(listed), rows=listed, published=len(listed),
                             non_eq=[], non_eq_ranks={}, excluded=[], nse_ts=None)
        return out

    everyone = sorted(changes)
    members = [symbol for symbol in everyone if symbol in fno] if fno else everyone
    # Non-F&O names cannot be judged against the exchange's whole-market
    # all-securities board: a curated, liquid extra almost never makes a
    # market-wide top-20 percentage-mover list. Keep that published board for
    # context, but also build a like-for-like reference from the scanned
    # non-F&O universe. The gate uses this reference first.
    extra = extra_universe()
    extras = [symbol for symbol in everyone if symbol in extra]
    views = {"F&O": board(members, top_n), "ALL": board(everyone, top_n),
             "NON-F&O": board(extras, top_n)}
    lists = {side: {cat: views[cat][side] for cat in ("F&O", "ALL", "NON-F&O")}
             for side in ("gainers", "losers")}
    return dict(as_of=at.isoformat(), host=None, source=OWN, derived=True, nse_ts=None,
                lists=lists, quotes=len(changes))


def note_quotes(quotes, at=None):
    """Install the own-bars fallback from the board refresh's own prices."""
    global _derived
    if not derived_enabled():
        return None
    snap = derive(quotes, at=at)
    if snap is None:
        return None
    with _lock:
        _derived = snap
    return snap


def derived_snapshot():
    with _lock:
        return _derived


def set_derived(value):
    """Tests and replay: install the fallback as if the board had just ranked it."""
    global _derived
    with _lock:
        _derived = value


def snapshot():
    with _lock:
        return _snapshot


def set_snapshot(value):
    """Tests and replay: install an exchange snapshot, dropping any fallback."""
    global _snapshot, _derived
    with _lock:
        _snapshot = value
        _derived = None


def _fresh(snap, at):
    if not snap:
        return False
    age = data_age(snap, None, at)
    return age is not None and age <= max_age_seconds()


def _complete(snap):
    """Both sides present. One side can fail on its own (NSE serves gainers and
    losers from separate calls), and half a picture must not win."""
    return all(side in ((snap or {}).get("lists") or {}) for side in ("gainers", "losers"))


def active(at=None):
    """What a line should be read from: the exchange when fresh, else own bars.

    Freshness wins over provenance: a 20-minute-old exchange list is less useful
    than a ranking built from the last candle, and both say which they are. A
    half-fetched exchange snapshot (one side missing) loses to a complete
    fallback rather than reporting "unavailable" for half the alerts.
    """
    at = stamp(at or now_ist())
    exchange = snapshot()
    derived = derived_snapshot() if derived_enabled() else None
    if _fresh(exchange, at) and _complete(exchange):
        return exchange
    if _fresh(derived, at) and _complete(derived):
        return derived
    if exchange and _complete(exchange):
        return exchange
    if derived and _complete(derived):
        return derived
    return exchange or derived


def _candidates():
    """Snapshots to answer one side from, best first: exchange, then own bars.

    A verdict is about one side, so the exchange is preferred even when only one
    of its sides arrived; the fallback covers the missing side. Each line is
    labelled with the source it actually used.
    """
    out = []
    for candidate in (snapshot(), derived_snapshot() if derived_enabled() else None):
        if candidate is not None and all(candidate is not item for item in out):
            out.append(candidate)
    return out


def health(at=None):
    at = stamp(at or now_ist())
    exchange = snapshot()
    derived = derived_snapshot() if derived_enabled() else None
    exchange_age = data_age(exchange, None, at) if exchange else None
    derived_age = data_age(derived, None, at) if derived else None
    source = (exchange or {}).get("source") if _fresh(exchange, at) else (
        (derived or {}).get("source") if _fresh(derived, at) else None)
    return dict(ok=source is not None, source=source,
                exchange=dict(fetched=bool(exchange),
                              age_seconds=None if exchange_age is None else round(exchange_age),
                              as_of=(exchange or {}).get("as_of"),
                              nse_ts=(exchange or {}).get("nse_ts"),
                              host=(exchange or {}).get("host"),
                              fresh=_fresh(exchange, at)),
                own_bars=dict(available=bool(derived),
                              enabled=derived_enabled(),
                              age_seconds=None if derived_age is None else round(derived_age),
                              as_of=(derived or {}).get("as_of"),
                              symbols=(derived or {}).get("quotes"),
                              fresh=_fresh(derived, at)),
                trace=fetch_trace(4),
                max_age_seconds=max_age_seconds(),
                # What the gate would do right now, and whether the own-bars
                # ranking exists in THIS process (a worker-process snapshot does
                # not count: every alert on 2026-12-01 said "unchecked" for that
                # reason until the board handed its prices back).
                gate=dict(mode=gate_mode() if enabled() else "off",
                          unavailable=unavailable_policy(), source=source_policy(),
                          enforceable=bool(_fresh(exchange, at) or _fresh(derived, at)),
                          own_bars_installed=derived is not None))


# ---------------------------------------------------------------- telemetry block
LISTS = ("gainers", "losers")
# Exchange boards plus the like-for-like non-F&O reference. Historical tape
# and PDF readers keep their own two-board schema; telemetry/audit use this
# full set so the extra-universe reference is visible.
CATS = ("F&O", "ALL", "NON-F&O")


def block(at=None):
    """The published and reference lists in force now, for one candle.

    Compact on purpose: it is appended to the candle trail every five minutes
    (four lists x 20 rows), and only the fields a reader needs later.
    """
    at = stamp(at or now_ist())
    snap = active(at)
    if not snap:
        return dict(status="unavailable", at=at.isoformat())
    age = data_age(snap, None, at)
    if age is None or age > max_age_seconds():
        return dict(status="stale", at=at.isoformat(), as_of=snap.get("as_of"),
                    source=snap.get("source"), nse_ts=snap.get("nse_ts"),
                    age_seconds=None if age is None else round(age))
    out = dict(status="OK", at=at.isoformat(), as_of=snap.get("as_of"),
               source=snap.get("source"), nse_ts=snap.get("nse_ts"),
               age_seconds=round(age))
    for cat in CATS:
        out[cat] = {}
        for side in LISTS:
            values = (snap.get("lists") or {}).get(side, {}).get(cat) or {}
            out[cat][side] = [{k: v for k, v in row.items() if v is not None}
                              for row in values.get("rows", [])]
    # The non-F&O reference is ranked from our own bars; the exchange never
    # publishes it. A fresh exchange snapshot must not blank it out of the
    # candle trail, or telemetry loses the only board the non-F&O gate uses.
    reference = derived_snapshot() if derived_enabled() else None
    if _fresh(reference, at):
        for side in LISTS:
            values = (reference.get("lists") or {}).get(side, {}).get("NON-F&O") or {}
            rows_ = values.get("rows") or []
            if rows_:
                out["NON-F&O"][side] = [{k: v for k, v in row.items() if v is not None}
                                        for row in rows_]
        out["non_fno_source"] = reference.get("source")
        out["non_fno_as_of"] = reference.get("as_of")
        out["non_fno_symbols"] = reference.get("quotes")
    return out


# ---------------------------------------------------------------- verdicts
def category(group):
    """Which board a group is checked against: the exchange F&O board or the
    like-for-like own-bars non-F&O reference. Never the market-wide allSec board.
    """
    return "F&O" if str(group or "").upper() in {"F&O", "FNO"} else "NON-F&O"


def verdict(symbol, side, group, at=None):
    """Where this stock stands on the list that matters for its side.

    status: OK       — the list (exchange or own bars) is fresh, answer definitive
            stale    — a list exists but is older than M16_MOVERS_MAX_AGE
            unavailable — no list at all

    F&O names always use the exchange's F&O board. Non-F&O names use the
    like-for-like own-bars NON-F&O reference built from the scanned non-F&O
    universe. They are never judged against the exchange's market-wide
    all-securities board: a liquid curated extra can be a top gainer in its own
    universe while being nowhere near the all-market top 20.
    """
    at = stamp(at or now_ist())
    symbol = str(symbol or "").strip().upper()
    want = SIDES.get(str(side or "").upper())
    cat = category(group)
    out = dict(status="unavailable", side=side, category=cat, list=want, source=None,
               on_list=None, rank=None, of=None, per_change=None, as_of=None, nse_ts=None)
    if not want:
        return out
    stale = None
    for snap in _candidates():
        is_own = snap.get("source") == OWN
        # F&O always uses the exchange's F&O board. Non-F&O uses only the
        # like-for-like own-bars reference; the exchange all-securities board
        # stays available as context but is not a valid entry gate.
        if cat == "F&O":
            cat_order = ("F&O",)
        elif is_own:
            cat_order = ("NON-F&O",)
        else:
            continue
        for wanted_cat in cat_order:
            block_ = (snap.get("lists") or {}).get(want, {}).get(wanted_cat)
            if not block_:
                continue
            age = data_age(snap, block_, at)
            if age is None or age > max_age_seconds():
                stale = stale or (snap, block_, age)
                continue
            out.update(status="OK", source=snap.get("source"), as_of=snap.get("as_of"),
                       category=wanted_cat, age_seconds=round(age), of=block_["count"],
                       published=block_.get("published"),
                       rank=block_["ranks"].get(symbol),
                       per_change=block_["changes"].get(symbol),
                       nse_ts=block_.get("nse_ts") or snap.get("nse_ts"),
                       non_eq=symbol in block_.get("non_eq", []),
                       non_eq_rank=block_.get("non_eq_ranks", {}).get(symbol))
            out["on_list"] = symbol in block_["ranks"]
            if cat == "NON-F&O" and not out["on_list"]:
                out["all_sec"] = _all_sec_context(snapshot(), want, symbol, at)
            return out
    if stale:
        snap, _block, age = stale
        out.update(status="stale", source=snap.get("source"), as_of=snap.get("as_of"),
                   nse_ts=snap.get("nse_ts"),
                   age_seconds=None if age is None else round(age))
    return out


def _all_sec_context(snap, side, symbol, at):
    """The exchange's market-wide row for this name, as context only.

    Historical reason: the gate used to check non-F&O names against `allSec`.
    On 2026-12-01 not one of 139 curated extras appeared on any of 45
    all-securities boards, so every extra was blocked even when it led its own
    universe. The board stays visible on the alert (it is a real published
    fact), but it can never turn a like-for-like miss into a pass.
    """
    if not snap or snap.get("source") != EXCHANGE:
        return None          # our own ranking is not the exchange's market-wide board
    block_ = (snap.get("lists") or {}).get(side, {}).get("ALL")
    if not block_:
        return None
    age = data_age(snap, block_, at)
    if age is None or age > max_age_seconds():
        return None
    rank = block_["ranks"].get(symbol)
    return dict(rank=rank, of=block_["count"], published=block_.get("published"),
                on_list=symbol in block_["ranks"],
                per_change=block_["changes"].get(symbol),
                non_eq=symbol in block_.get("non_eq", []),
                non_eq_rank=block_.get("non_eq_ranks", {}).get(symbol))


# ---------------------------------------------------------------- the gate
GATE_MODES = ("off", "advisory", "gate")


def gate_mode():
    """`M16_MOVERS_GATE`: off | advisory | gate. Default `gate` (2026-12-02).

    `off` keeps the old stamping-only behaviour; `advisory` records the decision
    and never suppresses; `gate` suppresses an entry whose stock is not on the
    list for its side.
    """
    value = str(os.getenv("M16_MOVERS_GATE", "gate")).strip().lower()
    return value if value in GATE_MODES else "gate"


def unavailable_policy():
    """`M16_MOVERS_GATE_UNAVAILABLE`: pass | block, for a stale or missing list.

    Default `block`: the alert contract is top-gainer/top-loser membership, so a
    missing or stale list must never invent a passing verdict. The old `pass`
    default silently disabled the gate whenever the exchange was unreachable.
    """
    return "pass" if str(os.getenv("M16_MOVERS_GATE_UNAVAILABLE", "block")).strip().lower() == "pass" else "block"


def source_policy():
    """`M16_MOVERS_GATE_SOURCE`: any | exchange. Default `any`.

    `any` accepts the own-bars ranking when the exchange's lists are unreachable
    (the M2 rule, labelled as such everywhere). `exchange` refuses to answer from
    our own bars, so the unavailable policy decides instead.
    """
    return "exchange" if str(os.getenv("M16_MOVERS_GATE_SOURCE", "any")).strip().lower() == "exchange" else "any"


def decision(symbol, side, group=None, at=None):
    """May this entry be delivered? The one place the movers gate is decided.

    action:
      off             — the gate is switched off; nothing was suppressed
      pass            — the stock is on the list for its side, definitively
      block           — it is not on that list
      pass_unchecked  — no usable list, and the policy is `pass`
      block_unchecked — no usable list, and the policy is `block`
      advisory        — the list says no, but the mode only annotates
    """
    mode = gate_mode() if enabled() else "off"
    value = verdict(symbol, side, group or group_of(symbol), at=at)
    out = dict(mode=mode, action="off", on_list=value.get("on_list"),
               rank=value.get("rank"), of=value.get("of"),
               list=value.get("list"), category=value.get("category"),
               source=value.get("source"), status=value.get("status"),
               unavailable_policy=unavailable_policy(), source_policy=source_policy(),
               reason="")
    if mode == "off":
        out["reason"] = "gate off"
        return out
    usable = value.get("status") == "OK"
    if usable and source_policy() == "exchange" and value.get("source") != EXCHANGE:
        usable = False
        out["reason"] = "own-bars only, and the gate asks for the exchange list"
    if not usable:
        blocked = unavailable_policy() == "block"
        out["action"] = "block_unchecked" if blocked else "pass_unchecked"
        out.setdefault("reason", "")
        out["reason"] = out["reason"] or (
            f"no usable {value.get('list') or 'movers'} list ({value.get('status')}); "
            f"policy {unavailable_policy()}")
        return out
    if value.get("on_list"):
        out["action"] = "pass"
        out["reason"] = f"rank {value.get('rank')} of {value.get('of')} on {value.get('list')} ({value.get('source')})"
        return out
    out["action"] = "advisory" if mode == "advisory" else "block"
    out["reason"] = (f"not on the {value.get('list')} list "
                     f"({value.get('source')}, {value.get('of')} rows); "
                     + ("annotated only" if mode == "advisory" else "entry suppressed"))
    return out


def line(value, at=None):
    """The one line an alert or an audit row carries. Empty when unchecked."""
    if not value:
        return ""
    derived = value.get("source") == OWN
    lead = "Movers (own bars)" if derived else "NSE movers"
    label = {"F&O": "F&O", "ALL": "all-securities",
             "NON-F&O": "non-F&O reference"}.get(value.get("category", "ALL"), "movers")
    what = {"gainers": "gainers", "losers": "losers"}.get(value.get("list"), "movers")
    when = ""
    if value.get("status") == "OK" and value.get("as_of"):
        when = f" at {stamp(value['as_of']).strftime('%H:%M')}"
    if value.get("status") == "OK":
        if value.get("non_eq"):
            where = (f"#{value['non_eq_rank']} of "
                     f"{value.get('published') or value.get('of') or TOP_N}")
            return (f"{lead}: {where} on the {label} {what} is a trade-for-trade row "
                    f"(BE/BZ), not a member")
        if value.get("on_list"):
            change = value.get("per_change")
            change = f", day {float(change):+.2f}%" if change is not None else ""
            return (f"{lead}: #{value.get('rank')} of {value.get('of')} {label} {what}"
                    f"{when}{change}")
        context = value.get("all_sec")
        # Say where the name stands on the exchange's market-wide board too:
        # it explains why a liquid extra that leads its own universe is still
        # not an all-market top-20 mover. Context, never a pass.
        note = ""
        if context and context.get("non_eq"):
            note = (f" (no. #{context['non_eq_rank']} on the all-securities {what} is a "
                    f"trade-for-trade row (BE/BZ), not a member; context only)")
        elif context:
            where = (f"#{context['rank']}" if context.get("rank")
                     else "not ranked")
            note = (f" (no. {where} on the all-securities {what}, context only)")
        return f"{lead}: not on the {label} {what} top-{value.get('of') or TOP_N}{when}{note}"
    if value.get("status") == "stale":
        minutes = max(1, round((value.get("age_seconds") or 0) / 60))
        return f"{lead}: unchecked (list {minutes} min old)"
    return "Movers: unchecked (no NSE list and no own-bars reference yet)"


def ranks_for(symbol, group, at=None):
    """The list position(s) for one telemetry cell, or empty when unverified.

    F&O cells read the exchange/own F&O board. Non-F&O cells read the
    like-for-like own-bars reference, including while a fresh exchange
    snapshot is the source for F&O cells. The exchange's market-wide
    all-securities cell is reported separately (`movers_all_*`) as context and
    never stands in for a non-F&O gate answer.
    """
    at = stamp(at or now_ist())
    symbol = str(symbol or "").upper()
    cat = category(group)
    for snap in _candidates():
        is_own = snap.get("source") == OWN
        wanted = ("F&O",) if cat == "F&O" else (("NON-F&O",) if is_own else ())
        for wanted_cat in wanted:
            out = {}
            for wanted_side, tag in (("gainers", "gain"), ("losers", "lose")):
                block_ = (snap.get("lists") or {}).get(wanted_side, {}).get(wanted_cat)
                if not block_:
                    continue
                age = data_age(snap, block_, at)
                if age is None or age > max_age_seconds():
                    continue
                rank = block_["ranks"].get(symbol)
                out[f"movers_{tag}_rank"] = rank or None
                out[f"movers_{tag}_of"] = block_["count"] if rank else None
            clean = {k: v for k, v in out.items() if v is not None}
            if clean:
                clean["movers_source"] = snap.get("source")
                if cat == "NON-F&O":
                    context = _all_sec_context(snapshot(), "gainers", symbol, at)
                    losing = _all_sec_context(snapshot(), "losers", symbol, at)
                    for side, tag, value in (("gainers", "gain", context),
                                             ("losers", "lose", losing)):
                        if value is None:
                            continue
                        clean[f"movers_all_{tag}_rank"] = value.get("rank")
                        clean[f"movers_all_{tag}_of"] = value.get("of") if value.get("rank") else None
                    clean = {k: v for k, v in clean.items() if v is not None}
                return clean
    return {}


# ---------------------------------------------------------------- background loop
def start(log=None, at=None):
    """Keep the snapshot fresh in a daemon thread. Idempotent, never raises."""
    global _thread
    if not enabled() or not fetch_enabled():
        return None
    with _lock:
        if _thread is not None and _thread.is_alive():
            return _thread
        stop_at = stamp(at or now_ist()).replace(hour=15, minute=35, second=0, microsecond=0)

        def loop():
            while now_ist() < stop_at:
                try:
                    snap = refresh()
                    if log:
                        if snap:
                            log("m16 movers: NSE " + json.dumps(
                                {side: {name: v["count"] for name, v in cats.items()}
                                 for side, cats in (snap.get("lists") or {}).items()},
                                default=str))
                        else:
                            log("m16 movers: NSE refused the lists — " + trace_text())
                except Exception as exc:
                    if log:
                        log(f"m16 movers: refresh failed ({type(exc).__name__}: {exc})")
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
        _sessions.clear()


def main(argv=None):
    """Probe the lists from wherever this runs.

        python m16_movers.py            # both lists, both categories
        python m16_movers.py MOTHERSON  # that symbol's verdict on each side
    """
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    snap = refresh()
    if not snap:
        print("NSE movers: no list reachable — every attempt:")
        for item in fetch_trace(40)[-8:]:
            print("  " + json.dumps(item, default=str))
        print("the alert path then falls back to its own bars (own-bars reference)")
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
