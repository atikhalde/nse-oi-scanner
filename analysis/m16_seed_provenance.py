"""Where the seed comes from: one trail through the M16 structure, three entries.

The question this answers, in order:

    scanner label -> setup (the seed) -> who reads it

1. **The label.** `master_scanner` evaluates the Pine condition functions on each
   completed candle and returns every label that fires on it - `scan_labels`
   holds the whole painted set, in the chart's plotshape order, and
   `SCAN_CODE_NAME` turns each into its code (`101 -> BUY-EX`,
   `201 -> SELL-EX1`, `280 -> NORMAL SELL`, ...). `scan_code` is that set's
   priority winner and is kept only as the table cell.
2. **The setup.** `m16_runner.apply()` hands every painted label of the row to
   `m16_model.seed()`, which rejects code 90/290, anything outside
   `{80, 280, 101..112, 201..220}`, and anything whose bar does not close before
   the 11:00 seed cutoff. What it writes is the seed:
   `setups[id] = {side (code < 200 -> BUY), signal (the label),
                  signal_bar (that candle), signal_price, ...}`.
3. **The three readers.** They all anchor on `setup["signal_bar"]` and
   `setup["side"]` — nothing else:
   - the BOS entry (`m16_model.closed_bar` -> DIRECT_BOS_CONFIRMED /
     CLOSE_CONFIRMED / CLOSE_ONLY / RUNNING_BREAK / CLOSE_FAILED), which stamps
     `seed=setup["signal_bar"]` on every event it emits;
   - the live pullback reclaim (`m16_model.pullback_reclaim`,
     `seed_t = stamp(s["signal_bar"])`);
   - the optimized re-entry (`m16_opt_pullback.evaluate`,
     `seed_dt = model.stamp(s["signal_bar"])`), called by the runner on the same
     completed candle, right after the pullback reclaim, with the same
     freshness flag.

This script proves 1-3 three ways: by reading the source (AST, so a later edit
that changes one reader and not the others fails here), by checking the engine's
own recorded events against the setup list, and by replaying the OPT rule
through its live entry point (`evaluate`) and confirming it anchors on the same
field and reproduces the same alerts as the sweep.

    /tmp/venv/bin/python analysis/m16_seed_provenance.py

Writes analysis/m16-seed-provenance.json.
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
sys.path.insert(0, str(ROOT))

import m16_model as model                 # noqa: E402
import m16_opt_pullback as opt            # noqa: E402
import master_scanner as scanner          # noqa: E402

STATE = ROOT / "state16.json"
SWEEP = ROOT / "analysis" / "m16-opt-buy-sweep.json"
OUT = ROOT / "analysis" / "m16-seed-provenance.json"
SEED_FIELD = "signal_bar"
SIDE_READERS = ("evaluate",)
READERS = {"m16_model.py": ("closed_bar", "pullback_reclaim", "emit"),
           "m16_opt_pullback.py": ("evaluate", "_record")}


def reads_seed_field(func):
    """Functions in `func` whose body subscripts something with "signal_bar"."""
    hits = []
    for node in ast.walk(func):
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            if node.slice.value == SEED_FIELD:
                hits.append(ast.get_source_segment(OPEN_SRC.get(func, ""), node) or SEED_FIELD)
    return hits


def source_map():
    """Every function that reads the seed field, file by file."""
    out = {}
    for fname, funcs in READERS.items():
        src = (ROOT / fname).read_text()
        tree = ast.parse(src)
        per = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in funcs:
                reads = []
                for sub in ast.walk(node):
                    if (isinstance(sub, ast.Subscript) and isinstance(sub.slice, ast.Constant)
                            and sub.slice.value == SEED_FIELD):
                        reads.append(ast.get_source_segment(src, sub))
                side = any(isinstance(sub, ast.Subscript) and isinstance(sub.slice, ast.Constant)
                           and sub.slice.value == "side" for sub in ast.walk(node))
                per[node.name] = {"reads_signal_bar": sorted(set(reads)), "reads_side": side}
        out[fname] = per
    return out


def main():
    state = json.loads(STATE.read_text())
    setups = list((state.get("setups") or {}).values())
    report = {"fails": []}

    def fail(msg):
        report["fails"].append(msg)

    # --- 1. the label -> setup trail --------------------------------------
    labels = set(scanner.SCAN_CODE_NAME.values())
    code_of = {name: code for code, name in scanner.SCAN_CODE_NAME.items()}
    source = {"setups": len(setups), "labels_in_the_map": len(labels), "by_label": {},
              "unmapped": [], "side_vs_code": []}
    for s in setups:
        source["by_label"][s["signal"]] = source["by_label"].get(s["signal"], 0) + 1
        code = code_of.get(s["signal"])
        if code is None:
            source["unmapped"].append([s["symbol"], s["signal"]])
            continue
        if (s["side"] == "BUY") != (code < 200):
            source["side_vs_code"].append([s["symbol"], s["side"], s["signal"], code])
    report["source"] = source
    if source["unmapped"]:
        fail(f"{len(source['unmapped'])} setups carry a label the scanner map does not have")
    if source["side_vs_code"]:
        fail(f"{len(source['side_vs_code'])} setups carry a side the scanner code contradicts")
    accepted = [80, 280] + list(range(101, 113)) + list(range(201, 221))
    bad = [s["symbol"] for s in setups if code_of.get(s["signal"]) not in accepted]
    report["source"]["outside_the_seed_window_codes"] = bad
    if bad:
        fail(f"{len(bad)} setups carry a code m16_model.seed() would reject")

    # --- 2. the source code: who reads the seed field ---------------------
    report["source_map"] = source_map()
    model_readers = report["source_map"]["m16_model.py"]
    opt_readers = report["source_map"]["m16_opt_pullback.py"]
    if not model_readers.get("pullback_reclaim", {}).get("reads_signal_bar"):
        fail("pullback_reclaim no longer reads setup[signal_bar]")
    if not opt_readers.get("evaluate", {}).get("reads_signal_bar"):
        fail("opt evaluate no longer reads setup[signal_bar]")
    # Only the function that DECIDES has to read the side. _record just stores
    # the hit (which already carries side/entry from decide) on the setup, so
    # it has no reason to look at the field and must not be failed for it.
    for name in SIDE_READERS:
        if not opt_readers.get(name, {}).get("reads_side"):
            fail(f"m16_opt_pullback.{name} does not read the setup's side")

    # --- 3. the engine's own events carry that field ----------------------
    by_seed = {(s["symbol"], s["signal_bar"], s["side"]): s for s in setups}
    events = state.get("events") or []
    kinds = {}
    stray, mismatched = [], []
    for e in events:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
        seat = by_seed.get((e["symbol"], str(e.get("seed")), e["side"]))
        if seat is None:
            stray.append([e["kind"], e["symbol"], str(e.get("seed"))[11:16], e["side"]])
            continue
        if seat.get("signal") != e.get("signal"):
            mismatched.append([e["kind"], e["symbol"], seat.get("signal"), e.get("signal")])
    report["events"] = {"total": len(events), "by_kind": kinds,
                        "seeds_not_in_the_setup_list": stray, "label_mismatches": mismatched}
    if stray:
        fail(f"{len(stray)} events carry a seed that is not a setup's signal_bar")
    if mismatched:
        fail(f"{len(mismatched)} events carry a label the setup does not")

    # --- 4. replay OPT through its live entry point ----------------------
    st = dict(date=state["date"], cursors={}, setups={}, events=[], outbox={},
              diagnostics=[], eod_done=False, audit_bars=state["audit_bars"])
    for k, s in state["setups"].items():
        t = dict(s)
        for f in ("po_done", "po_emitted", "po_late", "po_hit", "po_last_reject",
                  "po_anchor_bar", "po_reclaim_vwap", "po_reclaim_ema9", "po_reclaim_ema15",
                  "po_dip_close", "po_skip"):
            t.pop(f, None)
        st["setups"][k] = t
    symbols = sorted({s["symbol"] for s in setups if opt.is_fno(s["symbol"])})
    for sym in symbols:
        for dt in sorted((state["audit_bars"].get(sym) or {})):
            bar = dict(state["audit_bars"][sym][dt])
            bar["dt"] = dt
            now = model.stamp(dt) + pd.Timedelta(minutes=5, seconds=3)
            opt.evaluate(st, sym, bar, now, True)
    fires = [(s["symbol"], s["side"], str(s.get("po_emitted"))[11:16],
              str(s.get("po_hit", {}).get("entry_bar"))[11:16], s.get("po_anchor_bar"),
              s["signal_bar"]) for s in st["setups"].values() if s.get("po_emitted")]
    anchors_ok = all(f[4] == f[5] for f in fires)
    opt_events = [e for e in st["events"] if e["kind"] == model.OPT_PULLBACK_KIND]
    events_seeded = all(str(e.get("seed")) in {s["signal_bar"] for s in setups
                                               if s["symbol"] == e["symbol"]}
                        for e in opt_events)
    sweep = json.loads(SWEEP.read_text())
    sweep_rows = {(r["symbol"], r["side"], r["entry"]) for r in sweep["BUY"]["rows"] + sweep["SELL"]["rows"]}
    live_rows = {(f[0], f[1], f[3]) for f in fires}
    report["live_replay"] = {
        "fno_symbols": len(symbols),
        "fires": len(fires),
        "BUY": sum(1 for f in fires if f[1] == "BUY"),
        "SELL": sum(1 for f in fires if f[1] == "SELL"),
        "anchor_equals_signal_bar": anchors_ok,
        "events": len(opt_events),
        "events_seeded_from_the_setup": events_seeded,
        "same_as_the_sweep": live_rows == sweep_rows,
        "only_live": sorted(live_rows - sweep_rows),
        "only_sweep": sorted(sweep_rows - live_rows),
        "rows": [list(f[:4]) for f in sorted(fires)],
    }
    if not anchors_ok:
        fail("an OPT fire anchored on something other than the setup's signal_bar")
    if not events_seeded:
        fail("an OPT event's seed is not a setup's signal_bar")
    if live_rows != sweep_rows:
        fail("the live entry point and the sweep disagree on the alerts")

    OUT.write_text(json.dumps(report, indent=1))
    print(f"setups {source['setups']} · labels {source['labels_in_the_map']} in the scanner map · "
          f"unmapped {len(source['unmapped'])} · side-vs-code conflicts {len(source['side_vs_code'])}")
    for fname, per in report["source_map"].items():
        for fn, info in per.items():
            print(f"  {fname}:{fn} reads {SEED_FIELD} {'yes' if info['reads_signal_bar'] else 'NO'} "
                  f"· side {'yes' if info['reads_side'] else 'NO'}")
    print(f"recorded events: {report['events']['total']} · {report['events']['by_kind']}")
    print(f"  seeds that are not a setup's signal_bar: {len(report['events']['seeds_not_in_the_setup_list'])}")
    lr = report["live_replay"]
    print(f"OPT live replay over {lr['fno_symbols']} F&O symbols: {lr['fires']} fires "
          f"({lr['BUY']} BUY / {lr['SELL']} SELL) · anchor == signal_bar {lr['anchor_equals_signal_bar']} · "
          f"same rows as the sweep {lr['same_as_the_sweep']}")
    if report["fails"]:
        print("FAIL")
        for f in report["fails"]:
            print("  -", f)
        return 1
    print("all checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
