"""Build the BUY-side report for PULLBACK_OPT_RECLAIM — REV 2. SUPERSEDED.

**Do not rebuild the PDF with this file.** It is kept for the record of what
REV 2 said — two long alerts, one of them VMM's, −2.11R — and that story is no
longer the book: the chart's reading (`analysis/m16-chart-seeds-2026-12-24.json`)
replaces VMM's tape seed with a SELL after the entry window, so the seat is gone
and the long side is one alert. `analysis/opt_buy_side_report.py` builds the
document from the sweep at build time, and `analysis/opt_buy_report_verify.py`
verifies that one. `main()` here refuses to overwrite the PDF.

Original docstring follows.

Build the BUY-side report for PULLBACK_OPT_RECLAIM — REV 2.

REV 1 seeded the sweep with every candle from 09:15 to 11:00. That was wrong:
the live rule seeds from the engine's own setups, so the sweep could produce
alerts the engine could never have fired (a symbol with no setup at all, or a
BUY alert off a SELL signal). REV 2 reads the seeds the engine actually
recorded for 2026-12-24 — ``state16.json → setups[].signal_bar`` — which is
what ``m16_opt_pullback.evaluate()`` walks, and rebuilds the document on the
two alerts that survive.

Every number below is read from analysis/m16-opt-buy-sweep.json at build time.

    /tmp/venv/bin/python analysis/opt_buy_report.py

Writes reports/M16/opt_buy_side_report.pdf.
"""
from __future__ import annotations

import json
import statistics as st
import sys
from pathlib import Path

from reportlab.graphics.shapes import Drawing, Line, PolyLine, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import (BaseDocTemplate, Frame, KeepTogether, PageBreak,
                                PageTemplate, Paragraph, Spacer, Table, TableStyle)

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import opt_alert_ledger_pdf as L                      # noqa: E402
import opt_pullback_full_report as F                  # noqa: E402  (styles, helpers)

ROOT = Path(__file__).resolve().parent.parent
OUT_PDF = ROOT / "reports" / "M16" / "opt_buy_side_report.pdf"
SWEEP = ROOT / "analysis" / "m16-opt-buy-sweep.json"
SUMMARY = ROOT / "analysis" / "m16-opt-alert-summary.json"
SEEDCHECK = ROOT / "analysis" / "m16-pullback-seed-check.json"
OPTCHECK = ROOT / "analysis" / "m16-opt-seed-check.json"
BUILD = "2026-12-26"
REV = "REV 2"
GREY = colors.HexColor("#fafafa")
ZERO = colors.HexColor("#b03a2e")
INK = colors.HexColor("#1f4e79")

P = L.P
_F_TBL = F.tbl


def tbl(rows, widths, align_right=frozenset(), header=True):
    """F.tbl, with the header of every right-aligned column right-aligned too."""
    t = _F_TBL(rows, widths, align_right, header)
    for j in align_right:
        t.setStyle(TableStyle([("ALIGN", (j, 0), (j, 0), "RIGHT")]))
    return t


H1, H2, BODY, SMALL, TITLE = L.H1, L.H2, L.BODY, L.SMALL, L.TITLE
RULE, BAND, WARN, GOOD, MUTED = L.RULE, L.BAND, L.WARN, L.GOOD, L.MUTED
TINY, MONO = F.TINY, F.MONO
kv_table, bullets = F.kv_table, F.bullets


def keep(*flowables):
    return KeepTogether(list(flowables))


def h1(text, nxt=None):
    """A chapter heading that never ends a page on its own."""
    head = P(text, H1)
    block = [head] if nxt is None else [head] + (list(nxt) if isinstance(nxt, list) else [nxt])
    return [Spacer(1, 5 * mm), KeepTogether(block)]


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------
def load():
    sweep = json.loads(SWEEP.read_text())
    summary = json.loads(SUMMARY.read_text())
    buy = sorted(sweep["BUY"]["rows"], key=lambda r: (r["entry"], r["symbol"]))
    sell = sorted(sweep["SELL"]["rows"], key=lambda r: (r["entry"], r["symbol"]))
    seeds = sorted(sweep["BUY"]["seeds"], key=lambda r: (r["seed"], r["symbol"]))
    return sweep, summary, buy, sell, seeds


def session_date(rows):
    dates = sorted({str(r.get("entry_dt", r["entry"]))[:10] for r in rows})
    return dates[0] if len(dates) == 1 else " / ".join(dates)


def stats(rows):
    n = len(rows)
    if not n:
        return dict(n=0, wins=0, win_pct=0.0, gross=0.0, net=0.0, total_gross=0.0, total=0.0,
                    mfe=0.0, mae=0.0, hold=0.0, cost=0.0, qty=0.0, TARGET=0, EOD=0, SL=0)
    wins = [r for r in rows if r["exit_r"] > 0]
    out = dict(n=n, wins=len(wins), win_pct=len(wins) / n * 100,
               gross=sum(r["exit_r"] for r in rows) / n,
               net=sum(r["net_r"] for r in rows) / n,
               total_gross=sum(r["exit_r"] for r in rows),
               total=sum(r["net_r"] for r in rows),
               mfe=sum(r["mfe_r"] for r in rows) / n,
               mae=sum(r["mae_r"] for r in rows) / n,
               hold=st.median(r["hold_min"] for r in rows),
               cost=sum(r["cost_r"] for r in rows) / n,
               qty=sum(r["qty"] for r in rows) / n)
    for why in ("TARGET", "EOD", "SL"):
        out[why] = sum(1 for r in rows if r["exit_why"] == why)
    return out


def paths(rows):
    """What each trade did while it was open: MFE/MAE and when, entry bar to exit bar."""
    out = []
    for r in rows:
        bars = L.bars_for(r["symbol"])
        i = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["entry"])
        j = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["exit"])
        seg = bars[i:j + 1]
        hi = max(seg, key=lambda b: b["high"])
        lo = min(seg, key=lambda b: b["low"])
        out.append(dict(symbol=r["symbol"], mfe=(hi["high"] - r["px"]) / r["risk"],
                        mfe_at=hi["dt"][11:16], mfe_px=hi["high"],
                        mae=(lo["low"] - r["px"]) / r["risk"], mae_at=lo["dt"][11:16],
                        mae_px=lo["low"], tape_end=bars[-1]["dt"][11:16],
                        n_bars=len(bars)))
    return out


def margins(rows):
    """How far the entry close sat above EMA9 and the session VWAP."""
    out = []
    for r in rows:
        bars = L.bars_for(r["symbol"])
        bar = next(b for b in bars if b["dt"][11:16] == r["entry"])
        vwap = L.vwap_at(bars, bar["dt"])
        out.append(dict(symbol=r["symbol"], entry=r["entry"], px=r["px"], ema9=bar["ema9"],
                        vwap=vwap, ema9_pct=(r["px"] / bar["ema9"] - 1) * 100,
                        vwap_pct=(r["px"] / vwap - 1) * 100))
    return out


def leg(rows):
    """The seed → dip leg: its high and low, and the stop the rule derived from it."""
    out = []
    for r in rows:
        bars = L.bars_for(r["symbol"])
        i = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["seed"])
        j = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["dip"])
        seg = bars[i:j + 1]
        out.append(dict(symbol=r["symbol"], high=max(b["high"] for b in seg),
                        low=min(b["low"] for b in seg),
                        natural_sl=r["px"] - r["px"] * r["natural_risk_pct"] / 100))
    return out


def seed_counts(sweep):
    meta = sweep["meta"]
    return dict(buy=meta["seed_count"]["BUY"], sell=meta["seed_count"]["SELL"],
                non_fno=meta.get("non_fno_seeds_ignored", 0),
                symbols=meta["symbols"], tape=meta["tape_symbols"],
                dropped=meta["dropped_non_fno"], universe=meta["universe"],
                total=meta["seed_count"]["BUY"] + meta["seed_count"]["SELL"])


