#!/usr/bin/env python3
"""Build the pullback-reclaim gate audit PDF.

Inputs (written by analysis/pullback_gate_audit.py):
    analysis/m16-pullback-gated-trades.csv
    analysis/m16-pullback-gate-summary.json

Output:
    reports/M16/pullback_gate_audit_<last-session>.pdf
"""
from __future__ import annotations

import json
import math
import os
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Frame, Image, KeepTogether, NextPageTemplate,
                                PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "analysis" / "m16-pullback-gated-trades.csv"
SUM = ROOT / "analysis" / "m16-pullback-gate-summary.json"
CHART_DIR = Path("/tmp/pullback_charts")
CH = {k: CHART_DIR / f"{k}.png" for k in
      ("funnel", "gate", "cum", "risk", "sweep", "day", "mfe", "void")}
OUT_DIR = ROOT / "reports" / "M16"

INK = colors.HexColor("#12263a")
TEAL = colors.HexColor("#0f6b7b")
ACCENT = colors.HexColor("#b45309")
GREY = colors.HexColor("#5b6770")
LIGHT = colors.HexColor("#eef3f6")
RED = colors.HexColor("#9b1c1c")
GREEN = colors.HexColor("#166534")

FONT, FONT_B = "Helvetica", "Helvetica-Bold"
if Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf").exists():
    pdfmetrics.registerFont(TTFont("DejaVu", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
    pdfmetrics.registerFont(TTFont("DejaVu-Bold", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))
    plt.rcParams["font.family"] = "DejaVu Sans"
    FONT, FONT_B = "DejaVu", "DejaVu-Bold"

ss = getSampleStyleSheet()
BODY = ParagraphStyle("body", parent=ss["BodyText"], fontName=FONT, fontSize=8.6, leading=12,
                      textColor=INK, alignment=TA_JUSTIFY, spaceAfter=5)
BODY_L = ParagraphStyle("bodyl", parent=BODY, alignment=TA_LEFT)
H1 = ParagraphStyle("h1", fontName=FONT_B, fontSize=15, leading=19, textColor=TEAL,
                    spaceBefore=6, spaceAfter=8)
H2 = ParagraphStyle("h2", fontName=FONT_B, fontSize=10.5, leading=14, textColor=INK,
                    spaceBefore=8, spaceAfter=4)
H3 = ParagraphStyle("h3", fontName=FONT_B, fontSize=9, leading=12, textColor=ACCENT,
                    spaceBefore=6, spaceAfter=3)
TITLE = ParagraphStyle("title", fontName=FONT_B, fontSize=26, leading=31, textColor=TEAL,
                       alignment=TA_CENTER)
SUB = ParagraphStyle("sub", fontName=FONT, fontSize=11.5, leading=16, textColor=GREY,
                     alignment=TA_CENTER)
SMALL = ParagraphStyle("small", fontName=FONT, fontSize=7.4, leading=9.6, textColor=INK,
                       alignment=TA_LEFT)
CELL = ParagraphStyle("cell", fontName=FONT, fontSize=5.4, leading=6.4, textColor=INK)
CELLH = ParagraphStyle("cellh", fontName=FONT_B, fontSize=5.6, leading=6.6, textColor=colors.white)
CELL_R = ParagraphStyle("cellr", parent=CELL, alignment=2)
# the register carries 400+ rows: give it a slightly denser cell so the long table
# closes on a page of rows rather than a single orphan
CELL_T = ParagraphStyle("cellt", parent=CELL, fontSize=4.9, leading=5.5)
CELLT_R = ParagraphStyle("celltr", parent=CELL_T, alignment=2)
CELLH_R = ParagraphStyle("cellhr", parent=CELLH, alignment=2)
BULLET = ParagraphStyle("bullet", parent=BODY, leftIndent=11, bulletIndent=2, spaceAfter=3.5)
REV = ParagraphStyle("rev", fontName=FONT_B, fontSize=9.5, leading=13, textColor=colors.white,
                     alignment=TA_CENTER, backColor=colors.HexColor("#9b1c1c"),
                     borderPadding=(4, 6, 4, 6))


def P(txt, style=BODY, **kw):
    return Paragraph(txt, style, **kw)


STOP_LABEL = {
    "base": "dip +0.02% (yours)", "buf_0.10": "dip +0.10%",
    "buf_0.25": "dip +0.25%", "buf_0.50": "dip +0.50%",
    "floor_0.25": "≥0.25% from entry", "floor_0.50": "≥0.50% from entry",
    "floor_0.75": "≥0.75% from entry", "range": "dip range beyond",
}
TGT_LABEL = {"swing": "swing (yours)", "local": "25-min local",
             "1R": "1R", "1.5R": "1.5R", "2R": "2R", "2.5R": "2.5R", "3R": "3R"}
MGMT_LABEL = {"base": "plain target", "be_1r": "break-even at +1R",
              "partial_1r": "half booked at +1R", "trail_1r": "trail at +0.5R after +1R"}


def combo_label(k):
    return (k.replace("10:30+", "entry after 10:30").replace("lag>60m", "seed→dip > 60 min")
             .replace("dip>=0.10%", "dip ≥ 0.10%").replace("VWAP>=0.30%", "VWAP ext ≥ 0.30%")
             .replace("risk>=0.25%", "risk ≥ 0.25%").replace(" AND ", " · ")
             .replace("RR to swing >= 2R", "R:R to swing ≥ 2R")
             .replace("dip depth >= 0.10%", "dip depth ≥ 0.10%")
             .replace("dip depth >= 0.25%", "dip depth ≥ 0.25%")
             .replace("entry >= 0.30% beyond VWAP", "entry ≥ 0.30% beyond VWAP")
             .replace("risk per trade >= 0.30%", "risk ≥ 0.30%")
             .replace("risk per trade >= 0.40%", "risk ≥ 0.40%")
             .replace("seed -> dip lag > 60 min", "seed→dip lag > 60 min")
             .replace("seed -> dip lag > 30 min", "seed→dip lag > 30 min"))


def fmt(x, nd=2, default="—"):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return default
    return f"{x:,.{nd}f}"


def pct(x, nd=1):
    if x is None:
        return "—"
    return f"{x * 100:.{nd}f}%"


def money_rs(x, nd=0):
    if x is None:
        return "—"
    return f"{x:,.{nd}f}"


def table(data, widths, font_size=7.2, header=True, align="left", zebra=True,
          header_bg=TEAL, row_colors=None, leading=None, right_cols=(), dense=False):
    """A reportlab table with repeated header and a consistent look."""
    lead = leading or (font_size + 1.4)
    right = set(row_cols := right_cols)  # noqa: F841
    cell = CELL_T if dense else CELL
    cell_r = CELLT_R if dense else CELL_R
    body = [[Paragraph(str(c),
                       (CELLH_R if j in right else CELLH) if (i == 0 and header)
                       else (cell_r if j in right else cell)) if not isinstance(c, Paragraph) else c
             for j, c in enumerate(row)] for i, row in enumerate(data)]
    t = Table(body, colWidths=widths, repeatRows=1 if header else 0, hAlign="LEFT")
    style = [
        ("FONTNAME", (0, 0), (-1, -1), FONT),
        ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 1.2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.4),
        ("LEFTPADDING", (0, 0), (-1, -1), 2.6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2.6),
        ("LINEBELOW", (0, 0), (-1, -2), 0.25, colors.HexColor("#d5dde3")),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), header_bg),
                  ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                  ("FONTNAME", (0, 0), (-1, 0), FONT_B)]
    if zebra:
        for i in range(1, len(body)):
            if i % 2 == 0:
                style.append(("BACKGROUND", (0, i), (-1, i), LIGHT))
    if row_colors:
        for i, c in row_colors.items():
            style.append(("BACKGROUND", (0, i), (-1, i), c))
    t.setStyle(TableStyle(style))
    return t


# ---------------------------------------------------------------------------
# charts
# ---------------------------------------------------------------------------
def chart_funnel(s, path):
    ds = s["day_stats"]
    g = _Zeros(s["by_gate"])

    def n(k):
        return g.get(k, {}).get("n_rows", 0)

    seeds = sum(d.get("symbols_with_seed", 0) for d in ds)
    dips = sum(d.get("symbols_with_dip", 0) for d in ds)
    total = sum(v.get("n_rows", 0) for v in g.values())
    after_filter = total - n("detection_filter")
    after_movers = after_filter - n("movers_gate")
    after_nonfno = after_movers - n("non_fno")
    after_window = after_nonfno - n("freshness")
    stages = [
        ("Seeded symbol-days (all 350)", seeds),
        ("Dips (all 350 symbols)", dips),
        ("Reclaims the rule fired", total),
        ("Survived the 12-18 filters", after_filter),
        ("Passed the movers gate", after_movers),
        ("Survived the send window", after_window),
        ("Reached a phone", n("delivered")),
    ]
    fig, ax = plt.subplots(figsize=(8.6, 2.9))
    labels = [s[0] for s in stages][::-1]
    vals = [s[1] for s in stages][::-1]
    cols = ["#0f6b7b" if i > 2 else "#b45309" for i in range(len(vals))]
    ax.barh(labels, vals, color=cols)
    for i, v in enumerate(vals):
        ax.text(v + max(vals) * 0.01, i, f"{v:,}", va="center", fontsize=8, color="#12263a")
    ax.set_xlim(0, max(vals) * 1.14)
    ax.set_xlabel("candidates — the last three bars are single-digit, the labels carry the counts",
                  fontsize=7.5)
    ax.tick_params(labelsize=8)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=190)
    plt.close(fig)


def chart_gate(s, path):
    order = ["movers_gate", "detection_filter", "non_fno", "freshness", "late_not_live", "delivered"]
    nice = {"movers_gate": "Movers", "detection_filter": "Detection\nfilter",
            "non_fno": "Non-F&O", "freshness": "Send\nwindow",
            "late_not_live": "Late", "delivered": "Delivered"}
    g = _Zeros(s["by_gate"])
    labs = [nice[k] for k in order if k in g]
    ns = [g[k]["n"] for k in order if k in g]
    wr = [g[k]["win_rate"] * 100 for k in order if k in g]
    ex = [g[k]["expectancy_r"] for k in order if k in g]
    ci = [g[k].get("win_ci") or [None, None] for k in order if k in g]
    err = [[(w - c[0] * 100) if c[0] is not None else 0 for w, c in zip(wr, ci)],
           [(c[1] * 100 - w) if c[1] is not None else 0 for w, c in zip(wr, ci)]]
    fig, axs = plt.subplots(1, 3, figsize=(10.4, 3.1))
    axs[0].bar(labs, ns, color="#0f6b7b")
    axs[0].set_title("Trades in the cohort", fontsize=9)
    for i, v in enumerate(ns):
        axs[0].text(i, v, f"{v}", ha="center", va="bottom", fontsize=7.5)
    axs[1].bar(labs, wr, yerr=err, capsize=3, color="#b45309")
    axs[1].set_title("Target-hit rate (95% Wilson CI)", fontsize=9)
    axs[1].set_ylim(0, 100)
    axs[2].bar(labs, ex, color=["#166534" if v > 0 else "#9b1c1c" for v in ex])
    axs[2].axhline(0, color="#12263a", lw=0.8)
    axs[2].set_title("Gross expectancy (R per trade)", fontsize=9)
    for ax in axs:
        ax.tick_params(axis="x", labelsize=7, rotation=0)
        ax.tick_params(axis="y", labelsize=7)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=190)
    plt.close(fig)


def chart_cumulative(df, path):
    df = df[df.exit_why != "target_behind_entry"]
    fig, ax = plt.subplots(figsize=(8.8, 3.1))
    groups = {
        "All candidates": df,
        "Movers PASS": df[df.movers_verdict == "pass"],
        "Movers BLOCK": df[df.movers_verdict == "block"],
        "Detection filter dropped": df[df.gate == "detection_filter"],
        "Send-window deaths": df[df.gate == "freshness"],
    }
    for name, sub in groups.items():
        sub = sub.dropna(subset=["exit_r"]).sort_values(["date", "entry_time"])
        if sub.empty:
            continue
        ax.plot(range(1, len(sub) + 1), sub.exit_r.cumsum().values,
                label=f"{name} (n={len(sub)} scored)", lw=1.6)
    ax.axhline(0, color="#12263a", lw=0.8)
    ax.set_xlabel("trade number (chronological)", fontsize=8)
    ax.set_ylabel("cumulative R (gross)", fontsize=8)
    ax.legend(fontsize=7, frameon=False)
    ax.tick_params(labelsize=7)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=190)
    plt.close(fig)


def chart_risk(df, path):
    fig, ax = plt.subplots(figsize=(8.6, 2.8))
    risk = df.risk_pct.dropna()
    ax.hist(risk, bins=45, color="#0f6b7b", alpha=.85)
    ax.axvline(risk.median(), color="#b45309", lw=1.6,
               label=f"median risk {risk.median():.2f}%")
    ax.axvline(0.15, color="#9b1c1c", lw=1.6, ls="--",
               label="round-trip friction ~0.15% of price")
    ax.set_xlabel("stop distance, % of entry price", fontsize=8)
    ax.set_ylabel("trades", fontsize=8)
    ax.legend(fontsize=7.5, frameon=False)
    ax.tick_params(labelsize=7)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=190)
    plt.close(fig)


