#!/usr/bin/env python3
"""Rebuild a full-day activity dump offline so a model change can be measured.

    python analysis/m16_day_dump.py 2026-11-30 /tmp/activity_M16_2026-11-30.txt [SYM ...]
    python analysis/m16_day_dump.py 2026-11-30 /tmp/timed.txt --timed   # time-ordered clocks

Runs `m16_runner.replay` (disk-only causal replay, no bot, no feed) over the whole
universe and writes the same text `m16_runner.finish` would have written, so
`analysis/m16_trade_split.py` and `analysis/m16_trade_table.py` can be run on it.
Use it to compare two model versions on identical bars: replay once, change the
model, replay again, diff the two trade CSVs. Nothing is sent anywhere.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.chdir(Path(__file__).resolve().parent.parent)

import pandas as pd  # noqa: E402

import m16_audit                     # noqa: E402
import m16_model as model            # noqa: E402
import m16_runner as R               # noqa: E402
import m16_transport                 # noqa: E402


def timed_state(day, symbols):
    """Same replay, but every candle is applied at its own close + 2 s.

    `replay` stamps every event with one end-of-day clock, so a trade list built
    from it cannot show a delivery delay. Here each symbol's closed candles are
    applied in global time order with the clock the live sweep would have had,
    which is what makes the `first alert (delay)` column meaningful.
    """
    end = pd.Timestamp(f"{day} 15:30", tz=model.IST)
    st = model.fresh_state(day)
    st["mode"] = "offline_replay_timed"
    timeline = []
    for sym in symbols:
        path = R.shared.L.HIST / f"{sym}.csv"
        if not path.exists():
            continue
        bars = R.normalize(pd.read_csv(path), day)
        if bars is None or bars.empty:
            continue
        cache = R.shared.symbol_history(sym, day)
        _, rows = R.analyze((sym, bars, cache, None, end))
        timeline.extend((row[0]["dt"], sym, row) for row in rows)
    for dt, sym, row in sorted(timeline, key=lambda item: (item[0], item[1])):
        R.apply(st, sym, [row], model.stamp(dt) + pd.Timedelta(minutes=5, seconds=2))
    R.expire_setups(st, end)
    return st


def main(argv):
    if not argv:
        raise SystemExit(__doc__.strip().splitlines()[2].strip())
    day, out = argv[0], Path(argv[1])
    timed = "--timed" in argv
    names = [a for a in argv[2:] if not a.startswith("--")] or None
    m16_transport.install()
    R.install_extra_universe()
    symbols = names or list(R.shared.L.SYMS)
    if timed:
        st = timed_state(day, symbols)
    else:
        st = R.replay(day, symbols)
        R.expire_setups(st, pd.Timestamp(f"{day} 15:30", tz=model.IST))
    text = "\n\n".join(name + "\n" + "\n".join(lines) for name, lines in m16_audit.sections(st))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    counts = {}
    for event in st.get("events", []):
        counts[event["kind"]] = counts.get(event["kind"], 0) + 1
    print(f"{out}  symbols={len(symbols)}  setups={len(st['setups'])}  events={len(st.get('events', []))}")
    print("  " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
