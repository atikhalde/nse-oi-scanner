"""Check the built PDF of the revised trades against the data it claims to carry.

Re-reads reports/M16/opt_pullback_trades_2026-12-24.pdf, extracts its text, and
verifies that every one of the eight rows is really on the page (entry date,
entry, stop, target, exit), that each trade's sentence carries its entry date,
that the totals and the removed seats' VWAP numbers are there, and that no page
is empty. Exits 1 and names the failures otherwise.

    /tmp/venv/bin/python analysis/opt_trades_report_verify.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pypdfium2 as pdfium

ROOT = Path(__file__).resolve().parent.parent
PDF = ROOT / "reports" / "M16" / "opt_pullback_trades_2026-12-24.pdf"
SWEEP = ROOT / "analysis" / "m16-opt-buy-sweep.json"
STATE = ROOT / "state16.json"
PAGES = 5

fails: list[str] = []
checks = 0


def check(ok, what):
    global checks
    checks += 1
    if not ok:
        fails.append(what)


def money(x):
    return f"{x:,.2f}"


def main():
    doc = pdfium.PdfDocument(str(PDF))
    pages = [doc[i].get_textpage().get_text_range() for i in range(len(doc))]
    blob = "\n".join(pages)
    check(len(pages) == PAGES, f"page count is {len(pages)}, expected {PAGES}")
    for i, text in enumerate(pages, 1):
        check(len(text.strip()) > 200, f"page {i} is nearly empty ({len(text)} chars)")
        check(f"p. {i}" in text, f"page {i} has no page number")
        check("PULLBACK_OPT_RECLAIM · revised trades · 2026-12-24" in text,
              f"page {i} has no footer")

    sweep = json.loads(SWEEP.read_text())
    rows = [dict(r, side=s) for s in ("BUY", "SELL") for r in sweep[s]["rows"]]
    check(len(rows) == 8, f"the sweep carries {len(rows)} alerts, expected 8")

    entry_page = next((t for t in pages if "1. The eight trades" in t), "")
    exit_page = next((t for t in pages if "What each one returned" in t), "")
    check(bool(entry_page), "the entry table page is missing")
    check(bool(exit_page), "the exit table page is missing")

    for r in rows:
        sym, date, entry = r["symbol"], r["entry_dt"][:10], r["entry"]
        for token, where, name in (
                (sym, entry_page, "symbol"),
                (date, entry_page, "date"),
                (entry, entry_page, "entry time"),
                (money(r["px"]), entry_page, "entry px"),
                (money(r["sl"]), entry_page, "stop"),
                (money(r["target"]), entry_page, "target"),
                (f'{r["rr"]:.2f}', entry_page, "R:R"),
                (sym, exit_page, "symbol (exit)"),
                (money(r["exit_px"]), exit_page, "exit px"),
                (f'{r["net_r"]:+.2f}', exit_page, "net R"),
                (r["exit_why"], exit_page, "exit kind")):
            check(token in where, f"{sym}: {name} {token!r} is not on its table page")
        # each trade's own sentence must carry the entry DATE, not just the time
        check(f'{date} {entry}' in blob, f"{sym}: no sentence carries the entry date {date} {entry}")
        check(f'Seed — {r["seed_signal"]}' in blob or f"{r['seed_signal']}" in blob,
              f"{sym}: the seed code is missing")

    buy, sell = sweep["BUY"]["summary"], sweep["SELL"]["summary"]
    for token in (f'{buy["total_net"]:+.2f}', f'{sell["total_net"]:+.2f}',
                  f'{buy["total_net"] + sell["total_net"]:+.2f}', "0 of 2", "5 of 6"):
        check(token in blob, f"summary number {token!r} is missing")

    for token in ("7,575.82", "1,839.52", "31,055.77", "ABB", "HYUNDAI", "POWERINDIA",
                  "the pullback leg is too short", "the close is on the wrong side of VWAP"):
        check(token in blob, f"removed-seat evidence {token!r} is missing")

    for side in ("BUY", "SELL"):
        for reason, count in sweep[side]["rejects"].items():
            check(reason in blob, f"refusal {reason!r} is missing")
            check(str(count) in blob, f"refusal count {count} for {reason!r} is missing")

    for token in ("8 of 8", "8. Checks this document passed", "state16.json",
                  "analysis/m16-seed-provenance.json", "2026-12-26"):
        check(token in blob, f"provenance/check token {token!r} is missing")

    # Chapter 7 (the seed label/bar fix) is re-derived from the tape here, not
    # trusted from the paragraph that printed it: the chart's label set goes
    # back through the fixed runner and every seeded label+candle+phase must be
    # on the page.
    import m16_painted_seed_recheck as rk
    tape = json.loads(STATE.read_text())
    check("7. The seed label on the chart" in blob, "the label-fix chapter is missing")
    check("is seeded by the setup the tape already holds" in blob,
          "the label-fix chapter does not state that the eight rows are unchanged")
    # Table cells wrap, so match these on a whitespace-collapsed copy.
    flat = " ".join(blob.split())
    for sym, (bar, labels) in rk.CHART.items():
        check(sym in flat, f"{sym} is missing from the label-fix chapter")
        for label in labels:
            check(label in flat, f"{sym}: chart label {label!r} is missing")
        for setup in rk.replay(tape, sym, bar, labels)["setups"].values():
            if setup["symbol"] == sym and setup["signal_bar"][11:16] == bar:
                token = f'{setup["signal"]} {bar} {setup["phase"]}'
                check(token in flat, f"{sym}: seeded {token!r} is missing")
    recorded = {s["symbol"] for s in tape["setups"].values()}
    check("INDUSINDBK" not in recorded and "nothing" in blob,
          "INDUSINDBK's empty tape row is not stated")

    print(f"pages {len(pages)} · alerts {len(rows)} · checks {checks}")
    if fails:
        print(f"FAIL {len(fails)}/{checks}")
        for f in fails:
            print("  -", f)
        return 1
    print(f"all {checks} checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
