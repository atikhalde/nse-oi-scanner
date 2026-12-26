"""Verify reports/M16/opt_buy_side_report.pdf against the JSON it was built from.

REV 3 of the document covers ONE long alert, because the chart's reading removed
the other one. This checks the same claims the document makes, from the files
rather than from the builder's variables: the one row's levels and R against the
sweep and the raw bars, the VMM seat against the chart reading file, the three
VWAP seats against their own candles, the funnel's arithmetic, the control row,
and that nothing from the short side (or outside the F&O universe) leaked in.

    /tmp/venv/bin/python analysis/opt_buy_report_verify.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pypdf
import pypdfium2 as pdfium

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
sys.path.insert(0, str(ROOT))
import opt_alert_ledger_pdf as L  # noqa: E402  (bars_for / vwap_at, as the builder uses)

PDF = ROOT / "reports" / "M16" / "opt_buy_side_report.pdf"
SWEEP = ROOT / "analysis" / "m16-opt-buy-sweep.json"
CHART = ROOT / "analysis" / "m16-chart-seeds-2026-12-24.json"
FNO = ROOT / "fno_universe.csv"
OPTCHECK = ROOT / "analysis" / "m16-opt-seed-check.json"

PAGES = 3
SELL_ONLY = {"DMART", "LTM", "MARUTI", "MCX", "AMBER", "MARICO"}

fails: list[str] = []
checks = 0


def check(ok, what):
    global checks
    checks += 1
    if not ok:
        fails.append(what)
    return ok


def norm(text: str) -> str:
    for bad, good in (("\u2212", "-"), ("\u2013", "-"), ("\u2014", "-"), ("\u00a0", " ")):
        text = text.replace(bad, good)
    return re.sub(r"\s+", " ", text)


def word(sym: str, flat: str) -> bool:
    return re.search(rf"(?<![A-Z0-9]){re.escape(sym)}(?![A-Z0-9])", flat) is not None


def main():
    sweep = json.loads(SWEEP.read_text())
    buy, sell = sweep["BUY"], sweep["SELL"]
    rows = sorted(buy["rows"], key=lambda r: (r["entry"], r["symbol"]))
    chart = json.loads(CHART.read_text())

    doc = pypdf.PdfReader(str(PDF))
    flat = norm("\n".join(p.extract_text() or "" for p in doc.pages))

    # --- 1. the document itself -------------------------------------------
    check(len(doc.pages) == PAGES, f"page count is {len(doc.pages)}, expected {PAGES}")
    check(len(pdfium.PdfDocument(str(PDF))) == PAGES, "pypdfium2 sees a different page count")
    for i, page in enumerate(doc.pages):
        body = (page.extract_text() or "").strip()
        check(len(body) > 400, f"page {i + 1} carries only {len(body)} characters")

    # --- 2. it is the long-side document, at the revision that fixed it ---
    for heading in ("the long side, revised", "Why this is REV 3",
                    "1. The one trade, with the entry date", "What each one returned",
                    "2. Trade by trade", "3. What the revision removed",
                    "3.1 The seat the chart removed", "4. The funnel",
                    "5. Where these numbers come from", "5.1 The checks this document passed"):
        check(heading in flat, f"missing heading: {heading}")
    check("PULLBACK_OPT_RECLAIM · the long side ·" in flat, "the footer does not name the long side")
    check("REV 2 of this document narrated" in flat, "the cover does not say what REV 2 got wrong")

    # --- 3. exactly one row, and it is the sweep's -----------------------
    n = len(rows)
    check(n == 1, f"the sweep holds {n} BUY rows, not the one this document reports")
    check(n == buy["summary"]["n"], "the sweep's own BUY count disagrees with its rows")
    for r in rows:
        sym = r["symbol"]
        check(word(sym, flat), f"{sym} is not in the document")
        for field, fmt in (("px", "{:,.2f}"), ("sl", "{:,.2f}"), ("target", "{:,.2f}"),
                           ("exit_px", "{:,.2f}")):
            check(fmt.format(r[field]) in flat, f"{sym} {field} {fmt.format(r[field])} is missing")
        for key in ("seed", "dip", "entry", "exit", "seed_signal", "exit_why"):
            check(r[key] in flat, f"{sym} {key} {r[key]!r} is missing")
        check(f"{r['exit_r']:+.2f}" in flat, f"{sym} gross {r['exit_r']:+.2f}R is missing")
        check(f"{r['net_r']:+.2f}" in flat, f"{sym} net {r['net_r']:+.2f}R is missing")
        check(f"{r['qty']:,}" in flat, f"{sym} quantity {r['qty']:,} is missing")
        # the excursion numbers are the bars' own, not the builder's
        bars = L.bars_for(sym)
        ei = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["entry"])
        xi = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["exit"])
        risk = r["px"] - r["sl"]
        mfe = max((b["high"] - r["px"]) / risk for b in bars[ei:xi + 1])
        mae = min((b["low"] - r["px"]) / risk for b in bars[ei:xi + 1])
        check(f"{mfe:+.2f}" in flat, f"{sym} MFE {mfe:+.2f}R is not printed")
        check(f"{mae:+.2f}" in flat, f"{sym} MAE {mae:+.2f}R is not printed")
        # and its seed is the chart's reading, not the tape's row
        reading = next((c for c in chart["seeds"] if c["symbol"] == sym), None)
        check(reading is not None, f"{sym} has no chart reading in the file")
        if reading:
            check(r.get("seed_source") == "chart", f"{sym} is not chart-seeded in the sweep")
            check(r["seed"] == str(reading["bar"])[11:16], f"{sym}'s seed candle is not the chart's")
            check(r["seed_signal"] == reading["signal"], f"{sym}'s seed label is not the chart's")
            check(reading["signal"] in flat and f'at {r["seed"]}' in flat,
                  f"{sym}'s chart reading ({reading['signal']} at {r['seed']}) is not printed")

    # --- 4. the two seats that left, with the numbers that say why --------
    check("analysis/m16-chart-seeds-2026-12-24.json" in flat, "the chart reading file is not cited")
    vmm = next((c for c in chart["seeds"] if c["symbol"] == "VMM"), None)
    check(vmm is not None, "VMM has no chart reading in the file")
    check("VMM" in flat, "the seat the chart removed is not named")
    if vmm:
        tape = vmm.get("tape") or {}
        check(f'{tape.get("signal")} {str(tape.get("bar"))[11:16]}' in flat,
              "the tape row VMM's reading replaced is not printed")
        check(f'{vmm["signal"]} {str(vmm["bar"])[11:16]}' in flat,
              "the chart's own VMM label is not printed")
        check("no candidate reclaim after the seed" in flat, "the refusal VMM earned is not printed")
    # VMM's chart seed is a SELL, so its refusal sits on the short side's tally
    check(buy["rejects"].get("no candidate reclaim after the seed", 0)
          + sell["rejects"].get("no candidate reclaim after the seed", 0) == 1,
          "the sweep does not refuse exactly one seed for having no reclaim")
    for sym, entry in (("ABB", "11:05"), ("HYUNDAI", "10:35"), ("POWERINDIA", "10:30")):
        check(word(sym, flat), f"the removed seat {sym} is not named")
        bars = L.bars_for(sym)
        close = next(b["close"] for b in bars if b["dt"][11:16] == entry)
        vwap = L.vwap_at(bars, next(b["dt"] for b in bars if b["dt"][11:16] == entry))
        check(f"{close:,.2f}" in flat, f"{sym}'s {entry} close is not printed")
        check(f"{vwap:,.2f}" in flat, f"{sym}'s {entry} VWAP is not printed")
        # the document's claim: each of those seats closes under its own candle's VWAP
        check(close < vwap, f"{sym}'s {entry} close {close} is not under its own VWAP {vwap}")

    # --- 5. the funnel is the arithmetic of the seeds ---------------------
    rej = buy["rejects"]
    total = sum(rej.values())
    seeds = len(buy["seeds"])
    check(total + n == seeds, f"{total} refusals + {n} alerts is not the {seeds} seeds")
    check(f" {seeds}" in flat, f"the seed total {seeds} is not printed")
    for reason, count in rej.items():
        check(reason in flat, f"refusal reason {reason!r} is not printed")
        check(f"{count / seeds * 100:.0f}%" in flat,
              f"the share {count / seeds * 100:.0f}% of {reason!r} is not printed")
    check(str(n) in flat, "the kept seed is not counted in the funnel")
    check(all(a["outcome"] in ("alert", "refused") for a in buy["seeds"]),
          "a seed carries an outcome the document does not know")

    # --- 6. the control row is the SELL pass's own ------------------------
    check(f"SELL (control)" in flat, "the control row is missing")
    for token in (str(sell["summary"]["n"]), f'{sell["summary"]["total_net"]:+.2f}',
                  f'{sell["summary"]["gross"]:+.2f}'):
        check(token in flat, f"the control's {token} is not printed")
    check(sweep["meta"]["control_hit"] == 3, "the SELL control no longer hits 3 of 3")
    check(all(r["exit_r"] > 0 for r in sell["rows"]), "the control is not 6 of 6 positive gross")

    # --- 7. the checks table passed, and says so -------------------------
    check("pass" in flat, "the checks table is missing")
    check("FAIL" not in flat, "the document prints a failing check")
    check(OPTCHECK.exists(), "the OPT seed check has not been run")
    if OPTCHECK.exists():
        oc = json.loads(OPTCHECK.read_text())
        check(not oc.get("fails"), f"the OPT seed check is failing: {oc.get('fails')}")
        check(oc["seeds"]["chart"]["readings"] == len(chart["seeds"]),
              "the seed audit and the chart file disagree on the number of readings")
        check(not oc["seeds"]["chart"]["tape_seeds_left_on_overridden"],
              "a symbol the chart corrected still carries a tape seed")

    # --- 8. nothing off-side, nothing outside the universe, nothing raw ---
    universe = {ln.split(",")[0].strip().strip('"') for ln in FNO.read_text().splitlines()[1:] if ln.strip()}
    for sym in {r["symbol"] for r in rows}:
        check(sym in universe, f"{sym} is not an F&O name")
    for sym in SELL_ONLY:
        check(not word(sym, flat), f"short-side row {sym} leaked into the long-side report")
    dropped = [d[0] if isinstance(d, (list, tuple)) else d for d in sweep["meta"].get("dropped", [])]
    for sym in dropped:
        check(not word(str(sym), flat), f"excluded non-F&O name {sym} appears in the document")
    for bad in ("<b>", "</b>", "&amp;", "&lt;", "&gt;", "`", "\u20b9", "\ufffd", "{", "}", "\\n"):
        check(bad not in flat, f"the text leaks {bad!r}")
    for bad in ("nan", "None"):
        check(not re.search(rf"(?<![A-Za-z]){bad}(?![A-Za-z])", flat), f"the text leaks {bad!r}")

    print(f"pages {len(doc.pages)} · BUY rows {n} · seeds {seeds} · checks {checks}")
    if fails:
        print(f"FAIL {len(fails)}/{checks}")
        for f in fails:
            print("  -", f)
        return 1
    print(f"all {checks} checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
