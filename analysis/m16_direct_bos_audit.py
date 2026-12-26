#!/usr/bin/env python3
"""Why the FIRST direct BOS is missed: instrument `direct_original_bos` per seed.

    python analysis/m16_direct_bos_audit.py 2026-11-30 BDL HAL MAZDOCK MOTHERSON PARAS
    python analysis/m16_direct_bos_audit.py 2026-11-30 --all

For every seed the engine produced that day it replays the real search
(`m16_model.direct_original_bos`) over the real 5-minute bars and reports, per
candidate pattern start, how far the reconstructed state machine got:

    seed        the candidate's own seed bar and phase
    armed       no candidate pullback qualified before the signal candle
    not-conf    a candidate armed, but the original signal candle did not confirm
    FIRED       the original label closed beyond its own reconstructed BOS

That is the difference between "alert on the first break" and "alert on the next
higher peak", which is what the user's annotated charts show: BDL 1,101.00 missed
then 1,113.95, HAL 5,170.22 then 5,232.20, MAZDOCK 1,906.90 then 1,924.00,
MOTHERSON 163.16 then 164.44, PARAS 1,345.26 then 1,378.00.
"""
from __future__ import annotations

import os
import sys
from collections import Counter

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import m16_model as model           # noqa: E402
import m16_runner as R              # noqa: E402
import m16_transport                # noqa: E402


def bars_for(symbol, day):
    path = R.shared.L.HIST / f"{symbol}.csv"
    if not path.exists():
        return None
    bars = R.normalize(pd.read_csv(path), day)
    return None if bars is None or bars.empty else bars


def seeds_of(symbol, day):
    bars = bars_for(symbol, day)
    if bars is None:
        return [], None
    cache = R.shared.symbol_history(symbol, day)
    end = pd.Timestamp(f"{day} 15:30", tz=model.IST)
    _, rows = R.analyze((symbol, bars, cache, None, end))
    # A bar can carry several simultaneous chart labels; keep every row that
    # seeds at least one of them (R.row_labels holds the painted set).
    return [r for r in rows if R.row_labels(r)], bars


def run_seed(symbol, day, row):
    """Replicate apply(): seed, then the direct-BOS search, with a trace."""
    bar, code, name, context = row[0], row[1], row[2], row[3]
    st = model.fresh_state(day)
    ctx = pd.DataFrame(context)
    key = model.seed(st, symbol, code, name, bar, ctx)
    setup = st["setups"].get(key)
    trace = []

    def closed_spy(state, sym, b, now, max_lag=30):
        before = {k: s.get("phase") for k, s in state["setups"].items()}
        model.__dict__["_closed_bar_real"](state, sym, b, now, max_lag)
        for k, s in state["setups"].items():
            if before.get(k) != s.get("phase"):
                trace.append((model.stamp(b["dt"]).strftime("%H:%M"), before.get(k), s.get("phase"),
                              s.get("invalid_reason") or "", s.get("bos")))

    fired = False
    if setup is not None:
        now = model.stamp(bar["dt"]) + pd.Timedelta(minutes=5, seconds=5)
        original = model.closed_bar
        model.closed_bar = closed_spy
        try:
            fired = model.direct_original_bos(st, key, bar, ctx, now, 30)
        finally:
            model.closed_bar = original
    return setup, fired, trace


def main(argv):
    if not argv:
        raise SystemExit(__doc__.strip().splitlines()[2].strip())
    day = argv[0]
    names = [a for a in argv[1:] if not a.startswith("--")]
    if "--all" in argv or not names:
        names = sorted({s["symbol"] for s in model.fresh_state(day).get("setups", {}).values()}) or None
    if not names:
        names = sorted(p.stem for p in (R.shared.L.HIST).glob("*.csv"))
    m16_transport.install()
    model.__dict__["_closed_bar_real"] = model.closed_bar

    totals = Counter()
    missed_examples = []
    for symbol in names:
        rows, bars = seeds_of(symbol, day)
        if not rows:
            continue
        for row in rows:
            setup, fired, trace = run_seed(symbol, day, row)
            if setup is None:
                continue
            bar = row[0]
            stamp = model.stamp(bar["dt"]).strftime("%H:%M")
            totals["seeds"] += 1
            if setup.get("phase") == "invalid":
                totals["seed-invalid"] += 1
                continue
            if fired:
                totals["fired"] += 1
                if symbol in names[:25]:
                    print(f"{symbol:12s} {stamp} seed {setup['signal_price']:.2f} {setup['signal']:10s} "
                          f"-> DIRECT_BOS_CONFIRMED (BOS {setup.get('bos'):.2f})")
                continue
            totals["missed"] += 1
            armed = [t for t in trace if t[2] == "armed"]
            confirmed = [t for t in trace if t[2] == "confirmed"]
            if confirmed:
                why = "armed+confirmed but not the original candle"
            elif armed:
                last = armed[-1]
                why = f"armed at {last[0]} (BOS {last[4]:.2f}) but the signal close {setup['signal_price']:.2f} did not clear it"
            else:
                phases = Counter(t[2] for t in trace)
                why = "no candidate ever armed (" + ", ".join(f"{k} {v}" for k, v in phases.most_common(3)) + ")"
            if len(missed_examples) < 12:
                missed_examples.append((symbol, stamp, setup["signal_price"], why))
            print(f"{symbol:12s} {stamp} seed {setup['signal_price']:>9.2f} {setup['signal']:10s} "
                  f"-> MISSED: {why}")

    print("\nsummary")
    print(f"  seeds            {totals['seeds']}")
    print(f"  direct fired     {totals['fired']}")
    print(f"  missed           {totals['missed']}")
    print(f"  seed invalid     {totals['seed-invalid']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
