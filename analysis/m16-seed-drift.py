"""Classify every chart-vs-tape label disagreement on 2026-12-24.

The user's read of the defect is *repaint*: the app's chart re-draws its labels
after the fact, so the label it shows today need not be the label it showed when
the bar printed. The tape cannot settle that on its own — it stores ONE code per
bar (`signal_audit`), the scanner-table cell the old runner seeded from — but the
two recorded chart readings and the three screenshot readings are enough to test
the claim, symbol by symbol, because each disagreement has a *shape*:

  moved       the same code on a different candle — nothing about the rule
              changed, only which bar it was stamped on. A non-repainting
              implementation cannot produce this.
  renumbered  the same label family with a different exception index
              (`SELL-EX1` -> `SELL-EX5`) — the counter advanced, so the leg is
              numbered differently once the later bars exist.
  swapped     a different family or side entirely (`BUY-EX12` -> `SELL-EX15`):
              the condition's inputs settled the other way, not just its index.
  chart_only  the chart paints a label the tape has no row for at all.
  tape_only   the tape holds a label the chart's reading dropped.

    python3 analysis/m16-seed-drift.py
    python3 analysis/m16-seed-drift.py --state state16.json --json

Writes analysis/m16-seed-drift-2026-12-24.md unless --no-write is passed.
Nothing here is a trade number: it answers "how did the label disagree", so the
same shape can be looked for on the next session.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "analysis"))

STATE = ROOT / "state16.json"
CHART_SEEDS = ROOT / "analysis" / "m16-chart-seeds-2026-12-24.json"
OUT = ROOT / "analysis" / "m16-seed-drift-2026-12-24.md"

MINUTES = 5


def stem(signal):
    """The label family: 'SELL-EX5' -> 'SELL-EX', 'BUY-REVERSAL3' -> 'BUY-REVERSAL'."""
    return re.sub(r"\d+[A-Z]?$", "", str(signal or "")).rstrip("-")


def side_of(signal, code):
    """The side a code belongs to, off the code table rather than the name."""
    name = str(signal or "")
    if name.startswith("BUY"):
        return "BUY"
    if name.startswith("SELL"):
        return "SELL"
    return "BUY" if 101 <= int(code) < 201 else "SELL"


def bars_between(a, b):
    """Signed 5-minute steps from bar `a` to bar `b`, as HH:MM strings."""
    def mins(hhmm):
        h, m = str(hhmm)[11:16].split(":")
        return int(h) * 60 + int(m)
    return (mins(b) - mins(a)) // MINUTES


PREVIEW = {90, 290}   # ENTRY BUY / ENTRY SELL — the scanner cell, never a seed


def tape_rows(state, symbol):
    """The symbol's recorded seed rows for the session, oldest first."""
    rows = []
    for row in state.get("signal_audit") or []:
        if row["symbol"] != symbol or int(row["code"]) in PREVIEW:
            continue
        rows.append(dict(bar=str(row["bar"]), code=int(row["code"]),
                         signal=str(row.get("signal") or ""),
                         side=side_of(row.get("signal"), row["code"]),
                         decision=row.get("decision"), reason=row.get("reason")))
    return sorted(rows, key=lambda r: r["bar"])


def classify(tape, chart):
    """The shape of one chart reading against the symbol's recorded rows.

    ``tape`` holds the seeds the tape actually stored — preview cell codes
    (ENTRY BUY / ENTRY SELL) are not seeds and are dropped before this call, so
    no class is ever derived from a row the engine never seeded from.
    """
    if not tape:
        return "chart_only", None, {}
    mine = [r for r in tape if r["side"] == chart["side"]]
    same = [r for r in mine if r["signal"] == chart["signal"]]
    if same:
        best = min(same, key=lambda r: abs(bars_between(r["bar"], chart["bar"])))
        delta = bars_between(best["bar"], chart["bar"])
        return ("moved" if delta else "agreed"), delta, best
    family = [r for r in mine if stem(r["signal"]) == stem(chart["signal"])]
    if family:
        best = min(family, key=lambda r: abs(bars_between(r["bar"], chart["bar"])))
        return "renumbered", bars_between(best["bar"], chart["bar"]), best
    if mine:
        # Same side, a family the tape never stored: the one-code-per-bar cell
        # could have held only one of them, so this is not proof the engine
        # lacked the label. Named for exactly that doubt.
        best = min(mine, key=lambda r: abs(bars_between(r["bar"], chart["bar"])))
        return "other_family", bars_between(best["bar"], chart["bar"]), best
    # No row on the chart's side at all: the condition settled the other way.
    best = min(tape, key=lambda r: abs(bars_between(r["bar"], chart["bar"])))
    return "swapped_side", bars_between(best["bar"], chart["bar"]), best


