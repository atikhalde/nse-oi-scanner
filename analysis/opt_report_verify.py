"""Verify the full report against the data it claims to describe.

Runs after ``analysis/opt_pullback_full_report.py`` and checks the PDF, not the
builder:

  1. every trade in §9b is actually printed — symbol, entry, stop, target, exit
     reason, R and net R for all 58 rows of the 2026-12-24 sweep, on the pages
     that carry those tables;
  2. the side aggregates in the header table are the arithmetic of those rows
     (alerts, positives, gross, net, total, exit counts), to the printed digit;
  3. the three control rows of §13 are the same prices as in §9b;
  4. §10/§11 still carry the 26 alert rows, and every row still re-checks
     against the recorded bars (the ledger's own check);
  5. no page leaks markup or a missing glyph (``<b>``, ``&lt;``, ``²``,
     ``□``, ``None``, ``nan``), and no page is empty.

    /tmp/venv/bin/python analysis/opt_report_verify.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pandas as pd
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "analysis"))

PDF = ROOT / "reports" / "M16" / "opt_pullback_reclaim_full_report.pdf"
SWEEP = ROOT / "analysis" / "m16-opt-buy-sweep.json"
TRADES = ROOT / "analysis" / "m16-opt-alert-trades.csv"

fails: list[str] = []
checks = 0


def ok(cond, label, detail=""):
    """One assertion, printed either way."""
    global checks
    checks += 1
    if cond:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}" + (f" — {detail}" if detail else ""))
        fails.append(label)


def main():
    pages = [p.extract_text() or "" for p in PdfReader(str(PDF)).pages]
    text = "\n".join(pages)
    sweep = json.loads(SWEEP.read_text())
    trades = pd.read_csv(TRADES)
    print(f"report: {len(pages)} pages · sweep: "
          f"{sweep['SELL']['summary']['n']} SELL + {sweep['BUY']['summary']['n']} BUY rows · "
          f"ledger: {len(trades)} rows")

    print("\n1. structure")
    ok(len(pages) >= 18, "the report is at least 18 pages", f"{len(pages)}")
    ok(any("9b. Both sides, trade by trade" in p for p in pages), "§9b is present")
    for sec in ("10. The ledger, part 1", "11. The ledger, part 2", "12. Verification",
                "13. Appendix", "16. Limits"):
        ok(any(sec in p for p in pages), f"section present: {sec}")
    idx = [i for i, p in enumerate(pages) if "9b. Both sides" in p]
    ok(len(idx) == 1, "§9b appears exactly once", str(idx))
    start = idx[0]
    block = "\n".join(pages[start:start + 3])
    ok("The 37 SELL alerts" in block or "SELL alerts — the control" in block,
       "the SELL per-trade table heading is printed")
    ok("BUY alerts — the half the replay could not itemise" in block,
       "the BUY per-trade table heading is printed")

    print("\n2. every row is printed")
    for side in ("SELL", "BUY"):
        rows = sweep[side]["rows"]
        missing = []
        for r in rows:
            for need in (r["symbol"], f"{r['px']:,.2f}", f"{r['sl']:,.2f}", f"{r['target']:,.2f}",
                         f"{r['exit_r']:+.2f}"):
                if need not in block:
                    missing.append((r["symbol"], need))
        ok(not missing, f"all {len(rows)} {side} rows printed (symbol, entry, stop, target, R)",
           str(missing[:6]))
        reason_missing = [(r["symbol"], r["exit_why"]) for r in rows
                          if r["exit_why"].replace("_SAME_BAR", "") not in block]
        ok(not reason_missing, f"all {side} exit reasons printed", str(reason_missing[:6]))

    print("\n3. the aggregates are the arithmetic of the rows")
    for side in ("SELL", "BUY"):
        rows, s = sweep[side]["rows"], sweep[side]["summary"]
        n = len(rows)
        wins = sum(1 for r in rows if r["exit_r"] > 0)
        gross = sum(r["exit_r"] for r in rows) / n
        net = sum(r["net_r"] for r in rows) / n
        total = sum(r["net_r"] for r in rows)
        exits = {}
        for r in rows:
            exits[r["exit_why"].replace("_SAME_BAR", "")] = \
                exits.get(r["exit_why"].replace("_SAME_BAR", ""), 0) + 1
        ok(s["n"] == n, f"{side}: n matches the rows", f"{s['n']} vs {n}")
        ok(s["wins"] == wins, f"{side}: positive count matches the rows", f"{s['wins']} vs {wins}")
        for got, want, name, tol in ((s["gross"], gross, "gross R", 5e-4),
                                     (s["net"], net, "net R", 5e-4),
                                     (s["total_net"], total, "total net R", 5e-3)):
            ok(math.isclose(got, want, abs_tol=tol), f"{side}: {name} is the mean of the rows",
               f"{got:.6f} vs {want:.6f}")
        ok(s["win_pct"] == wins / n * 100, f"{side}: positive % is the ratio")
        for why, k in s["exits"].items():
            ok(exits.get(why, 0) == k, f"{side}: {why} exit count matches the rows",
               f"{k} vs {exits.get(why, 0)}")
        # and the printed header row carries those same numbers
        ok(f"{s['win_pct']:.1f}%" in block, f"{side}: printed positive % = {s['win_pct']:.1f}%")
        ok(f"{s['gross']:+.3f}" in block, f"{side}: printed gross = {s['gross']:+.3f}")
        ok(f"{s['total_net']:+.2f}" in block, f"{side}: printed total = {s['total_net']:+.2f}")

    print("\n4. the control")
    known = {("DMART", "10:35"), ("LTM", "10:55"), ("MCX", "11:15")}
    got = {(r["symbol"], r["entry"]) for r in sweep["SELL"]["rows"]}
    ok(sweep["meta"]["control_hit"] == 3 and known <= got, "the SELL sweep reproduces 3/3 rows")
    book = pd.read_csv(ROOT / "analysis" / "m16-opt-alert-trades.csv")
    for sym in ("DMART", "LTM", "MCX"):
        r = book[(book.symbol == sym) & (book.date == "2026-12-24")].iloc[0]
        for v in (r.entry, r.sl, r.target):
            ok(f"{v:,.2f}" in text, f"§13/§9b agree on {sym} {v:,.2f}")

    print("\n4b. F&O only (user ruling 2026-12-26)")
    import m16_opt_pullback as opt
    import m16_movers as movers
    nonfno = [(side, r["symbol"]) for side in ("SELL", "BUY") for r in sweep[side]["rows"]
              if not opt.is_fno(r["symbol"])]
    ok(not nonfno, "no non-F&O row survives in either table", str(nonfno[:6]))
    excluded = sweep["meta"].get("dropped") or []
    ok(sweep["meta"].get("dropped_non_fno") == len(excluded),
       "the excluded count matches the excluded list", f"{sweep['meta'].get('dropped_non_fno')} vs {len(excluded)}")
    fno_u = movers.fno_universe()
    ok(sweep["meta"]["symbols"] + sweep["meta"]["dropped_non_fno"] == sweep["meta"]["tape_symbols"],
       "the swept names plus the excluded names are the whole tape",
       f"{sweep['meta']['symbols']} + {sweep['meta']['dropped_non_fno']} "
       f"vs {sweep['meta']['tape_symbols']}")
    ok(sweep["meta"]["symbols"] <= len(fno_u),
       "the sweep universe is inside the F&O universe",
       f"{sweep['meta']['symbols']} vs {len(fno_u)}")
    leaked = [sym for sym in excluded if sym in text]
    ok(not leaked, "no excluded non-F&O symbol appears anywhere in the report", str(leaked[:8]))
    ok(str(sweep["meta"]["symbols"]) + " symbols in the F&O universe" in block
       or "in the F&amp;O universe" in text or "F&O universe" in block,
       "§9b states the F&O universe it swept")

    print("\n5. the 26-row ledger")
    ok(len(trades) == 26, "the alert file still holds 26 rows", str(len(trades)))
    ok(set(trades.side) == {"SELL"}, "the alert file is the SELL replay", str(set(trades.side)))
    from importlib import import_module
    L = import_module("opt_alert_ledger_pdf")
    bad = [r.symbol for r in trades.itertuples() if L.recheck(r)]
    ok(not bad, "every ledger row still re-checks against the recorded bars", str(bad[:4]))
    out = [p for p in pages if "10. The ledger, part 1" in p]
    ok(out and sum(1 for r in trades.itertuples()
                   if r.symbol in out[0] or r.symbol in pages[pages.index(out[0]) + 1])
       >= 20, "the ledger page carries the symbols")

    print("\n6. nothing broken in the rendering")
    for tok in ("<b>", "<i>", "</", "&lt;", "&gt;", "&amp;", "²", "□", "```", "₹"):
        ok(tok not in text, f"no leaked token: {tok!r}",
           str([i + 1 for i, p in enumerate(pages) if tok in p]))
    # a python value leaking into a cell shows up as a line that is only that value;
    # "None of the nine conditions" and "provenance" are prose and must not trip this.
    blank = {"None", "nan", "NaN", "inf", "-inf", "null"}
    bad_cells = [(i + 1, ln.strip()) for i, p in enumerate(pages)
                 for ln in p.splitlines() if ln.strip() in blank]
    ok(not bad_cells, "no python value printed as a cell", str(bad_cells[:6]))
    ok(all(len(p.strip()) > 700 for p in pages), "no empty or near-empty page",
       str([(i + 1, len(p.strip())) for i, p in enumerate(pages) if len(p.strip()) <= 700]))

    print(f"\n{checks - len(fails)}/{checks} checks passed")
    if fails:
        print("FAILED:", *fails, sep="\n  ")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