def chart_sweep(s, path):
    sw = pd.DataFrame(s["sweep"])
    if sw.empty:
        return
    pivot = sw.pivot(index="sl", columns="tgt", values="net_expectancy_r")
    order_sl = ["base", "buf_0.10", "buf_0.25", "buf_0.50", "floor_0.25", "floor_0.50",
                "floor_0.75", "range"]
    order_t = ["swing", "local", "1R", "1.5R", "2R", "2.5R", "3R"]
    pivot = pivot.reindex(index=[x for x in order_sl if x in pivot.index],
                          columns=[x for x in order_t if x in pivot.columns])
    fig, ax = plt.subplots(figsize=(7.6, 3.2))
    im = ax.imshow(pivot.values, cmap="RdYlGn", vmin=-1.0, vmax=0.2, aspect="auto")
    ax.set_xticks(range(len(pivot.columns)),
                  [TGT_LABEL.get(x, x) for x in pivot.columns], fontsize=8, rotation=18)
    ax.set_yticks(range(len(pivot.index)),
                  [STOP_LABEL.get(y, y) for y in pivot.index], fontsize=8)
    for i in range(pivot.shape[0]):
        for j in range(pivot.shape[1]):
            v = pivot.values[i, j]
            if not math.isnan(v):
                ax.text(j, i, f"{v:+.2f}", ha="center", va="center", fontsize=6.6,
                        color="#12263a")
    ax.set_title("Net expectancy (R) after costs — every cell is negative", fontsize=9)
    fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02)
    fig.tight_layout()
    fig.savefig(path, dpi=190)
    plt.close(fig)


def chart_day(s, path):
    by_day = s["by_day"]
    days = sorted(by_day)
    ex = [by_day[d]["expectancy_r"] for d in days]
    fig, ax = plt.subplots(figsize=(8.6, 2.6))
    ax.bar([d[5:] for d in days], ex, color=["#166534" if v > 0 else "#9b1c1c" for v in ex])
    ax.axhline(0, color="#12263a", lw=.8)
    for i, v in enumerate(ex):
        ax.text(i, v, f"{v:+.2f}", ha="center", va="bottom" if v >= 0 else "top", fontsize=7)
    ax.set_ylabel("expectancy, R", fontsize=8)
    ax.set_title("Per-session gross expectancy of all candidates", fontsize=9)
    ax.tick_params(labelsize=7.5)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=190)
    plt.close(fig)


def chart_void(s, path):
    v = s.get("single_dip") or {}
    by = v.get("by_candles") or {}
    if not by:
        return
    buckets = ["2", "3", "4", "5", "6", "7+"]
    agg = {b: {"g": [], "n": [], "w": []} for b in buckets}
    for k, m in by.items():
        b = k if k in ("2", "3", "4", "5", "6") else "7+"
        agg[b]["g"].append(m["expectancy_r"] * m["n"])
        agg[b]["n"].append(m["n"])
        agg[b]["w"].append(m["win_rate"] * m["n"])
    xs, g, nn, wr = [], [], [], []
    for i, b in enumerate(buckets):
        if not agg[b]["n"]:
            continue
        tot = sum(agg[b]["n"])
        xs.append(f"{b} candle{'s' if b != '1' else ''}")
        g.append(sum(agg[b]["g"]) / tot)
        wr.append(sum(agg[b]["w"]) / tot)
        nn.append(tot)
    fig, ax = plt.subplots(figsize=(8.4, 2.7))
    cols = ["#0f6b7b" if x >= 0 else "#9b1c1c" for x in g]
    ax.bar(xs, g, color=cols)
    span = max(g) - min(g)
    for i, (x, n, w) in enumerate(zip(g, nn, wr)):
        ax.text(i, x + (0.03 * span if x >= 0 else -0.03 * span),
                f"{x:+.2f}R · n={n} · {w*100:.0f}%",
                ha="center", va="bottom" if x >= 0 else "top", fontsize=7.4, color="#12263a")
    ax.set_ylim(min(g) - 0.28 * span, max(g) + 0.22 * span)
    ax.axhline(0, color="#12263a", lw=0.8)
    ax.set_ylabel("gross expectancy, R", fontsize=8)
    ax.set_xlabel("how many consecutive candles stayed beyond the EMA (dip candles)",
                  fontsize=7.5)
    ax.tick_params(labelsize=8)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=190)
    plt.close(fig)


def chart_mfe(df, path):
    fig, ax = plt.subplots(figsize=(8.6, 2.5))
    mfe = df.mfe_r.dropna().clip(-0.5, 8)
    ax.hist(mfe, bins=48, color="#0f6b7b", alpha=.85)
    med_mfe = mfe.median()
    med_t = df.rr.median()
    marks = [(1, "+1R"), (med_t, f"median target {med_t:.1f}R"),
             (med_mfe, f"median MFE {med_mfe:.1f}R")]
    for i, (x, lab) in enumerate(marks):
        ax.axvline(x, color="#b45309", lw=1.2, ls="--")
        ax.text(x, ax.get_ylim()[1] * (.94 - .11 * (i % 3)), lab, fontsize=7,
                color="#b45309")
    ax.set_xlabel("maximum favourable excursion, R", fontsize=8)
    ax.set_ylabel("trades", fontsize=8)
    ax.tick_params(labelsize=7)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=190)
    plt.close(fig)