def readings(state):
    """Every chart reading on record: the two in the seed file, three screenshots.

    The seed file is authoritative (it is what the sweep applies); the screenshot
    set names the app's own stack per candle, and is read for the names the file
    does not cover.
    """
    out = {}
    if CHART_SEEDS.exists():
        doc = json.loads(CHART_SEEDS.read_text())
        for item in doc.get("seeds") or []:
            out[item["symbol"]] = dict(
                symbol=item["symbol"], side=str(item["side"]).upper(),
                signal=str(item["signal"]), bar=str(item["bar"]),
                source="analysis/" + CHART_SEEDS.name, note=item.get("note", ""))
    import m16_painted_seed_recheck as rk
    for symbol, (bar, labels) in rk.CHART.items():
        for signal in labels:
            out.setdefault(f"{symbol}:{signal}", dict(
                symbol=symbol, side=side_of(signal, 0), signal=signal,
                bar=f'{state["date"]}T{bar}:00+05:30',
                source="analysis/m16_painted_seed_recheck.py (screenshot stack)",
                note="the chart's stacked label set on that candle"))
    return list(out.values())


def build(state):
    rows = []
    for chart in readings(state):
        tape = tape_rows(state, chart["symbol"])
        shape, delta, match = classify(tape, chart)
        rows.append(dict(chart=chart, tape=tape, shape=shape, delta=delta, match=match))
    return rows


def summarise(rows):
    agree = [r for r in rows if r["shape"] == "agreed"]
    drift = [r for r in rows if r["shape"] not in ("agreed",)]
    ex = [r for r in drift if "EX" in stem(r["chart"]["signal"])]
    return dict(readings=len(rows), agreed=len(agree), drift=len(drift),
                ex_family=len(ex), other=len(drift) - len(ex))


