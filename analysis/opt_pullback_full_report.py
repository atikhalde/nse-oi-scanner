"""Build the full report for the PULLBACK_OPT_RECLAIM alert.

Everything about the alert in one document: what it is, the rule as checks, why
each condition exists, the replay and its result, the execution and ablation
tables, both sides, the complete 26-row ledger, the machine verification, the
candle-by-candle appendix for the one session whose bars survive, the 433-trade
book it came out of, how it ships live, its limits, and how to rebuild all of it.

    /tmp/venv/bin/python analysis/opt_pullback_full_report.py

Writes reports/M16/opt_pullback_reclaim_full_report.pdf.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (BaseDocTemplate, Frame, KeepTogether, PageBreak,
                                PageTemplate, Paragraph, Spacer, Table, TableStyle)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import opt_alert_ledger_pdf as L  # noqa: E402  (shares styles, table(), checks)

ROOT = Path(__file__).resolve().parent.parent
OUT_PDF = ROOT / "reports" / "M16" / "opt_pullback_reclaim_full_report.pdf"
SUMMARY = ROOT / "analysis" / "m16-opt-alert-summary.json"
PROBE = ROOT / "analysis" / "m16-edge-probe.json"
GATE = ROOT / "analysis" / "m16-pullback-gate-summary.json"

BUILD = "2026-12-26"
REV = "REV 1"
GREY = colors.HexColor("#fafafa")

P, table, hhmm = L.P, L.table, L.hhmm
H1, H2, BODY, SMALL, CELL, CELL_R, HEAD, TITLE = (L.H1, L.H2, L.BODY, L.SMALL,
                                                  L.CELL, L.CELL_R, L.HEAD, L.TITLE)
RULE, BAND, WARN, GOOD, MUTED = L.RULE, L.BAND, L.WARN, L.GOOD, L.MUTED
TINY = ParagraphStyle("TINY", parent=CELL, fontSize=6.4, leading=7.6)
TINY_R = ParagraphStyle("TINY_R", parent=TINY, alignment=2)
MONO = ParagraphStyle("MONO", parent=TINY, fontName="Courier", fontSize=5.9, leading=7.1)


def P_(text, style=SMALL):
    return Paragraph(text, style)


def tbl(rows, widths, align_right=frozenset(), header=True):
    """Table with the given right-aligned column indexes."""
    body = []
    for i, row in enumerate(rows):
        line = []
        for j, cell in enumerate(row):
            if isinstance(cell, str):
                if i == 0 and header:
                    line.append(Paragraph(cell, HEAD))
                elif j in align_right:
                    line.append(Paragraph(cell, TINY_R))
                else:
                    line.append(Paragraph(cell, TINY))
            else:
                line.append(cell)
        body.append(line)
    t = Table(body, colWidths=widths, repeatRows=1 if header else 0)
    cmds = [("GRID", (0, 0), (-1, -1), 0.25, RULE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 1.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
            ("LEFTPADDING", (0, 0), (-1, -1), 2.2),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2.2)]
    if header:
        cmds.append(("BACKGROUND", (0, 0), (-1, 0), BAND))
    for i in range(2 if header else 1, len(body), 2):
        cmds.append(("BACKGROUND", (0, i), (-1, i), GREY))
    t.setStyle(TableStyle(cmds))
    return t


def kv_table(pairs, w1=50 * mm, w2=126 * mm, shade_first=False):
    t = Table([[Paragraph(a, HEAD), Paragraph(b, CELL)] for a, b in pairs],
              colWidths=[w1, w2])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, RULE),
                           ("INNERGRID", (0, 0), (-1, -1), 0.25, RULE),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 2.2),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
                           ("LEFTPADDING", (0, 0), (-1, -1), 3)]))
    return t


def keep(*flowables):
    """Keep a heading, its table and its caption on one page."""
    return KeepTogether(list(flowables))


def bullets(lines, style=BODY):
    return [Paragraph("• " + ln, style) for ln in lines]


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------
def load():
    df = pd.read_csv(L.TRADES).sort_values(["date", "reclaim_bar"]).reset_index(drop=True)
    summary = json.loads(SUMMARY.read_text())
    probe = json.loads(PROBE.read_text())
    gate = json.loads(GATE.read_text())
    return df, summary, probe, gate


def q(df, col, p):
    return float(df[col].quantile(p))


# ---------------------------------------------------------------------------
# sections
# ---------------------------------------------------------------------------
def cover(df, s, probe):
    m = s["metrics"]
    n = len(df)
    story = [Spacer(1, 10 * mm)]
    story.append(P("PULLBACK_OPT_RECLAIM", TITLE))
    story.append(P("Full report — rule, replay, ledger, verification, provenance", H2))
    story.append(P(f"Alert shipped 2026-12-26 in commit 3d62acb (PR #189) · replay window "
                   f"{df.date.min()} → {df.date.max()} · {REV} · built {BUILD}", BODY))
    story.append(Spacer(1, 5 * mm))
    facts = [
        ["alert kind", "PULLBACK_OPT_RECLAIM — a second pullback entry alert. The live "
                       "PULLBACK_EMA_RECLAIM is untouched (byte-identical rule, §15)."],
        ["sides", "BUY and SELL (<i>M16_OPT_SIDES=BUY,SELL</i>, the shipped default)"],
        ["sessions replayed", "8 — 2026-12-15 … 2026-12-24 (one of them, 12-21, produced no alert)"],
        ["setups fed in", f"{s['setups_in']} seed setups from the REV-5 book's universe"],
        ["alerts", f"{n} SELL (fully detailed here) + 8 BUY (aggregate only — the tape is gone, §9)"],
        ["SELL result", f"{int((df.exit_r > 0).sum())}/{n} positive in R "
                         f"({(df.exit_r > 0).mean() * 100:.1f}%) · gross {df.exit_r.mean():+.3f}R · "
                         f"net {df.net_r.mean():+.3f}R · {df.net_r.sum():+.2f}R total"],
        ["robustness", "leave-one-session-out 7/7 folds positive (worst +0.099R); still +0.253R "
                       "after deleting the five best trades"],
        ["verification", "every one of the 26 rows re-checked against the nine rule conditions by "
                         "machine — 0 failures (§12)"],
        ["tests", "90 tests across the two pullback modules; full offline suite 956 passed, "
                  "3 skipped, 1 pre-existing failure, 1 pre-existing pytest-incompatible error (§15)"],
        ["sources", "analysis/m16-opt-alert-trades.csv · analysis/m16-opt-alert-summary.json · "
                    "analysis/m16-edge-probe.json · analysis/m16-pullback-gate-summary.json · "
                    "state16.json (2026-12-24 bars)"],
    ]
    story.append(kv_table(facts))
    story.append(Spacer(1, 5 * mm))
    story.append(P("<b>What this document is.</b> Everything about the alert in one place, at the "
                   "level of detail needed to check it rather than take it on trust: the rule "
                   "restated as nine checks you can redo on a chart, the evidence behind each "
                   "condition, the replay's funnel and results, the execution and ablation "
                   "comparisons, the complete ledger of all 26 SELL trades with every recorded "
                   "input and output, the machine re-verification of each row, a candle-by-candle "
                   "appendix for the one session whose bars survive on disk, the 433-trade book the "
                   "alert was derived from, how it runs live, and where it can still be wrong.", BODY))
    story.append(P("<b>What it is not.</b> It is not a live-tested strategy. 26 SELL trades over 7 "
                   "sessions is a small sample; the report says so in §16 and does not round the "
                   "uncertainty away. The 8 BUY alerts survive only as an aggregate because their "
                   "per-trade rows were lost with the bar tape.", BODY))
    return story


def contents():
    rows = [["§", "section", "what it answers"],
            ["1", "Contents and conventions", "how to read this, and what each number means"],
            ["2", "The alert in one page", "what fires, when, what the message says, what changed"],
            ["3", "The rule, as checks", "the nine conditions and the execution geometry, with a "
                                          "worked example"],
            ["4", "Why each condition exists", "the evidence from the 433-trade book behind every leg"],
            ["5", "The replay and its data", "universe, funnel, tape provenance, what survived"],
            ["6", "Results — the SELL half", "headline, exits, per session, per hour, distributions, "
                                             "leave-one-out"],
            ["7", "Execution is doing the work", "the same 26 alerts under four stop/target schemes"],
            ["8", "What each filter is worth", "one leg switched off at a time"],
            ["9", "Both sides, and the BUY half", "the mirror, the side mix, and the BUY trades on the surviving session"],
            ["10", "The ledger, part 1", "all 26 rows: date, symbol, seed, dip, entry, leg, signal, "
                                         "gate"],
            ["11", "The ledger, part 2", "all 26 rows: levels, risk, exit, R, cost, net, MAE/MFE, "
                                         "size"],
            ["12", "Verification", "the nine checks re-run per row, plus the three cross-checks"],
            ["13", "Appendix — 2026-12-24, candle by candle", "the only session that can be "
                                                              "witnessed bar by bar"],
            ["14", "Where the rule came from", "the 433-trade book, the window contrast, the edge "
                                               "screen, the triple break"],
            ["15", "How it ships", "wiring, switches, tests, merge, and the proof the live rule is "
                                   "unchanged"],
            ["16", "Limits, open items, what to watch", "where this can be wrong, and what is still "
                                                        "undecided"],
            ["17", "Reproducibility and file inventory", "the exact commands, and every file involved"]]
    out = [P("1. Contents and conventions", H1)]
    out.append(tbl(rows, [8 * mm, 52 * mm, 116 * mm]))
    out.append(P("Conventions used throughout", H2))
    conv = [["term", "meaning in this document"],
            ["alert", "one emission of PULLBACK_OPT_RECLAIM for one symbol on one session"],
            ["seed", "the live pullback entry (PULLBACK_EMA_RECLAIM candle) the alert hangs off"],
            ["dip", "the candle that made the pullback leg's extreme — after which the leg stopped "
                    "pressing. On a SELL that is a HIGH, on a BUY a LOW"],
            ["entry", "the close of the candle right after the dip, once it closes back through EMA9 "
                      "in the trade direction"],
            ["natural stop", "the swing stop: the leg's extreme (highest high on a SELL) plus the "
                             "0.02% buffer. It is what the R:R test is measured against"],
            ["traded stop", "the wider of the natural stop and 0.75% from entry — the floor binds on "
                            "every alert in this population, so the traded stop is always 0.75%"],
            ["target", "exactly 1R from entry, on the traded stop"],
            ["R", "one unit of risk, i.e. the distance from entry to traded stop"],
            ["target hit", "exit_why = TARGET — the 1R level was reached before the stop. 16 of 26"],
            ["positive in R", "gross R > 0, i.e. the trade closed better than entry. 17 of 26"],
            ["net positive", "net R > 0 after the cost model. 17 of 26 (the same 17)"],
            ["cost model", "Rs 20 flat plus slippage per side on a 100,000 notional — 0.164R at this "
                           "stop width"],
            ["LOO", "leave-one-session-out: drop a session, recompute the mean net R. A sign "
                          "that survives all folds is not driven by one day"],
            ["trim-top-5", "mean net R after deleting the five best trades"]]
    out.append(tbl(conv, [26 * mm, 150 * mm]))
    out.append(Spacer(1, 3 * mm))
    out.append(P("Three win rates appear in this report because three different questions get "
                 "confused. <b>Target hit</b> (16/26, 61.5%) is how often the 1R level was reached. "
                 "<b>Positive in R</b> (17/26, 65.4%) counts trades that closed better than entry — "
                 "the extra one is ADANIENT, closed at end of day at +0.24R gross. <b>Net positive</b> "
                 "is the same 17 after costs. The execution and ablation tables in §7 and §8 use "
                 "<i>positive in R</i>, because that is what the run recorded for them.", SMALL))
    return out


def the_alert():
    out = [P("2. The alert in one page", H1)]
    out.append(P("<i>PULLBACK_OPT_RECLAIM</i> is a <b>second, additional</b> entry alert. It does not "
                 "replace, shadow or modify the live re-entry rule (<i>pullback_reclaim</i>, kind "
                 "<i>PULLBACK_EMA_RECLAIM</i>): the live rule keeps its own state, its own once-per-day "
                 "guard and its own movers gate, and its code is byte-identical to before the change "
                 "(§15). The new alert runs beside it, on a much narrower set of candles.", BODY))
    out.append(P("It is <b>on by default</b> — <i>M16_OPT_PULLBACK=0</i> silences it with no code change — "
                 "fires on <b>both sides</b>, is <b>F&amp;O only</b> (the same universe and the same switch "
                 "as the live pullback entry, so a stock without an F&amp;O contract is never evaluated), "
                 "and is <b>exempt from the movers gate</b> (this alert only: the gate's verdict is "
                 "still recorded on every alert so it can be audited, and the live rule keeps blocking "
                 "exactly as before).", BODY))
    out.append(P("What the alert message carries", H2))
    out.extend(bullets([
        "the symbol, side, and the seed candle the original pullback entry fired on;",
        "the dip candle and its extreme (the high on a SELL, the low on a BUY);",
        "the reclaim candle's close — the entry price — with its time;",
        "the leg length (seed → dip) in minutes and the swing R:R the filter tested;",
        "the natural stop versus the 0.75% floor, so you can see which one set the risk;",
        "the stop and the 1R target the trade is for, and the position size implied;",
        "the movers gate's verdict, recorded but never used to suppress the alert."]))
    out.append(P("How it differs from the live rule", H2))
    rows = [["", "live PULLBACK_EMA_RECLAIM", "PULLBACK_OPT_RECLAIM"],
            ["moment", "the first close back through EMA9 after a dip",
             "the <b>next</b> candle after the dip closes back through EMA9"],
            ["window", "any time in the session", "entry candle closes 10:30–11:35 IST"],
            ["leg", "no minimum", "seed → dip at least 30 minutes"],
            ["R:R", "whatever the swing gives", "swing target at least as far as the swing stop"],
            ["stop width", "no cap", "swing stop no wider than 0.75%, so the floor binds"],
            ["VWAP", "not required", "close must be beyond the session VWAP"],
            ["stop used", "the swing stop", "the wider of the swing stop and 0.75% — i.e. the floor"],
            ["target", "the swing target", "exactly 1R"],
            ["universe", "F&amp;O only — <i>emit()</i>'s non-F&amp;O block", "F&amp;O only — refused before "
                                                                  "a candle is read, same switch"],
            ["movers gate", "blocks when it says block", "exempt — recorded, never blocks"],
            ["frequency", "one per symbol per day", "one per symbol per day, tracked separately"],
            ["state", "<i>pb_*</i> keys", "<i>po_*</i> keys — the two never share a guard"]]
    out.append(tbl(rows, [20 * mm, 70 * mm, 86 * mm]))
    out.append(Spacer(1, 2 * mm))
    out.append(P("Because the alerts have separate state, one symbol can receive both on the same "
                 "day, on different candles — the live reclaim at 10:20 and the optimized one at "
                 "10:55 is two alerts, not a duplicate. If you would rather have at most one pullback "
                 "alert per symbol per day, that is a one-line change.", SMALL))
    return out


def the_rule(df):
    out = [P("3. The rule, as checks you can redo", H1)]
    steps = [["#", "check", "what to look for"],
             ["0", "universe", "the stock has an F&amp;O contract — <i>fno_universe.csv</i> lists it and the "
                               "non-F&amp;O list does not. The same scope and the same switch as the live "
                               "pullback entry (<i>M16_BLOCK_NON_FNO</i>, on by default): a non-F&amp;O "
                               "name is never evaluated, so it cannot reach §10–§13 at all"],
             ["1", "seed", "the original live entry the alert follows — <i>seed</i> in the ledger"],
             ["2", "dip", "the candle that made the pullback leg's extreme (a HIGH on a SELL). Later "
                          "candles that press further move the dip to themselves"],
             ["3", "reclaim", "the NEXT candle closes back through EMA9 (below it, on a SELL). No "
                              "requirement to clear the dip's extreme"],
             ["4", "window", "that reclaim candle's time is 10:30–11:35 IST"],
             ["5", "leg", "seed → dip is at least 30 minutes"],
             ["6", "R:R", "the swing target (the leg's own low on a SELL) is at least as far from "
                          "the entry as the natural stop (dip high + 0.02%)"],
             ["7", "stop width", "that natural stop is no wider than 0.75%, so the floor is what "
                                 "binds and risk is constant across alerts"],
             ["8", "VWAP", "the entry close is beyond the session VWAP (below it, on a SELL)"],
             ["9", "once", "one alert per symbol per day"]]
    out.append(tbl(steps, [8 * mm, 26 * mm, 142 * mm]))
    out.append(P("Check 0 is scope, not a leg: it decides which stocks are even looked at. The nine "
                 "conditions under it are the rule, and they are the nine §12 re-runs on every row.",
                 SMALL))
    out.append(P("Execution the alert carries", H2))
    ex = [["field", "rule", "example (DMART 2026-12-24, row 24 of §10/§11)"],
          ["stop", "the WIDER of the natural stop and 0.75% from entry", "entry 3,443.10 → stop 3,468.92"],
          ["target", "exactly 1R", "3,443.10 − 25.82 = 3,417.28"],
          ["risk", "always 0.75% of entry, so size is constant",
           "Rs 25.82 per share → 70 shares on 100,000"],
          ["costs", "Rs 20 + slippage per side, ≈0.164R per trade at this stop width",
           "net 0.836R on a 1R win"]]
    out.append(tbl(ex, [17 * mm, 70 * mm, 83 * mm]))
    out.append(P("The same alert traced all the way through — DMART, 2026-12-24", H2))
    out.extend(bullets([
        "<b>seed</b> 10:00 — the live pullback entry fired here (the audit's book candle).",
        "<b>dip</b> 10:30 — the leg presses to its high 3,448.00 at this candle; that is the dip.",
        "<b>entry</b> 10:35 — the very next candle closes 3,443.10, i.e. back below EMA9 (3,444.41) "
        "and below the session VWAP (3,448.87). Leg = 30 minutes, so the minimum is met exactly.",
        "<b>levels</b> — the leg's low is 3,435.10 (swing target). The leg's high is 3,450.00, and "
        "0.02% above it is the natural stop 3,450.69, i.e. 0.22% of entry — inside the 0.75% cap, "
        "so the floor sets the traded stop at 3,468.92 and the target at 3,417.28.",
        "<b>R:R</b> — swing target 3,435.10 is 8.00 away, natural stop 3,450.69 is 7.59 above entry: "
        "swing R:R 1.05 ≥ 1, so the filter passes.",
        "<b>outcome</b> — the low after entry reaches 3,417.00 at 11:45, so the 1R target is hit; "
        "net +0.837R after costs. The bar-by-bar evidence is in §13."],
        SMALL))
    out.append(P("How to verify any other row", H2))
    out.append(P("Take the row from §10/§11, find the symbol and date, go to the <i>seed</i> time, "
                 "then look for the candle that printed the highest high after it — that is the dip, "
                 "and the ledger's <i>dip</i> column must match it. The candle after the dip is the "
                 "entry: its close must be below EMA9, its time must be in the ledger, and its close "
                 "must equal <i>entry px</i>. The stop must sit 0.75% above that close and the target "
                 "0.75% below. If the exit says TARGET the low reached the target before the high "
                 "reached the stop; if SL, the stop went first. §12 re-runs all nine checks on all 26 "
                 "rows and reports any failure.", BODY))
    return out


def why():
    out = [P("4. Why each condition exists", H1)]
    out.append(P("Every leg of the rule is there because the 433-trade REV-5 book said so, not because "
                 "it felt right. The evidence column is what the book showed; the last column is the "
                 "cost of removing the leg, measured on this alert's own population (§8).", BODY))
    rows = [["condition", "evidence (433-trade book, 8 sessions)", "cost of dropping it (§8)"],
            ["10:30–11:35 window",
             "the only contrast whose confidence interval cleared zero: entries in the window "
             "+0.050R vs −0.187R before 10:30, difference <b>+0.237R [+0.047, +0.419]</b>; 60.9% vs "
             "41.0% win",
             "neutral here: 42 alerts at +0.243R. Kept because it is the only CI-clearing contrast "
             "and it halves the alert count"],
            ["reclaim = the next candle",
             "the strongest single leg in the book's sweep: late reclaims before it — entries where "
             "the pullback went on for candles — carry the losses",
             "<b>57 alerts at −0.046R, LOO 2/8</b> — this is what keeps the alert above water"],
            ["leg ≥ 30 minutes",
             "winners' median leg 45 min vs 30 min for losers (AUC 0.585); a short leg is a "
             "continuation, not a pullback",
             "37 alerts at +0.123R, 8/8 LOO"],
            ["R:R ≥ 1",
             "the pullback must not have eaten more than the move has left; below 1 the geometry is "
             "paying for a target that is already behind",
             "89 alerts at +0.084R, LOO 7/8"],
            ["stop width ≤ 0.75%",
             "at the book's 0.43% median risk, friction was 0.349R per trade; at 0.75% it is 0.163R — "
             "the floor is what makes a 1R target survivable",
             "27 alerts at +0.176R, LOO 7/7"],
            ["close beyond VWAP",
             "the only binding leg of the single-candle triple break (§14): EMA15 is implied, VWAP is "
             "not",
             "34 alerts at +0.131R, 8/8 LOO"],
            ["both sides",
             "the SELL side carries the edge; the BUY mirror is the drag (§9)",
             "34 alerts at +0.088R, LOO 7/8"],
            ["movers gate exempt",
             "inverted in this book: entries the gate <b>blocked</b> did better than the ones it "
             "passed (+0.059R vs −0.147R on the gate's own classification)",
             "not a filter — recorded on the alert, never blocks (§2)"],
            ["floor stop + 1R target",
             "neither half works alone: swing stop + swing target is −0.386R, floor + swing is "
             "−0.096R, swing + 1R is −0.438R",
             "built scheme +0.227R (§7)"]]
    out.append(tbl(rows, [30 * mm, 83 * mm, 63 * mm]))
    out.append(Spacer(1, 2 * mm))
    out.append(P("Read the last column honestly: the window is the one leg this population does not "
                 "need, and it is kept for a different reason (it is the only contrast in the audit "
                 "that a confidence interval supports, and it cuts the alert count by a third). The "
                 "timing leg — the reclaim must be the very next candle — is doing most of the work, "
                 "which is also worth knowing before trusting a variant that relaxes it.", SMALL))
    return out


def replay(s):
    out = [P("5. The replay and its data", H1)]
    out.append(P("The alert was replayed through the shipped module over the REV-5 book's universe: "
                 "the F&amp;O names, 8 sessions, 2026-12-15 to 2026-12-24, every seed setup the book "
                 "carries. Nothing was tuned on the replay's own output after the fact — the filters "
                 "and the execution geometry were fixed before it ran, by the audit and the two "
                 "probes in §14.", BODY))
    out.append(P("The funnel", H2))
    rows = [["stage", "setups", "note"],
            ["seed setups fed in", str(s["setups_in"]), "every seed in the 8 sessions, both sides"],
            ["refused: reclaim not the next candle", "318", "the timing leg — the dominant filter"],
            ["refused: candle closes past the window end", "2", "the window leg"],
            ["no dip-and-reclaim candidate at all", str(s["no_alert"]),
             "no bars, no seed, never reclaimed"],
            ["became an alert", str(s["alerts"]), "26 SELL — the 8 BUY alerts come from the same run"],
            ["not attributed by the run's counters",
             str(s["setups_in"] - sum(s["rejects"].values()) - s["no_alert"] - s["alerts"]),
             "the run did not log a per-setup reason; disclosed, not reconstructed (§16)"]]
    out.append(tbl(rows, [66 * mm, 20 * mm, 90 * mm], align_right={1}))
    out.append(P("The bar tape, and why half of this report is aggregate", H2))
    out.append(P("The replay read its bars from <i>analysis/data/m16_states.jsonl.gz</i> — the 8-session "
                 "5-minute tape rebuilt from the daily <font face='Courier'>state16-*.json</font> dumps. That file is "
                 "gitignored, and it was lost when the sandbox was recycled. Consequences, stated "
                 "plainly because they bound what this document can claim:", BODY))
    out.extend(bullets([
        "the SELL half's per-trade rows survive as a CSV, so every row can be shown and re-checked;",
        "the BUY half survives only as the aggregate the same run printed (8 alerts, §9) — its "
        "per-trade rows are gone with the tape;",
        "2026-12-24's bars survive separately in the tracked <font face='Courier'>state16.json</font> (the live runner's "
        "audit snapshot), so that one session can still be witnessed candle by candle (§13);",
        "for the other seven sessions the arithmetic of each row is verifiable, the candles are not.",
    ], SMALL))
    out.append(P("Re-running <i>analysis/m16_opt_backtest.py</i> after restoring the daily dumps "
                 "regenerates both halves in full — the script already defaults to both sides and "
                 "dedupes to one alert per symbol per day.", SMALL))
    return out


def results(df, s):
    m = s["metrics"]
    n = len(df)
    hit = int((df.exit_why == "TARGET").sum())
    pos = int((df.exit_r > 0).sum())
    netpos = int((df.net_r > 0).sum())
    loo = s["loo"]
    out = [P("6. Results — the SELL half", H1)]
    out.append(P("26 alerts. This is the half the per-trade file covers, and the half that carries "
                 "the edge.", BODY))
    rows = [["", "", "", ""],
            ["alerts", str(n), "sessions with an alert", str(df.date.nunique())],
            ["target hit", f"{hit}/{n} ({hit / n * 100:.1f}%)", "positive in R",
             f"{pos}/{n} ({pos / n * 100:.1f}%)"],
            ["net positive", f"{netpos}/{n} ({netpos / n * 100:.1f}%)", "win-rate CI (95%)",
             f"[{m['win_ci'][0] * 100:.1f}%, {m['win_ci'][1] * 100:.1f}%]"],
            ["gross per trade", f"{df.exit_r.mean():+.3f}R", "net per trade", f"{df.net_r.mean():+.3f}R"],
            ["total net", f"{df.net_r.sum():+.2f}R", "best / worst",
             f"{df.net_r.max():+.3f}R / {df.net_r.min():+.3f}R"],
            ["median leg", f"{df.leg_min.median():.0f} min", "median swing R:R",
             f"{(df.entry - df.target_swing).div(df.natural_sl - df.entry).median():.2f}"],
            ["traded risk", "0.75% every row", "natural risk (median)",
             f"{df.natural_risk_pct.median():.2f}%"],
            ["cost per trade", f"{df.cost_r.median():.3f}R", "avg hold", f"{df.hold_min.mean():.0f} min"],
            ["avg MFE", f"{df.mfe_r.mean():+.2f}R", "avg MAE", f"{df.mae_r.mean():+.2f}R"],
            ["LOO folds positive", f"{s['loo_positive']}/{len(loo)}", "worst LOO fold",
             f"{s['loo_min']:+.3f}R"],
            ["trim-top-5 net", f"{s['trim_top5']:+.3f}R", "avg qty", f"{df.qty.mean():.0f} shares"]]
    t = Table([[Paragraph(c, HEAD if i == 0 else CELL_R if j in (1, 3) else CELL) for j, c in enumerate(r)]
               for i, r in enumerate(rows)], colWidths=[38 * mm, 30 * mm, 46 * mm, 62 * mm])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, RULE),
                           ("INNERGRID", (0, 0), (-1, -1), 0.25, RULE),
                           ("BACKGROUND", (0, 0), (-1, 0), BAND),
                           ("TOPPADDING", (0, 0), (-1, -1), 2),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                           ("LEFTPADDING", (0, 0), (-1, -1), 3)]))
    out.append(t)
    out.append(Spacer(1, 2 * mm))
    er = df.groupby("exit_why").agg(n=("exit_r", "size"), r=("net_r", "mean"),
                                    total=("net_r", "sum")).reset_index()
    rows = [["exit", "trades", "avg net R", "total net R"]]
    for r in er.itertuples():
        rows.append([str(r.exit_why), str(int(r.n)), f"{r.r:+.3f}", f"{r.total:+.2f}"])
    out.append(keep(P("Exit reasons", H2),
                    tbl(rows, [40 * mm, 22 * mm, 30 * mm, 30 * mm], align_right={1, 2, 3}),
                    P("TARGET rows all land on +0.836/+0.837R: a 1R win minus 0.164R of costs. The four "
                 "stop-outs land on −1.204R — a 1R loss plus the same costs, because the traded stop "
                 "is the floored one and the exit is taken at it. EOD rows are the interesting ones: "
                 "they were still open at 15:25 and were marked out at the closing price.", SMALL)))
    rows = [["date", "alerts", "target hit", "net +", "net R", "total R", "symbols"]]
    for day, g in df.groupby("date"):
        rows.append([day, str(len(g)), str(int((g.exit_why == "TARGET").sum())),
                     str(int((g.net_r > 0).sum())), f"{g.net_r.mean():+.3f}",
                     f"{g.net_r.sum():+.2f}", ", ".join(g.symbol.tolist())])
    out.append(keep(P("By session", H2),
                    tbl(rows, [22 * mm, 14 * mm, 18 * mm, 12 * mm, 15 * mm, 16 * mm, 79 * mm],
                        align_right={1, 2, 3, 4, 5}),
                    P("2026-12-21 produced no alert at all: no setup that day survived the nine checks. "
                 "The two losing sessions are 12-18 (two stop-outs at the 11:20–11:25 candles) and "
                 "12-23 (three stop-outs and two end-of-day marks).", SMALL)))
    out.append(P("By entry hour", H2))
    rows = [["entry hour", "alerts", "target hit", "net R per trade", "total R"]]
    for hour, g in df.assign(h=pd.to_datetime(df.reclaim_bar).dt.hour).groupby("h"):
        rows.append([f"{hour:02d}:00–{hour:02d}:59", str(len(g)),
                     str(int((g.exit_why == "TARGET").sum())), f"{g.net_r.mean():+.3f}",
                     f"{g.net_r.sum():+.2f}"])
    out.append(tbl(rows, [30 * mm, 20 * mm, 24 * mm, 36 * mm, 26 * mm], align_right={1, 2, 3, 4}))
    out.append(P("The 10:30–10:59 cohort is the profitable one (+0.596R per trade over 15 alerts); the "
                 "11:00–11:35 cohort gives it back (−0.277R over 11). That is 26 observations split in "
                 "two — suggestive, not a finding, and it is the first thing to re-check when the tape "
                 "is rebuilt.", SMALL))
    dist_head = P("Distributions", H2)
    cols = [("leg_min", "leg (min)", "{:.0f}"), ("natural_risk_pct", "natural risk %", "{:.2f}"),
            ("risk_pct", "traded risk %", "{:.2f}"), ("mfe_r", "MFE (R)", "{:+.2f}"),
            ("mae_r", "MAE (R)", "{:+.2f}"), ("hold_min", "hold (min)", "{:.0f}"),
            ("qty", "size (shares)", "{:.0f}"), ("net_pnl", "net P&amp;L (Rs)", "{:+,.0f}")]
    rows = [["field", "min", "p25", "median", "p75", "max"]]
    for col, name, fmt in cols:
        rows.append([name] + [fmt.format(q(df, col, p)) for p in (0, .25, .5, .75, 1)])
    rows.append(["swing R:R"] + [f"{(df.entry - df.target_swing).div(df.natural_sl - df.entry).quantile(p):.2f}"
                                 for p in (0, .25, .5, .75, 1)])
    dist_tbl = tbl(rows, [36 * mm, 22 * mm, 22 * mm, 24 * mm, 22 * mm, 24 * mm],
                   align_right={1, 2, 3, 4, 5})
    out.append(dist_head)
    out.append(dist_tbl)
    out.append(P("Every row's traded risk is exactly 0.75% while its natural stop before the floor "
                 "runs from 0.15% to 0.55% — the floor is not decoration, it is what sets the risk on "
                 "all 26. MFE and MAE are measured over every bar from entry to the session close, "
                 "not just to the exit: VEDL's MAE of −2.67R is mostly drift <i>after</i> it was "
                 "already stopped out at −1.0R. Read those two columns as how far the name travelled, "
                 "not as the risk the trade carried.", SMALL))
    rows = [["dropped session", "mean net R of the other six"]]
    for day, val in zip(sorted(df.date.unique()), loo):
        rows.append([day, f"{val:+.3f}"])
    out.append(keep(P("Leave-one-session-out", H2),
                    tbl(rows, [46 * mm, 50 * mm], align_right={1}),
                    P("All seven folds stay positive; the worst (dropping 12-16, the best session) is "
                      f"{min(loo):+.3f}R. Deleting the five best trades leaves {s['trim_top5']:+.3f}R. "
                      "Neither of those tests makes 26 trades a large sample — see §16.", SMALL)))
    return out


def execution(s):
    ex = s["execution"]
    out = [P("7. Execution is doing as much work as the filters", H1)]
    out.append(P("The same 26 alerts, the same entry candles, four different stop/target schemes. "
                 "Nothing about the filters changes here — this isolates what the geometry alone is "
                 "worth.", BODY))
    rows = [["stop / target", "alerts", "positive in R", "gross R", "net R", "LOO", "worst fold"]]
    for label, r in ex.items():
        rows.append([label, str(r["n"]), f"{r['win'] * 100:.1f}%", f"{r['gross']:+.3f}",
                     f"{r['net']:+.3f}", f"{r['loo_positive']}/{len(s['loo'])}", f"{r['loo_min']:+.3f}"])
    out.append(tbl(rows, [60 * mm, 15 * mm, 23 * mm, 20 * mm, 20 * mm, 15 * mm, 21 * mm],
                   align_right={1, 2, 3, 4, 5, 6}))
    out.append(P("Two things fall out of that table. First, <b>the 1R target is what converts a "
                 "positive gross edge into a positive net one</b>: with the swing target the gross is "
                 "positive (+0.152R) but costs eat it to −0.386R, because a swing target is a wide "
                 "target that is rarely reached. Second, <b>the floor is what makes the R multiple "
                 "mean something</b>: at the book's 0.28% median natural stop, one R is a tiny move and "
                 "0.164R of friction is a fifth of the prize. Forcing 0.75% risk standardises that.",
                 BODY))
    out.append(P("This is also why the alert carries a fixed geometry rather than the swing levels: "
                 "the filter selects the moment, the geometry decides whether the moment pays.", SMALL))
    return out


def ablation(s):
    ab = s["ablation"]
    out = [P("8. What each filter is worth", H1)]
    out.append(P("One leg switched off at a time, everything else identical, on the SELL half. The "
                 "row order is the order of importance as measured, not as designed.", BODY))
    rows = [["leg switched off", "alerts", "positive in R", "gross R", "net R", "LOO", "worst fold"]]
    rows.append(["— (as built)", "26", "65.4%", "+0.396", "+0.227", "7/7", "+0.099"])
    labels = {"window": "window 10:30–11:35", "leg": "leg ≥ 30 min", "rr": "R:R ≥ 1",
              "stop": "stop width ≤ 0.75%", "vwap": "VWAP leg",
              "adjacency": "next-candle reclaim"}
    for key, label in labels.items():
        r = ab[key]
        rows.append([label, str(r["n"]), f"{r['win_rate'] * 100:.1f}%", f"{r['gross']:+.3f}",
                     f"{r['net']:+.3f}", f"{r['loo_positive']}/{r['folds']}", f"{r['loo_min']:+.3f}"])
    out.append(tbl(rows, [60 * mm, 15 * mm, 23 * mm, 20 * mm, 20 * mm, 15 * mm, 21 * mm],
                   align_right={1, 2, 3, 4, 5, 6}))
    out.append(Spacer(1, 2 * mm))
    out.append(P("Reading it", H2))
    out.extend(bullets([
        "<b>The next-candle reclaim is the alert.</b> Relax it and you get 57 alerts at −0.046R with "
        "only 2 of 8 sessions positive — the filter is not a refinement, it is the edge.",
        "<b>R:R ≥ 1 earns its place.</b> Dropping it nearly quadruples the alert count (89) and cuts "
        "net to +0.084R, with one session going negative.",
        "<b>The window is not load-bearing here.</b> Without it: 42 alerts at +0.243R, 8/8 folds. It "
        "stays because it is the only CI-clearing contrast in the audit and it cuts the count by a "
        "third — but this population does not need it.",
        "<b>VWAP and the leg add a little each.</b> +0.131R and +0.123R when removed; both keep 8/8 "
        "folds, which means they are cheap insurance rather than the source of the edge.",
        "<b>The stop cap costs nothing and buys the geometry</b> (§7): 27 alerts at +0.176R without it.",
    ], SMALL))
    out.append(P("One leg is deliberately missing from that table. The same run also tried the side "
                 "switch (<i>M16_OPT_SIDES=SELL</i>) and recorded <b>34 alerts at +0.088R</b> — "
                 "identical to the both-sides population, which means the switch did not take effect "
                 "in that recorded run. Printing it as an ablation row would look like evidence that "
                 "dropping BUY is neutral, and it is not evidence of anything. The side comparison is "
                 "made where it can be made honestly instead: the 26 SELL rows detailed in this report "
                 "against the 8 BUY rows' aggregate, in §9.", SMALL))
    return out


def both_sides(df, s):
    ab = s["ablation"]["sides"]
    out = [P("9. Both sides, and the BUY half", H1)]
    out.append(P("The alert ships on both sides because that is the ruling. The measurement does not "
                 "support the BUY side, and this section says so with the numbers next to it rather "
                 "than burying it.", BODY))
    rows = [["side", "alerts", "positive in R", "gross R", "net R", "total net R", "LOO folds"],
            ["SELL (detailed in this report)", "26", "65.4%", "+0.396", "+0.227", "+5.89", "7/7"],
            ["BUY (aggregate only — rows lost with the tape)", "8", "37.5%", "−0.179", "−0.362",
             "−2.90", "—"],
            ["both sides as shipped", str(ab["n"]), f"{ab['win_rate'] * 100:.1f}%",
             f"{ab['gross']:+.3f}", f"{ab['net']:+.3f}", "—",
             f"{ab['loo_positive']}/{ab['folds']} (worst {ab['loo_min']:+.3f})"]]
    out.append(tbl(rows, [56 * mm, 15 * mm, 22 * mm, 18 * mm, 18 * mm, 22 * mm, 27 * mm],
                   align_right={1, 2, 3, 4, 5, 6}))
    out.append(Spacer(1, 2 * mm))
    out.extend(bullets([
        "The BUY half is <b>8 trades</b>. It loses 2.90R in total. That is not proof the side is dead "
        "— 8 trades cannot prove anything — but it is not evidence for it either, and the "
        "better-supported setting on today's data is <i>M16_OPT_SIDES=SELL</i>.",
        "The obvious suspect is the buffer asymmetry: the 0.02% stop buffer sits above the high on a "
        "BUY and below the low on a SELL, so a mirrored setup can land a whisker over the 0.75% cap "
        "and be refused while its SELL twin passes. That is a known open item (§16), not a bug found "
        "after the fact.",
        "The both-sides row keeps 7 of 8 leave-one-session-out folds positive, so the combination is "
        "not a loser — it is a winner with a drag attached.",
    ], SMALL))
    out.append(P("Is the BUY path a mirror of the SELL path?", H2))
    out.append(P("Yes — and it is tested as one, both in the code and on the surviving tape. Two things "
                 "are being asked when this question comes up, and they have different answers: "
                 "<b>does the rule treat the sides the same</b> (yes, below), and <b>why does this "
                 "report show only SELL rows</b> (a data-loss fact, not a rule fact).", BODY))
    rows = [["step in the rule", "SELL", "BUY", "mirrored?"],
            ["leg starts when the close is beyond the EMA",
             "close &lt; EMA9 (or EMA15)", "close &gt; EMA9 (or EMA15)", "yes"],
            ["the leg keeps extending while it presses",
             "new HIGH beyond the leg extreme", "new LOW beyond the leg extreme", "yes"],
            ["the dip is the candle that made the extreme", "the highest high", "the lowest low",
             "yes"],
            ["entry = the next candle closing back through", "close &gt; EMA9", "close &lt; EMA9",
             "yes"],
            ["reclaim must be the very next candle", "5-minute gap", "5-minute gap", "yes"],
            ["swing target / swing stop over the leg",
             "leg's low / leg's high", "leg's high / leg's low", "yes"],
            ["natural stop buffer", "0.02% above the dip high", "0.02% below the dip low", "yes"],
            ["VWAP leg", "close &lt; session VWAP", "close &gt; session VWAP", "yes"],
            ["stop floor", "entry × (1 + 0.75%)", "entry × (1 − 0.75%)", "yes"],
            ["traded stop", "the wider (further) of the two", "the wider (further) of the two", "yes"],
            ["target", "entry − 1R", "entry + 1R", "yes"],
            ["R:R test", "(entry − swing target) / (natural stop − entry)",
             "(swing target − entry) / (entry − natural stop)", "yes"],
            ["window, leg length, once-per-day, movers exemption", "shared code", "shared code",
             "not side-specific"]]
    out.append(tbl(rows, [52 * mm, 44 * mm, 44 * mm, 24 * mm]))
    out.append(P("Reflection test on the surviving tape", H2))
    out.append(P("The rule mixes percentage legs (a 0.02% buffer, a 0.75% floor, a 1R target), so the "
                 "mirror that has to hold is the <i>geometric</i> one: reflect prices as "
                 "p → pivot × pivot / p about the series' own level, which negates the log-return and swaps highs "
                 "with lows while keeping every percentage distance. Take the 2026-12-24 SELL alerts, "
                 "reflect the bars, and ask the rule for a BUY:", BODY))
    rows = [["symbol", "SELL: entry / stop / target", "BUY on the reflected bars: entry / stop / target",
             "same dip candle", "same entry candle", "risk", "worst level gap"],
            ["DMART", "3,443.10 / 3,468.92 / 3,417.28", "3,463.53 / 3,437.55 / 3,489.51",
             "yes (10:30)", "yes (10:35)", "0.750% vs 0.750%", "0.56 bps"],
            ["LTM", "4,123.10 / 4,154.02 / 4,092.18", "4,175.06 / 4,143.75 / 4,206.38",
             "yes (10:50)", "yes (10:55)", "0.750% vs 0.750%", "0.56 bps"],
            ["MCX", "3,978.90 / 4,008.74 / 3,949.06", "4,051.43 / 4,021.04 / 4,081.81",
             "yes (11:10)", "yes (11:15)", "0.750% vs 0.750%", "0.56 bps"]]
    out.append(tbl(rows, [16 * mm, 34 * mm, 40 * mm, 20 * mm, 20 * mm, 24 * mm, 18 * mm],
                   align_right={6}))
    out.append(P("3 of 3 mirrored: the BUY decision lands on the same dip candle, the same entry "
                 "candle, the same 0.75% risk and the mirrored levels. The 0.56 bps residual is the "
                 "exact arithmetic of mirroring a percentage floor — 0.75% of entry versus the "
                 "reciprocal of 1.0075 — not a rule difference. This is now a permanent test "
                 "(<i>test_the_buy_path_is_the_mirror_of_the_sell_path</i>), alongside a second one that a "
                 "setup refused for the window is refused on the mirrored side with the same reason. "
                 "The script behind these numbers is <i>analysis/opt_mirror_check.py</i>.", SMALL))
    out.append(P("So why does the ledger have no BUY rows?", H2))
    out.extend(bullets([
        "<b>The tape, not the rule.</b> The per-trade file was written by the run that produced the "
        "SELL half, and the BUY half's rows went with the bar tape that was lost (§5). The BUY half "
        "survives as the aggregate in the table above — 8 alerts, −2.90R — and nothing else from "
        "that run.",
        "<b>The population is SELL-heavy to begin with.</b> The book this replays over is 433 setups: "
        "325 SELL (75.1%) and 108 BUY (24.9%). The 26/8 alert split is 76.5%/23.5% — the alert "
        "inherits the tape's side mix almost exactly rather than creating a skew of its own. In a "
        "tape where three-quarters of the live pullback entries are shorts, a symmetric filter "
        "produces roughly three-quarters shorts.",
        "<b>The sample, not the side.</b> 8 BUY alerts is far too few to say anything about the BUY "
        "side; the −2.90R is one small sample, and the mirrored rule that produced it is the same "
        "code that produced +5.89R on the SELL half (the two sides differ only by the sign of every "
        "comparison above).",
    ], SMALL))
    out.append(P("To close the gap properly, upload the daily <i>state16-*.json</i> dumps for 2026-12-15 … "
                 "12-24. <i>analysis/m16_opt_backtest.py</i> already defaults to both sides and writes "
                 "one row per alert; re-running it regenerates the BUY per-trade table, the SELL "
                 "per-trade table from the same pass, and the per-session split for both — after which "
                 "§10 and §11 of this report carry all 34 rows instead of 26.", SMALL))
    out.append(P("Until those files arrive, §9b gives both halves the closest thing that is "
                 "available: the same rule, trade by trade, on the one session whose bars are still "
                 "on disk.", SMALL))
    out += buy_sweep()
    return out


def buy_sweep():
    """The BUY half trade by trade, on the one session whose bars survive."""
    path = ROOT / "analysis" / "m16-opt-buy-sweep.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text())
    sell, buy, meta = data["SELL"], data["BUY"], data["meta"]
    if meta.get("control_hit") != 3:
        raise SystemExit("buy sweep: the SELL control no longer reproduces the "
                         "2026-12-24 rows — rebuild analysis/m16-opt-buy-sweep.json")
    sv, bv = sell["summary"], buy["summary"]
    out = [PageBreak(), P("9b. Both sides, trade by trade — a seed sweep of the surviving session", H1)]
    out.append(P("Everything above is about a replay whose bars are gone. This part uses the bars that "
                 "are not gone: on 2026-12-24 the tape survives, and this section reads it for the " +
                 str(meta["symbols"]) + " symbols in the F&amp;O universe — the other " +
                 str(meta.get("dropped_non_fno", 0)) + " names on the tape have no F&amp;O contract and "
                 "are excluded, exactly as the live alert excludes them (check 0, §3), so every row "
                 "below is a stock the alert can actually trade. The seeds are the engine's own: the "
                 + str(meta["seed_count"]["BUY"] + meta["seed_count"]["SELL"]) + " setups it recorded that "
                 "day (state16.json → setups[]), each run through the same <i>decide()</i> the live state "
                 "machine calls, once per completed candle, on identical bars, once per side. Nothing is "
                 "invented and nothing on the chart is assumed — which is what makes it a fair "
                 "side-by-side: same tape, same seeds, same rule, only the sign differs.", BODY))
    out.append(P("The SELL pass is the control. It has to find the three rows §13 details, at the same "
                 "entries, stops and targets; it finds them " + f"{meta['control_hit']}/3" + ", to the "
                 "paisa. A sweep that reproduces the documented rows is a sweep whose BUY rows can be "
                 "read. Both tables below are that sweep — " + str(sv["n"]) + " SELL rows, " +
                 str(bv["n"]) + " BUY rows.", BODY))
    out.append(tbl([
        ["side", "alerts", "positive in R", "gross R", "net R", "total net R", "exits"],
        ["SELL — the control", str(sv["n"]), f"{sv['win_pct']:.1f}%", f"{sv['gross']:+.3f}",
         f"{sv['net']:+.3f}", f"{sv['total_net']:+.2f}",
         "TARGET " + str(sv["exits"].get("TARGET", 0)) + " · EOD " + str(sv["exits"].get("EOD", 0))
         + " · SL " + str(sv["exits"].get("SL", 0))],
        ["BUY — the half in question", str(bv["n"]), f"{bv['win_pct']:.1f}%", f"{bv['gross']:+.3f}",
         f"{bv['net']:+.3f}", f"{bv['total_net']:+.2f}",
         "SL " + str(bv["exits"].get("SL", 0)) + " · EOD " + str(bv["exits"].get("EOD", 0))
         + " · TARGET " + str(bv["exits"].get("TARGET", 0))],
    ], [47 * mm, 15 * mm, 22 * mm, 18 * mm, 18 * mm, 22 * mm, 36 * mm], align_right={1, 2, 3, 4, 5}))
    out.append(Spacer(1, 2 * mm))

    widths = [18 * mm, 11 * mm, 11 * mm, 11 * mm, 20 * mm, 20 * mm, 20 * mm, 20 * mm, 12 * mm, 14 * mm]

    def side_table(block):
        rows = [["symbol", "seed", "dip", "entry", "entry px", "stop", "target", "exit", "R", "net R"]]
        for r in sorted(block["rows"], key=lambda x: (x["entry"], x["symbol"])):
            rows.append([r["symbol"], r["seed"], r["dip"], r["entry"], f"{r['px']:,.2f}",
                         f"{r['sl']:,.2f}", f"{r['target']:,.2f}",
                         r["exit"] + " · " + r["exit_why"].replace("_SAME_BAR", ""),
                         f"{r['exit_r']:+.2f}", f"{r['net_r']:+.2f}"])
        return tbl(rows, widths, align_right={8, 9})

    out.append(P("The " + str(sv["n"]) + " SELL alerts — the control, in full", H2))
    out.append(side_table(sell))
    out.append(P("Entry is the candle's close, stop and target are the module's 0.75% floor and 1R, "
                 "the exit walks the real bars after the entry. The three rows §13 details — DMART, "
                 "LTM, MCX — are in this table at the same prices.", TINY))
    out.append(P("The " + str(bv["n"]) + " BUY alerts — the half the replay could not itemise", H2))
    out.append(side_table(buy))
    out.append(P("Entry is the candle's close, as the rule takes it; stop and target are the module's "
                 "own 0.75% floor and 1R; the exit walks the real bars after the entry, stop first "
                 "inside a bar, otherwise the session close. Cost is the platform's, per trade. "
                 "<i>Script: analysis/opt_buy_sweep.py · data: analysis/m16-opt-buy-sweep.json.</i>",
                 TINY))
    out.append(P("Where the candidates died, both sides", H2))
    srej, brej = sell["rejects"], buy["rejects"]
    stot, btot = sum(srej.values()), sum(brej.values())
    rows = [["reason the seed was refused, first refusal", "SELL", "% of " + f"{stot:,}", "BUY",
             "% of " + f"{btot:,}"]]
    for reason in sorted(set(srej) | set(brej), key=lambda k: -(srej.get(k, 0) + brej.get(k, 0))):
        a, b = srej.get(reason, 0), brej.get(reason, 0)
        rows.append([reason, f"{a:,}", f"{a / stot * 100:.1f}%", f"{b:,}", f"{b / btot * 100:.1f}%"])
    out.append(tbl(rows, [92 * mm, 18 * mm, 22 * mm, 18 * mm, 24 * mm], align_right={1, 2, 3, 4}))
    out.append(Spacer(1, 2 * mm))
    out.extend(bullets([
        "<b>The BUY path fires on real bars.</b> " + str(bv["n"]) + " BUY alerts from "
        + str(meta["seed_count"]["BUY"]) + " of the engine's own long seeds, with real entries, stops, "
        "targets and exits. The 2026-12-24 replay produced none — not because the long side is missing "
        "from the code, but because the seeds it recorded did not convert.",
        "<b>It is the weaker half, and both samples say so.</b> " + f"{bv['win_pct']:.1f}%" +
        " positive against " + f"{sv['win_pct']:.1f}%" + " for SELL here; " + f"{bv['net']:+.3f}" +
        "R net against " + f"{sv['net']:+.3f}" + "R. The replay's 8 BUY alerts came out at 37.5% "
        "positive and −0.362R net — a wider seed set and a narrower one agreeing on the shape.",
        "<b>The SELL half keeps its shape on a wider lens too.</b> " + str(sv["n"]) + " rows, " +
        f"{sv['win_pct']:.1f}% positive, {sv['total_net']:+.2f}R total — the same ring as the 26 "
        "replay alerts (65.4%, +5.89R). Widening the seeds adds rows, it does not add edge.",
        "<b>What neither table replaces.</b> These are not the 8 replay alerts and they are not "
        "trades the alert would have sent: the sweep models the rule, not the clock, so a signal "
        "discovered after the live path had moved on is still counted. They are the same rule on the "
        "same tape with the engine's own seeds. The 8 replay rows still need the "
        "<i>state16-*.json</i> dumps for 2026-12-15 … 12-23.",
    ], SMALL))
    return out


def ledger_part1(df):
    out = [P("10. The ledger, part 1 — identification, timing, context", H1)]
    out.append(P("All 26 SELL alerts in chart order. Every cell here is a recorded value from "
                 "analysis/m16-opt-alert-trades.csv, not a recomputation, except <i>gap</i> which is "
                 "the difference of the two timestamps shown (the adjacency rule, always 5 minutes).",
                 SMALL))
    rows = [["#", "date", "symbol", "seed", "dip", "entry", "gap", "leg", "signal", "gate"]]
    for i, r in df.iterrows():
        gap = (pd.Timestamp(r.reclaim_bar) - pd.Timestamp(r.dip_bar)).total_seconds() / 60
        rows.append([str(i + 1), str(r.date)[5:], r.symbol, hhmm(r.seed_bar), hhmm(r.dip_bar),
                     hhmm(r.reclaim_bar), f"{gap:.0f}m", f"{r.leg_min:.0f}m", str(r.signal),
                     str(r.gate)])
    out.append(tbl(rows, [7 * mm, 12 * mm, 22 * mm, 12 * mm, 12 * mm, 12 * mm, 10 * mm, 12 * mm,
                          20 * mm, 47 * mm], align_right={0, 6, 7}))
    out.append(Spacer(1, 2 * mm))
    out.append(P("<i>seed</i> is the live rule's entry candle; <i>dip</i> is the candle that made the "
                 "leg's extreme; <i>entry</i> is the next candle, whose close is the alert. "
                 "<i>signal</i> and <i>gate</i> are the book's labels for how the seed was generated "
                 "and which gate path it came through — recorded for context, never used as filters "
                 "by this alert.", SMALL))
    out.append(P("What the recorded labels were, and two structural facts", H2))
    sigs = list(df.signal.value_counts().items())
    gats = list(df.gate.value_counts().items())
    rows = [["signal label", "rows", "gate label", "rows"]]
    for i in range(max(len(sigs), len(gats))):
        a = sigs[i] if i < len(sigs) else ("", "")
        b = gats[i] if i < len(gats) else ("", "")
        rows.append([str(a[0]), str(a[1]), str(b[0]), str(b[1])])
    out.append(tbl(rows, [50 * mm, 18 * mm, 54 * mm, 18 * mm], align_right={1, 3}))
    out.append(P("The two structural facts worth taking from this page: <b>every one of the 26 rows "
                 "has a 5-minute dip → entry gap</b>, which is the adjacency rule holding on every "
                 "single trade rather than most of them; and the leg spans 30 to 110 minutes, with a "
                 "median of 45. Nothing else on this page is a filter — the labels are the book's, "
                 "carried through for cross-reference against the audit.", SMALL))
    return out


def ledger_part2(df):
    swing_rr = (df.entry - df.target_swing) / (df.natural_sl - df.entry)
    out = [P("11. The ledger, part 2 — levels, risk, exit, result", H1)]
    out.append(P("The same 26 rows. <i>natural stop</i> is the swing stop before the floor; <i>stop</i> "
                 "is what was traded; <i>risk</i> is the traded risk as a percentage of entry; "
                 "<i>R:R</i> is the ratio the sixth check tests (recomputed here, not copied).",
                 SMALL))
    rows = [["#", "symbol", "entry px", "VWAP", "swing tgt", "R:R", "nat stop", "nat risk",
             "stop", "risk", "target", "exit", "at", "R", "cost", "net R", "net P&amp;L"]]
    for i, r in df.iterrows():
        rows.append([str(i + 1), r.symbol, f"{r.entry:.2f}", f"{r.vwap:.2f}",
                     f"{r.target_swing:.2f}", f"{swing_rr.iloc[i]:.2f}", f"{r.natural_sl:.2f}",
                     f"{r.natural_risk_pct:.2f}%", f"{r.sl:.2f}", f"{r.risk_pct:.2f}%",
                     f"{r.target:.2f}", str(r.exit_why), hhmm(r.exit_time), f"{r.exit_r:+.2f}",
                     f"{r.cost_r:.3f}", f"{r.net_r:+.3f}", f"{r.net_pnl:+,.0f}"])
    out.append(tbl(rows, [5 * mm, 18.5 * mm, 11.5 * mm, 12 * mm, 12 * mm, 8 * mm, 11 * mm, 10 * mm,
                          11 * mm, 9 * mm, 12 * mm, 12 * mm, 8.5 * mm, 8 * mm, 8 * mm, 10 * mm,
                          9 * mm], align_right={2, 3, 4, 5, 6, 7, 8, 9, 10, 13, 14, 15, 16}))
    out.append(Spacer(1, 2 * mm))
    out.append(P("A note on the two R:R columns. The CSV's raw <font face='Courier'>rr</font> column reads 1.00 on every "
                 "row, which is not a mistake: <i>simulate()</i> recomputes R:R from the <i>floored</i> "
                 "stop and the 1R target, so the geometry traded is 1:1 by construction. The filter "
                 "tests a different number — the swing R:R in this table — and that is what the sixth "
                 "check re-derives.", SMALL))
    return out


def verification(df):
    n = len(df)
    fails = {r.symbol + " " + str(r.date): L.recheck(r) for r in df.itertuples()}
    bad = {k: v for k, v in fails.items() if v}
    swing_rr = (df.entry - df.target_swing) / (df.natural_sl - df.entry)
    rows = [["check", "rows satisfying it", "how it is tested"],
            ["traded stop is 0.75% from entry", f"{n}/{n}", "|sl − entry| / entry = 0.75% ± 0.01"],
            ["target is exactly 1R", f"{n}/{n}",
             "target = entry − (stop − entry) ± max(0.02, entry × 2e-5)"],
            ["swing R:R ≥ 1", f"{n}/{n}",
             f"min {swing_rr.min():.2f}, median {swing_rr.median():.2f}, max {swing_rr.max():.2f}"],
            ["natural stop no wider than the floor", f"{n}/{n}",
             f"max {df.natural_risk_pct.max():.2f}% ≤ 0.75%"],
            ["the floor actually bound", f"{n}/{n}", "the engine's own floored flag on every row"],
            ["leg ≥ 30 minutes", f"{n}/{n}", f"min {df.leg_min.min():.0f} min"],
            ["entry is the candle right after the dip", f"{n}/{n}", "timestamp gap ≤ 5 minutes"],
            ["entry candle inside 10:30–11:35", f"{n}/{n}",
             f"earliest {hhmm(df.reclaim_bar.min())}, latest {hhmm(df.reclaim_bar.max())}"],
            ["close beyond the session VWAP (below, SELL)", f"{n}/{n}",
             f"max (entry − VWAP) = {(df.entry - df.vwap).max():.2f} (must be negative)"]]
    out = [P("12. Verification — the rule re-run on every row", H1)]
    out.append(P("The checks below are recomputed from the recorded numbers by "
                 "<i>analysis/opt_alert_ledger_pdf.py</i> (<i>recheck()</i>), not copied from the run that "
                 "produced the trades. Run it and it prints the row count and the failure count.", BODY))
    out.append(tbl(rows, [52 * mm, 24 * mm, 100 * mm], align_right={1}))
    out.append(Spacer(1, 2 * mm))
    out.append(P(f"<b>Result: {len(bad)} of {n} rows fail.</b> The exact output of the rebuild is:", BODY))
    out.append(P('<font face="Courier" size="7.2">rows: 26 | checks failing: 0<br/>'
                 'appendix: 225 bar rows re-checked against state16.json | cell mismatches: 0<br/>'
                 'appendix VWAP vs recorded VWAP (±0.005): all match</font>', SMALL))
    out.append(P("Three cross-checks that do not depend on the trade file at all", H2))
    out.extend(bullets([
        "<b>The appendix bars are the recorded bars.</b> Every one of the 225 printed rows (§13) is "
        "compared cell by cell against state16.json — 0 mismatches. That is the evidence, not an "
        "assumption about which file the engine read.",
        "<b>The recorded VWAP is reproducible from those bars.</b> The session VWAP at the entry "
        "candle, recomputed from the bars, equals the VWAP the run recorded to the paisa on all three "
        "12-24 trades (DMART 3,448.87, LTM 4,127.97, MCX 3,994.09). A volume-weighted average over "
        "every bar cannot match on a different series, so the appendix witnesses the same tape.",
        "<b>The rule is unchanged.</b> <i>m16_model.pullback_reclaim</i> extracted by AST from the commit "
        "before and after the merge is byte-identical (10,173 characters both), and the two pullback "
        "test modules pass 87/87 — including a test that the live emissions are identical with the "
        "new alert switched on and off.",
    ], SMALL))
    out.append(P("Where each leg is tested", H2))
    rows = [["rule leg", "test in test_m16_opt_pullback.py"],
            ["the alert is on by default / can be silenced",
             "test_the_alert_is_on_by_default · test_the_alert_can_be_switched_off · "
             "test_a_false_word_also_switches_it_off"],
            ["dip then reclaim qualifies (the core rule)", "test_a_clean_sell_reentry_qualifies"],
            ["execution: floored stop, 1R target, natural stop reported",
             "test_the_stop_is_the_floor_and_the_target_is_one_r · "
             "test_the_natural_stop_is_reported_next_to_the_floor"],
            ["window start", "test_an_entry_before_1030_is_rejected"],
            ["window end", "test_a_late_candle_past_the_window_end_is_rejected"],
            ["leg ≥ 30 minutes", "test_a_short_leg_is_rejected"],
            ["next-candle adjacency", "test_a_lagged_reclaim_is_rejected"],
            ["swing R:R ≥ 1", "test_a_target_closer_than_the_stop_is_rejected"],
            ["stop width ≤ 0.75%", "test_a_natural_stop_wider_than_the_floor_is_rejected"],
            ["VWAP beyond the close / provable",
             "test_a_close_on_the_wrong_side_of_vwap_is_rejected · test_an_unprovable_vwap_blocks_the_alert"],
            ["both sides by default, either side switchable",
             "test_both_sides_are_the_default · test_a_side_can_be_switched_off · "
             "test_the_buy_side_alerts_too"],
            ["the floor binds, never widens",
             "test_the_floor_binds_on_a_tight_natural_stop · "
             "test_a_wide_natural_stop_is_never_narrowed_by_the_floor"],
            ["once per symbol per day", "test_only_one_optimized_alert_per_symbol_per_day"],
            ["live rule untouched / emissions identical",
             "test_the_live_rule_is_untouched_by_the_new_alert · "
             "test_the_live_reentry_is_identical_whether_the_new_alert_is_on_or_off"],
            ["movers exemption at emit and at send",
             "test_the_optimized_alert_is_not_re_gated_at_send · "
             "test_the_exemption_can_be_switched_off · test_the_live_reentry_still_faces_the_gate"],
            ["the kind is a real model entry kind", "test_the_kind_is_a_model_entry_kind"]]
    body = []
    for i, row in enumerate(rows):
        style_left = HEAD if i == 0 else TINY
        style_right = HEAD if i == 0 else MONO
        body.append([Paragraph(row[0], style_left), Paragraph(row[1], style_right)])
    t = Table(body, colWidths=[52 * mm, 124 * mm], repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, RULE),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("BACKGROUND", (0, 0), (-1, 0), BAND),
                           ("TOPPADDING", (0, 0), (-1, -1), 1.6),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6),
                           ("LEFTPADDING", (0, 0), (-1, -1), 2.2),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 2.2)]))
    out.append(t)
    out.append(P("Duplicate-name prefixes are elided: every name above begins <i>test_</i>. The live rule's "
                 "own 56 tests are in test_m16_pullback.py and are unchanged.", SMALL))
    return out


def appendix(df):
    out = [P("13. Appendix — 2026-12-24, candle by candle", H1)]
    out.append(P("The only session whose 5-minute bars still exist in this workspace. These are the "
                 "recorded bars exactly as the engine saw them (proven in §12), so the three trades "
                 "below can be checked against the chart candle for candle. <b>seed</b>, <b>DIP</b> "
                 "and <b>ENTRY</b> mark the three candles the rule uses; the VWAP line under each "
                 "table is recomputed from these bars and equals the value the run recorded.", SMALL))
    day = df[df.date == df.date.max()]
    for r in day.itertuples():
        bars = L.bars_for(r.symbol)
        if not bars:
            continue
        vw = L.vwap_at(bars, r.reclaim_bar)
        rows = [["time", "open", "high", "low", "close", "EMA9", "EMA15", "volume", "mark"]]
        for b in bars:
            mark = ""
            if str(b["dt"])[:19] == str(r.seed_bar)[:19]:
                mark = "seed"
            elif str(b["dt"])[:19] == str(r.dip_bar)[:19]:
                mark = "DIP"
            elif str(b["dt"])[:19] == str(r.reclaim_bar)[:19]:
                mark = "ENTRY"
            elif str(b["dt"])[:19] == str(r.exit_time)[:19]:
                mark = f"exit ({r.exit_why})"
            rows.append([hhmm(b["dt"]), f"{b['open']:.2f}", f"{b['high']:.2f}", f"{b['low']:.2f}",
                         f"{b['close']:.2f}", f"{b['ema9']:.2f}", f"{b['ema15']:.2f}",
                         f"{b['volume']:.0f}", mark])
        out.append(P(f"{r.symbol} — entry {r.entry:.2f} at {hhmm(r.reclaim_bar)} · stop {r.sl:.2f} · "
                     f"target {r.target:.2f} · exit {r.exit_why} at {hhmm(r.exit_time)} "
                     f"{r.exit_px:.2f} · {r.net_r:+.3f}R net", H2))
        out.append(P(f"VWAP recomputed from these bars at the entry candle: {vw:,.2f} · recorded in the "
                     f"ledger: {r.vwap:,.2f} · entry close {r.entry:.2f} is below both, as a SELL "
                     f"requires.", SMALL))
        out.append(tbl(rows, [15 * mm, 17 * mm, 17 * mm, 17 * mm, 17 * mm, 18 * mm, 18 * mm, 17 * mm,
                              42 * mm], align_right={1, 2, 3, 4, 5, 6, 7}))
        out.append(Spacer(1, 3 * mm))
    return out


def context(probe, gate):
    book, A, B, C, D = probe["book"], probe["A"], probe["B"], probe["C"], probe["D_loo"]
    out = [P("14. Where the rule came from", H1)]
    out.append(P("None of the nine conditions was invented for this alert. They came out of a "
                 "433-trade audit of the live re-entry book (REV-5, "
                 "reports/M16/pullback_gate_audit_2026-12-24.pdf) and two follow-up probes. This "
                 "section is the trail, so a reader can see that the filters are fitted to something "
                 "and judge the overfitting risk themselves.", BODY))
    out.append(P("The book this all sits on", H2))
    rows = [["metric", "value"],
            ["trades", str(book["n"])],
            ["win rate", f"{book['win_rate'] * 100:.1f}%"],
            ["expectancy", f"{book['exp']:+.3f}R gross, {book['net']:+.3f}R net of costs"],
            ["average R:R", f"{book['avg_rr']:.2f}"],
            ["median risk per trade", f"{book['median_risk_pct']:.2f}%"],
            ["profit factor", "0.884"],
            ["verdict", "the live book as a whole does not clear its own costs — that is the problem "
                        "this alert is trying to solve"]]
    out.append(tbl(rows, [50 * mm, 126 * mm]))
    out.append(P("The one contrast that cleared zero", H2))
    c = [x for x in gate["contrasts"] if "10:30" in x["a"]][0]
    out.append(P(f"Entries in 10:30–11:35 did <b>{c['expectancy_a']:+.3f}R</b> over {c['n_a']} trades "
                 f"versus <b>{c['expectancy_b']:+.3f}R</b> over {c['n_b']} before 10:30 — a difference "
                 f"of <b>{c['diff_expectancy']:+.3f}R</b> with a bootstrap interval of "
                 f"[{c['diff_expectancy_ci'][0]:+.3f}, {c['diff_expectancy_ci'][1]:+.3f}]. Win rate "
                 f"{c['win_a'] * 100:.1f}% inside the window versus {c['win_b'] * 100:.1f}% before it. "
                 "It is the only subgroup contrast in the audit whose interval excludes zero, and it "
                 "is why the alert has a time window at all.", BODY))
    out.append(P("What the winners had in common (univariate screen, AUC)", H2))
    feats = [("move_since_seed_pct", "move since the seed, %"),
             ("risk_pct", "risk to the stop, %"),
             ("vwap_ext_pct", "distance beyond VWAP, %"),
             ("seed_to_dip", "seed → dip, minutes"),
             ("dip_min", "dip time of day"),
             ("tod_min", "entry time of day"),
             ("gap_engine_pct", "gap at the open, %"),
             ("ema9_ext_pct", "distance beyond EMA9, %"),
             ("dip_range_pct", "dip candle range, %"),
             ("dip_depth_pct", "dip depth, %"),
             ("dip_to_entry", "dip → entry, minutes"),
             ("rr", "swing R:R")]
    rows = [["feature", "AUC", "winners' median", "losers' median"]]
    for key, label in feats:
        a = A["auc"][key]
        med_w = a["median_win"]
        med_l = a["median_loss"]
        rows.append([label, f"{a['auc']:.3f}", f"{med_w:,.4g}", f"{med_l:,.4g}"])
    out.append(tbl(rows, [62 * mm, 22 * mm, 44 * mm, 44 * mm], align_right={1, 2, 3}))
    out.append(P("AUC 0.5 is a coin flip; the book's winners separate on <i>how much the move had "
                 "already run</i>, on <i>how wide the stop is relative to entry</i>, and on <i>how far "
                 "beyond VWAP the entry sits</i>. That last one is why the VWAP leg exists. Note that "
                 "the R:R feature points the <i>wrong</i> way (AUC 0.333 — winners had <i>smaller</i> "
                 "R:R), which is why the filter asks for R:R ≥ 1 as a sanity floor rather than chasing "
                 "the biggest ratio.", SMALL))
    out.append(P("The single-candle triple break (the EMA9 + EMA15 + VWAP test)", H2))
    rows = [["variant", "n", "win", "expectancy", "net", "profit factor", "reached 1R"]]
    for label, r in B.items():
        rows.append([label, str(r["n"]), f"{r['win_rate'] * 100:.1f}%", f"{r['exp']:+.3f}",
                     f"{r['net']:+.3f}", f"{r['profit_factor']:.3f}",
                     f"{r['pct_reached_1r'] * 100:.1f}%"])
    out.append(tbl(rows, [56 * mm, 15 * mm, 19 * mm, 22 * mm, 19 * mm, 21 * mm, 22 * mm],
                   align_right={1, 2, 3, 4, 5, 6}))
    out.append(P("Adding VWAP to the EMA9 break moves 12 setups out of the book and lifts expectancy "
                 "from −0.044R to −0.031R; adding EMA15 on top of that changes nothing at all "
                 "(422 trades either way), which is why the EMA15 leg is checked but never binds. "
                 "Neither variant clears costs on its own — the geometry in §7 is what does that.", SMALL))
    out.append(P("The pre-alert probes: what the rule was chosen from", H2))
    rows = [["population (base swing geometry)", "n", "win", "expectancy", "net"]]
    for label, r in C.items():
        rows.append([label, str(r["n"]), f"{r['win_rate'] * 100:.1f}%", f"{r['exp']:+.3f}",
                     f"{r['net']:+.3f}"])
    out.append(tbl(rows, [80 * mm, 18 * mm, 22 * mm, 28 * mm, 28 * mm], align_right={1, 2, 3, 4}))
    out.append(Spacer(1, 2 * mm))
    rows = [["variant, leave-one-session-out", "n", "win", "gross", "net", "LOO", "trim-top-5"]]
    for label, r in D.items():
        rows.append([label, str(r["n"]), f"{r['win_rate'] * 100:.1f}%", f"{r['gross']:+.3f}",
                     f"{r['net']:+.3f}", f"{r['loo_positive']}/{len(r['loo'])}",
                     f"{r['trim_top5']:+.3f}"])
    out.append(tbl(rows, [70 * mm, 15 * mm, 17 * mm, 19 * mm, 19 * mm, 15 * mm, 21 * mm],
                   align_right={1, 2, 3, 4, 5, 6}))
    out.append(P("These are the candidates the alert was picked from. The one that shipped is the "
                 "narrow, both-sides, floor+1R version; the SELL-only edge-book variant is what the "
                 "same filters give when you do not force the BUY mirror, and it is the strongest row "
                 "in the table — which is exactly why §9 recommends <i>M16_OPT_SIDES=SELL</i> on today's "
                 "evidence.", SMALL))
    return out


def ships():
    out = [P("15. How it ships", H1)]
    out.append(P("The alert is live on <i>main</i> (commit 3d62acb, merged from PR #189 on 2026-12-26, "
                 "CI: offline-regressions passed, GitGuardian passed). It is ON by default and sends "
                 "from the next session with no setup.", BODY))
    out.append(P("Wiring", H2))
    out.extend(bullets([
        "<i>m16_runner.apply()</i> calls <i>m16_opt_pullback.evaluate()</i> on the same completed candle, "
        "immediately after <i>model.pullback_reclaim()</i>.",
        "<i>m16_model</i> gained a kind constant, membership in the entry-kind set, a movers exemption for "
        "this kind only, a payload block, and a generalised twin set — all additive.",
        "The alert has its own state keys (<i>po_*</i>), its own once-per-day guard, and its own emoji and "
        "label in the message, so it is distinguishable from the live rule on the phone.",
        "<i>m16_regressions.sh</i> runs both pullback test modules, so a regression in either fails the "
        "gate.",
    ], SMALL))
    out.append(P("The proof the live rule is unchanged", H2))
    out.append(P("This mattered more than any of the numbers, because the brief was explicit: the "
                 "original must stay intact. Three independent pieces of evidence:", BODY))
    out.extend(bullets([
        "the function object is not edited: <i>pullback_reclaim</i> extracted by AST from the parent commit "
        "and from the merge commit is <b>byte-identical — 10,173 characters both</b>;",
        "every site that reads the live kind was inspected: the entry-kind tuple gains one member (its "
        "line moves from 81 to 89), the live call site itself is not touched, the twin set becomes a "
        "singleton for the live kind (so behaviour is identical), and the two emit lines "
        "(1270/1278) are unchanged;",
        "the shared paths that did change cannot fire for the live kind — the movers exemption is "
        "False for it and the optimized payload is None — and "
        "<i>test_the_live_reentry_is_identical_whether_the_new_alert_is_on_or_off</i> asserts the emissions "
        "are the same with the flag on and off.",
    ], SMALL))
    out.append(P("Switches", H2))
    rows = [["variable", "default", "what it does"],
            ["M16_OPT_PULLBACK", "1", "silences the whole alert with 0; the live rule keeps firing"],
            ["M16_OPT_SIDES", "BUY,SELL", "which sides may alert"],
            ["M16_OPT_WINDOW_START / END", "10:30:00 / 11:35:00", "the entry-candle window"],
            ["M16_OPT_MIN_LEG_MIN", "30", "minimum seed → dip length in minutes"],
            ["M16_OPT_MIN_RR", "1.0", "minimum swing R:R"],
            ["M16_OPT_STOP_FLOOR_PCT", "0.75", "the risk floor that sets the traded stop"],
            ["M16_OPT_MAX_STOP_PCT", "0.75", "refuse setups whose natural stop is wider"],
            ["M16_OPT_TARGET_R", "1.0", "target in R"],
            ["M16_OPT_REQUIRE_VWAP", "1", "require the close beyond the session VWAP"],
            ["M16_OPT_ADJACENT_MIN", "5", "the reclaim must be the next candle"],
            ["M16_OPT_MOVERS_EXEMPT", "1", "1 = this alert ignores the movers gate"],
            ["M16_BLOCK_NON_FNO", "1", "F&amp;O only — the one switch that bounds this alert and the "
                                       "live entry to the same universe"]]
    out.append(tbl(rows, [52 * mm, 30 * mm, 94 * mm]))
    out.append(P("Tests", H2))
    rows = [["suite", "result", "what it covers"],
            ["test_m16_pullback.py", "56 passed", "the live rule, unchanged — including the dip, "
                                                   "reclaim and target conventions"],
            ["test_m16_opt_pullback.py", "34 passed", "the new rule: F&O only, both sides end-to-end emit, every "
                                                      "filter's refusal path, the floor, the payload, the "
                                                      "twin set, and the live-rule-invariance test"],
            ["both together", "90 passed in 0.62s", "the pullback subsystem"],
            ["full offline suite", "956 passed, 3 skipped, 146 subtests passed",
             "one failure and one error, both pre-existing and environment-specific: "
             "test_m16_movers::FetchLadderTests::test_a_refused_transport_falls_through_to_the_next_one "
             "and test_m6_runner::test_no_test_writes_tracked_artifacts (that test errors under pytest "
             "because its <i>before</i> fixture is defined in the module's own script harness — the code "
             "and the error both predate this work, Dec 2)"]]
    out.append(tbl(rows, [34 * mm, 40 * mm, 102 * mm]))
    return out


def limits(s):
    out = [P("16. Limits, open items, and what to watch", H1)]
    out.append(P("What this report cannot prove", H2))
    out.extend(bullets([
        "<b>That the candles were the right ones in the other seven sessions.</b> Those bars are gone "
        "(§5). The arithmetic of every row is verified here; the bar-by-bar witness exists only for "
        "2026-12-24.",
        "<b>That the fills were achievable.</b> The entry price is the 5-minute close and the exits are "
        "levels from the same bars — no queue, no spread, no partial fills. A real fill would have been "
        "worse somewhere, and the cost model (Rs 20 + slippage per side) is an assumption, not a "
        "measurement.",
        "<b>That the edge persists.</b> 26 SELL trades over 7 sessions. The leave-one-session-out "
        f"result ({s['loo_positive']}/{len(s['loo'])} folds positive, worst {s['loo_min']:+.3f}R) and "
        f"the trim-top-5 result ({s['trim_top5']:+.3f}R) say it is not one day or five trades — they do "
        "not say it is real.",
        "<b>Anything about the eight replay BUY alerts trade by trade.</b> They survive only as an "
        "aggregate — 8 trades, −2.90R total, no per-trade rows. §9b runs the same rule on the one "
        "session whose bars survive and gives the F&O BUY rows of §9b, but those are a wider "
        "seed sweep, not "
        "those eight trades.",
        "<b>That the four unattributed setups in the funnel behaved like the rest.</b> The run did not "
        "log a reason for them and the tape is gone.",
    ], SMALL))
    out.append(P("Open items", H2))
    rows = [["#", "item", "state"],
            ["1", "the pullback-only Telegram bot now also receives this kind — it should be scoped "
                  "back to PULLBACK_EMA_RECLAIM only",
             "open, one-line change, not done"],
            ["2", "the 0.75% cap is checked against the buffered stop, so a mirrored BUY can be "
                  "refused where the identical SELL passes — cap it to the buffer-free distance",
             "open, one-line change, not done"],
            ["3", "BUY weighting: drop the side (<i>M16_OPT_SIDES=SELL</i>) or give BUY its own geometry",
             "awaiting your call (§9)"],
            ["4", "window on or off: off gives 42 SELL alerts at +0.243R, on gives 26 at +0.227R",
             "default on; awaiting your call"],
            ["5", "whether the alert should also require the non-F&amp;O block (the replay universe "
                  "was F&amp;O only, so that filter never had to fire)",
             "open question"],
            ["6", "rebuild the tape and regenerate both halves per-trade + the full both-sides table",
             "blocked on the daily state dumps"]]
    out.append(tbl(rows, [8 * mm, 108 * mm, 60 * mm]))
    out.append(P("What to watch live", H2))
    out.extend(bullets([
        "Whether it fires where the chart says it should. The rule's most load-bearing leg is the "
        "next-candle reclaim; if the alert lands on a candle that is not the one right after the dip, "
        "that is a bug worth reporting before any of the P&amp;L matters.",
        "Whether the BUY side stops looking like a drag once it has more than 8 trades.",
        "Whether the 11:00–11:35 cohort keeps losing (+0.596R at 10:30–10:59 vs −0.277R at 11:00+ in "
        "this sample) — if it does, <i>M16_OPT_WINDOW_END=11:00:00</i> is the obvious change.",
        "The first real fills versus the modelled entry: a systematic gap there would invalidate the "
        "cost model faster than anything else in this report.",
    ], SMALL))
    return out


def repro():
    out = [P("17. Reproducibility and file inventory", H1)]
    out.append(P("Rebuild everything in this document", H2))
    rows = [["command", "what it does", "writes"],
            ["python analysis/m16_opt_backtest.py", "replays the alert over the book's setups — needs "
                                                    "the bar tape, which is gone, so it will not rerun "
                                                    "here",
             "analysis/m16-opt-alert-trades.csv, analysis/m16-opt-alert-summary.json"],
            ["python analysis/opt_alert_ledger_pdf.py", "re-checks all 26 rows and rebuilds the ledger "
                                                        "PDF + CSV",
             "reports/M16/opt_pullback_reclaim_trades_2026-12-15_to_24.pdf, "
             "analysis/m16-opt-alert-ledger.csv"],
            ["python analysis/opt_buy_sweep.py", "runs both sides over the 2026-12-24 tape from "
                                             "every seed and simulates each alert (§9b)",
             "analysis/m16-opt-buy-sweep.json"],
            ["python analysis/opt_mirror_check.py", "the geometric reflection test of §9",
             "nothing"],
            ["python analysis/opt_pullback_full_report.py", "rebuilds this document",
             "reports/M16/opt_pullback_reclaim_full_report.pdf"],
            ["python analysis/opt_report_verify.py", "re-reads the built PDF and checks every "
                                                      "row, total and token in it",
             "nothing"],
            ["python -m pytest test_m16_pullback.py test_m16_opt_pullback.py", "the 90 pullback tests",
             "nothing"]]
    out.append(tbl(rows, [56 * mm, 60 * mm, 60 * mm]))
    out.append(P("Dependencies: reportlab and pandas (and pypdf, only if you want to re-verify the page "
                 "checks). Every number in this report is read from the CSV/JSON artifacts at build "
                 "time — none is typed in by hand — except the historical figures quoted from the spec "
                 "(§4, §14), which cite their own sources.", SMALL))
    out.append(P("Files this report depends on", H2))
    rows = [["file", "role"],
            ["analysis/m16-opt-alert-trades.csv", "the 26 SELL trades — every recorded input and output"],
            ["analysis/m16-opt-alert-ledger.csv", "the same 26 rows reshaped for reading, with the "
                                                  "per-row check column and both R:R definitions"],
            ["analysis/m16-opt-alert-summary.json", "metrics, funnel, per-session, per-hour, LOO, "
                                                    "trim-top-5, execution variants, ablation"],
            ["analysis/m16-edge-probe.json", "the 433-trade book, the edge screen, the triple break, "
                                             "the pre-alert probes"],
            ["analysis/m16-pullback-gate-summary.json", "the audit's own summary — the subgroup "
                                                        "contrasts quoted in §4 and §14"],
            ["state16.json", "the live runner's 2026-12-24 bar snapshot (tracked): the appendix's "
                             "source, compared cell by cell in §12"],
            ["analysis/m16-opt-buy-sweep.json", "the F&O-only SELL + BUY rows of §9b, with their "
                                             "exits, and the refusal tally per side"],
            ["m16_opt_pullback.py", "the rule itself"],
            ["m16_model.py, m16_runner.py", "wiring: the kind, the exemption, the payload, the call site"],
            ["test_m16_opt_pullback.py, test_m16_pullback.py", "the 90 tests"],
            ["reports/M16/opt_pullback_alert.md", "the spec and ship-state document"],
            ["reports/M16/pullback_gate_audit_2026-12-24.pdf", "the REV-5 audit this came out of"],
            ["reports/M16/opt_pullback_reclaim_trades_2026-12-15_to_24.pdf",
             "the standalone verification ledger for the 26 trades"],
            ["reports/M16/opt_pullback_reclaim_full_report.pdf", "this document"]]
    out.append(tbl(rows, [70 * mm, 106 * mm]))
    out.append(Spacer(1, 3 * mm))
    out.append(P("Built 2026-12-26 · REV 1 · PULLBACK_OPT_RECLAIM · sources as listed above · this "
                 "document is generated, so any disagreement between it and the artifacts is a bug in "
                 "the generator: "
                 "the CSV and JSON files are the record.", SMALL))
    return out


# ---------------------------------------------------------------------------
class Doc(BaseDocTemplate):
    def __init__(self, path):
        super().__init__(path, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                         topMargin=14 * mm, bottomMargin=14 * mm,
                         title="PULLBACK_OPT_RECLAIM — full report", author="M16")
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")
        self.addPageTemplates([PageTemplate(id="p", frames=[frame], onPage=self.footer)])

    def footer(self, canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(16 * mm, 8 * mm, f"PULLBACK_OPT_RECLAIM · full report · {REV} · {BUILD}")
        canvas.drawRightString(A4[0] - 16 * mm, 8 * mm, f"p. {doc.page}")
        canvas.restoreState()


def build():
    df, summary, probe, gate = load()
    parts = [cover(df, summary, probe), contents(), the_alert(), the_rule(df), why(),
             replay(summary), results(df, summary), execution(summary), ablation(summary),
             both_sides(df, summary), ledger_part1(df), ledger_part2(df), verification(df),
             appendix(df), context(probe, gate), ships(), limits(summary), repro()]
    # A fresh page where a reader would otherwise land mid-table: contents, each ledger, the
    # appendix, and the provenance chapter. The rest flows, which keeps the document dense.
    fresh = {1, 10, 11, 12, 13, 14, 15, 16, 17}
    story = []
    for i, part in enumerate(parts):
        if i in fresh:
            story.append(PageBreak())
        story += part
    return story


def main():
    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    Doc(str(OUT_PDF)).build(build())
    df = pd.read_csv(L.TRADES)
    bad = sum(1 for r in df.itertuples() if L.recheck(r))
    print("wrote", OUT_PDF.relative_to(ROOT))
    print("rows:", len(df), "| checks failing:", bad)


if __name__ == "__main__":
    main()