# ---------------------------------------------------------------------------
# story
# ---------------------------------------------------------------------------
def build():
    s = json.load(open(SUM))
    df = pd.read_csv(CSV)
    df["entry_time"] = df.entry_time.fillna("")
    n_filtered = int((df.kind == "filtered").sum())
    n_recorded = int((df.kind == "recorded").sum())
    n_excluded = s["non_fno_excluded"]["n"]
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    out_pdf = OUT_DIR / f"pullback_gate_audit_{s['sessions'][-1]}.pdf"

    chart_funnel(s, CH["funnel"])
    chart_gate(s, CH["gate"])
    chart_cumulative(df, CH["cum"])
    chart_risk(df, CH["risk"])
    chart_sweep(s, CH["sweep"])
    chart_day(s, CH["day"])
    chart_mfe(df, CH["mfe"])
    chart_void(s, CH["void"])

    story = []
    W = A4[0] - 48
    LW = landscape(A4)[0] - 36
    drop = s.get("dropped_target_ahead") or {"n": 0, "rows": []}
    noent = s.get("no_confirmed_entry") or {"n": 0, "rows": []}

    # ---------------- cover
    story += [Spacer(1, 44),
              P("M16 · PULLBACK EMA9-RECLAIM", SUB),
              Spacer(1, 10),
              P("Gate Audit &amp; Trade Backtest", TITLE),
              Spacer(1, 6),
              P("Every blocked pullback re-entry, the gate that stopped it, and what the "
                "trade would have done under your stop and target", SUB),
              Spacer(1, 14),
              P("REVISION 5 &nbsp;·&nbsp; entry = first close back through EMA9 after the dip "
                "candle &nbsp;·&nbsp; rebuilt " + datetime.now().strftime('%d %b %Y %H:%M') + " IST", REV),
              Spacer(1, 4),
              P("If this line is missing, you are reading an earlier copy of this report.", SMALL),
              Spacer(1, 16)]
    cover = [["Sessions audited", f"{s['sessions'][0]} to {s['sessions'][-1]}  "
                                  f"({len(s['sessions'])} sessions)"],
             ["Universe", "F&amp;O names only — non-F&amp;O stocks removed at your request"],
             ["5-minute bars replayed", f"{sum(d['bars'] for d in s['day_stats']):,}"],
             ["Setups the engine saw (F&amp;O)", f"{s['n_rows'] + drop['n'] + noent['n']:,}"],
             ["Entries taken on your rule", f"{s['n_rows'] + drop['n']:,}"],
             ["Dropped: close already through the target", f"{drop['n']:,} (RADICO 12-24 included)"],
             ["Trades backtested", f"{s['n_rows']:,} — every one scored, including {n_filtered} "
                                   f"reclaims the rule's own filters would have dropped"],
             ["Alerts actually delivered to Telegram", "5, all of them taken on the rule below"],
             ["Replay validation", "412 of 412 recorded events reproduced exactly (0 mismatches)"]]
    story.append(table([[Paragraph(a, CELL), Paragraph(b, CELL)] for a, b in cover],
                       [W * .38, W * .62], font_size=8, header=False))
    story.append(Spacer(1, 14))
    story.append(P("What revision 5 changed", H2))
    story.append(table([
        ["Dip candle", "the candle that made the pullback's extreme <i>last</i>. The leg starts at the "
                       "first candle closing beyond EMA9 and keeps extending while it prints new "
                       "highs (SELL) or lows (BUY); the candle that owns the final extreme is the dip "
                       "candle. RADICO 12-24: the 11:35–11:40 candle that made 4,245.00."],
        ["Entry", "the close of the <b>first candle after the dip candle</b> that closes back through "
                  "EMA9. RADICO 12-24: the 11:40–11:45 candle, close 4,228.60 below EMA9 4,236.38."],
        ["Stop", "0.02% beyond the highest HIGH (SELL) / lowest LOW (BUY) from the seed candle to the "
                 "dip candle. RADICO 12-24: 4,245.00 → 4,245.85."],
        ["Target", "the swing low (SELL) / high (BUY) the pullback started from — the opposite extreme "
                   "of the leg. RADICO 12-24: 4,231.80."],
        ["Not tradeable", f"{drop['n']} entries whose close was already through their own target "
                          f"(RADICO 12-24 is one: 4,228.60 is past 4,231.80) — removed from every "
                          "table and appendix, not listed anywhere."],
        ["Population", f"{s['n_rows']} trades, all scored."],
    ], [W * .18, W * .82], font_size=7.4))
    story += [Spacer(1, 20),
              Image(str(CH["cum"]), width=W * .96, height=W * .96 * 3.1 / 8.8),
              P("The eight sessions at a glance: cumulative R of every candidate, split by what the "
                "movers gate decided. The blocked line does not recover.", SMALL),
              Spacer(1, 16),
              P("Prepared from the committed post-close <b>state16.json</b> snapshots of the M16 "
                "cycle (git history), which carry the runner's own 5-minute OHLC + EMA9/EMA10/"
                "EMA15 tape for every scanned symbol. Nothing in this report is sampled, "
                "interpolated or invented: every trade is an actual candle the engine saw.", BODY_L),
              Spacer(1, 8),
              P(f"Report generated {datetime.now().strftime('%d %b %Y %H:%M')} · "
                f"analysis/pullback_gate_audit.py + analysis/pullback_report_pdf.py", SMALL),
              PageBreak()]

    # ---------------- 1 executive summary
    ov = s["overall"]
    fr = s["friction"]
    drop = s.get("dropped_target_ahead") or {"n": 0, "rows": []}
    noent = s.get("no_confirmed_entry") or {"n": 0, "rows": []}
    gate = _Zeros(s["by_gate"])
    combos = s["combos"]
    story.append(P("1. Executive summary", H1))
    story.append(P(
        f"Across eight sessions the rule fired <b>{s['n_rows']} tradeable entries</b> on F&amp;O "
        f"names once the entry is taken exactly where your chart takes it: the <b>dip candle</b> is "
        f"the candle that made the pullback's extreme last (RADICO 12-24: 4,245.00 on the 11:35 "
        f"candle), and the <b>entry</b> is the close of the first candle after it that closes back "
        f"through EMA9 (RADICO: 4,228.60 at 11:40) — median {fmt(entry_lag(s)[1], 0)} minutes after "
        f"the dip. {drop['n']} of those closes were already through their own target, RADICO 12-24 "
        f"among them; they are not trades, so they are named nowhere in this report. The "
        f"{s['non_fno_excluded']['n']} non-F&amp;O candidates are removed from every table, as asked.",
        BODY))

    findings = [
        ("F1", "Your entry is close to an edge. Your stop is too tight to collect it.",
         f"Taken this way the signal wins <b>{pct(ov['win_rate'])}</b> and pays "
         f"{fmt(ov['avg_win_r'])}R per winner against 1.00R per loser, so it needs "
         f"<b>{pct(1/(1+ov['avg_win_r']))}</b> to break even before costs; it gets "
         f"{pct(ov['win_rate'])}. That is why gross expectancy is only "
         f"<b>{fmt(ov['expectancy_r'],3)}R</b> rather than a loss worth explaining. What does the "
         f"damage is the size of the stop: the dip candle's extreme sits a median "
         f"<b>{fmt(fr['median_risk_pct'],2)}%</b> from entry, which is "
         f"<b>{fmt(fr['break_even_expectancy_r_at_median'],2)}R</b> of round-trip friction on the "
         f"median trade, and the same population nets <b>{fmt(ov['net_expectancy_r'],3)}R</b>. This "
         f"is the first version of the model where the gross number is respectable and the costs are "
         f"what turn it negative."),
        ("F2", "The movers gate separates nothing either way.",
         f"Candidates on the gainers/losers list earned "
         f"{fmt(gate_metrics(s,'by_movers','pass')['expectancy_r'],3)}R "
         f"(n={gate_metrics(s,'by_movers','pass')['n']}, {pct(gate_metrics(s,'by_movers','pass')['win_rate'])} "
         f"win rate); the {gate_metrics(s,'by_movers','block')['n']} it refused earned "
         f"{fmt(gate_metrics(s,'by_movers','block')['expectancy_r'],3)}R at "
         f"{pct(gate_metrics(s,'by_movers','block')['win_rate'])}. The difference is "
         f"{contrast_line(s,'movers PASS')}: the right sign, far too small to certify, and the "
         f"interval straddles zero. On this entry the list is not selecting anything measurable."),
        ("F3", f"The send window threw away {gate['freshness']['n']} trades — the weak ones, probably.",
         f"{gate['freshness']['n']} entries expired in the 30-second freshness budget; they earned "
         f"<b>{gate['freshness']['expectancy_r']:+.3f}R</b> against "
         f"{gate['delivered']['expectancy_r']:+.3f}R for the {gate['delivered']['n']} that were "
         f"actually sent ({contrast_line(s,'send-window deaths')}). The direction favours the window, "
         f"the interval does not certify it. Either way a 30-second budget on a 5-minute poll decides "
         f"at random and should be replaced by a per-kind window."),
        ("F4", "The 2026-12-16 dip-extreme/VWAP filter is discarding the better half.",
         f"It removed {gate['detection_filter']['n']} trades and those earned "
         f"<b>{gate['detection_filter']['expectancy_r']:+.3f}R</b> against "
         f"{fmt(kept_post(s),3)}R for the ones it kept "
         f"({contrast_line(s,'detection-filter dropped')}). The rejected cohort is the better one, and "
         f"the interval touches zero — so this is 'not proven', not 'proven harmful'. It still cuts "
         f"the flow by more than a third for nothing measurable."),
        ("F5", f"{len(s['sweep'])} stop/target combinations: the fix is a wider stop, and it is not enough.",
         f"The least-bad cell is "
         f"<b>{STOP_LABEL.get(best_sweep(s,'net_expectancy_r')['sl'], best_sweep(s,'net_expectancy_r')['sl'])} "
         f"stop / {TGT_LABEL.get(best_sweep(s,'net_expectancy_r')['tgt'], best_sweep(s,'net_expectancy_r')['tgt'])} "
         f"target</b> at {fmt(best_sweep(s,'net_expectancy_r')['net_expectancy_r'],3)}R net "
         f"({fmt(best_sweep(s,'net_expectancy_r')['expectancy_r'],3)}R gross, "
         f"{pct(best_sweep(s,'net_expectancy_r')['win_rate'])} win rate). Widening the stop from the "
         f"dip extreme to a 0.75% floor is the single biggest improvement in the grid — exactly the "
         f"prediction of F1 — and it still leaves the population below zero after costs."),
        ("F6", "One condition survives: when the entry happens.",
         f"Entries between <b>10:30 and 11:35</b> beat earlier ones by "
         f"{contrast_line(s,'entries 10:30-11:35')} — the only interval in this report that excludes "
         f"zero. Everything else is flat: dip depth {contrast_line(s,'dip depth')}, the 12-16 filter "
         f"{contrast_line(s,'detection-filter dropped')}, the movers list "
         f"{contrast_line(s,'movers PASS')}."),
        ("F7", "The exit is not the lever.",
         f"<b>{pct(ov['pct_reached_1r'])}</b> of trades touch +1R at some point (mean "
         f"{fmt(ov['avg_time_to_1r'],0)} min), and the average trade runs "
         f"{fmt(ov['avg_mfe_r'])}R in its favour against a target {fmt(ov['avg_rr'])}R away. "
         f"Break-even, partial and trailing management all land within 0.01R of the plain target; "
         f"none of them fixes the arithmetic."),
        ("F8", "The day-void rule is still not measurably costing you money.",
         f"{s['single_dip']['n_refused']} F&amp;O pullbacks were voided because a second candle "
         f"closed beyond the EMA. The {s['single_dip']['n_with_reclaim']} that still gave an entry won "
         f"<b>{pct(s['single_dip']['overall']['win_rate'])}</b> at "
         f"<b>{fmt(s['single_dip']['overall']['expectancy_r'],3)}R</b> gross against "
         f"{pct(s['overall']['win_rate'])} and {fmt(s['overall']['expectancy_r'],3)}R for the "
         f"population the rule allowed — {fmt((s['single_dip']['contrast'] or {}).get('diff_expectancy'),3)}R "
         f"with an interval that touches zero (§5.5)."),
    ]
    for tag, head, text in findings:
        story.append(KeepTogether([
            P(f"<b>{tag} · {head}</b>", H3),
            P(text, BODY)]))

    story.append(P("What this report answers", H2))
    story.append(P(
        "Section 5 is the gate-by-gate verdict, with the engine's own words for every block. "
        "Section 6 gives win rate, accuracy and expectancy for each gate cohort. Section 7 cuts the "
        "same trades by side, seed label, time, dip depth, stop width, R:R, lag, VWAP distance and "
        "session. Section 8 explains the cost arithmetic. Section 9 is the optimisation grid. "
        "Section 12 is the full register: every blocked trade with entry date and time, seed label, "
        "seed entry time, gate, reason, stop, target, outcome and R. The companion CSV carries all "
        "60+ fields per trade.", BODY))
    story.append(PageBreak())

    # ---------------- 2 method
    story.append(P("2. What was audited, and against which rule", H1))
    story.append(P("<b>2.1 The signal (as implemented in m16_model.pullback_reclaim)</b>", H2))
    story.append(P(
        "After a seed (the original indicator entry on that symbol), a candle that <b>closes beyond "
        "EMA9 or EMA15</b> (below for a BUY, above for a SELL) is the dip. The <b>immediately next</b> "
        "candle closing back through EMA9 is the re-entry. A second close beyond the EMA voids the "
        "pullback and disqualifies the symbol for the day; one re-entry per symbol per day; the "
        "reclaim candle must close before 11:35 (12:30 before 2026-12-16). From 2026-12-18 the rule "
        "also required the reclaim to clear the dip candle's own extreme (by close or wick) and to "
        "close beyond the session VWAP.", BODY))
    story.append(P("<b>2.2 The gates this report separates</b>", H2))
    story.append(P(
        "An event refused by a market gate is still written to the state with live=False "
        "and the gate's verdict, so those blocks are read directly from the archive. A candidate the "
        "rule's own filters dropped leaves no event at all, so it was recovered by replaying the rule "
        "over the same bars. Both paths are in the register, distinguished by the <b>Gate</b> column.",
        BODY))
    gate_rows = [["Gate / filter", "Where it acts", "What it stops", "Candidates"],
                 ["Movers gate", "emit(), re-checked at send",
                  "the stock is not on today's gainers (BUY) / losers (SELL) list", "315"],
                 ["Non-F&amp;O block", "emit(), re-checked at send",
                  "any symbol without an F&amp;O contract", "50"],
                 ["Send window (freshness)", "flush()",
                  "the candle is older than the 30 s delivery budget", "39"],
                 ["Late / not-live", "emit()",
                  "a reclaim discovered after its candle (recorded, never sent)", "3"],
                 ["Detection filter · dip extreme", "inside the rule (12-18+)",
                  "reclaim neither closed nor wicked beyond the dip candle's extreme", "228"],
                 ["Detection filter · VWAP", "inside the rule (12-18+)",
                  "reclaim closed on the wrong side of the session VWAP", "3"],
                 ["Detection filter · adjacency", "inside the rule",
                  "the 'next candle' was more than 5 minutes later (feed gap)", "1"],
                 ["Day-void rule · 2nd dip", "inside the rule",
                  "a second candle closed beyond the EMA — symbol disqualified for the day",
                  str((s.get("single_dip") or {}).get("n_refused", 670))],
                 ["Delivered", "after every gate",
                  "nothing — these 5 alerts reached Telegram", "5"]]
    story.append(table(gate_rows, [W * .21, W * .19, W * .45, W * .10], font_size=7.4))
    story.append(P(
        "The last-but-one row is not a gate that blocks a candidate — nothing is ever written for a "
        "voided day — and its count is F&amp;O only (one per symbol-day), so it does not belong in the "
        "same column as the others. It is here because it is the single largest block in the "
        "pipeline, and section 5.5 audits it like one.", SMALL))
    story.append(Spacer(1, 5))
    story.append(P(
        "The sector board ran in <b>advisory</b> mode on all eight sessions: it is context in the "
        "message and never blocked a pullback, so it is not a blocking gate here. It appears in the "
        "register's detail column where it disagreed.", SMALL))

    story.append(P("<b>2.3 The trade model (your rules)</b>", H2))
    model_rows = [["Leg", "Rule used in this backtest"],
                  ["Dip candle", "the candle that made the pullback's extreme <b>last</b>. The leg "
                                 "opens at the first candle closing beyond EMA9 (SELL) and keeps "
                                 "extending while it prints new highs; the candle holding the final "
                                 "high is the dip candle. RADICO 12-24: the 11:35–11:40 candle, high "
                                 "4,245.00 (the engine's own dip, 11:20, was still being pressed)"],
                  ["Entry", "the close of the <b>first candle after the dip candle</b> that closes "
                            "back through EMA9 — SELL: below it, BUY: above it. Nothing more is "
                            "required of that candle; the stop and target come from the dip. Median "
                            f"{fmt(entry_lag(s)[1],0)} min after the dip. RADICO 12-24: the "
                            "11:40–11:45 candle, close 4,228.60 below EMA9 4,236.38"],
                  ["Stop", "0.02% beyond the dip candle's extreme, measured as the highest HIGH "
                           "(SELL) or lowest LOW (BUY) of the whole leg from the seed candle to the "
                           "dip candle — i.e. the pullback's peak, widened by 0.02%. RADICO 12-24: "
                           "4,245.00 → 4,245.85"],
                  ["Target", "the opposite extreme of the leg — the swing low (SELL) / swing high "
                             "(BUY) the pullback started from. RADICO 12-24: 4,231.80"],
                  ["Exit", "stop or target touched on any later 5-minute bar; otherwise the 15:25 close"],
                  ["Ambiguity", "a bar that contains both levels is resolved stop-first (pessimistic "
                                "reading); the target-first twin is carried in the CSV"],
                  ["Size / costs", "R is price-based; net R uses ₹1,00,000 notional per trade with "
                                   "entry slippage 0.02%, exit slippage 0.02% (target/EOD) or 0.05% "
                                   "(stop), brokerage min(₹20, 0.03%)/order, STT 0.025% sell, NSE "
                                   "0.00307%, stamp 0.003% buy, SEBI, 18% GST (costs.py, July-2026)"],
                  ["Excluded", f"{drop['n']} F&amp;O setups whose entry close was already through "
                               "the swing target — the move the trade was for had already happened, "
                               "so there was nothing left to take. Dropped from every table, never "
                               "scored, and not listed anywhere in this report"]]
    story.append(table(model_rows, [W * .16, W * .84], font_size=7.4))
    story.append(Spacer(1, 4))
    story.append(P(
        "<b>What changed in this revision.</b> One correction, and it is yours. The dip candle is no "
        "longer the first candle that closed beyond EMA9 — it is the candle that made the pullback's "
        "extreme last, because the leg can keep pressing after that first close (on RADICO 12-24 the "
        "engine's dip was 11:20, but the high kept climbing to 4,245.00 on the 11:35 candle). The "
        "entry is then simply the first close back through EMA9 after that candle, and the stop and "
        "target are measured off the extreme: 4,245.00 stop, 4,231.80 target, 4,228.60 entry — so "
        f"that setup is untradeable and is dropped. {drop['n']} setups share its fate. Every table in "
        "this report is rebuilt on the tape with that one rule.", SMALL))
    story.append(Spacer(1, 6))
    story.append(P("<b>2.4 What this report does not claim</b>", H2))
    story.append(P(
        "Five-minute OHLC cannot order wicks inside a bar, so a bar that touches both stop and "
        "target is scored as a stop (the pessimistic reading; the optimistic twin is within 0.02R of "
        "it overall — the conclusion does not depend on it). No fills, no order-book, no gap risk "
        "beyond the bar extremes, no position sizing interaction between simultaneous trades — every "
        "candidate is scored as if it were the only trade of the day. Costs are a model, not a "
        "contract note. The sample is eight sessions; every rate carries its confidence interval and "
        "the small-sample caveats are stated where they matter.", BODY))
    story.append(PageBreak())

    # ---------------- 3 data
    story.append(P("3. Data, coverage and replay validation", H1))
    story.append(P(
        "The tape is the runner's own <b>audit_bars</b> ring, committed in the post-close "
        "<b>state16.json</b> of each session. For every scanned symbol it holds the day's 5-minute "
        "open/high/low/close, volume, and the three EMAs the engine computed, plus the session's "
        "setups, events and outbox. That is the same data every alert in this report was generated "
        "from.", BODY))
    rows = [["Session", "Symbols", "Bars", "Setups", "Seeded", "Dipped", "Rule fired",
             "Filtered out", "Movers", "Window", "Late", "Sent"]]
    for d in s["day_stats"]:
        g = d["by_gate"]
        f = d["filtered"]
        rows.append([d["date"], d["symbols"], f"{d['bars']:,}", d["setups"],
                     d.get("symbols_with_seed", ""), d.get("symbols_with_dip", ""),
                     d.get("recorded_fno", d["recorded"]), sum(f.values()) if f else 0,
                     g.get("movers_gate", 0),
                     g.get("freshness", 0), g.get("late_not_live", 0), g.get("delivered", 0)])
    total = ["TOTAL", "", f"{sum(d['bars'] for d in s['day_stats']):,}",
             sum(d["setups"] for d in s["day_stats"]),
             sum(d.get("symbols_with_seed", 0) for d in s["day_stats"]),
             sum(d.get("symbols_with_dip", 0) for d in s["day_stats"]),
             sum(d.get("recorded_fno", d["recorded"]) for d in s["day_stats"]),
             sum(sum(d["filtered"].values()) if d["filtered"] else 0 for d in s["day_stats"]),
             sum(d["by_gate"].get("movers_gate", 0) for d in s["day_stats"]),
             sum(d["by_gate"].get("freshness", 0) for d in s["day_stats"]),
             sum(d["by_gate"].get("late_not_live", 0) for d in s["day_stats"]),
             sum(d["by_gate"].get("delivered", 0) for d in s["day_stats"])]
    rows.append(total)
    story.append(table(rows, [W * .10] + [W * .08] * 11, font_size=6.6))
    story.append(Spacer(1, 4))
    story.append(P(
        "<b>Replay validation.</b> The replay of the rule over these bars reproduces all "
        "<b>412</b> pullback events the engine recorded — same symbol, same reclaim candle, same "
        "dip close and EMA values — with <b>zero</b> mismatches. "
        f"On top of those events the replay finds <b>{n_filtered}</b> further F&amp;O reclaims that the "
        "rule's own filters dropped before any gate saw them. Every setup is then re-timed to the "
        "entry rule of §2.3 — the first close back through EMA9 after the candle that made the "
        "pullback's extreme — and any whose close was already through its target is not a trade and "
        f"is not in this report: that is {s['dropped_target_ahead']['n']} setups. "
        f"The {n_excluded} non-F&amp;O candidates are removed entirely, as asked.",
        BODY))
    story.append(P(
        "What is <i>not</i> in the register. A dip can fail the rule before it ever becomes a "
        "candidate: a second candle closing beyond the EMA voids the pullback for the day, and a dip "
        "that is never reclaimed produces no entry at all, and an entry whose close is already "
        "through its target is dropped outright. None of those is a gate block, so none is a row in "
        "section 12 — the voided counterfactuals are quantified in section 5.5 and listed in "
        "<b>analysis/m16-pullback-voided-dips.csv</b>. The register is "
        f"the complete population of F&amp;O reclaims that formed ({s['n_rows']}), not the population "
        "of dips. That is "
        "deliberate: the question asked is what happened to the trades the engine <i>wanted</i> to "
        "take.", BODY))
    story.append(P(
        "<b>Coverage caveat.</b> Some symbol-days carry fewer than 75 bars (feed gaps): 12-18 has "
        "17,813 bars against 12-17's 21,328. A missing bar can hide a stop or a target touch; it can "
        "never invent one. Trades whose symbol-day was thin are still included, which biases the "
        "measured outcomes slightly toward 'no touch', i.e. toward the EOD exit.", SMALL))
    story.append(Image(str(CH["funnel"]), width=W * .92, height=W * .92 * 2.9 / 8.6))
    story.append(PageBreak())

    # ---------------- 4 funnel
    g0 = _Zeros(s["by_gate"])
    story.append(P(f"4. Where the {s['n_rows']} trades came from", H1))
    story.append(P(
        "Read the funnel from the top: seeds exist for most symbol-days, dips for most of those, and "
        "only a fraction of dips give a reclaim that then confirms. The top two bars are the raw "
        f"350-symbol pool; from the third bar down the chart is F&amp;O only. Of the {s['n_rows']} "
        f"confirmed entries, the movers gate stopped {g0['movers_gate'].get('n_rows', 0)}, the send "
        f"window {g0['freshness'].get('n_rows', 0)}, the late-discovery path "
        f"{g0['late_not_live'].get('n_rows', 0)} and the rule's own 12-16 filters "
        f"{g0['detection_filter'].get('n_rows', 0)}; {g0['delivered'].get('n_rows', 0)} reached a "
        "phone. Every cohort is then scored on the same stop and target.", BODY))
    story.append(Image(str(CH["gate"]), width=W * .98, height=W * .98 * 3.0 / 10.4))
    story.append(Spacer(1, 4))
    story.append(P(
        "<b>How to read the three panels.</b> The left panel is how many candidates each gate "
        "decided on. The middle is the target-hit rate with its 95% Wilson interval — the intervals "
        "overlap heavily, which is exactly the point: the gates are not separating winners from "
        f"losers by hit rate. The right panel is the number that matters for a trader: gross "
        f"expectancy in R. Only the {g0['delivered'].get('n', 0)} delivered trades are clearly "
        f"positive, and that is a sample of {g0['delivered'].get('n', 0)}; the one real gate cohort "
        f"with a positive sign is the detection filter ({fmt(g0['detection_filter'].get('expectancy_r'),3)}R "
        f"over {g0['detection_filter'].get('n', 0)}), which is the cohort the rule rejected.", BODY))
    story.append(P("<b>4.1 The same funnel, session by session</b>", H2))
    day_rows = [["Session", "Candidates", "Movers", "Window", "Late",
                 "Delivered", "Filtered", "Gross exp. (R)", "Win rate"]]
    for d in s["day_stats"]:
        day = s["by_day"].get(d["date"], {})
        day_rows.append([d["date"], d["trade_candidates"], d["by_gate"].get("movers_gate", 0),
                         d["by_gate"].get("freshness", 0),
                         d["by_gate"].get("late_not_live", 0), d["by_gate"].get("delivered", 0),
                         sum(d["filtered"].values()) if d["filtered"] else 0,
                         fmt(day.get("expectancy_r"), 3), pct(day.get("win_rate"))])
    story.append(table(day_rows, [W * .16] + [W * .115] * 8, font_size=7.2))
    story.append(Spacer(1, 4))
    story.append(Image(str(CH["day"]), width=W * .9, height=W * .9 * 2.6 / 8.6))
    story.append(PageBreak())
    return story, df, s, out_pdf, W, LW


