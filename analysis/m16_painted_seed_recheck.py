"""Re-derive the seeds for the three chart names that disagreed with the tape.

The 2026-12-24 tape stores ONE code per bar (`signal_audit`), because the runner
seeded from the scanner table cell. A chart paints every simultaneous label on
a bar - TRENT's 09:35 candle carries BUY-REVERSAL2 + BUY-REVERSAL3 + BUY-EX10 +
BUY-EX11 stacked - so the recorded label/bar could never match the chart.

`m16_runner.analyze` now returns the painted set (`scan_labels`) with each bar
and `apply` seeds every label in it. This script replays the recorded candles
through that path twice:

  as recorded   the tape's own single label per bar (the old behaviour)
  chart labels  the same bars, with the chart's label set on the chart's bar

Same candles, same EMAs, same state machine - only the seeding differs, so the
before/after lines are exactly the label/bar defect and its fix. Nothing here
is a trade report: it answers "which setup, on which candle, and how did it end"
for the names whose labels disagreed.

    python3 analysis/m16_painted_seed_recheck.py
    python3 analysis/m16_painted_seed_recheck.py --state state16.json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import m16_model as model          # noqa: E402
import m16_runner as R             # noqa: E402

# Labels read off the 2026-12-26 screenshots of the app's chart for the
# 2026-12-24 session. The bar is the candle the label stack is drawn on, read
# from the chart's own axis (a phone screenshot cannot resolve the candle more
# precisely than the 5-minute grid it is drawn on).
CHART = {
    "TRENT": ("09:35", ["BUY-REVERSAL2", "BUY-REVERSAL3", "BUY-EX10", "BUY-EX11"]),
    "NESTLEIND": ("09:20", ["SELL-EX5"]),
    "INDUSINDBK": ("10:15", ["BUY-REVERSAL3", "BUY-EX12"]),
}
CODE = {name: code for code, name in R.scanner.SCAN_CODE_NAME.items()}


def tape(state):
    """Per symbol: the recorded label rows and the recorded bars, in order."""
    labels = {}
    for row in state.get("signal_audit") or []:
        labels.setdefault(row["symbol"], {}).setdefault(row["bar"], []).append(
            (int(row["code"]), str(row.get("signal") or "")))
    return labels


def context(bars, iso):
    """The last 24 recorded candles ending at `iso`, as the runner passes it."""
    keys = sorted(k for k in bars if k <= iso)[-24:]
    return pd.DataFrame([dict(bars[k], dt=bars[k].get("dt", k)) for k in keys]).to_dict("list")


def replay(state, symbol, painted_bar=None, painted_labels=()):
    bars = state["audit_bars"][symbol]
    recorded = tape(state).get(symbol, {})
    st = model.fresh_state(state["date"])
    for iso in sorted(bars):
        labels = recorded.get(iso, [])
        if painted_bar and iso.startswith(state["date"] + "T" + painted_bar):
            labels = [(CODE[n], n) for n in painted_labels]
            row = (dict(bars[iso]), labels[0][0], labels[0][1], context(bars, iso), labels)
        elif labels:
            row = (dict(bars[iso]), labels[0][0], labels[0][1], context(bars, iso))
        else:
            row = (dict(bars[iso]), None, "", context(bars, iso))
        now = model.stamp(iso) + pd.Timedelta(minutes=5, seconds=1)
        R.apply(st, symbol, [row], now)
    return st


def lines(st, symbol):
    out = []
    for setup in st["setups"].values():
        if setup["symbol"] != symbol:
            continue
        reason = setup.get("invalid_reason") or setup.get("direct_kind") or "-"
        out.append(f"{setup['side']:4s} {setup['signal']:14s} seed "
                   f"{setup['signal_bar'][11:16]}  {setup['phase']:9s} {reason}")
    return sorted(out) or ["(no setup at all)"]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state", default="state16.json")
    args = ap.parse_args()
    state = json.loads(pathlib.Path(args.state).read_text())
    print(f"tape {args.state}  session {state['date']}")
    for symbol, (bar, painted) in CHART.items():
        if symbol not in state.get("audit_bars", {}):
            print(f"\n{symbol}: not in the tape")
            continue
        print(f"\n{symbol}   chart paints {', '.join(painted)} on the {bar} candle")
        print("  as recorded:")
        for line in lines(replay(state, symbol), symbol):
            print("    " + line)
        # A phone screenshot pins the label stack to the 5-minute grid but not
        # to the candle: show the +/-1 candle neighbourhood so no single guess
        # is presented as the answer.
        stamp = pd.Timestamp(f"{state['date']} {bar}", tz=model.IST)
        for shift in (-5, 0, 5):
            when = (stamp + pd.Timedelta(minutes=shift)).strftime("%H:%M")
            if when < "09:15" or when > "11:00":
                continue
            print(f"  chart labels seeded on {when}"
                  f"{'  (screenshot bar)' if shift == 0 else ''}:")
            for line in lines(replay(state, symbol, when, painted), symbol):
                print("    " + line)


if __name__ == "__main__":
    main()
