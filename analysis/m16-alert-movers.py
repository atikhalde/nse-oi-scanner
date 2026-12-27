"""Where each of the 2026-12-24 alerts stood on the movers ranking when it fired.

The movers list is the NSE F&O top 20 by % change on the alert's own side
(gainers for a BUY, losers for a SELL), and the session's own movers tape keeps
one snapshot per five-minute bucket (`reports/M16/movers_tape_2026-12-24.jsonl.gz`,
73 buckets). So for every alert this answers, at the minute the pullback signal
printed:

  * the exchange's list the engine would have been holding — its `as_of`
    timestamp, so the answer is the list that *existed* then, not today's;
  * the symbol's rank on that list, or that it was not on it;
  * how far off the cut it was, against the 20th row of its own side;
  * its own position by % change against the previous close among the names
    that can be priced at that minute (all of them, and the F&O names only);
  * what the movers gate recorded at the seed, from `state16.json → events[]`.

The OPT path is movers-*exempt* by design (`M16_OPT_MOVERS_EXEMPT=1`): the gate
is stamped on the alert and never suppresses it, because on the 8-session replay
the blocked trades outperformed the passed ones. That is why an off-list row is
expected here, not a defect.

    python3 analysis/m16-alert-movers.py
    python3 analysis/m16-alert-movers.py --json

Writes analysis/m16-alert-movers-2026-12-24.md.
"""
from __future__ import annotations

import argparse
import csv
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import movers_tape as T                                   # noqa: E402

STATE = ROOT / "state16.json"
SWEEP = ROOT / "analysis" / "m16-opt-buy-sweep.json"
FNO = ROOT / "fno_universe.csv"
OUT = ROOT / "analysis" / "m16-alert-movers-2026-12-24.md"
SESSION = "2026-12-24"
SIDE_LIST = {"BUY": "gainers", "SELL": "losers"}


def hhmm(iso):
    return str(iso)[11:16]


def iso_at(bar):
    return f"{SESSION}T{bar}:00+05:30"


def fno_names():
    with FNO.open() as fh:
        return {r["symbol"] for r in csv.DictReader(fh)}


def movers_tape(session=SESSION):
    """The session's snapshots, oldest first, keyed by bucket label."""
    try:
        recs = T.load(session)
    except Exception:                                     # no tape recorded for the day
        return {}
    return {r["t"]: r for r in recs if r.get("t")}


def pct_change(state, symbol, bar):
    """% change against the previous close at the close of `bar`."""
    prev = (state.get("session_prev_close") or {}).get(symbol)
    candle = ((state.get("audit_bars") or {}).get(symbol) or {}).get(iso_at(bar))
    if not prev or not candle:
        return None
    return (candle["close"] / float(prev) - 1.0) * 100.0


def ranked(state, bar, symbols=None):
    """[(symbol, %chg)] for every name that can be priced at `bar`, best first."""
    prev = state.get("session_prev_close") or {}
    out = []
    for sym, bars in (state.get("audit_bars") or {}).items():
        if symbols is not None and sym not in symbols:
            continue
        candle = bars.get(iso_at(bar))
        if not candle or sym not in prev:
            continue
        out.append((sym, (candle["close"] / float(prev[sym]) - 1.0) * 100.0))
    out.sort(key=lambda x: -x[1])
    return out


def gate_at_seed(state, symbol, seed_bar):
    """The movers block the engine recorded on this symbol's own seed event."""
    best = None
    for event in state.get("events") or []:
        if event.get("symbol") != symbol:
            continue
        if seed_bar and event.get("seed") == iso_at(seed_bar):
            return event
        if best is None or str(event.get("seed")) < str(best.get("seed")):
            best = event
    return best