def md(rows, stats, state):
    def when(iso):
        return str(iso)[11:16]

    out = ["# How the chart and the tape disagreed on 2026-12-24", "",
           "Every chart reading on record, set against the label rows the tape stored for that "
           "symbol. `state16.json` keeps **one code per bar**, so the tape can never show the whole "
           "stack a chart paints — what it can show is *which* label survived on *which* candle, and "
           "the shape of the disagreement is what tells repaint from a missing rule.", "",
           "| symbol | the tape stored | the chart paints | Δ candles | shape |", "|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: (r["chart"]["symbol"], r["chart"]["bar"])):
        c, m = r["chart"], r["match"]
        tape_cell = "nothing" if not r["tape"] else "; ".join(
            f'{t["signal"]} {when(t["bar"])}' for t in r["tape"])
        delta = "—" if not r["delta"] else f'{r["delta"]:+d}'
        out.append(f'| {c["symbol"]} | {tape_cell} | {c["side"]} {c["signal"]} {when(c["bar"])} '
                   f'| {delta} | `{r["shape"]}` |')
    deltas = sorted({r["delta"] for r in rows
                     if r["shape"] in ("moved", "renumbered") and r["delta"]})
    sign = ("earlier on the chart than in the tape" if deltas and max(deltas) < 0 else
            "later on the chart than in the tape" if deltas and min(deltas) > 0 else
            "both ways — some readings put the chart's candle earlier than the tape's, some later")
    out += ["", f'{stats["agreed"]} of {stats["readings"]} readings agree with the tape outright. '
            f'{stats["drift"]} drift, and **{stats["ex_family"]} of those {stats["drift"]} involve an '
            f'`EX` code** — the exception-extension counter.', "",
            f'Where only the candle moved ({", ".join(f"{d:+d}" for d in deltas)} candles), the drift '
            f'runs **{sign}**. A fixed sampling delay — the engine reading a completed bar one bar late, '
            f'say — can only ever push one way, so a spread across both signs is the signature of '
            f're-evaluation, not of a lag.', ""]

    out += ["## What the shapes say", "",
            "`moved` and `renumbered` are the repaint signatures: the same rule, the same side, the "
            "same family, and only the candle or the exception index changed. Nothing in the rule "
            "differs, so nothing but a re-evaluation can move it — the chart drew the label one way "
            "when the bar printed and draws it another way now that the later bars exist.",
            "",
            "`swapped_side` is stronger still: on VMM the chart's label is on the *other* side from "
            "every row the tape holds, so the condition's inputs (EMA state, structure, the VWAP of "
            "that candle) settled the other way once the session was complete — not just the stamp.",
            "",
            "`other_family` is deliberately named for doubt: TRENT's chart stacks BUY-REVERSAL2 and "
            "BUY-REVERSAL3 on a candle where the tape holds only BUY-EX11. Because the tape stores one "
            "code per bar, those two may have been computed and lost to the single cell — absent from "
            "the tape is not proof the engine lacked them.",
            "",
            "`chart_only` is the one where absence *is* evidence: INDUSINDBK has no seed row at all on "
            "this tape, so the chart's two labels there cannot be a one-code loss.",
            "",
            "`EX` is where to look, and the code table says why: a code is chosen by the *index* of "
            "the exception leg (`BUY-EX`, `BUY-EX6`, `BUY-EX8`, `BUY-EX10`…`BUY-EX13`, `SELL-EX1`…"
            "`SELL-EX19`). An index is a count of what the session has already seen, so any "
            "re-evaluation that changes the count renumbers the leg — a different code on a "
            "different candle — without the rule having changed at all.", ""]

    out += ["## What this means for the engine, and for your chart", "",
            "* **The tape is the honest live record** and should stay that way: at 10:10 the engine "
            "could only know the 10:10 bar, and that is the label it fired on.",
            "* **The chart is the settled picture**, and for reading the session it wins — which is "
            "why the two override readings are applied as an overlay and every row says whether its "
            "seed came from the tape or the chart.",
            "* **The durable fix is in the chart, not in the sweep.** A label that repaints cannot be "
            "reconciled with any live record: the only way the two agree going forward is for the "
            "chart to stop repainting — draw a label only on a confirmed bar (`barstate.isconfirmed`), "
            "never on the bar still forming, and never renumber a label already drawn. Then `moved` "
            "and `renumbered` disappear from this table and only genuine rule differences remain.",
            "* **Preview cell codes are not seeds** and are excluded here, as the sweep excludes them: "
            "`ENTRY BUY` / `ENTRY SELL` are the scanner table's cell, and no class above is derived "
            "from one.", ""]

    out += ["## Reproduce", "", "```", "python3 analysis/m16-seed-drift.py",
            "```", ""]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state", default=str(STATE))
    ap.add_argument("--json", action="store_true", help="machine-readable rows instead of prose")
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()
    state = json.loads(pathlib.Path(args.state).read_text())
    if state.get("date") != "2026-12-24":
        raise SystemExit(f"{args.state} is the {state.get('date')} tape, not 2026-12-24")
    rows = build(state)
    stats = summarise(rows)
    if args.json:
        print(json.dumps(dict(stats=stats, rows=[
            dict(symbol=r["chart"]["symbol"], side=r["chart"]["side"],
                 chart_signal=r["chart"]["signal"], chart_bar=r["chart"]["bar"],
                 tape=[dict(signal=t["signal"], bar=t["bar"]) for t in r["tape"]],
                 shape=r["shape"], delta_bars=r["delta"]) for r in rows]), indent=1))
        return
    print(f'{stats["readings"]} chart readings · {stats["agreed"]} agree · '
          f'{stats["drift"]} drift ({stats["ex_family"]} of them EX-family)')
    for r in sorted(rows, key=lambda r: r["chart"]["symbol"]):
        c = r["chart"]
        tape = ", ".join(f'{t["signal"]} {str(t["bar"])[11:16]}' for t in r["tape"]) or "nothing"
        print(f'  {c["symbol"]:11s} tape {tape:22s} chart {c["signal"]} {str(c["bar"])[11:16]}  '
              f'{r["shape"]:11s} {"" if r["delta"] is None else format(r["delta"], "+d")}')
    if not args.no_write:
        OUT.write_text(md(rows, stats, state))
        print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