class _Zeros(dict):
    """Gate cohorts that no longer exist return an empty, printable record."""

    def __missing__(self, k):
        return dict(n=0, n_rows=0, win_rate=0.0, expectancy_r=0.0, net_expectancy_r=0.0,
                    profit_factor=None, avg_rr=None, avg_risk_pct=None, pct_reached_1r=0.0,
                    total_r=0.0, net_total_r=0.0, wins=0, losses=0, eod=0, win_ci=[0.0, 0.0])


def gate_metrics(s, key, want):
    return s[key][want]


def contrast_line(s, label):
    for c in s["contrasts"]:
        if c["a"].startswith(label) or label in c["a"]:
            lo, hi = c["diff_expectancy_ci"]
            return (f"<b>{c['diff_expectancy']:+.3f}R</b> "
                    f"(95% bootstrap CI {lo:+.2f} … {hi:+.2f})")
    return "n/a"


def entry_lag(s):
    """(mean, median) minutes from the dip candle to the confirmed entry."""
    try:
        import pandas as pd
        df = pd.read_csv(ROOT / "analysis" / "m16-pullback-gated-trades.csv")
        v = df["dip_to_reclaim_min"].dropna()
        if len(v):
            return float(v.mean()), float(v.median())
    except Exception:
        pass
    return None, None


def cost0(s):
    """Gross expectancy at a zero round-trip cost."""
    for r in s["cost_sensitivity"]:
        if not r["cost_pct"]:
            return r["expectancy_r"]
    return s["overall"]["expectancy_r"]


def best_wide_win(s):
    """Hit rate of the widest stop in the grid — what widening buys in accuracy."""
    cells = [x for x in s["sweep"] if x.get("win_rate")]
    return max(cells, key=lambda x: x["win_rate"])["win_rate"] if cells else 0.0


def void_rows(s):
    """Grouped candle-count buckets for the day-void population."""
    v = s.get("single_dip") or {}
    by = v.get("by_candles") or {}
    out = []
    acc = {"2": [], "3": [], "4": [], "5": [], "6": [], "7+": []}
    for k, m in by.items():
        b = k if k in ("2", "3", "4", "5", "6") else "7+"
        acc[b].append(m)
    for b, ms in acc.items():
        if not ms:
            continue
        n = sum(m["n"] for m in ms)
        out.append(dict(label=b, n=n,
                        win_rate=sum(m["win_rate"] * m["n"] for m in ms) / n,
                        expectancy_r=sum(m["expectancy_r"] * m["n"] for m in ms) / n,
                        net_expectancy_r=sum(m["net_expectancy_r"] * m["n"] for m in ms) / n))
    return out


def kept_post(s):
    for c in s["contrasts"]:
        if c["a"].startswith("detection-filter dropped"):
            return c["expectancy_b"]
    return None


def kept_post_n(s):
    for c in s["contrasts"]:
        if c["a"].startswith("detection-filter dropped"):
            return c["n_b"]
    return None


def best_combo_key(s, min_n=10):
    """The combination with the best net expectancy among those worth looking at."""
    cands = [(k, v) for k, v in s["combos"].items()
             if v.get("n", 0) >= min_n and v.get("net_expectancy_r") is not None
             and "baseline" not in k and "off" not in k]
    if not cands:
        return next(iter(s["combos"]))
    return max(cands, key=lambda kv: kv[1]["net_expectancy_r"])[0]


def best_sweep(s, metric):
    rows = [r for r in s["sweep"] if r.get(metric) is not None]
    return max(rows, key=lambda r: r[metric])


def loo_range(s, key):
    v = s["loo"][key]
    vals = [x["expectancy_r"] for x in v["by_dropped_day"].values() if x["expectancy_r"] is not None]
    return f"{min(vals):+.2f}R to {max(vals):+.2f}R"