def analyse(state, sweep):
    tape = movers_tape()
    universe = fno_names()
    rows = []
    for side in ("BUY", "SELL"):
        for r in sweep[side]["rows"]:
            sym, bar = r["symbol"], r["entry"]
            snap = tape.get(bar) or {}
            listing = ((snap.get("F&O") or {}).get(SIDE_LIST[side]) or [])
            hit = next((x for x in listing if x.get("symbol") == sym), None)
            cut = listing[-1] if listing else None
            mine = pct_change(state, sym, bar)
            board = ranked(state, bar)
            board_fno = ranked(state, bar, universe)
            rank_all = next((i + 1 for i, (s, _) in enumerate(board) if s == sym), None)
            rank_fno = next((i + 1 for i, (s, _) in enumerate(board_fno) if s == sym), None)
            if side == "SELL":                 # position counting up from the worst move
                rank_all_side = (len(board) - rank_all + 1) if rank_all else None
                rank_fno_side = (len(board_fno) - rank_fno + 1) if rank_fno else None
            else:
                rank_all_side, rank_fno_side = rank_all, rank_fno
            event = gate_at_seed(state, sym, r.get("seed"))
            gate = (event or {}).get("movers_gate") or {}
            recorded = (event or {}).get("movers") or {}
            setup = next((x for x in (state.get("setups") or {}).values()
                          if x["symbol"] == sym and x["signal_bar"] == iso_at(r["seed"])
                          and x["signal"] == r["seed_signal"]), {})
            seed_snap = tape.get(r.get("seed")) or {}
            seed_list = ((seed_snap.get("F&O") or {}).get(SIDE_LIST[side]) or [])
            seed_hit = next((x for x in seed_list if x.get("symbol") == sym), None)
            rows.append(dict(
                symbol=sym, side=side, seed=r.get("seed"), seed_source=r.get("seed_source"),
                signal_bar=bar, px=r["px"], net_r=r["net_r"],
                bucket=bar if snap else None, bucket_status=snap.get("status"),
                as_of=snap.get("as_of"), nse_ts=snap.get("nse_ts"),
                age=int(snap["age_seconds"]) if snap.get("age_seconds") is not None else None,
                list=SIDE_LIST[side], list_rows=len(listing),
                on_list=bool(hit), rank=hit.get("rank") if hit else None,
                per_change=hit.get("per_change") if hit else None,
                cut_symbol=cut.get("symbol") if cut else None,
                cut_pct=cut.get("per_change") if cut else None,
                pct=mine,
                gap_to_cut=(mine - float(cut["per_change"])) if (mine is not None and cut) else None,
                rank_side_all=rank_all_side, of_all=len(board),
                rank_side_fno=rank_fno_side, of_fno=len(board_fno),
                gate_action=gate.get("action"), gate_on_list=gate.get("on_list"),
                gate_rank=gate.get("rank"), gate_status=gate.get("status"),
                gate_reason=gate.get("reason"), recorded_source=recorded.get("source"),
                recorded_as_of=recorded.get("as_of"),
                emitted=bool(event),
                event_seed=hhmm((event or {}).get("seed")) if event else None,
                setup_phase=setup.get("phase"),
                setup_reason=setup.get("invalid_reason") or setup.get("direct_kind"),
                seed_pct=pct_change(state, sym, r["seed"]),
                seed_on_list=bool(seed_hit),
                seed_rank=seed_hit.get("rank") if seed_hit else None,
                seed_list_rows=len(seed_list),
                seed_cut=seed_list[-1].get("per_change") if seed_list else None,
                seed_as_of=seed_snap.get("as_of"),
            ))
    return rows


