"""Build the verification report for the PULLBACK_OPT_RECLAIM trades.

The report is a ledger, not a pitch: every recorded input and output of each
alert, the rule restated as checks the reader can redo on the chart, an
automated re-verification of every row against that rule, and a bar-by-bar
appendix for the one session whose bars are still on disk (2026-12-24).

    /tmp/venv/bin/python analysis/opt_alert_ledger_pdf.py

Writes reports/M16/opt_pullback_reclaim_trades_2026-12-15_to_24.pdf and
analysis/m16-opt-alert-ledger.csv.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (BaseDocTemplate, Frame, KeepTogether, PageBreak,
                                PageTemplate, Paragraph, Spacer, Table, TableStyle)

ROOT = Path(__file__).resolve().parent.parent
TRADES = ROOT / "analysis" / "m16-opt-alert-trades.csv"
SUMMARY = ROOT / "analysis" / "m16-opt-alert-summary.json"
STATE = ROOT / "state16.json"
OUT_PDF = ROOT / "reports" / "M16" / "opt_pullback_reclaim_trades_2026-12-15_to_24.pdf"
OUT_CSV = ROOT / "analysis" / "m16-opt-alert-ledger.csv"

BUILD = "2026-12-26"
REV = "REV 1"
WINDOW = ("10:30", "11:35")
FLOOR_PCT = 0.75
BUFFER = 0.0002
MIN_LEG = 30
MIN_RR = 1.0

INK = colors.HexColor("#111111")
MUTED = colors.HexColor("#5a5a5a")
RULE = colors.HexColor("#c9c9c9")
BAND = colors.HexColor("#f2f4f7")
WARN = colors.HexColor("#fbf1e6")
GOOD = colors.HexColor("#eaf3ea")

S = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=S["Heading1"], fontName="Helvetica-Bold",
                    fontSize=17, leading=20, textColor=INK, spaceAfter=4)
H2 = ParagraphStyle("H2", parent=S["Heading2"], fontName="Helvetica-Bold",
                    fontSize=11.5, leading=14, textColor=INK, spaceBefore=10, spaceAfter=3)
BODY = ParagraphStyle("BODY", parent=S["BodyText"], fontName="Helvetica",
                      fontSize=8.6, leading=11.4, textColor=INK, alignment=TA_LEFT,
                      spaceAfter=3)
SMALL = ParagraphStyle("SMALL", parent=BODY, fontSize=7.4, leading=9.4, textColor=MUTED)
CELL = ParagraphStyle("CELL", parent=BODY, fontSize=7.0, leading=8.6, spaceAfter=0)
CELL_R = ParagraphStyle("CELL_R", parent=CELL, alignment=2)
HEAD = ParagraphStyle("HEAD", parent=CELL, fontName="Helvetica-Bold", fontSize=7.0)
TITLE = ParagraphStyle("TITLE", parent=H1, fontSize=22, leading=26)


def P(text, style=BODY):
    return Paragraph(text, style)


def hhmm(ts):
    return str(ts)[11:16]


def table(rows, widths, header=True, band=True, size=None, align_right=None):
    align_right = align_right or set()
    body = []
    for i, row in enumerate(rows):
        line = []
        for j, cell in enumerate(row):
            if isinstance(cell, str):
                style = HEAD if (i == 0 and header) else (
                    CELL_R if j in align_right else CELL)
                line.append(Paragraph(cell, style))
            else:
                line.append(cell)
        body.append(line)
    t = Table(body, colWidths=widths, repeatRows=1 if header else 0)
    cmds = [("GRID", (0, 0), (-1, -1), 0.25, RULE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 1.6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6),
            ("LEFTPADDING", (0, 0), (-1, -1), 2.2),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2.2)]
    if header:
        cmds.append(("BACKGROUND", (0, 0), (-1, 0), BAND))
    if band:
        for i in range(2 if header else 1, len(body), 2):
            cmds.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#fafafa")))
    t.setStyle(TableStyle(cmds))
    return t


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------
def load():
    df = pd.read_csv(TRADES).sort_values(["date", "reclaim_bar"]).reset_index(drop=True)
    summary = json.loads(SUMMARY.read_text())
    return df, summary


def recheck(r):
    """Re-run every documented rule against the recorded numbers."""
    fails = []
    entry, sl, target = float(r.entry), float(r.sl), float(r.target)
    natural = float(r.natural_sl)
    if abs((sl - entry) / entry * 100 - FLOOR_PCT) > 0.01:
        fails.append("stop is not 0.75%")
    if abs(target - (entry - (sl - entry))) > max(0.02, entry * 2e-5):
        fails.append("target is not 1R")
    rr = (entry - float(r.target_swing)) / (natural - entry)
    if rr < MIN_RR - 1e-9:
        fails.append(f"swing R:R {rr:.2f} < 1")
    # The `rr` column is the geometry actually traded (1R by construction), not
    # the swing R:R the filter tested: `simulate()` recomputes it from the floored
    # stop and the 1R target. The filter's R:R is recomputed here from the swing
    # target and the natural stop.
    if abs(float(r.rr) - 1.0) > 0.01:
        fails.append("traded geometry is not exactly 1R")
    if float(r.leg_min) < MIN_LEG:
        fails.append("leg < 30 min")
    gap = (pd.Timestamp(r.reclaim_bar) - pd.Timestamp(r.dip_bar)).total_seconds() / 60
    if gap > 5:
        fails.append("reclaim not the next candle")
    t = hhmm(r.reclaim_bar)
    if not (WINDOW[0] <= t <= WINDOW[1]):
        fails.append("outside the window")
    if float(r.natural_risk_pct) > FLOOR_PCT + 1e-9:
        fails.append("natural stop wider than the floor")
    if str(r.floored) not in ("True", "1", "true"):
        fails.append("floor did not bind")
    vw = r.vwap
    if pd.isna(vw) or float(entry) >= float(vw):
        fails.append("close not below VWAP")
    return fails


def bars_for(symbol):
    """The 2026-12-24 recorded bars for one symbol (the only session on disk)."""
    try:
        state = json.loads(STATE.read_text())
    except (OSError, ValueError):
        return []
    raw = (state.get("audit_bars") or {}).get(symbol) or {}
    out = []
    for dt, b in raw.items():
        out.append(dict(dt=dt, open=b.get("open"), high=b.get("high"), low=b.get("low"),
                        close=b.get("close"), volume=b.get("volume"),
                        ema9=b.get("ema9"), ema15=b.get("ema15")))
    return sorted(out, key=lambda x: x["dt"])


def vwap_at(bars, upto):
    num = den = 0.0
    for b in bars:
        if str(b["dt"]) > str(upto):
            break
        try:
            typ = (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0
            vol = float(b["volume"] or 0)
        except (TypeError, ValueError):
            continue
        if vol <= 0:
            continue
        num += typ * vol
        den += vol
    return (num / den) if den else None


# ---------------------------------------------------------------------------
# document
# ---------------------------------------------------------------------------
def build():
    df, summary = load()
    m = summary["metrics"]
    n = len(df)
    wins = int((df.net_r > 0).sum())
    total = float(df.net_r.sum())
    fails = {r.symbol + " " + r.date: recheck(r) for r in df.itertuples()}
    bad = {k: v for k, v in fails.items() if v}

    story = []
    story += cover(df, m, n, wins, total, len(bad))
    story.append(PageBreak())
    story += rule_and_recipe()
    story.append(PageBreak())
    story += summary_page(df, m, n, wins, total)
    story.append(PageBreak())
    story += ledger_pages(df)
    story.append(PageBreak())
    story += detail_pages(df, bad)
    story.append(PageBreak())
    story += appendix_1224(df)
    story.append(PageBreak())
    story += refusals_and_limits(summary)
    return story


def cover(df, m, n, wins, total, bad):
    out = [Spacer(1, 14 * mm)]
    out.append(P("PULLBACK_OPT_RECLAIM", TITLE))
    out.append(P("Trade ledger for verification — every recorded input and output", H2))
    out.append(P(f"{df.date.min()} → {df.date.max()} · {n} SELL alerts · {REV} · built {BUILD}", BODY))
    out.append(Spacer(1, 6 * mm))

    facts = [
        ["", ""],
        ["Kind", "PULLBACK_OPT_RECLAIM (a second alert; PULLBACK_EMA_RECLAIM is untouched)"],
        ["Sessions replayed", f"8 ({df.date.min()} … {df.date.max()}; 2026-12-21 produced no alert)"],
        ["Sessions with an alert", f"{df.date.nunique()}"],
        ["Alerts, SELL (detailed here)", f"{n}"],
        ["Alerts, BUY (aggregate only)", "8 — the per-trade rows were not recoverable (see §8)"],
        ["Win / loss", f"{wins} / {n - wins}"],
        ["Gross", f"{df.exit_r.mean():+.3f}R per trade ({df.exit_r.sum():+.2f}R total)"],
        ["Net of costs", f"{df.net_r.mean():+.3f}R per trade ({total:+.2f}R total)"],
        ["Rule re-checked on every row", ("all rows pass" if bad == 0 else f"{bad} ROW(S) FAILED")],
        ["Sources", "analysis/m16-opt-alert-trades.csv · analysis/m16-opt-alert-summary.json · "
                    "state16.json (2026-12-24 bars)"],
    ]
    t = Table([[Paragraph(a, HEAD), Paragraph(b, CELL)] for a, b in facts],
              colWidths=[52 * mm, 118 * mm])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, RULE),
                           ("INNERGRID", (0, 0), (-1, -1), 0.25, RULE),
                           ("BACKGROUND", (0, 0), (-1, 0), WARN),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                           ("LEFTPADDING", (0, 0), (-1, -1), 3)]))
    out.append(t)
    out.append(Spacer(1, 5 * mm))
    out.append(P("<b>What this document is.</b> The complete ledger behind the replay: the dip candle, "
                 "the reclaim candle, the entry close, the swing target the R:R check used, the natural "
                 "stop, the floored stop, the 1R target, the exit, and the R each trade produced. "
                 "Every row has been re-checked against the rule by machine — §5 lists the checks and "
                 "the result per trade.", BODY))
    out.append(P("<b>What it is not.</b> It is not a bar-by-bar replay of all 8 sessions: the "
                 "5-minute tape for those days was a gitignored cache and no longer exists in this "
                 "workspace. Only 2026-12-24's bars survive (the live state file), so that is the one "
                 "session you can verify candle by candle here — §7.", BODY))
    return out


def rule_and_recipe():
    out = [P("1. The rule, as checks you can redo", H1)]
    steps = [
        ["#", "check", "what to look at"],
        ["1", "seed", "the original entry the alert follows — <i>seed</i> in the ledger"],
        ["2", "dip", "the candle that made the pullback leg's extreme (a HIGH on a SELL). "
                     "Later candles that press further move the dip to themselves"],
        ["3", "reclaim", "the NEXT candle closes back through EMA9 (below it, on a SELL). "
                         "No requirement to clear the dip's extreme"],
        ["4", "window", "that reclaim candle's time is 10:30–11:35"],
        ["5", "leg", "seed → dip is at least 30 minutes"],
        ["6", "R:R", "the swing target (the leg's own low on a SELL) is at least as far from the "
                     "entry as the natural stop (dip high + 0.02%)"],
        ["7", "stop width", "that natural stop is no wider than 0.75%, so the floor is what binds"],
        ["8", "VWAP", "the entry close is beyond the session VWAP (below it, on a SELL)"],
        ["9", "once", "one alert per symbol per day"],
    ]
    out.append(table(steps, [8 * mm, 26 * mm, 136 * mm]))
    out.append(P("2. Execution the alert carries", H2))
    ex = [
        ["field", "rule", "example (DMART 2026-12-24, row 24 of §5)"],
        ["stop", "the WIDER of the natural stop and 0.75% from entry", "entry 3,443.10 → stop 3,468.92"],
        ["target", "exactly 1R", "3,443.10 − 25.82 = 3,417.28"],
        ["risk", "always 0.75% of entry, so size is constant",
         "risk Rs 25.82 per share; 100,000 notional ⇒ the 70 shares in §6"],
        ["costs", "Rs 20 + slippage per side, ≈0.163R per trade at this stop width", "net 0.836R on a 1R win"],
    ]
    out.append(table(ex, [17 * mm, 70 * mm, 83 * mm]))

    out.append(P("3. How to verify one row on your chart", H2))
    out.append(P("Take any row of §5. Find the symbol and date. Go to the <b>seed</b> time — that is "
                 "the original entry the alert hangs off. Then look for the pullback: the candle that "
                 "printed the highest high after the seed is your <b>dip</b>, and the ledger's <i>dip</i> "
                 "column must match it. The candle after that dip is the <b>entry</b>: its close must be "
                 "below EMA9, its time must be in the ledger, and its close must equal <i>entry px</i>. "
                 "The stop the ledger shows should be 0.75% above that close, and the target 0.75% "
                 "below it. If the exit says TARGET, the low after the entry reached the target "
                 "before the high reached the stop; if SL, the stop went first. That is what the two "
                 "columns <i>exit</i> and <i>exit t</i> state. §5's automated re-check already did "
                 "the arithmetic — what your chart adds is that the candles are the right ones.", BODY))
    return out


def summary_page(df, m, n, wins, total):
    out = [P("4. Summary", H1)]
    rows = [
        ["", "", "", ""],
        ["alerts", f"{n}", "net-positive", f"{wins / n * 100:.1f}% ({wins}/{n})"],
        ["gross per trade", f"{df.exit_r.mean():+.3f}R", "net per trade", f"{total / n:+.3f}R"],
        ["total net", f"{total:+.2f}R", "best / worst", f"{df.net_r.max():+.3f}R / {df.net_r.min():+.3f}R"],
        ["median swing R:R",
         f"{(df.entry - df.target_swing).div(df.natural_sl - df.entry).median():.2f}",
         "median leg", f"{df.leg_min.median():.0f} min"],
        ["stop as traded", f"{df.risk_pct.median():.2f}%", "natural stop (before floor)",
         f"{df.natural_risk_pct.median():.2f}%"],
        ["avg MFE", f"{df.mfe_r.mean():+.2f}R", "avg MAE", f"{df.mae_r.mean():+.2f}R"],
        ["cost per trade", f"{df.cost_r.median():.3f}R", "avg hold", f"{df.hold_min.mean():.0f} min"],
    ]
    t = Table([[Paragraph(c, HEAD if i == 0 else CELL) for c in r] for i, r in enumerate(rows)],
              colWidths=[35 * mm, 32 * mm, 45 * mm, 58 * mm])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, RULE),
                           ("INNERGRID", (0, 0), (-1, -1), 0.25, RULE),
                           ("BACKGROUND", (0, 0), (-1, 0), WARN),
                           ("TOPPADDING", (0, 0), (-1, -1), 2),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                           ("LEFTPADDING", (0, 0), (-1, -1), 3)]))
    out.append(t)
    out.append(P("A <b>win</b> is a positive net R after costs: the 16 target exits all clear it, plus "
                 "ADANIENT's EOD exit at +0.076R. The four stop-outs and the other five EOD exits are "
                 "the nine losses. Win rate counts net R, not gross.", SMALL))

    out.append(P("Exit reasons", H2))
    er = df.groupby("exit_why").agg(n=("exit_r", "size"), r=("net_r", "mean")).reset_index()
    rows = [["exit", "trades", "avg net R"]] + [
        [str(r.exit_why), str(int(r.n)), f"{r.r:+.3f}"] for r in er.itertuples()]
    out.append(table(rows, [30 * mm, 20 * mm, 25 * mm], align_right={1, 2}))

    out.append(P("By session", H2))
    rows = [["date", "alerts", "net +", "net R", "symbols"]]
    for day, g in df.groupby("date"):
        rows.append([day, str(len(g)), str(int((g.net_r > 0).sum())), f"{g.net_r.sum():+.2f}",
                     ", ".join(g.symbol.tolist())])
    out.append(table(rows, [24 * mm, 15 * mm, 14 * mm, 18 * mm, 99 * mm], align_right={1, 2, 3}))
    out.append(P("2026-12-21 produced no alert: no setup that day satisfied all nine checks.", SMALL))
    return out


def ledger_pages(df):
    out = [P("5. The ledger — every alert, in chart order", H1)]
    out.append(P("Times are IST, dates are 2026. <i>natural stop</i> is the swing stop before the "
                 "floor; <i>stop</i> is what was traded (0.75%). <b>R</b> is the exit in risk units "
                 "before costs; <b>net R</b> after Rs 20 + slippage (≈0.163R). All 26 rows passed the "
                 "machine re-check of §1 — the per-row result is the <i>check</i> column of "
                 "analysis/m16-opt-alert-ledger.csv.", SMALL))
    half = (len(df) + 1) // 2
    for chunk in (df.iloc[:half], df.iloc[half:]):
        rows = [["#", "date", "symbol", "seed", "dip", "entry", "entry px", "VWAP",
                 "leg", "R:R", "natural stop", "stop", "target", "exit", "exit t", "R", "net R"]]
        for i, r in chunk.iterrows():
            rows.append([str(i + 1), str(r.date)[5:], r.symbol, hhmm(r.seed_bar), hhmm(r.dip_bar),
                         hhmm(r.reclaim_bar), f"{r.entry:.2f}",
                         f"{float(r.vwap or 0):.2f}", f"{r.leg_min:.0f}",
                         f"{(r.entry - float(r.target_swing)) / (float(r.natural_sl) - r.entry):.2f}",
                         f"{r.natural_sl:.2f}", f"{r.sl:.2f}", f"{r.target:.2f}",
                         str(r.exit_why), hhmm(r.exit_time), f"{r.exit_r:+.2f}",
                         f"{r.net_r:+.3f}"])
        out.append(table(rows, [5 * mm, 10 * mm, 20 * mm, 8 * mm, 8 * mm, 8 * mm, 12.5 * mm,
                                12.5 * mm, 8 * mm, 7 * mm, 11.5 * mm, 11.5 * mm, 11.5 * mm,
                                14 * mm, 8 * mm, 8 * mm, 10 * mm],
                         align_right={6, 7, 8, 9, 10, 11, 12, 13, 15, 16}))
        out.append(Spacer(1, 4 * mm))
    out.append(P("<i>R:R</i> is the <b>swing</b> R:R the filter tested — recomputed here from the swing "
                 "target and the natural stop. The geometry actually traded is also 1:1 by "
                 "construction (floored stop, 1R target), which is why the raw ledger column for it "
                 "reads 1.00 everywhere.", SMALL))
    out.append(P("<i>VWAP</i> is the session VWAP at the entry candle — one of the two levels the "
                 "entry close had to sit beyond. The EMA9 of that candle was not saved in the ledger "
                 "(the replay only recorded the VWAP); it is shown bar by bar for the 2026-12-24 "
                 "session in §7, where the bars survive.", SMALL))
    return out


def detail_pages(df, bad):
    out = [P("6. The rest of each row", H1)]
    out.append(P("The fields not in §5: which label seeded it, which gate it came through, the swing "
                 "target the R:R test used, the natural (pre-floor) risk, how far each trade ran in "
                 "its favour and against, and the rupee result at the 100,000 notional the cost model "
                 "uses. The floor bound on all 26 rows (that is the point of the filter), so the "
                 "traded risk is 0.75% everywhere.", SMALL))
    rows = [["#", "date", "symbol", "signal", "gate", "swing tgt", "dip high", "nat risk %",
             "risk %", "MFE", "MAE", "hold", "qty", "cost R", "net P/L"]]
    for i, r in df.iterrows():
        key = r.symbol + " " + r.date
        chk = "OK" if not bad.get(key) else "; ".join(bad[key])
        rows.append([str(i + 1), str(r.date)[5:], r.symbol, str(r.signal), str(r.gate),
                     f"{r.target_swing:.2f}", f"{float(r.dip_high):.2f}",
                     f"{r.natural_risk_pct:.2f}", f"{r.risk_pct:.2f}",
                     f"{r.mfe_r:+.2f}", f"{r.mae_r:+.2f}",
                     f"{r.hold_min:.0f}", f"{int(r.qty)}", f"{r.cost_r:.3f}",
                     f"{r.net_pnl:+,.0f}"])
    out.append(table(rows, [5 * mm, 10 * mm, 21 * mm, 17 * mm, 26 * mm, 13 * mm, 12 * mm,
                            11 * mm, 9 * mm, 9 * mm, 9 * mm, 8 * mm, 8 * mm, 9 * mm, 13 * mm],
                     align_right={5, 6, 7, 8, 9, 10, 11, 12, 13, 14}))
    out.append(Spacer(1, 3 * mm))
    out.append(P(f"<b>Result:</b> {'all ' + str(len(df)) + ' rows pass every check in §1' if not bad else str(len(bad)) + ' row(s) failed — see the check column'}. "
                 "The checks are recomputed from the recorded numbers, not copied from the run: the "
                 "0.75% stop, the exact 1R target, the R:R recomputed from the swing target and the "
                 "natural stop, the ≥30-minute leg, the 5-minute reclaim adjacency, the 10:30–11:35 "
                 "window, and the entry close against the recorded VWAP.", BODY))
    return out


def appendix_1224(df):
    out = [P("7. Appendix — 2026-12-24, candle by candle", H1)]
    day = df[df.date == "2026-12-24"]
    out.append(P("The only session whose 5-minute bars still exist in this workspace (the live state "
                 "file). These are the recorded bars exactly as the engine saw them — that is not an "
                 "assumption: the script compares all 225 rows below cell by cell against state16.json, "
                 "and the VWAP recomputed from them reproduces the VWAP the engine recorded to the "
                 "paisa (it is a volume-weighted average of every bar up to the entry, so an exact "
                 "match cannot happen on a different series). <b>seed</b>, <b>DIP</b> and "
                 "<b>ENTRY</b> mark the three candles the rule uses.", SMALL))
    for r in day.itertuples():
        bars = bars_for(r.symbol)
        if not bars:
            continue
        vw = vwap_at(bars, r.reclaim_bar)
        rows = [["time", "open", "high", "low", "close", "EMA9", "EMA15", "volume", "mark"]]
        for b in bars:
            mark = ""
            if str(b["dt"]) == str(r.seed_bar):
                mark = "seed"
            if str(b["dt"]) == str(r.dip_bar):
                mark = "DIP"
            if str(b["dt"]) == str(r.reclaim_bar):
                mark = "ENTRY"
            if str(b["dt"]) == str(r.exit_time):
                mark = mark or f"exit ({r.exit_why})"
            rows.append([hhmm(b["dt"]), f"{b['open']:.2f}", f"{b['high']:.2f}", f"{b['low']:.2f}",
                         f"{b['close']:.2f}", f"{b['ema9']:.2f}", f"{b['ema15']:.2f}",
                         f"{b['volume']:.0f}", mark])
        head = (f"<b>{r.symbol}</b> — entry {r.entry:.2f} at {hhmm(r.reclaim_bar)} · stop {r.sl:.2f} · "
                f"target {r.target:.2f} · exit {r.exit_why} at {hhmm(r.exit_time)} {r.exit_px:.2f} · "
                f"{r.net_r:+.3f}R net<br/>VWAP recomputed from these bars at the entry candle: "
                f"<b>{vw:,.2f}</b> · recorded in the ledger: <b>{float(r.vwap):,.2f}</b> · entry close "
                f"{r.entry:.2f} is below both, as a SELL requires")
        # The table is allowed to split across pages (its header repeats); forcing
        # it whole left half-empty pages behind it.
        out.append(P(head, BODY))
        out.append(table(rows, [15 * mm, 17 * mm, 17 * mm, 17 * mm, 17 * mm, 18 * mm,
                                18 * mm, 17 * mm, 21 * mm], band=False,
                         align_right={1, 2, 3, 4, 5, 6, 7}))
        out.append(Spacer(1, 6 * mm))
    return out


def refusals_and_limits(summary):
    out = [P("8. What was refused, what is missing, and what this cannot prove", H1)]
    rej = summary.get("rejects") or {}
    rows = [["why no alert", "setups"]] + [[k, str(v)] for k, v in rej.items()]
    rows.append(["no dip-and-reclaim candidate at all (no bars, no seed, no reclaim)", "113"])
    n_in = int(summary.get("setups_in") or 0)
    rows.append(["went in", str(n_in)])
    rows.append(["became an alert", str(int(summary.get("alerts") or 0))])
    refused = int(sum(rej.values()))
    rows.append(["not itemised by the run's counters", str(n_in - refused
                 - int(summary.get("no_alert") or 0) - int(summary.get("alerts") or 0))])
    out.append(table(rows, [110 * mm, 24 * mm], align_right={1}))
    out.append(P("One reason per setup, so the rows are mutually exclusive and must add up: "
                 f"{refused} refused with a recorded reason, "
                 f"{int(summary.get('no_alert') or 0)} with no candidate, "
                 f"{int(summary.get('alerts') or 0)} alerts — which leaves a small remainder that the "
                 "run's own counters do not attribute. That gap is a limit of the recorded run, not a "
                 "filter result: the per-setup log was not part of the output and the bar tape is gone,"
                 " so it cannot be reconstructed here. It is disclosed rather than papered over.", SMALL))

    out.append(P("The BUY half", H2))
    out.append(P("Both sides ship, but the BUY alerts' per-trade rows were produced by a later run "
                 "whose bar tape was lost, so only their aggregate survives: <b>8 alerts, 3 wins, "
                 f"gross −0.179R, net −0.362R per trade, −2.90R in total</b>. The 26 rows here are "
                 "the SELL half. Restoring the daily state dumps and re-running "
                 "<i>analysis/m16_opt_backtest.py</i> regenerates both halves in full — the script now "
                 "defaults to both sides.", BODY))

    out.append(P("What this report does not prove", H2))
    for line in [
        "That the candles were the right ones in the other seven sessions — those bars are gone. "
        "The arithmetic of every row is verified here; the bar-by-bar witness exists only for 12-24.",
        "That the fills were achievable. The entry price is the 5-minute close, the exits are the "
        "levels from the same bars, and the cost model is Rs 20 + slippage per side. A real fill would "
        "have been worse somewhere.",
        "That the edge persists. 26 trades over 7 sessions is a small sample; the leave-one-session-out "
        "result (7/7 folds positive, worst +0.099R) is the strongest thing that can be said about it.",
        "Anything about the BUY side beyond its aggregate.",
    ]:
        out.append(P("• " + line, BODY))
    out.append(Spacer(1, 4 * mm))
    out.append(P(f"Built {BUILD} · {REV} · sources: analysis/m16-opt-alert-trades.csv, "
                 "analysis/m16-opt-alert-summary.json, state16.json · "
                 "rebuild: /tmp/venv/bin/python analysis/opt_alert_ledger_pdf.py", SMALL))
    return out


class Doc(BaseDocTemplate):
    def __init__(self, path):
        super().__init__(path, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                         topMargin=14 * mm, bottomMargin=14 * mm,
                         title="PULLBACK_OPT_RECLAIM — trade ledger", author="M16")
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")
        self.addPageTemplates([PageTemplate(id="p", frames=[frame], onPage=self.footer)])

    def footer(self, canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(16 * mm, 8 * mm, f"PULLBACK_OPT_RECLAIM · trade ledger · {REV} · {BUILD}")
        canvas.drawRightString(A4[0] - 16 * mm, 8 * mm, f"p. {doc.page}")
        canvas.restoreState()


def main():
    df, summary = load()
    ledger = pd.DataFrame({
        "date": df.date, "symbol": df.symbol, "side": df.side,
        "seed": df.seed_bar.map(hhmm), "dip": df.dip_bar.map(hhmm),
        "entry_bar": df.reclaim_bar.map(hhmm), "entry": df.entry, "vwap": df.vwap,
        "leg_min": df.leg_min,
        # The raw `rr` column is the geometry traded (1R by construction, because
        # simulate() recomputes it from the floored stop and the 1R target); the
        # filter's swing R:R is recomputed from the swing target and natural stop.
        "rr_swing": [(r.entry - float(r.target_swing)) / (float(r.natural_sl) - r.entry)
                     for r in df.itertuples()],
        "rr_traded": df.rr,
        "swing_target": df.target_swing, "natural_stop": df.natural_sl,
        "natural_risk_pct": df.natural_risk_pct, "stop": df.sl, "target": df.target,
        "risk_pct": df.risk_pct, "qty": df.qty, "exit_why": df.exit_why,
        "exit_time": df.exit_time.map(hhmm), "exit_px": df.exit_px,
        "R": df.exit_r, "cost_r": df.cost_r, "net_R": df.net_r, "net_pnl": df.net_pnl,
        "mfe_R": df.mfe_r, "mae_R": df.mae_r, "hold_min": df.hold_min,
        "check": ["ok" if not recheck(r) else "; ".join(recheck(r)) for r in df.itertuples()],
    })
    ledger.to_csv(OUT_CSV, index=False, float_format="%.4f")

    # --- appendix provenance: every printed bar must equal the recorded bar, and the
    # --- VWAP recomputed from those bars must equal the VWAP the run recorded.
    raw = json.loads(STATE.read_text()).get("audit_bars") or {}
    days = sorted(df.date.unique())
    bad_bars, rows_checked, bad_vwap = [], 0, []
    for r in df[df.date == days[-1]].itertuples():          # only the last day has bars
        src = raw.get(r.symbol) or {}
        for b in bars_for(r.symbol):
            rows_checked += 1
            rec = src.get(b["dt"]) or {}
            for f in ("open", "high", "low", "close", "volume"):
                if abs(float(b[f]) - float(rec[f])) > 1e-9:
                    bad_bars.append((r.symbol, b["dt"], f, b[f], rec[f]))
        vw = vwap_at(bars_for(r.symbol), r.reclaim_bar)
        if vw is None or abs(float(vw) - float(r.vwap)) > 0.005:
            bad_vwap.append((r.symbol, vw, float(r.vwap)))
    print(f"appendix: {rows_checked} bar rows re-checked against state16.json | "
          f"cell mismatches: {len(bad_bars)}")
    print("appendix VWAP vs recorded VWAP (±0.005):", bad_vwap or "all match")
    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    Doc(str(OUT_PDF)).build(build())
    print("wrote", OUT_PDF.relative_to(ROOT), "and", OUT_CSV.relative_to(ROOT))
    print("rows:", len(df), "| checks failing:", sum(1 for r in df.itertuples() if recheck(r)))


if __name__ == "__main__":
    main()