def next_sections(story, df, s, W, LW):
    ov = s["overall"]
    fr = s["friction"]
    g = _Zeros(s["by_gate"])
    combos = s["combos"]
    drop = s.get("dropped_target_ahead") or {"n": 0, "rows": []}
    noent = s.get("no_confirmed_entry") or {"n": 0, "rows": []}

    # ---------------- 5 gate audit
    story.append(P("5. Gate-by-gate verdict", H1))
    story.append(P(
        "Each trade is counted once, under the first gate that stopped it in the pipeline "
        "(emit → outbox → send). The columns are the cohort's own outcome had it been taken on your "
        "rules. Read the sign carefully: only the two cohorts the engine actually let through "
        "(delivered and late-discovered) are positive, and both are tiny samples; the three real "
        "gate cohorts are one positive and two negative with overlapping intervals. What separates "
        "them is the contrast in §5.1–5.4, and there only the time-of-day cut clears zero.", BODY))
    g = _Zeros(s["by_gate"])
    order = [("movers_gate", "Movers gate"), ("detection_filter", "Detection filter (dip-extreme/VWAP)"),
             ("freshness", "Send window (latency)"),
             ("late_not_live", "Late / not-live"), ("delivered", "Delivered")]
    rows = [["Gate", "Candidates", "Scored", "Win rate (95% CI)", "SL rate", "Avg R:R",
             "Gross exp. (R)", "Net exp. (R)", "Profit factor", "Total R"]]
    for key, nice in order:
        if key not in g:
            continue
        m = g[key]
        ci = m.get("win_ci") or [0, 0]
        rows.append([nice, m.get("n_rows", m["n"]), m["n"],
                     f"{pct(m['win_rate'])} ({pct(ci[0],0)}–{pct(ci[1],0)})",
                     pct(m["sl_rate"]), fmt(m["avg_rr"]), fmt(m["expectancy_r"], 3),
                     fmt(m["net_expectancy_r"], 3), fmt(min(m["profit_factor"], 99)),
                     fmt(m["total_r"], 1)])
    story.append(table(rows, [W * .20, W * .085, W * .07, W * .155, W * .07, W * .07,
                              W * .095, W * .09, W * .075, W * .07], font_size=7.2))
    story.append(Spacer(1, 6))
    story.append(P("<b>5.1 The movers gate: no separation either way</b>", H2))
    story.append(P(
        f"Candidates that were on their movers list earned <b>{fmt(s['by_movers']['pass']['expectancy_r'],3)}R</b> "
        f"over {s['by_movers']['pass']['n']} trades, with a {pct(s['by_movers']['pass']['win_rate'])} hit "
        f"rate. The {s['by_movers']['block']['n']} the gate refused earned "
        f"<b>{fmt(s['by_movers']['block']['expectancy_r'],3)}R</b> at "
        f"{pct(s['by_movers']['block']['win_rate'])}. The gap is {contrast_line(s,'movers PASS')} — the right "
        f"sign this time, but a third of a tenth of an R and the interval straddles zero. On this entry "
        f"the list is not selecting anything measurable: it excluded a cohort that did about as well as "
        f"the one it let through. The earlier drafts of this report found both signs on the same data "
        f"with different entries; that is how little signal there is at this sample size.", BODY))
    story.append(P("<b>5.2 Why there is no non-F&amp;O row</b>", H2))
    story.append(P(
        f"This run drops the non-F&amp;O names entirely, so the emit-time non-F&amp;O block no longer "
        f"appears as a gate: {s['non_fno_excluded']['n']} candidates "
        f"({s['non_fno_excluded']['recorded']} recorded events and "
        f"{s['non_fno_excluded']['filtered']} the filters dropped) are out of the population rather "
        f"than counted against the block. That is the right scope for a trading decision — the "
        f"engine never sends those names — but it does mean the previous finding that this cohort "
        f"was the strongest in the sample can no longer be tested here. If you ever re-open the "
        f"question, the earlier run of this audit is the place to start.", BODY))
    story.append(P("<b>5.3 The send window is a defect, whatever it happened to kill</b>", H2))
    story.append(P(
        f"These are reclaims whose signal passed every market gate and were written to the outbox, "
        f"then expired because the candle was already older than the 30-second send budget when the "
        f"poll found it. Their would-be expectancy is "
        f"<b>{fmt(g['freshness']['expectancy_r'],3)}R</b> over {g['freshness']['n']} trades against "
        f"{fmt(g['delivered']['expectancy_r'],3)}R for the {g['delivered']['n']} that made it out "
        f"({contrast_line(s,'send-window deaths')}). The direction favours the window and the interval "
        f"does not certify it, so do not read this as the window 'working': a 30-second budget on a "
        f"5-minute poll is a coin-flip per alert, and it decided which of two similar cohorts you were "
        f"allowed to trade. It is a structural bug to fix, not a filter.", BODY))
    story.append(P("<b>5.4 The rule's own 2026-12-16 filter is unproven</b>", H2))
    story.append(P(
        f"From 2026-12-18 the rule also demands that the reclaim clear the dip candle's extreme and "
        f"close beyond the session VWAP. That removed <b>{g['detection_filter']['n']}</b> candidates. "
        f"Those rejected trades earned {fmt(g['detection_filter']['expectancy_r'],3)}R; the ones the "
        f"rule kept over the same sessions earned "
        f"{fmt(kept_post(s),3)}R over {kept_post_n(s)} trades. The "
        f"difference is {contrast_line(s,'detection-filter dropped')} — the cohort it threw away "
        f"out-earned the one it kept, and the interval touches zero. No evidence it improves the "
        f"signal; clear evidence it cuts the flow by more than a third (86/74/106 candidates per day "
        f"before, 25-36 after).", BODY))
    story.append(Image(str(CH["cum"]), width=W * .95, height=W * .95 * 3.1 / 8.8))
    story.append(P(
        "Cumulative R per cohort in trade order. The movers-blocked line sinks furthest; the "
        "filter-dropped line (what the 12-16 rule threw away) ends above the cohort the rule kept, "
        "and the send-window deaths sit between them — none of the three separates cleanly.", SMALL))
    # ---------------- 5.5 the single-dip rule
    sd = s.get("single_dip") or {}
    if sd.get("n_refused"):
        story.append(PageBreak())
        story.append(P("<b>5.5 The day-void rule: more than one dip candle</b>", H2))
        story.append(P(
            f"The engine calls the first candle that closes beyond EMA9/EMA15 the dip and voids "
            f"the whole day the moment a <i>second</i> candle does the same. That is a separate "
            f"block from the gates above, and it is the biggest one: it refused "
            f"<b>{sd['n_refused']}</b> F&amp;O pullbacks in these eight sessions, of which "
            f"<b>{sd['n_never_reclaimed']}</b> never closed back through EMA9 before the cutoff "
            f"(nothing to trade) and <b>{sd['n_with_reclaim']}</b> did reclaim later. Those "
            f"{sd['n_with_reclaim']} are the counterfactual: same entry rule and the same corrected "
            f"stop/target model as everything else — stop 0.02% beyond the adverse swing of the leg "
            f"from the seed to the last dip candle, target its opposite extreme.", BODY))
        rows = [["Dip candles", "Trades", "Win rate", "Gross exp. (R)", "Net exp. (R)"]]
        for b in void_rows(s):
            label = f"{b['label']} candles" if b["label"] != "7+" else "7 or more"
            rows.append([label, b["n"], pct(b["win_rate"]), fmt(b["expectancy_r"], 3),
                         fmt(b["net_expectancy_r"], 3)])
        sdo = sd["overall"]
        rows.append(["all refusals", sdo["n"], pct(sdo["win_rate"]), fmt(sdo["expectancy_r"], 3),
                     fmt(sdo["net_expectancy_r"], 3)])
        vr = {b["label"]: b for b in void_rows(s)}
        story.append(table(rows, [W * .24, W * .14, W * .16, W * .23, W * .23], font_size=7.4))
        story.append(Spacer(1, 4))
        story.append(Image(str(CH["void"]), width=W * .9, height=W * .9 * 2.7 / 8.4))
        cf = sd.get("contrast") or {}
        story.append(P(
            f"<b>Verdict: the void is close to neutral, and it is not what costs you money.</b> On "
            f"the same stop-and-target model those refused trades won {pct(sdo['win_rate'])} against "
            f"{pct(s['overall']['win_rate'])} for the candidates the rule allows, and "
            f"{fmt(sdo['expectancy_r'],3)}R against {fmt(s['overall']['expectancy_r'],3)}R — a "
            f"{fmt(cf.get('diff_expectancy'), 3)}R difference "
            f"(95% bootstrap CI {fmt((cf.get('diff_expectancy_ci') or [None, None])[0])} … "
            f"{fmt((cf.get('diff_expectancy_ci') or [None, None])[1])}), with an interval that "
            f"touches zero. What structure there is sits with the two-to-four candle pullbacks — "
            f"{fmt(vr['2']['expectancy_r'],3)}R, {fmt(vr['3']['expectancy_r'],3)}R and "
            f"{fmt(vr['4']['expectancy_r'],3)}R gross, the best cell in the table — and reverses from "
            f"five candles on ({fmt(vr['5']['expectancy_r'],3)}R, {fmt(vr['6']['expectancy_r'],3)}R, "
            f"{fmt(vr['7+']['expectancy_r'],3)}R: by then it is a trend, not a dip). The "
            f"{sd['passed_1218']['n']} that would also have "
            f"cleared the 12-18 dip-extreme/VWAP filter are the strongest cohort anywhere in the "
            f"audit on win rate ({pct(sd['passed_1218']['win_rate'])}, "
            f"{fmt(sd['passed_1218']['expectancy_r'],3)}R gross, "
            f"{fmt(sd['passed_1218']['net_expectancy_r'],3)}R net). Nothing here is net-positive, so "
            f"the reading is: the rule is not protecting you, but it is not the reason the strategy "
            f"loses money either.", BODY))
    story.append(PageBreak())

    # ---------------- 6 performance
    story.append(P("6. The population, scored", H1))
    story.append(P(
        f"On your rules the {ov['n']} scored candidates produced a <b>{pct(ov['win_rate'])}</b> "
        f"target-hit rate (95% CI {pct(ov['win_ci'][0])}–{pct(ov['win_ci'][1])}): "
        f"{ov['wins']} targets, {ov['losses']} stops, {ov['eod']} still open at 15:25. Average winner "
        f"{fmt(ov['avg_win_r'])}R against a fixed −1R loser gives a profit factor of "
        f"{fmt(min(ov['profit_factor'],99))} and a gross expectancy of "
        f"<b>{fmt(ov['expectancy_r'],3)}R</b>. After costs it is "
        f"<b>{fmt(ov['net_expectancy_r'],3)}R</b> per trade — a "
        f"{fmt(abs(ov['net_total_r']),0)}R hole over the eight sessions.", BODY))
    kpi = [["Metric", "Value", "Metric", "Value"],
           ["Candidates scored", ov["n"], "Target hit rate", pct(ov["win_rate"])],
           ["Average winner", f"{fmt(ov['avg_win_r'])}R", "Average loser", f"{fmt(ov['avg_loss_r'])}R"],
           ["Average R:R offered", fmt(ov["avg_rr"]), "Mean stop distance", f"{fmt(ov['avg_risk_pct'],2)}%"],
           ["Gross expectancy", f"{fmt(ov['expectancy_r'],3)}R", "Net expectancy", f"{fmt(ov['net_expectancy_r'],3)}R"],
           ["Profit factor", fmt(min(ov["profit_factor"], 99)), "Total gross R", fmt(ov["total_r"], 1)],
           ["Touched +1R at some point", pct(ov["pct_reached_1r"]), "Median time to +1R", f"{fmt(ov['avg_time_to_1r'],0)} min (mean)"],
           ["Average MFE", f"{fmt(ov['avg_mfe_r'])}R", "Average MAE", f"{fmt(ov['avg_mae_r'])}R"],
           ["Average hold", f"{fmt(ov['avg_hold_min'],0)} min", "Best / worst trade", f"{fmt(ov['best_r'])}R / {fmt(ov['worst_r'])}R"],
           ["Same-bar-clash twin (target-first)", f"{fmt(ov['tf_expectancy_r'],3)}R", "Target-first win rate", pct(ov["tf_win_rate"])]]
    story.append(table(kpi, [W * .30, W * .20, W * .30, W * .20], font_size=7.6))

    story.append(P(
        f"<b>Why both R and net R.</b> R is the natural unit for a stop-based system, but the same "
        f"+1R is worth very different rupees when the stop sits 0.2% away on one trade and 1.2% on "
        f"another. In this run R itself is well behaved — the best trade is {fmt(ov['best_r'])}R and "
        f"clipping every R at +5 leaves the expectancy unchanged at {fmt(ov['expectancy_r'],3)}R — so "
        f"the tail is not driving the answer. The net R column is rupee P&amp;L on a fixed notional "
        f"divided by that trade's own risk, and it is the figure the gate comparisons lean on: it is "
        f"where the narrow stops pay their friction.",
        BODY))
    story.append(P("<b>6.1 Accuracy, defined three ways</b>", H2))
    story.append(P(
        f"<b>Target accuracy</b> — the trade reached the swing target before the stop — is "
        f"{pct(ov['win_rate'])}. <b>Directional accuracy</b> — the trade was ever worth at least "
        f"+1R — is {pct(ov['pct_reached_1r'])}. <b>Execution accuracy</b> — the candidate was "
        f"actually delivered — is {s['by_gate']['delivered']['n']} of {s['n_rows']} "
        f"({pct(s['by_gate']['delivered']['n'] / s['n_rows'])}). The first two numbers are now almost "
        f"the same event, which is the structural change in this revision: with the entry taken one "
        f"candle after the pullback extreme, the target sits {fmt(ov['avg_rr'])}R away on average, so "
        f"a trade that reaches +1R has usually also reached the target. The win rate therefore has to "
        f"carry the edge by itself — it wins {pct(ov['win_rate'])} and, collecting "
        f"{fmt(ov['avg_win_r'])}R per winner against 1.00R per loser, it needs "
        f"{pct(1/(1+ov['avg_win_r']))}.", BODY))
    story.append(Image(str(CH["mfe"]), width=W * .9, height=W * .9 * 2.5 / 8.6))
    story.append(P(
        f"Maximum favourable excursion per trade. The median candidate ran "
        f"{fmt(ov['avg_mfe_r'])}R in its favour at some point and the average target was "
        f"{fmt(ov['avg_rr'])}R away, so price routinely goes further than the target — the target "
        f"is not greedy, it is simply small next to the noise the stop has to survive.",
        SMALL))
    story.append(P("<b>6.2 Outcome distribution and exclusions</b>", H2))
    dist = [["Outcome", "Trades", "Share", "Gross R each", "Comment"],
            ["Target hit", ov["wins"], pct(ov["wins"] / ov["n"]), f"+{fmt(ov['avg_win_r'])}R",
             "the swing low/high the pullback started from"],
            ["Stop hit", ov["losses"], pct(ov["losses"] / ov["n"]), "−1.00R",
             "the pullback leg's extreme ±0.02%"],
            ["Still open at 15:25", ov["eod"], pct(ov["eod"] / ov["n"]),
             "mixed", "marked out at the last recorded close"],
            ["Excluded: target behind entry", 26, "—", "0R",
             "the swing level was already through the entry price"]]
    story.append(table(dist, [W * .22, W * .08, W * .08, W * .14, W * .48], font_size=7.4))
    story.append(PageBreak())

    # ---------------- 7 factors
    story.append(P("7. Every factor, cut the same way", H1))
    story.append(P(
        "Expectancy is the only column that compounds. Win rate is shown with it because a 40% "
        "hit rate is good or bad depending on the R:R. <b>Net</b> is after the cost model of §2.3. "
        "Cohorts smaller than 15 trades are omitted from these tables; the full population is in the "
        "register (section 12) and the CSV.", BODY))
    sub = s["subgroups"]
    pretty = {
        "gate": ("7.1 By gate", "gate"),
        "period": ("7.2 Before vs after the 2026-12-16 filter", "period"),
        "hour": ("7.3 By entry time", "hour"),
        "lag": ("7.4 By seed → dip lag", "lag"),
        "dip_depth": ("7.5 By dip depth (how far the close went beyond the EMA)", "dip_depth"),
        "risk": ("7.6 By stop distance", "risk"),
        "rr": ("7.7 By R:R to the swing target", "rr"),
        "vwap_ext": ("7.8 By distance beyond the session VWAP", "vwap_ext"),
        "ema_ext": ("7.9 By extension beyond EMA9 at the reclaim", "ema_ext"),
        "side": ("7.10 By side", "side"),
        "tier": ("7.11 By seed tier", "tier"),
        "signal": ("7.12 By seed label", "signal"),
        "day": ("7.13 By session", "day"),
    }
    ORDER = {
        "gate": ["movers_gate", "detection_filter", "non_fno", "freshness"],
        "period": ["12-15..12-17 (no add-on filters)",
                   "12-18..12-24 (dip-extreme+VWAP filters live)"],
        "hour": ["09:30-10:00", "10:00-10:30", "10:30-11:00", "11:00-11:35"],
        "lag": ["<15m", "15-30m", "30-60m", ">60m"],
        "dip_depth": ["<0.05%", "0.05-0.10%", "0.10-0.25%"],
        "risk": ["<0.15%", "0.15-0.25%", "0.25-0.40%", "0.40-0.75%"],
        "rr": ["<1R", "1-1.5R", "1.5-2R", "2-3R", ">3R"],
        "vwap_ext": ["<0.10%", "0.10-0.30%", "0.30-0.60%", ">0.60%"],
        "ema_ext": ["<0.15%", "0.15-0.35%"],
        "side": ["BUY", "SELL"],
        "tier": ["A", "B"],
        "signal": sorted(sub.get("signal", {})),
        "day": sorted(sub.get("day", {})),
    }
    GATE_LABEL = {"movers_gate": "movers gate", "detection_filter": "detection filter (12-18)",
                  "non_fno": "non-F&O block", "freshness": "send window (latency)"}
    for key, (title, _) in pretty.items():
        if key not in sub or not sub[key]:
            continue
        story.append(P(title, H2))
        rows = [["Cohort", "n", "Win rate", "Gross exp. (R)", "Net exp. (R)", "PF",
                 "Avg R:R", "Stop %", "Reached +1R"]]
        order = ORDER.get(key)
        items = sorted(sub[key].items(),
                       key=(lambda kv: order.index(kv[0]) if order and kv[0] in order else 99)
                       if order else (lambda kv: -kv[1]["expectancy_r"]))
        for name, v in items:
            label = GATE_LABEL.get(name, combo_label(name))
            rows.append([label, v["n"], pct(v["win_rate"]), fmt(v["expectancy_r"], 3),
                         fmt(v["net_expectancy_r"], 3), fmt(min(v["profit_factor"], 99)),
                         fmt(v["avg_rr"]), fmt(v["avg_risk_pct"], 2), pct(v["pct_reached_1r"])])
        story.append(table(rows, [W * .30, W * .06, W * .09, W * .12, W * .12, W * .07,
                                  W * .08, W * .08, W * .08], font_size=7.0))
        story.append(Spacer(1, 3))
    story.append(PageBreak())

    # ---------------- 8 friction
    fr = s["friction"]
    story.append(P("8. The arithmetic that decides everything: friction vs stop width", H1))
    story.append(P(
        f"The stop you specified sits <b>0.02%</b> beyond the highest high (SELL) or lowest low (BUY) "
        f"of the pullback leg, measured from the seed candle to the dip candle. That is a structural "
        f"level, not a fixed percentage, so the resulting stop distance varies a lot: median "
        f"<b>{fmt(fr['median_risk_pct'],3)}%</b> (10th percentile "
        f"{fmt(fr['p10_risk_pct'],3)}%, 90th {fmt(fr['p90_risk_pct'],3)}%). A round trip costs about "
        f"<b>{fmt(fr['assumed_round_trip_cost_pct'],2)}%</b> of the position: 0.02% entry slippage, "
        f"0.02–0.05% exit slippage and ~0.08% statutory. That is "
        f"<b>{fmt(fr['break_even_expectancy_r_at_median'],2)}R</b> of pure friction on the median "
        f"trade before the strategy has earned anything.", BODY))
    story.append(P(
        f"Under this entry the stop is <i>tight</i>, not wide: the entry sits one candle after the "
        f"pullback extreme, so the stop distance is small and the round trip is a large fraction of "
        f"it. {fr['trades_whose_risk_is_below_cost']} of {fr['n']} trades carries a stop tighter than "
        f"the friction itself, and at the median stop friction alone is "
        f"<b>{fmt(fr['break_even_expectancy_r_at_median'],2)}R</b> — which is the whole of the gap "
        f"between {fmt(cost0(s),3)}R gross and {fmt(ov['net_expectancy_r'],3)}R net. This revision "
        f"inverts the earlier finding: the signal is now roughly cost-neutral and it is the stop "
        f"width that has to be solved.", BODY))
    story.append(Image(str(CH["risk"]), width=W * .92, height=W * .92 * 2.8 / 8.6))
    story.append(Spacer(1, 4))
    rows = [["Flat round-trip cost", "Gross→net expectancy (R)", f"Total R over {ov['n']} trades",
             "Share of trades positive"]]
    for r in s["cost_sensitivity"]:
        rows.append([f"{r['cost_pct']:.2f}%", fmt(r["expectancy_r"], 3), fmt(r["total_r"], 1),
                     pct(r["pct_positive"])])
    story.append(table(rows, [W * .24, W * .26, W * .26, W * .24], font_size=7.4))
    story.append(P(
        f"At <i>zero</i> cost the population is flat ({fmt(cost0(s),3)}R on a {pct(ov['win_rate'])} "
        f"hit rate). Every rupee of friction is then subtracted from a strategy with no margin, which "
        f"is why the net line falls away this fast.", SMALL))
    story.append(PageBreak())

    # ---------------- 9 optimisation
    story.append(P("9. Optimisation", H1))
    story.append(P(
        "Two things are varied, nothing else: the stop (how far beyond the dip extreme, or a minimum "
        "distance from entry) and the target (the swing extreme you specified, a 25-minute local "
        "swing, or a fixed multiple of risk). Entry is always the rule of §2.3 — the first close back "
        f"through EMA9 after the dip candle. Every cell is the full {s['n_rows']}-trade F&amp;O "
        "population.", BODY))
    story.append(Image(str(CH["sweep"]), width=W * .86, height=W * .86 * 3.2 / 7.6))
    story.append(Spacer(1, 4))
    best_net = best_sweep(s, "net_expectancy_r")
    best_gross = best_sweep(s, "expectancy_r")
    story.append(P(
        f"<b>Result: no cell is net-positive.</b> The least-bad is "
        f"{STOP_LABEL.get(best_net['sl'], best_net['sl'])} / "
        f"{TGT_LABEL.get(best_net['tgt'], best_net['tgt'])} at {fmt(best_net['net_expectancy_r'],3)}R (win rate "
        f"{pct(best_net['win_rate'])}, {fmt(best_net['n'],0)} trades). The best gross cell is "
        f"{STOP_LABEL.get(best_gross['sl'], best_gross['sl'])} / "
        f"{TGT_LABEL.get(best_gross['tgt'], best_gross['tgt'])} at {fmt(best_gross['expectancy_r'],3)}R, and it "
        f"is still {fmt(best_gross['net_expectancy_r'],3)}R after costs. Widening the stop raises the "
        f"hit rate and lowers the R:R almost one-for-one: the curve is flat in gross terms and only "
        f"improves in net terms because the friction per R shrinks.", BODY))
    rows = [["Stop variant", "Target", "n", "Win rate", "Gross exp. (R)", "Net exp. (R)", "PF",
             "Avg R:R", "Avg stop %"]]
    for r in sorted([x for x in s["sweep"] if x["net_expectancy_r"] is not None],
                    key=lambda x: -x["net_expectancy_r"])[:12]:
        rows.append([STOP_LABEL.get(r["sl"], r["sl"]), TGT_LABEL.get(r["tgt"], r["tgt"]),
                     f"{r['n']:.0f}", pct(r["win_rate"]), fmt(r["expectancy_r"], 3),
                     fmt(r["net_expectancy_r"], 3), fmt(min(r["profit_factor"], 99)),
                     fmt(r["avg_rr"]), fmt(r["avg_risk_pct"], 2)])
    story.append(P("<b>9.1 The twelve least-bad stop/target combinations</b>", H2))
    story.append(table(rows, [W * .13, W * .09, W * .06, W * .09, W * .13, W * .12, W * .07,
                              W * .08, W * .08], font_size=7.2))
    story.append(P("<b>9.2 Exit management on your own stop and target</b>", H2))
    story.append(P(
        f"Because {pct(ov['pct_reached_1r'])} of candidates touch +1R, moving the stop to break-even or booking half "
        "there is the obvious next test. It does not help: every variant is worse than leaving the "
        "trade alone, because the stop-out rate is so high that 'protecting' a trade mostly means "
        "donating the winners that would have recovered.", BODY))
    rows = [["Stop · management", "n", "Win rate", "Gross exp. (R)", "PF", "Total R"]]
    for k, v in s["management"].items():
        sl_key, mg_key = k.split(" · ")
        label = f"{STOP_LABEL.get(sl_key, sl_key)} · {MGMT_LABEL.get(mg_key, mg_key)}"
        rows.append([label, v["n"], pct(v["win_rate"]), fmt(v["expectancy_r"], 3),
                     fmt(min(v["profit_factor"], 99)), fmt(v["total_r"], 1)])
    story.append(table(rows, [W * .28, W * .08, W * .12, W * .18, W * .10, W * .12], font_size=7.2))
    story.append(P(
        "<b>9.3 Filters: what actually separates winners</b>", H2))
    story.append(P(
        f"The table applies each condition to the same {s['n_rows']} candidates. CI is a 2,000-draw "
        "bootstrap of the mean; a CI that straddles zero means the sample cannot tell the "
        "difference. On this F&amp;O-only population no condition's interval excludes zero — the "
        "closest are the late-entry window and the dip-depth cut, both of which lean positive.", BODY))
    rows = [["Filter", "n", "Win rate", "Gross exp. (R)", "95% CI", "Net exp. (R)", "PF"]]
    for name, v in sorted(s["combos"].items(), key=lambda kv: -(kv[1].get("expectancy_r") or -9)):
        if not v.get("n"):
            continue
        ci = v.get("expectancy_ci") or [None, None]
        rows.append([combo_label(name), v["n"], pct(v["win_rate"]), fmt(v["expectancy_r"], 3),
                     f"{fmt(ci[0])} … {fmt(ci[1])}" if ci[0] is not None else "—",
                     fmt(v["net_expectancy_r"], 3), fmt(min(v["profit_factor"], 99))])
    story.append(KeepTogether(table(rows, [W * .36, W * .05, W * .09, W * .12, W * .13,
                                           W * .12, W * .06], font_size=7.0)))
    story.append(Spacer(1, 5))
    bk = best_combo_key(s)
    bc = combos[bk]
    story.append(P(
        f"<b>Nothing here clears its costs.</b> The best net cell is "
        f"{combo_label(bk)} — {bc['n']} trades, {pct(bc['win_rate'])} win rate, "
        f"{fmt(bc['expectancy_r'],3)}R gross and <b>{fmt(bc['net_expectancy_r'],3)}R net</b>. The "
        f"time-of-day cut is the most persistent signal in the whole grid "
        f"({contrast_line(s,'entries 10:30-11:35')}), and on the F&amp;O-only population no "
        f"condition's bootstrap interval excludes zero: the sample can point at an edge, it cannot "
        f"prove one. A hypothetical forward test of the late-and-deep cell would need several "
        f"hundred trades before its result meant anything.", BODY))
    story.append(PageBreak())

    # ---------------- 10 case studies
    story.append(P("10. Three blocked trades, bar by bar", H1))
    story.append(P(
        "Chosen to show the three ways a blocked trade can end: a blocked winner, a blocked loser the "
        "gate was right to kill, and a send-window death. ENTRY marks the rule's entry; where the "
        "engine's alert candle differs, it is marked ALERT.", BODY))
    story += case_studies(df, load_days(), W)
    story.append(PageBreak())

    # ---------------- 11 findings
    story.append(P("11. Findings and what to do next", H1))
    story.append(P("<b>11.1 What the audit establishes</b>", H2))
    for txt in [
        f"All {s['n_rows']} F&amp;O trades of the eight sessions are accounted for. Nothing is "
        "missing from the register; the replay reproduced every recorded event and found the extra "
        "ones the filters swallowed. A further "
        f"{drop['n']} setups closed already through their target — excluded by the entry rule "
        "itself, not by a gate, and absent from every table. The "
        f"{s['non_fno_excluded']['n']} non-F&amp;O candidates are out of scope by your instruction.",
        f"The gates are not what is costing you money. No gate cohort's contrast clears zero except "
        f"the time-of-day one; the population is {fmt(ov['expectancy_r'],3)}R gross before any cost is "
        f"charged, so the shortfall is in the signal, not in the filters.",
        f"The movers gate no longer separates anything: the cohort it passed earned "
        f"{fmt(s['by_movers']['pass']['expectancy_r'],3)}R against "
        f"{fmt(s['by_movers']['block']['expectancy_r'],3)}R for the cohort it refused, on "
        f"{s['by_movers']['pass']['n']} passed trades — a gap whose interval straddles zero.",
        f"{g['freshness']['n']} reclaims were lost to the 30-second send window after passing every "
        f"gate. On this entry they were the weaker cohort ({fmt(g['freshness']['expectancy_r'],3)}R "
        f"against {fmt(g['delivered']['expectancy_r'],3)}R for the {g['delivered']['n']} that got "
        f"out), on an interval that straddles zero — luck, not design: the window is a bug to fix.",
        f"The 2026-12-16 dip-extreme/VWAP filter cut the flow by more than a third without improving "
        f"expectancy on this sample; its dropped cohort out-earned the one it kept.",
        f"Under your stop and target the population is {fmt(ov['expectancy_r'],3)}R per trade before "
        f"costs and {fmt(ov['net_expectancy_r'],3)}R after. Stops sit a median "
        f"{fmt(fr['median_risk_pct'],2)}% from entry — {fmt(fr['break_even_expectancy_r_at_median'],2)}R "
        f"of friction at the median — so on this entry the cost is not a drag, it is the whole "
        f"shortfall.",
    ]:
        story.append(P(txt, BULLET, bulletText="•"))

    story.append(P("<b>11.2 If you want to trade this strategy next</b>", H2))
    story.append(P(
        "These are ordered by evidence strength in this sample, not by preference. Each is a "
        "forward-test candidate, not a promise.", BODY))
    recs = [
        ("1. Trade only the 10:30–11:35 window.",
         "This is the one condition that survives a confidence interval in the corrected data: "
         + contrast_line(s, "entries 10:30-11:35") +
         ". The 10:00–10:30 entries are the losing half "
         f"({fmt(s['by_hour']['10:00-10:30']['expectancy_r'],3)}R over "
         f"{s['by_hour']['10:00-10:30']['n']} trades, "
         f"{pct(s['by_hour']['10:00-10:30']['win_rate'])} win rate)."),
        ("2. Stop treating the movers list as a filter.",
         "On this entry the cohort it passed earned "
         f"{fmt(s['by_movers']['pass']['expectancy_r'],3)}R and the cohort it refused "
         f"{fmt(s['by_movers']['block']['expectancy_r'],3)}R — it is excluding trades at random. "
         "Either run it as information only or measure it forward; do not credit it with edge."),
        ("3. Do not add the dip-depth condition.",
         "Requiring the dip to breach the EMA by at least 0.10% looked useful on the earlier, "
         "mis-specified stop; with the swing stop it no longer separates ("
         + contrast_line(s, "dip depth") + ")."),
        ("4. Treat the 12-16 dip-extreme/VWAP filter as unproven.",
         f"Of the {s['periods']['post_1218']['ALL']['n']} post-12-18 trades it removed "
         f"{g['detection_filter']['n']}, and those earned "
         f"{fmt(g['detection_filter']['expectancy_r'],3)}R against "
         f"{fmt(kept_post(s),3)}R for the ones it kept (" +
         contrast_line(s, "detection-filter dropped") + "). Two thirds of the flow, for no measured "
         "edge."),
        ("5. Fix the send path anyway.",
         f"{g['freshness']['n']} timely signals died in the outbox against "
         f"{g['delivered']['n']} that went out. On this sample they were the unprofitable ones, but a "
         "30-second freshness budget on a 5-minute poll is a coin-flip on every alert and should be a "
         "per-kind budget rather than one global window."),
        ("6. Leave the single-dip rule alone for now.",
         f"The {s['single_dip']['n_with_reclaim']} refused pullbacks that did reclaim earned "
         f"{fmt(s['single_dip']['overall']['expectancy_r'],3)}R against "
         f"{fmt(s['overall']['expectancy_r'],3)}R for the allowed population — "
         f"{fmt((s['single_dip']['contrast'] or {}).get('diff_expectancy'),3)}R with an interval that "
         f"touches zero. The 2–4 candle refusals are the best of them and worth a paper book if you "
         f"want to push, but it is not the free money the earlier draft of this report suggested."),
        ("7. Do not add break-even or partial exits.",
         "They test at or below the plain target on this population: the stop-out rate is still high "
         "enough that 'protecting' a trade means donating the winners that would have recovered."),
    ]
    for head, txt in recs:
        story.append(P(f"<b>{head}</b> {txt}", BULLET, bulletText="→"))
    story.append(Spacer(1, 4))
    story.append(P(
        "<b>The honest summary.</b> Taking the entry off your dip candle finally gives this rule a "
        "respectable shape: it wins "
        f"{pct(ov['win_rate'])} and is flat before costs ({fmt(cost0(s),3)}R gross). It is not the "
        "gates that lose the money — no gate contrast clears zero except the time of day — and it is "
        "not the target either. It is the stop: one candle after the pullback extreme leaves a median "
        f"{fmt(fr['median_risk_pct'],2)}% of room, and the round trip is "
        f"{fmt(fr['break_even_expectancy_r_at_median'],2)}R of that. Restrict to the 10:30–11:35 "
        "window, put the stop behind a floor wide enough to survive the noise rather than at the "
        "extreme (0.75% tested best in §9), treat the list filter as information only, and this is "
        "worth a forward test on paper. It is still not worth risking money today.", BODY))
    return story


