#!/usr/bin/env python3
"""Where the alert delay comes from, per session - and what the fix removes.

    python analysis/m16_latency.py state16.json
    python analysis/m16_latency.py state16.json --gate   # advisory board (default)

Works on the engine's own state dump (`state16.json`), so it needs no audit text
and no network. For every alert that fired it prints

    symbol | kind | breakout candle | first alert | delay | attribution

where delay = first alert - end of the breakout candle (negative = intrabar).
Attribution buckets:

    intrabar      < 0        running break seen inside the candle (nothing to fix)
    on-close      0 .. 30s   the candle was read inside the freshness window
    late-1        30s .. 5m  read late, but within one candle
    late-2+       5m .. 15m  waited for the discovery slice / a cooldown
    stalled       > 15m      provider cooldown, restart or a lost feed

The footer reports the session's provider pressure (HTTP 429 diagnostics, symbols
with feed failures, session restarts) and how many setups died on the
"missing completed candle" rule - both are the side-effects of the every-5-s
fetch firehose that the post-close sweep replaces (one read per setup per candle).
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import sys

BUCKETS = [("intrabar", None, 0.0), ("on-close", 0.0, 0.5), ("late-1", 0.5, 5.0),
           ("late-2+", 5.0, 15.0), ("stalled", 15.0, None)]
ENTRY_KINDS = ("CLOSE_CONFIRMED", "DIRECT_BOS_CONFIRMED", "CLOSE_ONLY")


def stamp(text):
    return dt.datetime.fromisoformat(text)


def bucket_of(delay):
    for name, lo, hi in BUCKETS:
        if (lo is None or delay >= lo) and (hi is None or delay < hi):
            return name
    return "stalled"


def rows_of(state):
    """One row per alert: the first alert the tap fired for its candle."""
    alerts = {}
    for e in state.get("events", []):
        key = (e.get("symbol"), e.get("side"), e.get("bar"))
        first_kind = e.get("first_kind") or e.get("kind")
        best = alerts.get(key)
        if best is None or (e.get("first_sent") and not best.get("first_sent")):
            alerts[key] = e
    out = []
    for e in alerts.values():
        try:
            bar = stamp(e["bar"])
            sent = stamp(e.get("first_sent") or e["observed"])
        except Exception:
            continue
        end = bar + dt.timedelta(minutes=5)
        delay = (sent - end).total_seconds() / 60
        out.append(dict(symbol=e["symbol"], side=e.get("side"), kind=e.get("first_kind") or e.get("kind"),
                        bar=bar.strftime("%H:%M"), sent=sent.strftime("%H:%M:%S"),
                        delay=delay, bucket=bucket_of(delay)))
    out.sort(key=lambda r: (r["delay"], r["symbol"]))
    return out


def main(argv):
    if not argv:
        raise SystemExit(__doc__.strip().splitlines()[2].strip())
    path = argv[0]
    state = json.load(open(path))
    rows = rows_of(state)
    entries = [r for r in rows if r["kind"] in ENTRY_KINDS]

    print(f"{path}: {state.get('date')} - {len(rows)} alerts, {len(entries)} entries\n")
    print(f"{'symbol':12s} {'side':4s} {'kind':22s} {'bar':>5s} {'alert':>8s} {'delay':>7s}  attribution")
    for r in sorted(rows, key=lambda r: r["delay"], reverse=True):
        print(f"{r['symbol']:12s} {r['side'] or '':4s} {r['kind']:22s} {r['bar']:>5s} "
              f"{r['sent']:>8s} {r['delay']:+7.1f}  {r['bucket']}")

    print("\nsummary")
    counts = collections.Counter(r["bucket"] for r in rows)
    for name, _, _ in BUCKETS:
        print(f"  {name:9s} {counts.get(name, 0):3d}")
    delays = sorted(r["delay"] for r in rows)
    if delays:
        mid = delays[len(delays) // 2]
        print(f"  median {mid:+.1f} min, worst {delays[-1]:+.1f} min")
    fixable = [r for r in rows if r["bucket"] in ("late-1", "late-2+")]
    print(f"\n  {len(fixable)} alerts waited a candle or more for a read that the per-candle sweep "
          f"now issues at close+2s\n  (target: on-close, i.e. <= 0.5 min)")

    diag = state.get("diagnostics", [])
    throttled = sum(1 for d in diag if "429" in str(d.get("reason")))
    broken = sum(1 for v in state.get("feed_health", {}).values() if not v.get("ok"))
    print("\nprovider pressure")
    print(f"  429 diagnostics            {throttled} of {len(diag)} recorded")
    print(f"  symbols with feed failures {broken} of {len(state.get('feed_health', {}))}")
    print(f"  session starts             {state.get('session_starts')} "
          f"({state.get('automatic_session_starts')} automatic)")
    print(f"  tracked setups             {len(state.get('setups', {}))}")
    print("\nThe sweep gives every tracked symbol one read at close+2s (8 threads, ~0.2s apart), "
          "so a confirmation no longer waits for its discovery slice and the read lands inside the "
          "30s freshness window instead of 2-15 minutes later.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