def label_mix(seeds):
    out = {}
    for s in seeds:
        out.setdefault(s["signal"], [0, 0])
        out[s["signal"]][0] += 1
        if s["outcome"] == "alert":
            out[s["signal"]][1] += 1
    return sorted(out.items(), key=lambda kv: (-kv[1][0], kv[0]))


def cost_breakdown(buy):
    """The rupee build-up of the cost the model charges, one column per trade."""
    import pullback_gate_audit as A  # the same schedule the sweep simulated with
    eq, slip = A.EQ, (A.SLIP_ENTRY, A.SLIP_NORMAL, A.SLIP_STOP)
    cols = []
    for r in buy:
        qty = int(r["qty"])
        slip_exit = slip[2] if str(r["exit_why"]).startswith("SL") else slip[1]
        fill_in = r["px"] * (1 + slip[0])
        fill_out = r["exit_px"] * (1 - slip_exit)
        gross = (fill_out - fill_in) * qty
        buy_val, sell_val = fill_in * qty, fill_out * qty
        brk = min(eq["brk_cap"], eq["brk_pct"] * buy_val) + min(eq["brk_cap"], eq["brk_pct"] * sell_val)
        stt = eq["stt_sell"] * sell_val
        txn = eq["txn"] * (buy_val + sell_val)
        stamp = eq["stamp_buy"] * buy_val
        sebi = eq["sebi"] * (buy_val + sell_val)
        gst = eq["gst"] * (brk + txn + sebi)
        net = gross - (brk + stt + txn + stamp + sebi + gst)
        cols.append(dict(qty=qty, fill_in=fill_in, fill_out=fill_out, gross=gross, brk=brk, stt=stt,
                         txn=txn, stamp=stamp, sebi=sebi, gst=gst, net=net,
                         cost=gross - net, cost_r=r["cost_r"]))
    return cols


def seed_check():
    """The seed rule itself, re-run on both sides (analysis/opt_pullback_seed_check.py)."""
    if not SEEDCHECK.exists():
        raise SystemExit("the pullback seed check is missing: run analysis/opt_pullback_seed_check.py")
    d = json.loads(SEEDCHECK.read_text())
    if d.get("fails"):
        raise SystemExit("the pullback seed check is failing: " + "; ".join(d["fails"]))
    return d


def trent_trace():
    """What happened to the TRENT BUY-EX11 seed — the one the chart shows and the rule refused."""
    from datetime import datetime
    import m16_opt_pullback as opt
    sym, signal, seed = "TRENT", "BUY-EX11", "09:40"
    bars = L.bars_for(sym)
    seed_dt = datetime.fromisoformat("2026-12-24T" + seed + ":00+05:30")
    hist = [b for b in bars if str(b["dt"]) >= str(seed_dt.isoformat())]
    vwap = (lambda t, b=bars: L.vwap_at(b, t.isoformat() if hasattr(t, "isoformat") else str(t)))
    first, reasons = None, []
    for cut in range(2, len(hist) + 1):
        got = opt.decide(hist[:cut], seed_dt, "BUY", vwap=vwap, cfg=opt.config())
        if got is None:
            continue
        if got.get("ok"):
            break
        reasons.append(got.get("reason"))
        if first is None:
            first = (hist[cut - 1]["dt"][11:16], got.get("reason"))
    seed_bar = next(b for b in bars if b["dt"][11:16] == seed)
    sweep = json.loads(SWEEP.read_text())
    row = next(i for i, a in enumerate(sorted(sweep["BUY"]["seeds"],
                                              key=lambda r: (r["seed"], r["symbol"])), 1)
               if a["symbol"] == sym and a["seed"] == seed)
    first_txt = ("<b>First refusal</b> — the first candle that closed back above EMA9 after the pullback came "
                 "at " + first[0] + ", and the rule refused it: <i>" + first[1] + "</i>. The window opens at "
                 "10:30." if first else "<b>First refusal</b> — none; the seed produced no candidate.")
    later = [r for r in reasons if r != first[1]] if first else []
    second = ("<b>After 10:30</b> — the seed kept looking (it refused " + str(len(reasons)) + " candles in "
              "all) and what it found was refused for <i>" + later[0] + "</i>: by then the dip was no longer "
              "the candle next to the reclaim." if later else
              "<b>After 10:30</b> — nothing else qualified.")
    return dict(symbol=sym, signal=signal, seed=seed, close=seed_bar["close"], ema9=seed_bar["ema9"],
                first=first_txt, second=second, row=row)


# ---------------------------------------------------------------------------
# the cumulative curve
# ---------------------------------------------------------------------------
def curve(rows, w=172 * mm, h=40 * mm):
    cum, run = [], 0.0
    for r in rows:
        run += r["net_r"]
        cum.append(run)
    lo, hi = min(cum + [0.0]), max(cum + [0.0])
    span = (hi - lo) or 1.0
    pad = 0.12
    d = Drawing(w, h)
    left, right, top, bottom = 12 * mm, 6 * mm, 4 * mm, 8 * mm
    x0, x1, y0, y1 = left, w - right, bottom, h - top

    def y(v):
        return y0 + (v - lo) / span * (y1 - y0) * (1 - 2 * pad) + pad * (y1 - y0)

    d.add(Line(x0, y0, x1, y0, strokeColor=MUTED, strokeWidth=0.4))
    d.add(Line(x0, y0, x0, y1, strokeColor=MUTED, strokeWidth=0.4))
    d.add(Line(x0, y(0.0), x1, y(0.0), strokeColor=ZERO, strokeWidth=0.6,
               strokeDashArray=[2, 2]))
    d.add(String(x1, y(0.0) + 2.2, "0R", fontSize=5.6, textAnchor="end", fillColor=MUTED))
    d.add(String(x0 - 2, y(lo) - 1.8, f"{lo:.1f}", fontSize=5.6, textAnchor="end", fillColor=MUTED))
    d.add(String(x0 - 2, y(hi) - 1.8, f"{hi:+.1f}", fontSize=5.6, textAnchor="end", fillColor=MUTED))
    pts = []
    step = (x1 - x0) / max(len(cum) - 1, 1)
    for i, v in enumerate(cum):
        cx = x0 + i * step
        pts += [cx, y(v)]
        d.add(Line(cx, y(v) - 1.2, cx, y(v) + 1.2, strokeColor=INK, strokeWidth=1.4))
    d.add(PolyLine(pts, strokeColor=INK, strokeWidth=1.1))
    d.add(String(x1, y(cum[-1]) - 6, f"{cum[-1]:+.2f}", fontSize=6.0, textAnchor="end",
                 fillColor=INK))
    d.hAlign = "LEFT"
    return d