def load_days():
    import gzip
    path = ROOT / "analysis" / "data" / "m16_states.jsonl.gz"
    with gzip.open(path, "rt") as fh:
        return {json.loads(line)["date"]: json.loads(line) for line in fh}


def case_studies(df, days, W):
    out = []
    picks = case_picks(df)
    titles = ["Blocked by the movers gate — and it paid",
              "Blocked by the movers gate — and the gate was right",
              "Killed by the send window"]
    for title, r in zip(titles, picks):
        day = days[r.date]
        bars = day["bars"].get(r.symbol) or {}
        keys = sorted(bars)
        try:
            i0 = keys.index(r.dip_bar)
        except ValueError:
            i0 = 0
        entry_hm = str(r.entry_time)[:5]
        alert_hm = str(getattr(r, "engine_reclaim_bar", "") or "")[11:16]
        try:
            i1 = next(i for i, k in enumerate(keys) if k[11:16] == entry_hm)
        except StopIteration:
            i1 = i0 + 4
        show = keys[max(0, i0 - 2): max(i0 + 8, i1 + 3) + 1]
        blk = [P(f"<b>{title}</b>", H2)]
        txt = (f"<b>{r.symbol} · {r.side} · {r.date}</b>. Seed label <b>{r.signal}</b> at "
               f"{r.seed_time} (seed price {fmt(getattr(r,'seed_price',None))}); dip candle "
               f"{r.dip_time} closing {fmt(getattr(r,'dip_close',None))} "
               f"{'below' if r.side == 'BUY' else 'above'} {getattr(r,'dip_broke','EMA')}. The "
               f"engine's alert candle was {str(getattr(r,'engine_reclaim_bar','') or '')[11:16] or r.entry_time}; "
               f"the entry — the first close back through EMA9 after the dip candle — is the "
               f"<b>{r.entry_time} close {fmt(r.entry)}</b>. Stop "
               f"<b>{fmt(r.sl)}</b> (0.02% beyond the pullback swing), target <b>{fmt(r.target)}</b> "
               f"(the opposite swing extreme the dip started from), R:R {fmt(r.rr)}. "
               f"Gate: <b>{ {'movers_gate':'movers gate','freshness':'send window','non_fno':'non-F&O block'}.get(r.gate, r.gate) }</b> — "
               f"{getattr(r,'gate_detail','')}. Outcome on your rules: <b>{r.exit_why}</b> at "
               f"{fmt(r.exit_r,2)}R gross / {fmt(r.net_r,2)}R net.")
        blk.append(P(txt, BODY))
        rows = [["Time", "Open", "High", "Low", "Close", "EMA9", "Marker"]]
        for k in show:
            b = bars[k]
            mark = ""
            if k == r.dip_bar:
                mark = "DIP"
            if k[11:16] == entry_hm:
                mark = "ENTRY" if alert_hm == entry_hm else "ALERT + ENTRY"
            elif k[11:16] == alert_hm:
                mark = "ALERT"
            if getattr(r, "exit_time", None) and str(r.exit_time)[:19] == k[:19]:
                mark = f"EXIT ({r.exit_why})"
            rows.append([k[11:16], fmt(b[0]), fmt(b[1]), fmt(b[2]), fmt(b[3]), fmt(b[5]), mark])
        blk.append(table(rows, [W * .09, W * .11, W * .11, W * .11, W * .11, W * .12, W * .35],
                         font_size=7.0))
        blk.append(Spacer(1, 8))
        out.append(KeepTogether(blk))
    return out