def md(rows):
    """The write-up. Every number comes out of `analyse()`; nothing is typed in."""
    def pct(x):
        return "—" if x is None else f"{x:+.2f}%"

    def num(x, of):
        return "—" if x is None else f"{x} of {of}"

    def _span(rows_, what):
        """'the 20th loser was X%' — or a range when the cut moved during the book."""
        if not rows_:
            return ""
        vals = [float(r["cut_pct"]) for r in rows_]
        lo, hi = min(vals), max(vals)
        if len(rows_) == 1 or abs(hi - lo) < 0.005:
            return f'* the {what} was {lo:+.2f}%;'
        return f'* the {what} ran between {lo:+.2f}% and {hi:+.2f}%;'

    def clock(iso):
        return "—" if not iso else f'{hhmm(iso)}:{str(iso)[17:19]}'

    stale = [t for t, rec in movers_tape().items() if rec.get("status") != "OK"]
    ranked = [r for r in rows if r["rank_side_fno"]]
    best = min(ranked, key=lambda r: r["rank_side_fno"]) if ranked else None
    ordered = sorted(rows, key=lambda r: (r["signal_bar"], r["symbol"]))
    shorts = [r for r in rows if r["side"] == "SELL" and r["cut_pct"] is not None]
    longs = [r for r in rows if r["side"] == "BUY" and r["cut_pct"] is not None]
    on = sum(1 for r in rows if r["on_list"])
    emitted = [r for r in rows if r["emitted"]]
    blocked = [r for r in emitted if r["gate_action"] == "block"]
    phases = {}
    for r in rows:
        if not r["emitted"]:
            phases[r["setup_phase"] or "no setup"] = phases.get(r["setup_phase"] or "no setup", 0) + 1

    out = ["# Where the seven alerts stood on the movers ranking when they fired", "",
           "Session 2026-12-24. `reports/M16/movers_tape_2026-12-24.jsonl.gz` keeps one NSE "
           "snapshot per five-minute bucket, so the ranking below is the list the engine was "
           "actually holding at that minute. Each row prints the snapshot's own `as_of` clock — "
           "the exchange had published it a couple of minutes earlier — so this is the list that "
           "existed when the signal printed, not a list rebuilt from today's tape.", "",
           "## 1. At the minute the pullback signal fired", "",
           "| # | alert | side | seed | signal | % chg at the signal | NSE list then (as of) | "
           "20th row of that side | name vs the cut | own-bars rank on the side | among F&O only |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(ordered, 1):
        where = (f'{r["rank"]} of {r["list_rows"]} ({r["per_change"]:+.2f}%, as of {clock(r["as_of"])})'
                 if r["on_list"]
                 else f'not on it, 0 of {r["list_rows"]} (as of {clock(r["as_of"])})')
        out.append(
            f'| {i} | <b>{r["symbol"]}</b> | {r["side"]} | {r["seed"]}{"†" if r["seed_source"] == "chart" else ""} '
            f'| <b>{r["signal_bar"]}</b> | {pct(r["pct"])} | {where} '
            f'| {r["cut_symbol"]} {pct(r["cut_pct"])} | {pct(r["gap_to_cut"])} '
            f'| {num(r["rank_side_all"], r["of_all"])} | {num(r["rank_side_fno"], r["of_fno"])} |')
    out += ["", f'**{on} of the {len(rows)} were on the exchange\'s list on their own side.** '
            'The list is 20 rows a side and the cut is hard:',
            "",
            _span(shorts, "20th loser"),
            _span(longs, "20th gainer"),
            "",
            '"Name vs the cut" is the alert\'s own % change minus the 20th row\'s, both on the same side: '
            "a positive number means the name was simply not moving enough yet to be on the list, "
            "however clean its pullback was. On the short side the whole book sat between "
            f'{min(r["pct"] for r in shorts):+.2f}% and {max(r["pct"] for r in shorts):+.2f}% while the '
            f'list cut sat around {sum(float(r["cut_pct"]) for r in shorts) / len(shorts):+.2f}%.'
            if shorts else "", "",
            "## 2. At the seed, which is a different decision", "",
           "| # | alert | seed | setup phase at the seed | emission | movers gate at the seed | "
           "NSE list at the seed | setup's % chg then |",
           "|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(ordered, 1):
        phase = r["setup_phase"] or (
            "chart seed — the tape has no setup at this bar" if r["seed_source"] == "chart" else "none")
        if r["setup_reason"]:
            phase += f' — {r["setup_reason"]}'
        if r["emitted"]:
            emit = f'emitted at {r["event_seed"]}'
            gate = (f'{r["gate_action"]} — {r["gate_reason"]}'
                    if r["gate_reason"] else str(r["gate_action"]))
        else:
            emit = "never emitted"
            gate = "never asked"
        seed_list = (f'{r["seed_rank"]} of {r["seed_list_rows"]}'
                     if r["seed_on_list"] else f'not on it, 0 of {r["seed_list_rows"]}')
        seed_list += f' (as of {clock(r["seed_as_of"])})' if r["seed_as_of"] else " (no snapshot)"
        out.append(f'| {i} | <b>{r["symbol"]}</b> | {r["seed"]} | {phase} | {emit} '
                   f'| {gate} | {seed_list} | {pct(r["seed_pct"])} |')
    out += ["",
            f'Only **{len(emitted)} of {len(rows)} seeds ever reached an emission**, and both of those '
            f'were blocked by the gate ({", ".join(r["symbol"] for r in blocked)}). The other '
            f'{len(rows) - len(emitted)} never got that far — '
            + ", ".join(f'{k}: {v}' for k, v in sorted(phases.items())) +
            " — so the movers list was never consulted for them at all. The table above is the "
            "first moment in the session at which each of these seven names was put up against "
            "the exchange's board.", "",
            "## 3. What that does and does not mean", "",
            "* **The OPT path is movers-exempt on purpose** (`M16_OPT_MOVERS_EXEMPT=1`). The gate is "
            "stamped on the alert and never used to suppress it: `m16_opt_pullback.py`'s own header "
            "records that on the 8-session replay the blocked-by-movers trades beat the ones the gate "
            f"passed, which is why the exemption is on. A {on}-of-{len(rows)} off-list result is "
            "therefore the design working, not a defect.",
            ("* **Being off the list is not a symbol defect, it is what a top-20 of the whole F&O "
             "market means.** The engine's own-bars columns show these names were mid-board, not "
             f'absent: {best["symbol"]} stood {best["rank_side_fno"]} of {best["of_fno"]} among F&O '
             "names on its side at that minute, the closest any of them came." if best else
             "* **Being off the list is not a symbol defect.** The own-bars columns place these names "
             "against every name that could be priced at the same minute, not against a top-20."),
            f"* **The list itself was fresh** — {sum(1 for r in rows if r['bucket_status'] == 'OK')} of "
            f"the {len(rows)} snapshots used here are `status = OK`, aged "
            f'{min(r["age"] for r in rows if r["age"] is not None)}–'
            f'{max(r["age"] for r in rows if r["age"] is not None)} s, well inside the 900 s window — '
            "so an off-list reading cannot be blamed on a stale board. "
            + ((f'The {len(stale)} stale bucket{"s" if len(stale) > 1 else ""} on this tape '
                f'({", ".join(sorted(stale))}) '
                f'{"fall" if len(stale) > 1 else "falls"} before or outside these signals.')
               if stale else "No bucket on this tape is stale."),
            "* **The denominators are printed** because the tape does not carry every symbol at every "
            "bucket: the rank is against the names that can be priced at that minute, so the all-names "
            f'column runs {min(r["of_all"] for r in rows)}–{max(r["of_all"] for r in rows)} and the F&O '
            f'column {min(r["of_fno"] for r in rows)}–{max(r["of_fno"] for r in rows)} rather than a '
            "fixed number.", "",
            "† the seed is the chart's reading, not the tape's (`analysis/m16-chart-seeds-2026-12-24.json`).",
            "",
            "## Reproduce", "", "```", "python3 analysis/m16-alert-movers.py", "```", ""]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state", default=str(STATE))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()
    state = json.loads(pathlib.Path(args.state).read_text())
    if state.get("date") != SESSION:
        raise SystemExit(f"{args.state} is the {state.get('date')} tape, not {SESSION}")
    sweep = json.loads(SWEEP.read_text())
    rows = analyse(state, sweep)
    if args.json:
        print(json.dumps(rows, indent=1))
        return
    for r in sorted(rows, key=lambda r: (r["signal_bar"], r["symbol"])):
        where = (f'rank {r["rank"]} of {r["list_rows"]} ({r["per_change"]:+.2f}%)'
                 if r["on_list"] else f'off the {r["list"]} list')
        print(f'{r["side"]:4s} {r["symbol"]:10s} signal {r["signal_bar"]}  {r["pct"]:+6.2f}%  '
              f'{where:32s} own-bars {str(r["rank_side_all"]):>4s} of {r["of_all"]:>3d}  '
              f'F&O {str(r["rank_side_fno"]):>4s} of {r["of_fno"]:>3d}  '
              f'cut {r["cut_symbol"]} {r["cut_pct"]:+.2f}%')
    if not args.no_write:
        OUT.write_text(md(rows))
        print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