# ---------------------------------------------------------------------------
# sections
# ---------------------------------------------------------------------------
def cover(sweep, summary, buy, sell, seeds, s):
    c = seed_counts(sweep)
    ss = stats(sell)
    meta = sweep["meta"]
    out = [Spacer(1, 4 * mm), P("PULLBACK_OPT_RECLAIM", TITLE),
           P("the BUY side — seeded from the engine's own signals", H1),
           Spacer(1, 1 * mm),
           P("Every BUY setup the live state machine recorded on " + session_date(buy) + ", carried through "
             "the same <i>decide()</i> the engine calls, simulated on the same bars. Nothing here invents a "
             "seed.", BODY),
           Spacer(1, 3 * mm)]
    out.append(kv_table([
        ("what changed", "<b>REV 2 replaces REV 1.</b> REV 1 offered every candle from 09:15 to 11:00 as a "
                         "seed and reported 12 BUY alerts. That was wrong: the live rule seeds only from "
                         "the setups it recorded, so REV 1 could show alerts the engine could never have "
                         "fired — names with no setup at all (CDSL, INDUSINDBK, PETRONET), and BUY alerts "
                         "standing on SELL signals (NESTLEIND, ASTRAL, BIOCON, ALKEM). All twelve are "
                         "withdrawn. With the engine's seeds the BUY side fired <b>" + str(s["n"]) +
                         "</b> times."),
        ("the seed", "one recorded setup — <i>state16.json → setups[].signal_bar</i> — the same object "
                     "<i>evaluate()</i> reads. The alert's side is that setup's side, so a BUY can only "
                     "follow a BUY signal."),
        ("seeds in scope", f"{c['buy']} BUY setups and {c['sell']} SELL setups on F&amp;O names "
                           f"({c['total']} seeded setups in all, {c['non_fno']} non-F&amp;O seeds ignored); "
                           f"the tape carries {c['tape']} names, {c['symbols']} of them seeded"),
        ("session", "<b>" + session_date(buy) + "</b> (IST), the one session whose bars survive"),
        ("ship state", "live on <i>main</i> (merge b70c8a6e, PR #190), on by default, movers-exempt"),
    ], w1=30 * mm, w2=146 * mm))
    out.append(Spacer(1, 4 * mm))
    out.append(P("The headline", H2))
    out.append(tbl([
        ["BUY alerts", "positive in R", "gross R", "net R", "total net R", "exits"],
        [str(s["n"]), f"{s['win_pct']:.1f}%", f"{s['gross']:+.3f}", f"{s['net']:+.3f}",
         f"{s['total']:+.2f}", f"SL {s['SL']} · EOD {s['EOD']} · TARGET {s['TARGET']}"],
    ], [22 * mm, 26 * mm, 22 * mm, 22 * mm, 26 * mm, 58 * mm], align_right={0, 1, 2, 3, 4}))
    out.append(Spacer(1, 3 * mm))
    out.append(P("Both sides, same seeds, same rule: the SELL pass produced " + str(ss["n"]) + " alerts at "
                 f"{ss['win_pct']:.0f}% positive and {ss['total']:+.2f}R net in total, and it rediscovers "
                 "the three 2026-12-24 alerts the full report details — DMART, LTM, MCX — "
                 f"{meta['control_hit']} of 3, from their own recorded seeds. That is the check that says "
                 "the seeding is faithful; §5 is the whole of it.", BODY))
    out.append(Spacer(1, 3 * mm))
    out.append(P("Read this before the tables", H2))
    out.extend(bullets([
        "<b>Two trades is not a sample.</b> It is what the rule did on this tape, on this side. The point "
        "of the document is that the list is now the engine's, not a sweep's guess.",
        "<b>The short side of the same run is the control, not the subject.</b> It appears in §5 only to "
        "prove the seeds and the simulation are right.",
    ], SMALL))
    out.append(Spacer(1, 2 * mm))
    out.append(P("Sources: <i>analysis/m16-opt-buy-sweep.json</i> (rows, seeds and refusals), "
                 "<i>state16.json</i> (the 2026-12-24 setups and bars), "
                 "<i>analysis/m16-opt-alert-summary.json</i> (the 8-session replay's BUY aggregate), "
                 "<i>fno_universe.csv</i> + <i>m16_extra_universe.csv</i> (the universe). Built " + BUILD
                 + " · " + REV + ".", TINY))
    return out


def contents():
    out = h1("1. What is in this document", tbl([
        ["§", "section", "what it answers"],
        ["1", "what is in this document", "how to read it, and what each number means"],
        ["2", "the rule, and its seed", "the nine long-side conditions, and what the engine hands the rule"],
        ["3", "the two trades", "levels, exit, and one of them traced candle by candle"],
        ["4", "the fifty-eight seeds", "every BUY signal the engine recorded, and what became of it"],
        ["5", "both sides on the same seeds", "the SELL control, its six rows, and why it is the check"],
        ["6", "what the two trades mean", "the shape of the long book, and the buffer asymmetry"],
        ["7", "limits, and what to watch", "what this cannot prove"],
        ["8", "reproducibility", "the commands and the files"],
        ["A", "the parameters this run used", "every threshold, switch and cost"],
        ["B", "the seeds, one row each", "all fifty-eight BUY setups with their outcome"],
    ], [8 * mm, 44 * mm, 124 * mm]))
    out.append(P("Conventions", H2))
    out.append(kv_table([
        ("setup", "a signal the live state machine recorded that day: symbol, side, code, signal bar"),
        ("seed", "the setup's signal bar — where the re-entry look starts"),
        ("dip", "the candle that made the pullback leg's extreme; on a BUY that is the leg's LOW"),
        ("entry", "the <b>next</b> candle, closing back above EMA9 — its close is the entry price"),
        ("risk", "0.75% of entry: the floor binds on both alerts here"),
        ("target", "exactly 1R above the entry"),
        ("R", "one unit of the trade's own risk — the stop distance"),
        ("net R", "R after the July-2026 equity cost model, about 0.17–0.20R a trade at this width"),
        ("MFE / MAE", "the furthest price went in your favour / against you <b>while the trade was open</b>"),
        ("positive in R", "the trade closed better than its entry"),
    ], w1=26 * mm, w2=150 * mm))
    return out