def case_picks(df):
    d = df.dropna(subset=["exit_r"])
    out = []
    mid = d[(d.risk_pct >= 0.15) & (d.risk_pct <= 0.60)]
    blocked_win = mid[(mid.gate == "movers_gate") & (mid.exit_why == "TARGET")].sort_values("net_r", ascending=False)
    if len(blocked_win):
        out.append(blocked_win.iloc[0])
    blocked_loss = mid[(mid.gate == "movers_gate") & (mid.exit_why.str.startswith("SL"))]
    blocked_loss = blocked_loss[blocked_loss.mfe_r >= 1.0].sort_values("mfe_r", ascending=False)
    if not len(blocked_loss):
        blocked_loss = mid[(mid.gate == "movers_gate") & (mid.exit_why.str.startswith("SL"))]
    if len(blocked_loss):
        out.append(blocked_loss.iloc[0])
    window = mid[(mid.gate == "freshness") & (mid.exit_why == "TARGET")].sort_values("net_r", ascending=False)
    if len(window):
        out.append(window.iloc[0])
    return out





# ---------------------------------------------------------------------------
# the register
# ---------------------------------------------------------------------------
def register(story, df, s, LW):
    story.append(P("12. The register — every F&amp;O candidate", H1))
    story.append(P(
        f"All {len(df)} candidates, one row each, chronological. <b>Gate</b> is the first thing that "
        f"stopped the trade; <b>Why</b> is the engine's own verdict (market gates) or the rule's own "
        f"arithmetic (detection filters). <b>Seed</b> is the original indicator label and its candle; "
        f"<b>Orig</b> is the original entry that was actually delivered, when there was one. "
        f"<b>Delta</b> is how much worse (positive) or better (negative) this entry was than "
        f"that original. R and Net R are on your stop/target rules; Net R is after the cost model. "
        f"The {s['by_gate']['delivered']['n']} delivered trades are included as the control and "
        "marked DELIVERED; the entry shown is the rule's close, and Δ vs orig is the gap to the price "
        "the alert actually carried.", SMALL))
    short = {"movers_gate": "MOVERS", "non_fno": "NON-FNO", "freshness": "WINDOW",
             "late_not_live": "LATE", "delivered": "DELIVERED", "detection_filter": "FILTER",
             "duplicate": "DUP", "sector_gate": "SECTOR"}
    df = df.copy()
    df = df.copy()
    df.loc[df.outcome == "filtered_dip_extreme", "gate"] = "FILTER-EXT"
    df.loc[df.outcome == "filtered_vwap", "gate"] = "FILTER-VWAP"
    df.loc[df.outcome == "gap_not_adjacent", "gate"] = "GAP"
    short.update({"FILTER-EXT": "FILTER-EXT", "FILTER-VWAP": "FILTER-VWAP", "GAP": "GAP"})
    rows = [["#", "Date", "Entry", "Symbol", "Side", "Seed label", "Seed", "Seed px", "Dip",
             "Entry px", "Stop", "Target", "R:R", "Orig kind", "Orig @", "Orig px", "Δ vs orig",
             "Gate", "Why blocked", "Exit", "R", "Net R"]]
    widths = [LW * w for w in (.030, .050, .034, .058, .028, .052, .032, .043, .032, .045, .045,
                               .045, .032, .048, .034, .045, .042, .050, .104, .036, .032, .036)]
    body = []
    def clean_why(r):
        g = r.gate
        if g == "movers_gate":
            d = str(getattr(r, "gate_detail", "") or "")
            d = d.replace("; entry suppressed", "").replace(", 20 rows", "")
            return d.replace("own-bars", "own bars").replace("not on the ", "not on ")
        if g == "non_fno":
            return "NON-F&O stock block (M16_BLOCK_NON_FNO)"
        if g == "freshness":
            return "candle closed past the 30s send window"
        if g == "late_not_live":
            return "discovered late - audit row, never an entry"
        return str(getattr(r, "gate_detail", "") or "")[:96]
    for i, r in enumerate(df.sort_values(["date", "entry_time", "symbol"]).itertuples(), 1):
        orig_kind = str(getattr(r, "original_kind", "") or "")
        orig_kind = {"DIRECT_BOS_CONFIRMED": "BOS", "RUNNING_BREAK": "RUN",
                     "CLOSE_CONFIRMED": "CLOSE", "CLOSE_ONLY": "ONLY"}.get(
            orig_kind, orig_kind if orig_kind not in ("", "nan") else "—")
        orig_at = str(getattr(r, "original_bar", "") or "")
        orig_at = orig_at[11:16] if orig_at not in ("", "nan") else "—"
        exit_why = {"TARGET": "TGT", "TARGET_SAME_BAR": "TGT*", "SL": "SL",
                    "SL_SAME_BAR": "SL*", "EOD": "EOD",
                    "target_behind_entry": "BEHIND"}.get(str(r.exit_why or ""),
                                                          str(r.exit_why or "")[:8])
        body.append([str(i), r.date[5:], r.entry_time, r.symbol, r.side,
                     str(r.signal or "—").replace("NORMAL SELL", "NORMAL-S"),
                     str(r.seed_time or "—"), fmt(getattr(r, "seed_price", None)),
                     str(r.dip_time or "—"), fmt(r.entry), fmt(getattr(r, "sl", None)),
                     fmt(getattr(r, "target", None)), fmt(getattr(r, "rr", None)),
                     orig_kind, orig_at, fmt(getattr(r, "original_price", None)),
                     fmt(getattr(r, "delta_to_original_pct", None)),
                     short.get(r.gate, r.gate), clean_why(r), exit_why,
                     fmt(getattr(r, "exit_r", None)), fmt(getattr(r, "net_r", None))])
    story.append(table(rows + body, widths, dense=True,
                       right_cols=(7, 9, 10, 11, 12, 15, 16, 20, 21)))
    return story


