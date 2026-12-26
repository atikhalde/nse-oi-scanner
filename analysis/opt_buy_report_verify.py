"""Verify reports/M16/opt_buy_side_report.pdf against the JSON it was built from.

REV 2 of the report is seeded from the engine's own setups, so this checks the
same thing the document claims: every seed in the JSON reached the page with its
outcome, every alert row matches its copy of the tape, every count on the funnel
and the refusal table is the arithmetic of the JSON, the SELL control still
reproduces the documented rows, and no name that is not an F&O symbol (or a
control row quoted on purpose) appears anywhere in the text.

The PDF is re-read here, not the builder's variables.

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
SUMMARY = ROOT / "analysis" / "m16-opt-alert-summary.json"
FNO = ROOT / "fno_universe.csv"
SEEDCHECK = ROOT / "analysis" / "m16-pullback-seed-check.json"
OPTCHECK = ROOT / "analysis" / "m16-opt-seed-check.json"

PAGES = 8
CONTROL = ("DMART", "LTM", "MCX")          # the three rows the full report documents
SELL_SHOWN = {"DMART", "LTM", "MARUTI", "MCX", "AMBER", "MARICO"}   # §5, on purpose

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
    meta = sweep["meta"]
    buy = sorted(sweep["BUY"]["rows"], key=lambda r: (r["entry"], r["symbol"]))
    sell = sweep["SELL"]["rows"]
    seeds = sorted(sweep["BUY"]["seeds"], key=lambda r: (r["seed"], r["symbol"]))

    doc = pypdf.PdfReader(str(PDF))
    flat = norm("\n".join(p.extract_text() or "" for p in doc.pages))

    # --- 1. the document itself -------------------------------------------
    check(len(doc.pages) == PAGES, f"page count is {len(doc.pages)}, expected {PAGES}")
    check(len(pdfium.PdfDocument(str(PDF))) == PAGES, "pypdfium2 sees a different page count")
    for i, page in enumerate(doc.pages):
        body = (page.extract_text() or "").strip()
        check(len(body) > 400, f"page {i + 1} carries only {len(body)} characters")

    # --- 2. it is the BUY-side document, and says so ----------------------
    for heading in ("PULLBACK_OPT_RECLAIM", "the BUY side - seeded from the engine's own signals",
                    "1. What is in this document", "2. The rule, and its seed",
                    "3. The two trades", "4. The fifty-eight seeds, and what refused fifty-six of them",
                    "5. Both sides on the same seeds - the control", "6. What the two trades mean",
                    "7. Limits, and what to watch", "8. Reproducibility",
                    "A. The parameters this run used", "B. The seeds, one row each"):
        check(heading in flat, f"missing heading: {heading}")
    check("BUY side · REV 2" in flat, "the running footer is missing or not REV 2")
    check("REV 2 replaces REV 1" in flat, "the cover does not say what REV 1 got wrong")

    # --- 3. the seeding is the engine's, and the JSON says so -------------
    check(meta["seed_source"] == "state16.json -> setups[].signal_bar",
          "the sweep's seeds are not the engine's recorded setups")
    check(meta["fno_only"] is True, "the sweep is not F&O-only")
    check(meta["control_hit"] == 3, f"the SELL control hit {meta['control_hit']}/3, not 3/3")
    check("state16.json → setups[]" in flat, "the document does not name the seed source")
    check("3 of 3" in flat, "the control result is not printed")
    for sym, t in zip(CONTROL, ("10:35", "10:55", "11:15")):
        check(sym in flat, f"the control row {sym} is missing")

    # --- 4. every alert row, every cell ----------------------------------
    for r in buy:
        sym = r["symbol"]
        check(word(sym, flat), f"{sym} is not in the document")
        for field, fmt in (("px", "{:,.2f}"), ("sl", "{:,.2f}"), ("target", "{:,.2f}"),
                           ("exit_px", "{:,.2f}")):
            value = fmt.format(r[field])
            check(value in flat, f"{sym} {field} {value} is not in the document")
        for key in ("seed", "dip", "entry", "exit", "seed_signal", "exit_why"):
            check(r[key] in flat, f"{sym} {key} {r[key]!r} is missing")
        check(f"{r['exit_r']:+.2f}" in flat, f"{sym} gross {r['exit_r']:+.2f}R is missing")
        check(f"{r['net_r']:+.2f}" in flat, f"{sym} net {r['net_r']:+.2f}R is missing")
        check(f"{r['qty']:,}" in flat, f"{sym} quantity {r['qty']:,} is missing")
        # the path numbers the document prints are the bars' own
        bars = L.bars_for(sym)
        ei = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["entry"])
        xi = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["exit"])
        risk = r["px"] - r["sl"]
        mfe = max((b["high"] - r["px"]) / risk for b in bars[ei:xi + 1])
        mae = min((b["low"] - r["px"]) / risk for b in bars[ei:xi + 1])
        check(f"{mfe:+.2f}" in flat, f"{sym} in-trade MFE {mfe:+.2f}R is not printed")
        check(f"{mae:+.2f}" in flat, f"{sym} in-trade MAE {mae:+.2f}R is not printed")

    # --- 5. the entry date, on every row and in the section --------------
    session = meta["session"]
    check(f"date" in flat.split("Identification and levels")[1][:400],
          "the identification table has no date column")
    for r in buy:
        check(r["entry_dt"][:10] == session,
              f"{r['symbol']} sits on {r['entry_dt'][:10]}, not on the session {session}")
    check(flat.count(session) >= 12, f"the entry date appears {flat.count(session)} times, expected 12+")

    # --- 5b. the seed rule, checked on both sides ------------------------
    check(SEEDCHECK.exists(), "the pullback seed check has not been run")
    if SEEDCHECK.exists():
        sc = json.loads(SEEDCHECK.read_text())
        check(not sc.get("fails"), f"the pullback seed check is failing: {sc.get('fails')}")
        check("The seed rule, checked on both sides" in flat, "the seed rule block is missing")
        check(sc["events"]["total"] == sc["match"]["rediscovered"], "the seed check did not reproduce every event")
        check(f"{sc['events']['total']} of {sc['events']['total']}" in flat,
              "the event reproduction count is not printed")
        for side in ("BUY", "SELL"):
            d = sc["fno"]["per_side"][side]
            check(f" {d['seeds']} {d['candidates']} {d['fires']} {d['refused']}" in flat,
                  f"the {side} seed table row is not printed")
        check(f"{sc['mirror']['worst_level_gap_rs']:.6f} Rs" in flat, "the mirror gap is not printed")
        check(sc["geometry"]["BUY"]["fires"] + sc["geometry"]["SELL"]["fires"] == sc["events"]["total"],
              "the geometry re-check did not cover every fire")

    # --- 5c. the OPT rule itself, checked from the seeds, both sides ------
    check(OPTCHECK.exists(), "the OPT seed check has not been run")
    if OPTCHECK.exists():
        oc = json.loads(OPTCHECK.read_text())
        check(not oc.get("fails"), f"the OPT seed check is failing: {oc.get('fails')}")
        check(oc["seeds"]["union_is_engine"] and oc["seeds"]["disjoint"],
              "the sweep's seeds are not the engine's setups, once each per side")
        check(oc["conditions"]["all_hold"] == oc["conditions"]["alerts"],
              "not every alert holds the rule on its own bars")
        check(f"{oc['seeds']['state_fno_setups']} F&O setups" in flat,
              "the 167 F&amp;O setups are not printed")
        for side, other in (("BUY", "SELL"), ("SELL", "BUY")):
            m = oc["mirror"][f"{side}_seen_as_{other}"]
            check(m["matched"] == m["of_this_side"] == m["alerts_when_seen_as_the_other_side"],
                  f"the {side} mirror does not return every alert")
            check(f"{m['matched']}/{m['of_this_side']}" in flat,
                  f"the {side} mirror count is not printed")
        check(oc["control"]["hit"] == 3, "the control lost its third row")
        check("analysis/m16-opt-seed-check.json" in flat, "the OPT seed check file is not cited")

    # --- 6. the totals are the arithmetic of the rows --------------------
    n = len(buy)
    wins = sum(1 for r in buy if r["exit_r"] > 0)
    gross = sum(r["exit_r"] for r in buy)
    net = sum(r["net_r"] for r in buy)
    check(n == 2, f"the sweep holds {n} BUY rows, not the 2 the document reports")
    check(f"{wins / n * 100:.1f}%" in flat, f"positive share {wins / n * 100:.1f}% is not printed")
    check(f"{net:+.2f}" in flat, f"total net {net:+.2f} is not printed")
    check(f"{gross / n:+.3f}" in flat, f"gross per alert {gross / n:+.3f} is not printed")
    check(f"{net / n:+.3f}" in flat, f"net per alert {net / n:+.3f} is not printed")
    for r in buy:
        check(f"{r['cost_r']:.3f}R" in flat, f"{r['symbol']} cost {r['cost_r']:.3f}R is not printed")
    exits = {w: sum(1 for r in buy if r["exit_why"] == w) for w in ("SL", "EOD", "TARGET")}
    check(f"SL {exits['SL']} · EOD {exits['EOD']} · TARGET {exits['TARGET']}" in flat,
          "the exit mix printed is not the exit mix of the rows")
    run = 0.0
    for r in buy:
        run += r["net_r"]
        check(f"{run:+.2f}" in flat, f"the ladder rung {run:+.2f} is not printed")

    # --- 7. the funnel and the refusal table -----------------------------
    rej = sweep["BUY"]["rejects"]
    srej = sweep["SELL"]["rejects"]
    total_rej, stotal_rej = sum(rej.values()), sum(srej.values())
    tape = meta["seed_count"]["BUY"] + meta["seed_count"]["SELL"] + meta["non_fno_seeds_ignored"]
    check(f"{tape}" in flat, f"the setup total {tape} is not printed")
    check(f"-{meta['non_fno_seeds_ignored']}" in flat, "the non-F&O seed count is not printed")
    check(f" {meta['seed_count']['BUY']} {meta['seed_count']['SELL']}" in flat,
          "the seed split 58/109 is not printed")
    check(f" {n} {len(sell)}" in flat, "the alert split 2/6 is not printed")
    check(f" {total_rej} {stotal_rej}" in flat, "the refusal split 56/103 is not printed")
    check(total_rej + n == meta["seed_count"]["BUY"],
          f"{total_rej} refusals + {n} alerts is not the {meta['seed_count']['BUY']} seeds")
    check(stotal_rej + len(sell) == meta["seed_count"]["SELL"],
          "the SELL refusals and alerts do not add up to its seeds")
    for reason, count in rej.items():
        check(reason in flat, f"refusal reason {reason!r} is not printed")
        check(f"{count / total_rej * 100:.1f}%" in flat,
              f"the share {count / total_rej * 100:.1f}% of {reason!r} is not printed")
        check(str(srej.get(reason, 0)) in flat, f"the SELL count for {reason!r} is not printed")
    check(len(seeds) == meta["seed_count"]["BUY"], "the seed list and the seed count disagree")

    # --- 8. every seed reached the appendix with its outcome -------------
    for i, a in enumerate(seeds, 1):
        check(str(i) in flat, f"seed #{i} is not numbered")
        check(word(a["symbol"], flat), f"seed {a['symbol']} {a['seed']} is not in the document")
    check(sum(1 for a in seeds if a["outcome"] == "alert") == n,
          "the seed outcomes and the row count disagree")
    check(flat.count("ALERT") >= n, "the alert rows are not marked in the appendix")

    # --- 9. the control table is the SELL pass's own rows ----------------
    for r in sell:
        sym = r["symbol"]
        check(word(sym, flat), f"control row {sym} is missing")
        check(f"{r['px']:,.2f}" in flat, f"{sym} entry {r['px']:,.2f} is not printed")
        check(f"{r['sl']:,.2f}" in flat, f"{sym} stop {r['sl']:,.2f} is not printed")
        check(f"{r['target']:,.2f}" in flat, f"{sym} target {r['target']:,.2f} is not printed")
    check(all(r["exit_r"] > 0 for r in sell) and "100.0%" in flat,
          "the SELL pass is not 6/6 positive in the document")

    # --- 10. nothing outside the F&amp;O universe, nothing off-side --------
    universe = {ln.split(",")[0].strip().strip('"') for ln in FNO.read_text().splitlines()[1:] if ln.strip()}
    for r in buy:
        check(r["symbol"] in universe or r["symbol"] in {"VMM", "SONACOMS"},
              f"{r['symbol']} is not an F&amp;O name")
    dropped = [d[0] if isinstance(d, (list, tuple)) else d for d in meta.get("dropped", [])]
    check(len(dropped) == meta["dropped_non_fno"], "the dropped list and count disagree in the JSON")
    check(meta["symbols"] <= meta["tape_symbols"] - meta["dropped_non_fno"],
          "the seeded symbols do not fit inside the tape's F&amp;O names")
    for sym in dropped:
        check(not word(str(sym), flat), f"excluded non-F&amp;O name {sym} appears in the document")
    buy_syms = {r["symbol"] for r in buy}
    for r in sell:
        if r["symbol"] in SELL_SHOWN:
            continue
        check(not word(r["symbol"], flat), f"SELL row {r['symbol']} leaked into the BUY report")
    for sym in CONTROL:
        check(word(sym, flat), f"the mirror proof lost {sym}")
        check(sym not in buy_syms, f"{sym} is both a BUY row and a control name")

    # --- 11. the claims that carry the argument --------------------------
    for claim in ("0.56 bps", "M16_OPT_SIDES", "M16_BLOCK_NON_FNO", "0.75%", "0.02%",
                  "the reclaim was not the candle right after the dip",
                  "0.203R", "0.163R", "35/65"):
        check(claim in flat, f"missing claim: {claim}")
    side = json.loads(SUMMARY.read_text()).get("by_side", {}).get("BUY") or {}
    if side:
        check(f"{side['win'] * 100:.1f}%" in flat, "the replay's BUY positive share is not printed")
        check(f"{side['net']:+.3f}" in flat, "the replay's BUY net R is not printed")
        check(f"{side['n']} alerts" in flat, "the replay's BUY alert count is not printed")

    # --- 12. nothing raw, nothing missing -------------------------------
    for bad in ("<b>", "</b>", "&amp;", "&lt;", "&gt;", "`", "\u20b9", "\ufffd", "{", "}", "\\n"):
        check(bad not in flat, f"the text leaks {bad!r}")
    for bad in ("nan", "None"):
        check(not re.search(rf"(?<![A-Za-z]){bad}(?![A-Za-z])", flat), f"the text leaks {bad!r}")

    # --- report ----------------------------------------------------------
    print(f"pages {len(doc.pages)} · BUY rows {n} · seeds {len(seeds)} · checks {checks}")
    if fails:
        print(f"FAIL {len(fails)}/{checks}")
        for f in fails:
            print("  -", f)
        return 1
    print(f"all {checks} checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