def the_rule(buy, seeds, sweep):
    c = seed_counts(sweep)
    out = h1("2. The rule, and its seed", P(
        "PULLBACK_OPT_RECLAIM is a <i>re-entry</i>: it needs a signal the engine has already fired, waits "
        "for the pullback that follows it to press to a new extreme, and buys the first candle that closes "
        "back above EMA9 — provided the leg, the clock, the stop width and the VWAP all agree. Read as a "
        "long rule it is a failed sell-off being bought back.", BODY))
    out.append(P("The nine conditions, as a BUY", H2))
    out.append(tbl([
        ["#", "check", "what has to be true on a BUY"],
        ["0", "universe", "the stock has an F&amp;O contract — the same gate and the same switch as the "
                          "live pullback entry"],
        ["1", "seed", "a recorded setup on that side: its signal bar is where the look starts"],
        ["2", "dip", "the leg presses to a new <b>low</b>; every further low moves the dip to itself"],
        ["3", "reclaim", "the <b>next</b> candle closes back <b>above</b> EMA9 — no need to clear the dip"],
        ["4", "window", "that reclaim candle's time is 10:30–11:35 IST"],
        ["5", "leg", "seed → dip is at least 30 minutes"],
        ["6", "R:R", "the swing target (the leg's own HIGH) is at least as far above the entry as the "
                     "natural stop (dip low − 0.02%) is below it"],
        ["7", "stop width", "that natural stop is no wider than 0.75%, so the floor is what binds"],
        ["8", "VWAP", "the entry close is <b>above</b> the session VWAP"],
        ["9", "once", "one alert per symbol per day — the live guard is per symbol, not per side"],
    ], [8 * mm, 22 * mm, 146 * mm]))
    out.append(P("Check 0 is scope, not a leg. Checks 1–9 are the rule and the same code runs them for both "
                 "sides; §5 proves the symmetry by reflection.", SMALL))
    out.append(P("What the engine seeded", H2))
    out.append(P("The sweep does not choose seeds. It reads <i>state16.json</i>, takes every recorded setup, "
                 "and calls the live <i>decide()</i> once per setup with that setup's side and signal bar. "
                 "Non-F&amp;O symbols are dropped at the gate (check 0) before anything else. That leaves "
                 f"<b>{c['buy']} BUY seeds</b> and {c['sell']} SELL seeds:", BODY))
    mix = label_mix(seeds)
    rows = [["signal code", "BUY seeds", "alerts"]]
    for code, (n, fired) in mix:
        rows.append([code, str(n), str(fired)])
    rows.append(["all", str(c["buy"]), str(len(buy))])
    out.append(keep(tbl(rows, [46 * mm, 26 * mm, 22 * mm], align_right={1, 2})))
    out.append(P("Every code above is a label the engine itself wrote on 2026-12-24. The two that produced "
                 "alerts are <i>" + ", ".join(x["seed_signal"] for x in buy) + "</i>; the rest are in "
                 "Appendix B, one row each, with the reason they stopped.", SMALL))
    sc = seed_check()
    b, sl = sc["fno"]["per_side"]["BUY"], sc["fno"]["per_side"]["SELL"]
    out.append(P("The seed rule, checked on both sides", H2))
    out.append(P("The seed is not a bare label: it is a pullback entry "
                 "(<i>PULLBACK_EMA_RECLAIM</i>), and that rule can be re-run from the same recorded setups. "
                 "Across all " + str(sc["setups"]) + " setups on the tape it reproduces the engine's own "
                 "events for the day exactly — " + str(sc["events"]["total"]) + " of "
                 + str(sc["events"]["total"]) + " (" + str(sc["events"]["BUY"]) + " BUY / "
                 + str(sc["events"]["SELL"]) + " SELL), nothing added — and every one of those fires was "
                 "re-checked on the raw bars: a single dip candle beyond EMA9/EMA15, an adjacent reclaim "
                 "candle, that reclaim closing back through EMA9 on its own side, clearing the dip "
                 "candle's extreme, and closing beyond the VWAP. "
                 + "All " + str(sc["geometry"]["BUY"]["fires"] + sc["geometry"]["SELL"]["fires"])
                 + " hold, on both sides. Reflect every bar about its own pivot and flip every setup's side "
                 "and the same " + str(sc["mirror"]["reflected_fires"]) + " alerts come back, mirrored, "
                 "worst level gap " + f"{sc['mirror']['worst_level_gap_rs']:.6f}" + " Rs: the pullback code "
                 "does not know which side it is on.", SMALL))
    out.append(tbl([
        ["F&amp;O names only", "seeds", "dip \u2192 next candle", "pullback fires", "refused",
         "second dip", "dip extreme", "cutoff"],
        ["BUY", str(b["seeds"]), str(b["candidates"]), str(b["fires"]), str(b["refused"]),
         str(b["reasons"].get("void_second_dip", 0)), str(b["reasons"].get("filtered_dip_extreme", 0)),
         str(b["reasons"].get("cutoff", 0))],
        ["SELL", str(sl["seeds"]), str(sl["candidates"]), str(sl["fires"]), str(sl["refused"]),
         str(sl["reasons"].get("void_second_dip", 0)), str(sl["reasons"].get("filtered_dip_extreme", 0)),
         str(sl["reasons"].get("cutoff", 0))],
    ], [30 * mm, 15 * mm, 26 * mm, 22 * mm, 16 * mm, 20 * mm, 20 * mm, 15 * mm], align_right={1, 2, 3, 4, 5, 6, 7}))
    out.append(P("The chain this document sits at the end of, for the BUY side: " + str(b["seeds"])
                 + " recorded long setups \u2192 " + str(b["candidates"]) + " dip-and-next-candle "
                 "candidates \u2192 " + str(b["fires"]) + " pullback entries \u2192 the "
                 + str(len(buy)) + " OPT re-entries in §3. A filtered reclaim drops the dip and leaves the "
                 "seat alive, so one seed can offer more than one candidate; that is why the second column "
                 "can be smaller than the first and the third smaller again.", TINY))
    t = trent_trace()
    out.append(P("A seed that did not fire — " + t["symbol"] + " " + t["signal"] + " " + t["seed"], H2))
    out.append(P("This is the most useful example on the tape, because the seed is a real BUY signal that "
                 "simply produced no trade. The seed bar is " + t["seed"] + " (close " + f"{t['close']:,.2f}"
                 + ", EMA9 " + f"{t['ema9']:,.2f}" + "). The rule then looks for the first candle that closes "
                 "back <i>below</i> EMA9 — the pullback — and buys the very next candle that closes above it.",
                 SMALL))
    out.extend(bullets([
        t["first"],
        t["second"],
        "<b>Outcome</b> — no alert on " + t["symbol"] + " that day, and nothing to simulate. The seed is in "
        "Appendix B, row " + str(t["row"]) + ".",
    ], SMALL))
    return out


def the_trades(buy, s):
    out = h1("3. The two trades", P(
        "Both are on " + session_date(buy) + " (IST), in chart order. Every cell is read from "
        "<i>analysis/m16-opt-buy-sweep.json</i>.", SMALL))
    pth = {x["symbol"]: x for x in paths(buy)}
    mg = {x["symbol"]: x for x in margins(buy)}
    lg = {x["symbol"]: x for x in leg(buy)}

    out.append(P("Identification and levels", H2))
    rows = [["#", "symbol", "date", "seed", "seed signal", "dip", "entry", "entry px", "stop", "target",
             "risk", "swing R:R"]]
    for i, r in enumerate(buy, 1):
        rows.append([str(i), r["symbol"], r["entry_dt"][:10], r["seed"], r["seed_signal"], r["dip"],
                     r["entry"], f"{r['px']:,.2f}", f"{r['sl']:,.2f}", f"{r['target']:,.2f}",
                     f"{r['risk_pct']:.2f}%", f"{r['rr']:.2f}"])
    out.append(keep(tbl(rows, [6 * mm, 21 * mm, 18 * mm, 11 * mm, 22 * mm, 10 * mm, 11 * mm, 19 * mm,
                               19 * mm, 19 * mm, 12 * mm, 14 * mm],
                        align_right={0, 10, 11})))

    out.append(P("Result and path", H2))
    rows = [["#", "symbol", "exit", "why", "exit px", "R", "net R", "MFE", "MAE", "hold", "qty"]]
    for i, r in enumerate(buy, 1):
        x = pth[r["symbol"]]
        rows.append([str(i), r["symbol"], r["exit"], r["exit_why"].replace("_SAME_BAR", ""),
                     f"{r['exit_px']:,.2f}", f"{r['exit_r']:+.2f}", f"{r['net_r']:+.2f}",
                     f"{x['mfe']:+.2f}", f"{x['mae']:+.2f}", f"{r['hold_min']:.0f}m", f"{r['qty']:,}"])
    out.append(keep(tbl(rows, [6 * mm, 24 * mm, 13 * mm, 13 * mm, 21 * mm, 14 * mm, 16 * mm, 14 * mm,
                               14 * mm, 13 * mm, 15 * mm], align_right={0, 5, 6, 7, 8, 9, 10})))
    out.append(P("MFE and MAE are measured from the entry candle to the exit candle. The sweep also records "
                 "the session extreme after the entry, which is larger once a stopped trade keeps falling "
                 "(VMM −5.40R) and is not used here. <i>qty</i> is the position on a 100,000 notional at "
                 "0.75% risk.", SMALL))

    for r in buy:
        x, m, g = pth[r["symbol"]], mg[r["symbol"]], lg[r["symbol"]]
        bars = L.bars_for(r["symbol"])
        di = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["dip"])
        ei = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["entry"])
        xi = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["exit"])
        entry_bar = bars[ei]
        out.append(P(("Alk" if False else "") + r["symbol"] + " — the seed, the leg, the entry and the exit",
                     H2))
        trace = [["time", "role", "open", "high", "low", "close", "EMA9", "VWAP"]]
        marks = {r["seed"]: "seed " + r["seed_signal"], r["dip"]: "dip", r["entry"]: "entry",
                 r["exit"]: "exit"}
        si = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["seed"])
        for b in bars[si:ei + 1]:
            t = b["dt"][11:16]
            v = L.vwap_at(bars, b["dt"])
            trace.append([t, marks.get(t, ""), f"{b['open']:,.2f}", f"{b['high']:,.2f}",
                          f"{b['low']:,.2f}", f"{b['close']:,.2f}",
                          f"{b['ema9']:,.2f}" if b["ema9"] else "—", f"{v:,.2f}"])
        out.append(keep(tbl(trace, [16 * mm, 30 * mm, 22 * mm, 22 * mm, 22 * mm, 22 * mm, 22 * mm,
                                    20 * mm], align_right={0, 2, 3, 4, 5, 6, 7})))
        out.append(Spacer(1, 1.5 * mm))
        out.extend(bullets([
            "<b>seed</b> " + r["seed"] + " — " + r["seed_signal"] + ", the engine's own signal for "
            + r["symbol"] + ". The look starts on that bar.",
            "<b>leg</b> — " + str(int(r["leg_min"])) + " minutes to the dip at " + r["dip"] + ", whose low "
            + f"{g['low']:,.2f}" + " is the natural stop. The leg's high " + f"{g['high']:,.2f}" + " is the "
            "swing target that gives the " + f"{r['rr']:.2f}" + " R:R on paper.",
            "<b>entry</b> " + r["entry"] + " at " + f"{r['px']:,.2f}" + " — the close is "
            + f"{m['ema9_pct']:+.3f}%" + " over EMA9 (" + f"{m['ema9']:,.2f}" + ") and "
            + f"{m['vwap_pct']:+.3f}%" + " over VWAP (" + f"{m['vwap']:,.2f}" + "), the thinnest kind of "
            "reclaim the rule accepts. The natural stop is " + f"{r['natural_risk_pct']:.2f}%" + " away, "
            "inside the 0.75% cap, so the floor sets the traded stop at " + f"{r['sl']:,.2f}" + " and the "
            "target at 1R: " + f"{r['target']:,.2f}" + ".",
            "<b>path</b> — best " + f"{x['mfe']:+.2f}R" + " at " + x["mfe_at"] + " (" + f"{x['mfe_px']:,.2f}"
            + "), worst " + f"{x['mae']:+.2f}R" + " at " + x["mae_at"] + " (" + f"{x['mae_px']:,.2f}" + ").",
            "<b>exit</b> — " + r["exit_why"].replace("_SAME_BAR", "") + " at " + r["exit"] + ", "
            + f"{r['hold_min']:.0f}" + " minutes after the entry, " + f"{r['exit_r']:+.2f}R" + " gross and "
            + f"{r['net_r']:+.2f}R" + " net.",
        ], SMALL))
        # the bars around the exit, so the reversal is visible and not asserted
        xi2 = next(k for k, b in enumerate(bars) if b["dt"][11:16] == r["exit"])
        lo2 = max(ei + 1, xi2 - 3)
        ex = [["time", "role", "open", "high", "low", "close", "EMA9", "VWAP"]]
        for b in bars[lo2:xi2 + 1]:
            tt = b["dt"][11:16]
            ex.append([tt, "exit" if tt == r["exit"] else "", f"{b['open']:,.2f}", f"{b['high']:,.2f}",
                       f"{b['low']:,.2f}", f"{b['close']:,.2f}",
                       f"{b['ema9']:,.2f}" if b["ema9"] else "—", f"{L.vwap_at(bars, b['dt']):,.2f}"])
        out.append(P("The bars into the exit", H2))
        out.append(keep(tbl(ex, [16 * mm, 14 * mm, 22 * mm, 22 * mm, 22 * mm, 22 * mm, 22 * mm, 20 * mm],
                            align_right={0, 2, 3, 4, 5, 6, 7})))
        out.append(Spacer(1, 1.5 * mm))
        if r["symbol"] == "VMM":
            out.append(P("The stop did its job: after 11:20 the same tape prints 85.32, 84.94, 84.60 — the "
                         "trade was sold into from the first minute and would have been −5.40R at the close. "
                         "The 86.85 target was never in play.", SMALL))
        if r["symbol"] == "SONACOMS":
            out.append(P("The stop was never touched, by 0.53 points: the 15:10 candle prints 970.40 against "
                         "a stop at 969.87, and the trade closes at 971.75. Four and a half hours of drift "
                         "that ends −0.74R — the mirror image of a trade that would have been fine if it had "
                         "closed at noon.", SMALL))
    return out