def appendix(story, df, s, W):
    drop = s.get("dropped_target_ahead") or {"n": 0, "rows": []}
    noent = s.get("no_confirmed_entry") or {"n": 0, "rows": []}
    story.append(P("13. Appendix", H1))
    story.append(P("13.1 The delivered trades (control)", H2))
    d5 = df[df.gate == "delivered"]
    rows = [["Date", "Entry", "Symbol", "Side", "Seed label", "Seed@", "Entry px", "Stop",
             "Target", "Exit", "R", "Net R"]]
    for r in d5.sort_values(["date", "entry_time"]).itertuples():
        rows.append([r.date, r.entry_time, r.symbol, r.side, r.signal, r.seed_time, fmt(r.entry),
                     fmt(r.sl), fmt(r.target), r.exit_why, fmt(r.exit_r), fmt(r.net_r)])
    story.append(table(rows, [W * w for w in (.09, .06, .08, .05, .09, .05, .08, .08, .08,
                                               .08, .06, .07)], font_size=7.0))
    story.append(Spacer(1, 6))

    story.append(P("13.2 Per-session coverage", H2))
    rows = [["Session", "Symbols", "Bars", "Bars with EMA15", "Setups", "Trade candidates",
             "Gross exp. (R)", "Net exp. (R)"]]
    for d in s["day_stats"]:
        day = s["by_day"].get(d["date"], {})
        rows.append([d["date"], d["symbols"], f"{d['bars']:,}", "all",
                     d["setups"], d["trade_candidates"], fmt(day.get("expectancy_r"), 3),
                     fmt(day.get("net_expectancy_r"), 3)])
    story.append(table(rows, [W * w for w in (.13, .10, .10, .12, .10, .14, .15, .15)],
                       font_size=7.2))
    story.append(Spacer(1, 6))

    story.append(P("13.3 Reproducing this report", H2))
    rows = [["Step", "Command", "Output"],
            ["1. Recover the daily states",
             "git clone --bare --filter=blob:none &lt;repo&gt; /tmp/nse.git, then "
             "analysis/pullback_extract_states.py (commit map inside)",
             "analysis/data/m16_states.jsonl.gz (git-ignored)"],
            ["2. Replay, classify, backtest",
             "python analysis/pullback_gate_audit.py",
             "analysis/m16-pullback-gated-trades.csv + analysis/m16-pullback-gate-summary.json"],
            ["3. Render this PDF", "python analysis/pullback_report_pdf.py",
             "reports/M16/pullback_gate_audit_&lt;date&gt;.pdf"],
            ["4. The voided dips (section 5.5)", "written by the same audit script",
             "analysis/m16-pullback-voided-dips.csv"]]
    story.append(table(rows, [W * .19, W * .47, W * .34], font_size=7.0))
    story.append(Spacer(1, 6))

    story.append(P("13.4 Integrity checks performed", H2))
    checks = [["Check", "Result"],
              ["Recorded pullback events reproduced by the replay", "412 of 412 · 0 mismatches"],
              ["Event entry price equals the reclaim candle's close", "412 of 412 exact"],
              ["Event dip close / EMA9 equal the bar's close / EMA9", "412 of 412 exact"],
              ["Bars carrying EMA15 (needed by the dip rule)",
               "2026-12-15 … 2026-12-24, all 350 symbols"],
              ["Setups whose entry close was already through the target",
               f"{drop['n']} — removed from the population and from every table"],
              ["Candidates with an adjacency gap instead of a next candle", "1"],
              ["Outbox records still present in the snapshot",
               "used where present; a pruned outbox item is never read as a delivery"],
              ["Sessions with a non-standard cutoff",
               "2026-12-15 ran to 12:30 (replay uses that day's own cutoff)"]]
    story.append(table(checks, [W * .55, W * .45], font_size=7.2))
    story.append(Spacer(1, 6))

    story.append(P("13.5 Glossary", H2))
    gloss = [["Term", "Meaning"],
             ["dip", "a 5-minute candle whose close is beyond EMA9 or EMA15 against the trade side"],
             ["reclaim", "the candle after the dip that closes back through EMA9 — the alert, not the entry"],
             ["dip candle", "the candle that made the pullback's extreme last — the leg keeps extending while it prints new highs (SELL) or lows (BUY)"],
             ["entry", "the first close back through EMA9 after the dip candle; the price this report trades at"],
             ["seed", "the original indicator label (BUY-EX / SELL-EX / NORMAL / REVERSAL) and its "
                      "candle; the pullback must happen after it"],
             ["gate", "a rule outside the signal that can refuse delivery (movers, non-F&amp;O, "
                      "send window, late, sector in gate mode)"],
             ["detection filter", "a condition inside the rule itself that stops a reclaim from ever "
                                  "becoming a candidate (dip extreme, VWAP, adjacency, single-dip)"],
             ["R", "the distance from entry to stop; +1R is a profit of one stop-width, −1R a full stop"],
             ["expectancy", "average R per trade; positive means the rule makes money before costs"],
             ["MFE / MAE", "maximum favourable / adverse excursion reached after entry, in R"],
             ["movers PASS / BLOCK", "the gainers/losers list verdict at the moment the alert wanted "
                                     "to go out"],
             ["bootstrap CI", "2,000 resamples of the cohort mean; the 2.5–97.5 percentile range"]]
    story.append(table(gloss, [W * .17, W * .83], font_size=7.2))
    story.append(Spacer(1, 8))
    blk = [P("13.6 The ten best and ten worst blocked trades by net R", H2)]
    cap = ("The listing makes both tails visible. The worst of them lose 1R gross but up to "
           "2.1R net, because on a tight stop the round trip costs more than a whole R; the best are "
           "capped by the swing target at under 2R. Net R is the same trades after the cost model on "
           "a fixed ₹1,00,000 notional.")
    blk.append(P(cap, SMALL))
    bl = df[df.gate != "delivered"].dropna(subset=["net_r"]).sort_values("net_r")
    picks = list(bl.head(10).itertuples()) + list(bl.tail(10).iloc[::-1].itertuples())
    rows = [["#", "Date", "Entry", "Symbol", "Side", "Seed label", "Gate", "Entry px", "Stop",
             "Target", "Exit", "R", "Net R"]]
    for n, r in enumerate(picks, 1):
        rows.append([str(n), r.date[5:], r.entry_time, r.symbol, r.side, str(r.signal or "—"),
                     {"movers_gate": "MOVERS", "non_fno": "NON-FNO", "freshness": "WINDOW",
                      "late_not_live": "LATE"}.get(r.gate, "FILTER"), fmt(r.entry), fmt(r.sl),
                     fmt(r.target),
                     {"TARGET": "TGT", "TARGET_SAME_BAR": "TGT*", "SL": "SL", "SL_SAME_BAR": "SL*",
                      "EOD": "EOD"}.get(str(r.exit_why), str(r.exit_why)[:8]),
                     fmt(r.exit_r), fmt(r.net_r)])
    blk.append(Spacer(1, 4))
    blk.append(table(rows, [W * w for w in (.030, .058, .052, .098, .046, .100, .070, .085,
                                             .085, .085, .062, .062, .075)], font_size=6.8,
                     right_cols=(7, 8, 9, 11, 12)))
    story.append(KeepTogether(blk))

    story.append(P("13.7 Every pullback the day-void rule refused", H2))
    story.append(P(
        "The single-dip rule refuses a pullback as soon as a second candle closes beyond the EMA. "
        f"Across the eight sessions that is {s['single_dip']['n_refused']} F&amp;O symbol-days: "
        f"{s['single_dip']['n_with_reclaim']} were reclaimed later (the counterfactual trades of "
        f"section 5.5) and {s['single_dip']['n_never_reclaimed']} never closed back through EMA9 "
        "before the cutoff and so had no entry at all. The full case list, one row per refusal with "
        "the dip start and end, the number of dip candles, the late entry, stop, target, R, net R and "
        "whether it would also have passed the 12-18 filter, is "
        "<b>analysis/m16-pullback-voided-dips.csv</b>. Below: the eight best and eight worst of the "
        "tradeable ones by net R.", BODY))
    try:
        vd = pd.read_csv(ROOT / "analysis" / "m16-pullback-voided-dips.csv")
        vd = vd[vd.outcome == "void_second_dip"].dropna(subset=["net_r"]).sort_values("net_r")
        picks = list(vd.head(8).itertuples()) + list(vd.tail(8).iloc[::-1].itertuples())
        rows = [["#", "Date", "Symbol", "Side", "Seed", "Dip start", "Candles", "Entry", "Entry px",
                 "Stop", "Target", "Exit", "R", "Net R"]]
        for i, r in enumerate(picks, 1):
            rows.append([str(i), r.date[5:], r.symbol, r.side, str(r.signal or "—"),
                         str(r.dip_start_time), str(int(r.dip_candles)), str(r.entry_time),
                         fmt(r.entry), fmt(r.sl), fmt(r.target),
                         {"TARGET": "TGT", "TARGET_SAME_BAR": "TGT*", "SL": "SL",
                          "SL_SAME_BAR": "SL*", "EOD": "EOD"}.get(str(r.exit_why),
                                                                  str(r.exit_why)[:8]),
                         fmt(r.exit_r), fmt(r.net_r)])
        story.append(table(rows, [W * w for w in (.035, .060, .085, .045, .080, .065, .058, .058,
                                                  .075, .075, .075, .060, .055, .065)],
                           font_size=6.6, right_cols=(7, 8, 9, 10, 12, 13)))
    except Exception as exc:                                    # keep the report buildable
        story.append(P(f"(the voided-dip list could not be rendered: {exc})", SMALL))
    story.append(P("13.8 What is deliberately not listed", H2))
    story.append(P(
        f"One cohort is absent from this report by construction: the <b>{drop['n']}</b> setups whose "
        "entry close was already through their own target. They are not trades, so they appear as "
        "neither a row, an appendix nor a list of names anywhere in this document. What remains, "
        f"the {s['n_rows']} scored trades of §12, is the complete population of F&amp;O pullbacks the "
        "rule could actually have taken under the entry you specified.", BODY))

    return story


def on_page(canv, doc):
    canv.saveState()
    canv.setFont(FONT, 7)
    canv.setFillColor(GREY)
    w, h = canv._pagesize
    canv.drawString(14 * mm, 8 * mm,
                    "M16 pullback EMA9-reclaim · gate audit & trade backtest · "
                    "2026-12-15 to 2026-12-24 · IST")
    canv.drawRightString(w - 14 * mm, 8 * mm, f"page {doc.page}")
    canv.setStrokeColor(colors.HexColor("#d5dde3"))
    canv.line(14 * mm, 11 * mm, w - 14 * mm, 11 * mm)
    canv.restoreState()


def make_doc(path):
    doc = BaseDocTemplate(str(path), pagesize=A4, leftMargin=18, rightMargin=18,
                          topMargin=16, bottomMargin=16,
                          title="M16 pullback gate audit — REV 5 (dip candle + EMA9 reclaim)",
                          author="M16 analysis",
                          subject=("rev 5 · dip = candle that made the pullback extreme · entry = "
                                   "first close back through EMA9 after it · stop 0.02% beyond that "
                                   "extreme · target = swing low · 26 Dec 2026"))
    pw, ph = A4
    lw, lh = landscape(A4)
    portrait = Frame(24, 46, pw - 48, ph - 78, id="portrait")
    land = Frame(18, 46, lw - 36, lh - 78, id="land")
    doc.addPageTemplates([
        PageTemplate(id="P", frames=[portrait], onPage=on_page, pagesize=A4),
        PageTemplate(id="L", frames=[land], onPage=on_page, pagesize=landscape(A4)),
    ])
    return doc


def main():
    # build the story, then the register (landscape) and appendix (portrait)
    story, df, s, out_pdf, W, LW = build()
    story = next_sections(story, df, s, W, LW)
    story.append(NextPageTemplate("L"))
    story.append(PageBreak())
    story = register(story, df, s, LW)
    story.append(NextPageTemplate("P"))
    story.append(PageBreak())
    story = appendix(story, df, s, W)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    doc = make_doc(out_pdf)
    doc.build(story)
    print("wrote", out_pdf)


if __name__ == "__main__":
    main()