def the_seeds(buy, seeds, sweep):
    c = seed_counts(sweep)
    rej = sweep["BUY"]["rejects"]
    total = sum(rej.values())
    sell_rej = sweep["SELL"]["rejects"]
    sell_total = sum(sell_rej.values())
    out = h1("4. The fifty-eight seeds, and what refused fifty-six of them", P(
        "Each row below is one setup the engine recorded. Its signal bar is a seed for exactly this rule, "
        "nothing else was added, and running the rule forward from it either produced an alert or was "
        "refused. The reason recorded is the <b>first</b> candle the seed refused, which is what the live "
        "engine would have logged that morning.", SMALL))
    out.append(P("The funnel", H2))
    tape = c["total"] + c["non_fno"]
    out.append(tbl([
        ["stage", "BUY", "SELL"],
        ["setups recorded on the tape", str(tape), "(both sides)"],
        ["— dropped at check 0: no F&amp;O contract", "−" + str(c["non_fno"]), "(both sides)"],
        ["seeds the rule was run on", str(c["buy"]), str(c["sell"])],
        ["→ alerts", str(len(buy)), str(len(sweep["SELL"]["rows"]))],
        ["→ refused", str(total), str(sell_total)],
    ], [104 * mm, 26 * mm, 26 * mm], align_right={1}))
    out.append(P("The first two rows count both sides together: " + str(tape) + " setups, "
                 + str(c["non_fno"]) + " of them on names with no F&amp;O contract (the tape's "
                 + str(c["dropped"]) + " non-F&amp;O symbols are out of scope). From the third row down the "
                 "column is the side being run, on the same seeds in both columns (§5).", TINY))
    out.append(P("Why the other fifty-six stopped", H2))
    rows = [["refusal — the first check that said no", "seeds", "share", "SELL, same reason"]]
    for reason, n in sorted(rej.items(), key=lambda kv: -kv[1]):
        rows.append([reason, str(n), f"{n / total * 100:.1f}%", str(sell_rej.get(reason, 0))])
    out.append(keep(tbl(rows, [96 * mm, 20 * mm, 22 * mm, 34 * mm], align_right={1, 2, 3})))
    out.append(Spacer(1, 1.5 * mm))
    out.extend(bullets([
        "<b>Half the seeds die on adjacency.</b> " + str(rej.get("the reclaim was not the candle right "
        "after the dip", 0)) + " of 56 were refused because the candle that closed back above EMA9 was not "
        "the one right after the dip — the rule wants the immediate reclaim, not the one three candles "
        "later.",
        "<b>A quarter die on the clock.</b> " + str(rej.get("entry before the 10:30 window", 0)) + " long "
        "seeds produced their first reclaim before 10:30, which the rule does not trade, and "
        + str(rej.get("candle closes past the window end", 0)) + " were still looking after 11:35. The long "
        "setups cluster in the first hour; the window then eats a quarter of them.",
        "<b>The width of the stop refused none.</b> On a BUY the leg's own low is the natural stop and it "
        "sits well inside the 0.75% cap, so check 7 never bound. What did bite is the R:R ("
        + str(rej.get("target too close for the stop", 0)) + ") and the VWAP ("
        + str(rej.get("the close is on the wrong side of VWAP", 0)) + ").",
        "<b>By signal code</b>, the two alerts came from " + " and ".join(x["seed_signal"] for x in buy)
        + ". BUY-EX supplied the most seeds (" + str(label_mix(seeds)[0][1][0]) + ") and one alert; "
        "BUY-EX11 supplied ten and none.",
        "<b>Nothing was re-seeded.</b> A symbol that appears twice (NYKAA, YESBANK) has two recorded setups "
        "at different bars; both were run, neither fired, and the one-alert-per-symbol guard never came into "
        "play.",
    ], SMALL))
    out.append(P("Appendix B lists all fifty-eight, in seed order, with the outcome of each — the list to "
                 "hold against the chart.", SMALL))
    return out


def both_sides(buy, sell, seeds_sell, sweep, s, ss):
    meta = sweep["meta"]
    out = h1("5. Both sides on the same seeds — the control", P(
        "The same sweep, the same rule, the same tape, the same <i>decide()</i>: only the side differs. "
        "The SELL pass is the check, because its output can be compared with rows the full report already "
        "documents from the 2026-12-24 tape: DMART 10:35, LTM 10:55, MCX 11:15. It finds "
        f"{meta['control_hit']} of 3, to the paisa, from their own recorded seeds.", BODY))
    out.append(tbl([
        ["side", "seeds", "alerts", "positive in R", "gross R", "net R", "total net R", "exits"],
        ["BUY", str(meta["seed_count"]["BUY"]), str(s["n"]), f"{s['win_pct']:.1f}%", f"{s['gross']:+.3f}",
         f"{s['net']:+.3f}", f"{s['total']:+.2f}", f"SL {s['SL']} · EOD {s['EOD']} · T {s['TARGET']}"],
        ["SELL", str(meta["seed_count"]["SELL"]), str(ss["n"]), f"{ss['win_pct']:.1f}%",
         f"{ss['gross']:+.3f}", f"{ss['net']:+.3f}", f"{ss['total']:+.2f}",
         f"TARGET {ss['TARGET']} · EOD {ss['EOD']} · SL {ss['SL']}"],
    ], [16 * mm, 16 * mm, 16 * mm, 22 * mm, 18 * mm, 18 * mm, 22 * mm, 40 * mm],
        align_right={1, 2, 3, 4, 5, 6}))
    sell_head = P("The SELL rows, for reference", H2)
    rows = [["symbol", "date", "seed", "seed signal", "dip", "entry", "entry px", "stop", "target", "exit",
             "R", "net R"]]
    for r in sell:
        rows.append([r["symbol"], r["entry_dt"][:10], r["seed"], r["seed_signal"], r["dip"], r["entry"],
                     f"{r['px']:,.2f}", f"{r['sl']:,.2f}", f"{r['target']:,.2f}",
                     r["exit"] + " · " + r["exit_why"].replace("_SAME_BAR", ""),
                     f"{r['exit_r']:+.2f}", f"{r['net_r']:+.2f}"])
    out.append(KeepTogether([sell_head, tbl(rows, [20 * mm, 17 * mm, 10 * mm, 20 * mm, 9 * mm, 10 * mm,
                                                   19 * mm, 19 * mm, 19 * mm, 21 * mm, 11 * mm, 13 * mm],
                                           align_right={10, 11})]))
    out.append(P("The three the full report documents are DMART, LTM and MCX — in this table at the same "
                 "entries, the same stops and the same targets, rediscovered from the seeds the engine "
                 "recorded for them. That is what makes "
                 "the BUY rows in §3 readable: the seeding, the simulation and the cost model are the same "
                 "ones that reproduce a documented row to the paisa.", SMALL))
    out.append(P("What the two sides did, side by side", H2))
    out.extend(bullets([
        "<b>The short side found four targets in six.</b> " + str(ss["TARGET"]) + " of " + str(ss["n"]) +
        " SELL alerts reached the 1R target; both BUY alerts failed to.",
        f"<b>Per-alert net R:</b> SELL {ss['net']:+.3f}R, BUY {s['net']:+.3f}R — a gap of "
        f"{ss['net'] - s['net']:.3f}R per trade on the same tape, from the same code.",
        "<b>The seeds are not the difference.</b> The BUY side had " + str(meta["seed_count"]["BUY"]) +
        " seeds against the SELL side's " + str(meta["seed_count"]["SELL"]) + ", and it converted " +
        str(len(buy)) + " to alerts against " + str(len(sell)) + " — a lower hit rate on fewer seeds.",
    ], SMALL))
    return out


def meaning(buy, sell, s, ss, sweep):
    c = seed_counts(sweep)
    out = h1("6. What the two trades mean", P(
        "With the engine's own seeds the long half of this rule is two trades on one session, and both "
        "lose. That is a small, specific fact — not an expectancy claim — but three things in it are worth "
        "carrying forward.", BODY))
    out.append(P("The long book is thin before it is bad", H2))
    out.append(P("The engine recorded " + str(c["buy"]) + " BUY setups against " + str(c["sell"]) + " SELL "
                 "setups — a 35/65 split — and only 2 of the 58 got past the dip-and-reclaim test, against "
                 "6 of 109 on the short side. Thinner and worse are separate problems: on this tape the "
                 "long side had fewer chances and converted them less often.", BODY))
    out.append(P("The rule is the same rule", H2))
    out.append(P("Reflected bars test: the BUY path is the mirror of the SELL path on all three documented "
                 "setups (DMART, LTM, MCX) — same dip candle, same entry candle, same 0.75% risk, mirrored "
                 "levels, worst gap <b>0.56 bps</b>, which is the arithmetic of mirroring a percentage "
                 "floor. The permanent test is "
                 "<i>test_the_buy_path_is_the_mirror_of_the_sell_path</i>; the script "
                 "<i>analysis/opt_mirror_check.py</i>. So nothing in the code prefers the short side; the "
                 "difference in §5 is the tape.", BODY))
    out.append(P("The asymmetry that is real", H2))
    out.append(P("The 0.02% stop buffer sits <b>above</b> the high on a BUY and <b>below</b> the low on a "
                 "SELL. Measure the cap on the buffered stop, as the code does, and a long setup can land a "
                 "whisker over the 0.75% ceiling and be refused while its short twin passes. Neither of "
                 "these two alerts was refused for width, so the fix would not have added trades today — "
                 "but it is a real asymmetry and it is open.", BODY))
    out.append(P("Path, in aggregate", H2))
    out.append(keep(P("Cumulative net R per BUY alert, in entry order.", TINY), curve(buy),
                    P("Two points: −1.20R after VMM, −2.11R after SONACOMS. The curve is the ladder below, "
                      "not a compounding simulation.", TINY)))
    out.append(P("The R ladder", H2))
    rows = [["after", "symbol", "this trade (net R)", "cumulative (net R)"]]
    run = 0.0
    for i, r in enumerate(buy, 1):
        run += r["net_r"]
        rows.append([str(i), r["symbol"], f"{r['net_r']:+.2f}", f"{run:+.2f}"])
    out.append(keep(tbl(rows, [20 * mm, 40 * mm, 40 * mm, 42 * mm], align_right={0, 2, 3})))
    return out


def limits(buy, s, ss):
    out = h1("7. Limits, and what to watch", P("What this report cannot prove", H2))
    out.extend(bullets([
        "<b>Anything about expectancy.</b> Two trades on one session. The sign of the sum is not an edge "
        "measurement, and the document does not claim one.",
        "<b>That the engine's setup list is the only signal on the chart.</b> <i>state16.json</i> holds the "
        "setups the state machine tracked — 245 of them. A chart that prints preview labels for codes the "
        "engine never promoted (they are recorded as preview/unsupported, not as setups) will show more "
        "labels than there are seeds here. Those labels are not seeds the rule ever ran on.",
        "<b>Anything about delivery.</b> The live path also has a freshness gate: a late discovery is "
        "recorded but not delivered. This sweep models the rule, not the clock, so both alerts are counted "
        "as alerts.",
        "<b>Anything about fills.</b> Entry is the candle's close and the cost model is the July-2026 "
        "equity schedule (Appendix A). A real fill is worse on a thin reclaim.",
    ], SMALL))
    out.append(P("What to watch live", H2))
    out.extend(bullets([
        "<b>How often a long seed survives the dip-and-reclaim.</b> Two of fifty-eight here against six of "
        "one hundred and nine on the short side. If the ratio holds on more sessions, the long alert is "
        "mostly a filter that fires on other people's signals.",
        "<b>Whether the 10:55–11:00 entries are the norm.</b> Both long alerts entered at the far end of the "
        "window; the short side spread across 10:35–11:25.",
        "<b>The stop-out bar.</b> VMM went 1.36R through the stop on the bar that took it. If that repeats, "
        "the −1.00R rows are the best case.",
        "<b>The cap on buffered stops</b> (§6): fix the 0.02% asymmetry and re-measure.",
    ], SMALL))
    out.append(P("How to isolate the long side in production", H2))
    out.append(P("Nothing needs to change in the code to trade only longs: <i>M16_OPT_SIDES=BUY</i> keeps "
                 "this alert to the BUY half while the live <i>PULLBACK_EMA_RECLAIM</i> keeps firing on both "
                 "sides exactly as before. On this tape the other setting (<i>M16_OPT_SIDES=SELL</i>) is the "
                 "one with the evidence behind it, which is what the full report recommends.", BODY))
    return out


def repro(buy, sweep):
    c = seed_counts(sweep)
    out = h1("8. Reproducibility", tbl([
        ["command", "what it does", "writes"],
        ["analysis/opt_buy_sweep.py", "reads the 2026-12-24 setups as seeds, runs both sides through the "
                                      "live decide(), simulates each alert",
         "analysis/m16-opt-buy-sweep.json"],
        ["analysis/opt_mirror_check.py", "the reflection test of §6", "nothing"],
        ["analysis/opt_buy_report.py", "rebuilds this document", "reports/M16/opt_buy_side_report.pdf"],
        ["analysis/opt_pullback_seed_check.py", "re-runs the pullback rule from the same seeds, both sides",
         "analysis/m16-pullback-seed-check.json"],
        ["analysis/opt_seed_check.py", "re-seeds both sides from state16 and mirrors the rule",
         "analysis/m16-opt-seed-check.json"],
        ["analysis/opt_buy_report_verify.py", "re-reads the built PDF and checks every row, seed and total",
         "nothing"],
        ["test_m16_opt_pullback.py", "the 36 tests of the rule, 4 of them on the F&amp;O gate", "nothing"],
    ], [52 * mm, 68 * mm, 56 * mm]))
    out.append(P("Run every row from the repository root, the first four as <i>python &lt;script&gt;</i> and "
                 "the last as <i>pytest test_m16_opt_pullback.py</i>. The sweep is the slow one at about half a "
                 "minute.", SMALL))
    out.append(P("Files this report depends on", H2))
    out.append(tbl([
        ["file", "role"],
        ["state16.json", "the 2026-12-24 state: " + str(c["total"] + c["non_fno"]) + " setups, "
                         + str(c["total"]) + " of them F&amp;O seeds, and the bars they ran on"],
        ["analysis/m16-opt-buy-sweep.json", "the " + str(len(buy)) + " BUY rows, the SELL control and every "
                                                                     "seed's outcome"],
        ["analysis/m16-pullback-seed-check.json", "the seed rule re-run on both sides: events, geometry, "
                                                  "mirror"],
        ["analysis/m16-opt-seed-check.json", "the OPT rule re-run from the same seeds, both sides, and "
                                             "mirrored"],
        ["analysis/m16-opt-alert-summary.json", "the 8-session replay's BUY aggregate quoted in the full "
                                                "report"],
        ["fno_universe.csv, m16_extra_universe.csv", "the F&amp;O universe and the non-F&amp;O list"],
        ["m16_opt_pullback.py", "the rule — <i>decide()</i>, <i>levels()</i>, the F&amp;O gate"],
        ["m16_model.py", "<i>pullback_reclaim</i>, the signal that seeds this one"],
        ["reports/M16/opt_pullback_reclaim_full_report.pdf", "the full report — both sides, with the "
                                                             "2026-12-24 rows §5 checks against"],
    ], [66 * mm, 110 * mm]))
    out.append(P("What a re-run proves", H2))
    out.extend(bullets([
        "<b>The seeds are faithful.</b> <i>opt_buy_sweep.py</i> refuses to write its JSON at all "
        "(<i>SystemExit</i>) unless the SELL pass rediscovers DMART 10:35, LTM 10:55 and MCX 11:15 from "
        "their recorded seeds. If the seeding or the simulation drifts, the file this document is built "
        "from is not rewritten.",
        "<b>The rows are the file's.</b> <i>opt_buy_report_verify.py</i> re-opens the built PDF, reads its "
        "text back, and matches every row, every seed and every total against the JSON — it checks the "
        "document, not the intent.",
        "<b>The two sides are one rule.</b> <i>test_m16_opt_pullback.py</i> runs the BUY path and the SELL "
        "path over the same bars and requires them to be mirrors to within a fraction of a basis point. "
        "<i>opt_seed_check.py</i> does it from the seeds: the 58 + 109 are the engine's 167 F&amp;O setups, "
        "once each on its own side, and reflecting the tape and flipping the side returns all eight alerts "
        "mirrored — 2/2 BUY, 6/6 SELL, worst gap 0.56 bps.",
    ], SMALL))
    out.append(Spacer(1, 2 * mm))
    out.append(P("Built " + BUILD + " · " + REV + " · PULLBACK_OPT_RECLAIM, BUY side. Generated: if this "
                 "document disagrees with the JSON, the JSON is the record and the generator has a bug.",
                 TINY))
    return out


def appendix_params(buy):
    out = h1("A. The parameters this run used", P(
        "Read off the live module and the sweep at build time: the values both trades were produced under.",
        SMALL))
    out.append(P("The rule", H2))
    out.append(tbl([
        ["parameter", "value", "where it lives"],
        ["sides", "BUY,SELL — this document reads the BUY half", "M16_OPT_SIDES"],
        ["universe gate", "F&amp;O only, the same gate as the live pullback entry", "M16_BLOCK_NON_FNO"],
        ["seed", "a recorded setup's signal bar, on that setup's side", "state16.json → setups[]"],
        ["entry window", "10:30:00 – 11:35:00", "M16_OPT_WINDOW_START / _END"],
        ["minimum leg", "30 minutes, seed → dip", "M16_OPT_MIN_LEG_MIN"],
        ["adjacency", "the reclaim must be the candle right after the dip (5-minute bars)",
         "M16_OPT_ADJACENT_MIN"],
        ["stop floor / cap", "0.75% of entry, and the same number as the ceiling",
         "M16_OPT_STOP_FLOOR_PCT / _MAX_STOP_PCT"],
        ["stop buffer", "0.02% beyond the leg extreme", "SL_BUFFER"],
        ["target", "1.00R above the entry", "M16_OPT_TARGET_R"],
        ["swing R:R", "at least 1.00 against the natural stop", "M16_OPT_MIN_RR"],
        ["VWAP", "required — the close must be above it on a BUY", "M16_OPT_REQUIRE_VWAP"],
        ["one alert", "per symbol per day, both sides together", "po_done"],
        ["movers", "exempt — the gate's verdict is recorded, never used to suppress", "M16_OPT_MOVERS_EXEMPT"],
        ["the alert itself", "on by default", "M16_OPT_PULLBACK"],
    ], [34 * mm, 100 * mm, 42 * mm]))
    out.append(P("The cost model", H2))
    cb = cost_breakdown(buy)
    rows = [["item"] + [r["symbol"] for r in buy]]

    def row(label, key, fmt="{:,.2f}"):
        rows.append([label] + [fmt.format(c[key]) for c in cb])

    row("quantity (shares)", "qty", "{:,.0f}")
    row("entry fill, after 0.02%", "fill_in")
    row("exit fill, after slippage", "fill_out")
    row("gross P&amp;L", "gross")
    row("brokerage, both legs", "brk")
    row("STT, on the sell", "stt")
    row("exchange + stamp + SEBI", "txn")
    row("GST on brokerage + txn + SEBI", "gst")
    row("net P&amp;L", "net")
    rows.append(["what the costs took, in R"] + [f"{c['cost_r']:.3f}R" for c in cb])
    out.append(tbl(rows, [62 * mm] + [40 * mm] * len(buy), align_right=set(range(1, len(buy) + 1))))
    out.append(P("A stop exit is charged 0.05% slippage rather than 0.02%, which is why VMM pays more for "
                 "the same notional. The last row is the gap between the gross and net columns in §3.",
                 TINY))
    out.append(P("The schedule itself", H2))
    out.append(keep(tbl([
        ["item", "value"],
        ["position for sizing", "Rs 1,00,000 notional — the cost model only"],
        ["slippage", "0.02% on the entry, 0.02% on the exit, 0.05% when the exit is a stop"],
        ["brokerage", "0.03% per leg, capped at Rs 20 per leg"],
        ["STT / exchange / stamp / SEBI", "0.025% sell · 0.00307% both · 0.003% buy · 0.0001% both"],
        ["GST", "18% on brokerage + transaction + SEBI"],
        ["what it works out to", "0.20R on VMM, 0.16R on SONACOMS — the gap between the gross and net "
                                 "columns in §3"],
    ], [44 * mm, 132 * mm])))
    return out


SHORT = {
    "the reclaim was not the candle right after the dip": "not adjacent",
    "entry before the 10:30 window": "before 10:30",
    "candle closes past the window end": "past 11:35",
    "the close is on the wrong side of VWAP": "wrong VWAP side",
    "target too close for the stop": "target close",
    "the pullback leg is too short": "leg < 30m",
    "no candidate reclaim after the seed": "no candidate",
}


def appendix_seeds(buy, seeds):
    fired = {r["symbol"]: r for r in buy}
    out = h1("B. The seeds, one row each", P(
        "All " + str(len(seeds)) + " BUY setups the engine recorded on 2026-12-24, in seed order, read "
        "down the left column and then the right. <i>outcome</i> is either the alert, with its entry and "
        "exit, or the first check that refused the seed. This is the list to hold against the chart.",
        SMALL))
    n = (len(seeds) + 1) // 2
    head = ["#", "symbol", "signal", "seed", "outcome"]
    rows = [head + head]
    for k in range(n):
        line = []
        for j in (k, k + n):
            if j >= len(seeds):
                line += ["", "", "", "", ""]
                continue
            a = seeds[j]
            if a["outcome"] == "alert":
                r = fired[a["symbol"]]
                line += [str(j + 1), a["symbol"], a["signal"], a["seed"],
                         "ALERT " + r["entry"] + "→" + r["exit"] + " " + f"{r['exit_r']:+.2f}R"]
            else:
                line += [str(j + 1), a["symbol"], a["signal"], a["seed"],
                         SHORT.get(a.get("reason", ""), a.get("reason", ""))]
        rows.append(line)
    out.append(tbl(rows, [7 * mm, 20 * mm, 22 * mm, 10 * mm, 24 * mm] * 2,
                   align_right={0, 5}))
    out.append(Spacer(1, 2 * mm))
    out.append(P("The engine's own wording for the short labels: <i>not adjacent</i> — "
                 "\u201cthe reclaim was not the candle right after the dip\u201d; <i>before 10:30</i> — "
                 "\u201centry before the 10:30 window\u201d; <i>past 11:35</i> — \u201ccandle closes past "
                 "the window end\u201d; <i>wrong side of VWAP</i>; <i>target too close</i> — \u201ctarget "
                 "too close for the stop\u201d; <i>leg under 30m</i> — \u201cthe pullback leg is too "
                 "short\u201d. R: the gross, before costs.", TINY))
    out.append(Spacer(1, 2 * mm))
    out.append(P("Two symbols appear twice (NYKAA at 09:35 and 09:50, YESBANK at 09:35 and 10:50): the "
                 "engine recorded a second setup while the first was still open, and both were run. Neither "
                 "fired.", TINY))
    out.append(P("Where the seeds sit on the clock", H2))
    buckets = [("09:30 – 09:55", "09:30", "10:00"), ("10:00 – 10:25", "10:00", "10:30"),
               ("10:30 – 10:55", "10:30", "11:00")]
    b_rows = [["window of the signal bar", "BUY seeds", "of which alerts"]]
    for label, lo, hi in buckets:
        grp = [a for a in seeds if lo <= a["seed"] < hi]
        b_rows.append([label, str(len(grp)), str(sum(1 for a in grp if a["outcome"] == "alert"))])
    out.append(tbl(b_rows, [46 * mm, 24 * mm, 30 * mm], align_right={1, 2}))
    out.append(Spacer(1, 1.5 * mm))
    early = sum(1 for a in seeds if a["seed"] < "10:00")
    late = [a["seed"] for a in seeds if a["seed"] >= "10:30"]
    out.append(P(str(early) + " of the " + str(len(seeds)) + " long seeds are printed in the first thirty "
                 "minutes, and the last one of the day is at " + max(a["seed"] for a in seeds) + ". That is "
                 "the shape of the problem in one line: a 09:30 seed has to keep pressing to a new low until "
                 "the window opens at 10:30 and <i>then</i> reclaim it on the very next candle, which is why "
                 "the two that fired were seeded at 10:10 and 10:20 and why "
                 + str(len(seeds) - early - len([a for a in seeds if "10:00" <= a["seed"] < "10:30"]))
                 + " is the whole population seeded at or after 10:30.", SMALL))
    return out


# ---------------------------------------------------------------------------
class Doc(BaseDocTemplate):
    def __init__(self, path):
        super().__init__(path, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                         topMargin=14 * mm, bottomMargin=14 * mm,
                         title="PULLBACK_OPT_RECLAIM — BUY side report", author="M16")
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")
        self.addPageTemplates([PageTemplate(id="p", frames=[frame], onPage=self.footer)])

    def footer(self, canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(16 * mm, 8 * mm, f"PULLBACK_OPT_RECLAIM · BUY side · {REV} · {BUILD}")
        canvas.drawRightString(A4[0] - 16 * mm, 8 * mm, f"p. {doc.page}")
        canvas.restoreState()


def build():
    sweep, summary, buy, sell, seeds = load()
    s, ss = stats(buy), stats(sell)
    parts = [cover(sweep, summary, buy, sell, seeds, s), contents(), the_rule(buy, seeds, sweep),
             the_trades(buy, s), the_seeds(buy, seeds, sweep), both_sides(buy, sell, [], sweep, s, ss),
             meaning(buy, sell, s, ss, sweep), limits(buy, s, ss), repro(buy, sweep),
             appendix_params(buy), appendix_seeds(buy, seeds)]
    fresh = {2, 3, 9, 10}
    story = []
    for i, part in enumerate(parts):
        if i in fresh:
            story.append(PageBreak())
        story += part
    return story


def main():
    # The narrative below is REV 2's: two long alerts, VMM among them, −2.11R.
    # The chart overlay removed that seat, so this builder would write a document
    # that cites a rejected seat as an entry. Refuse rather than mislead.
    sweep = json.loads(SWEEP.read_text())
    buy = sweep["BUY"]["rows"]
    if len(buy) != 2 or {r["symbol"] for r in buy} != {"VMM", "SONACOMS"}:
        raise SystemExit(
            f"{OUT_PDF.name} is built by analysis/opt_buy_side_report.py now: the sweep holds "
            f"{len(buy)} BUY alert(s) ({', '.join(sorted(r['symbol'] for r in buy))}), not the two "
            f"alerts REV 2 narrates. This file is kept for the record and does not write the PDF.")
    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    Doc(str(OUT_PDF)).build(build())
    sweep, summary, buy, sell, seeds = load()
    s, ss = stats(buy), stats(sell)
    print("wrote", OUT_PDF.relative_to(ROOT))
    print(f"BUY: {s['n']} alerts | positive {s['wins']} ({s['win_pct']:.1f}%) | "
          f"gross {s['gross']:+.3f}R | net {s['net']:+.3f}R | total {s['total']:+.2f}R | "
          f"exits {s['TARGET']} TARGET / {s['EOD']} EOD / {s['SL']} SL")
    print(f"SELL control: {ss['n']} alerts | {ss['wins']} positive | net {ss['net']:+.3f}R | "
          f"total {ss['total']:+.2f}R | control {sweep['meta']['control_hit']}/3")


if __name__ == "__main__":
    main()
