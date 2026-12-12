"""EOD PDF for the per-candle edge-signal tape (`m16_edge.py`).

One document, three parts:

1. **Coverage** — how many of the 73 five-minute buckets were captured, how many
   symbols carried edge signals, and how much of the day had OI data (the OI
   feed is a separate NSE endpoint and can be offline independently of Yahoo).
2. **The day's edge leaders** — the top stocks by how many candles they were
   tracked, with each of the four signals (OI / Volume / Flow / Structure) shown
   as its own best and average sub-score. There is no composite score: every
   signal stands on its own.
3. **Per-stock edge summary** — every stock that scored at least once, with the
   four signals tracked separately (best and average for each), the OI
   direction and how many candles were tracked.

The edge signals are alerts-only context (they never gate entry), so this report
is an audit of what the entry alerts were carrying — not an execution record. A
stock with no feed simply does not appear; a candle with no OI still scores the
three Yahoo-only signals, and the OI columns read '-' for those.
"""
import json
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

import m16_telemetry

ROOT = Path(__file__).resolve().parent
CAPTION = ("NSE OI / edge-signal tape {day} - every 5 min, 09:15-15:15, "
           "OI % change / volume / flow / structure tracked separately (PDF)")

COMPONENTS = ("oi", "volume", "flow", "structure")
COMP_LABEL = {"oi": "OI", "volume": "Vol", "flow": "Flow", "structure": "Struct"}
DIR_ARROW = {"rise": "↑", "fall": "↓", "flat": "→"}


def reports_dir():
    """Where this model's EOD documents live: `ROOT/reports/M16` (see report.py)."""
    return ROOT / "reports" / "M16"


def report_path(day):
    return reports_dir() / f"edge_report_{day}.pdf"


def json_path(day):
    return reports_dir() / f"edge_report_{day}.json"


def telemetry_path(day):
    """The candle trail for `day`: `reports/` first, then a pre-move root copy."""
    moved = reports_dir() / f"telemetry_M16_{day}.jsonl"
    legacy = ROOT / f"telemetry_M16_{day}.jsonl"
    return moved if moved.exists() or not legacy.exists() else legacy


def _font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for candidate in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                      "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"):
        if Path(candidate).exists():
            if "EdgeReport" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("EdgeReport", candidate))
            return "EdgeReport"
    return "Helvetica"


def _num(value):
    return m16_telemetry._num(value)


def _score(value):
    number = _num(value)
    return "-" if number is None else f"{number:.1f}"


def _signal(row, key):
    signals = row.get("edge_signals") or {}
    return _num(signals.get(key))


def _oi_dir(row):
    detail = row.get("edge_detail") or {}
    return detail.get("oi_direction")


def _oi_pct(row):
    """The raw signed % change in OI since the previous close.

    Reported next to the direction so the tape carries the number NSE
    publishes, not only the 0-100 sub-score. Absent on days recorded before
    2026-12-12, where only the score and direction survive.
    """
    detail = row.get("edge_detail") or {}
    return _num(detail.get("oi_pct"))


def _oi_pct_cell(value):
    """Signed % change in OI, or '-' when the day recorded no raw OI%."""
    if value is None:
        return "-"
    try:
        return f"{float(value):+.2f}%"
    except (TypeError, ValueError):
        return "-"


def _dir_cell(direction):
    if not direction:
        return "-"
    return DIR_ARROW.get(direction, direction)


def summarize(day, records=None, path=None):
    """Aggregate the edge-signal trail into a per-stock summary.

    The four signals are tracked **separately** — each gets its own best and
    average sub-score, with no composite. Returns a dict with coverage facts
    and a per-symbol rollup: for each signal its best and average (averaged
    over the candles where that signal was available, so a missing OI feed does
    not drag the Yahoo-only numbers down), the OI direction (last seen), and
    the count of candles tracked.

    ``path`` is the JSONL trail to read; defaults to the repo-root telemetry
    file for `day`. Callers with a patched state dir pass the real trail path.
    """
    if records is None:
        records = m16_telemetry.load(Path(path) if path else telemetry_path(day))
    candles = m16_telemetry.candles()
    scored_candles = set()
    per_stock = {}
    oi_candles = 0
    for record in records:
        t = record.get("t")
        if t:
            scored_candles.add(t)
        for sym, row in (record.get("stocks") or {}).items():
            signals = row.get("edge_signals") or {}
            if not signals:
                continue
            entry = per_stock.setdefault(sym, dict(
                symbol=sym, sector=row.get("sector"), group=row.get("group"),
                candles=0, last_oi_dir=None,
                best={k: None for k in COMPONENTS},
                sum={k: 0.0 for k in COMPONENTS},
                count={k: 0 for k in COMPONENTS}))
            entry["candles"] += 1
            for key in COMPONENTS:
                v = _signal(row, key)
                if v is not None:
                    entry["sum"][key] += v
                    entry["count"][key] += 1
                    if entry["best"][key] is None or v > entry["best"][key]:
                        entry["best"][key] = v
            oi_dir = _oi_dir(row)
            if oi_dir:
                entry["last_oi_dir"] = oi_dir
            pct = _oi_pct(row)
            if pct is not None:
                entry.setdefault("oi_pct_sum", 0.0)
                entry.setdefault("oi_pct_count", 0)
                entry["oi_pct_sum"] += abs(pct)
                entry["oi_pct_count"] += 1
                if (entry.get("last_oi_pct") is None
                        or abs(pct) >= abs(entry["last_oi_pct"])):
                    entry["last_oi_pct"] = pct
            if signals.get("oi") is not None:
                oi_candles += 1
    for entry in per_stock.values():
        for key in COMPONENTS:
            c = entry["count"][key]
            entry["avg_" + key] = (round(entry["sum"][key] / c, 1) if c else None)
            entry["best_" + key] = (round(entry["best"][key], 1)
                                    if entry["best"][key] is not None else None)
        pc = entry.get("oi_pct_count") or 0
        entry["avg_oi_pct"] = (round(entry["oi_pct_sum"] / pc, 2) if pc else None)
    # No composite: order by coverage (most candles tracked first), then symbol.
    ordered = sorted(per_stock.values(), key=lambda e: (-e["candles"], e["symbol"]))
    return dict(
        day=day, candles=candles, recorded=len(scored_candles),
        expected=len(candles), symbols=len(ordered), oi_candles=oi_candles,
        first=sorted(scored_candles)[0] if scored_candles else None,
        last=sorted(scored_candles)[-1] if scored_candles else None,
        stocks=ordered,
    )


def _signal_header(small):
    """The four-signal header row, each tracked separately (best / avg)."""
    from reportlab.platypus import Paragraph
    cols = [Paragraph("<b>symbol</b>", small), Paragraph("<b>sector</b>", small)]
    for key in COMPONENTS:
        cols.append(Paragraph(f"<b>{COMP_LABEL[key]} best</b>", small))
        cols.append(Paragraph(f"<b>{COMP_LABEL[key]} avg</b>", small))
    cols.append(Paragraph("<b>OI dir</b>", small))
    cols.append(Paragraph("<b>OI% last</b>", small))
    cols.append(Paragraph("<b>OI% avg</b>", small))
    cols.append(Paragraph("<b>candles</b>", small))
    return cols


def _signal_row(e, small):
    """One stock's four signals, each best + avg, tracked separately."""
    from reportlab.platypus import Paragraph
    cells = [Paragraph(escape(e["symbol"]), small),
             Paragraph(escape(str(e.get("sector") or "-")), small)]
    for key in COMPONENTS:
        cells.append(Paragraph(_score(e.get("best_" + key)), small))
        cells.append(Paragraph(_score(e.get("avg_" + key)), small))
    cells.append(Paragraph(_dir_cell(e.get("last_oi_dir")), small))
    cells.append(Paragraph(_oi_pct_cell(e.get("last_oi_pct")), small))
    cells.append(Paragraph(_oi_pct_cell(e.get("avg_oi_pct")), small))
    cells.append(Paragraph(escape(str(e["candles"])), small))
    return cells


def _signal_table(data, col_widths, small):
    from reportlab.lib import colors
    from reportlab.platypus import Table, TableStyle
    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#164e63")),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               # 2pt a side, not the 6pt default: the default
                               # cost 12pt of every column and broke "+62.62%"
                               # mid-number in a 34pt column.
                               ("LEFTPADDING", (0, 0), (-1, -1), 2),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                               ("TOPPADDING", (0, 0), (-1, -1), 2),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    return table


# symbol, sector | OI/Vol/Flow/Struct best+avg | OI dir, OI% last, OI% avg, candles
# Two extra OI% columns must not push the table past the 439pt page width.
# A signed change like "+62.62%" measures 30.2pt at 6.5pt type. Table cells
# carry 2pt of padding a side (see _signal_table), so the two OI% columns get
# 36pt - 32pt of room - and the number stays on one line. Total 426pt against
# 439pt usable.
_COL_WIDTHS = [48, 36] + [27, 27] * 4 + [27, 36, 36, 27]


def build(day, path=None, facts=None):
    """Write the edge-signal PDF for `day`; returns the path."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    facts = facts or summarize(day)
    path = Path(path) if path else report_path(day)
    path.parent.mkdir(parents=True, exist_ok=True)
    font = _font()
    normal = ParagraphStyle("normal", fontName=font, fontSize=8, leading=11, spaceAfter=3, wordWrap="CJK")
    small = ParagraphStyle("small", parent=normal, fontSize=6.5, leading=8.5)
    heading = ParagraphStyle("heading", parent=normal, fontSize=11, leading=14, spaceAfter=6,
                             textColor=colors.HexColor("#164e63"))
    title = ParagraphStyle("title", parent=heading, fontSize=16, leading=20, alignment=TA_CENTER)

    story = [Paragraph("NSE OI / EDGE SIGNALS - FIVE-MINUTE TAPE", title),
             Paragraph(escape(str(day)) + " - IST, alerts-only context (never gates entry)", normal),
             Spacer(1, 8)]

    # ---------------------------------------------------------- coverage
    oi_pct = (f"{facts['oi_candles']} of {facts['recorded']} tracked candles had OI data"
              if facts["recorded"] else "no candles tracked")
    coverage = [
        ["candles tracked", f"{facts['recorded']} of {facts['expected']} (09:15-15:15)"],
        ["window", f"{facts['first'] or '-'} to {facts['last'] or '-'}"],
        ["symbols tracked", f"{facts['symbols']}"],
        ["OI data", oi_pct],
    ]
    body = [[Paragraph(escape(a), small), Paragraph(escape(b), small)] for a, b in coverage]
    table = Table(body, colWidths=[110, 400])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                               ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
                               ("TOPPADDING", (0, 0), (-1, -1), 2),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    story += [Paragraph("Coverage", heading), table, Spacer(1, 8)]

    if not facts["symbols"]:
        story.append(Paragraph(
            "No edge signals were recorded for this date - no feed data reached the "
            "cycle, so the entry alerts carried no edge context.", normal))
        doc = SimpleDocTemplate(str(path), pagesize=(511, 723),
                                leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36)
        doc.build(story)
        return path

    # ---------------------------------------------------------- edge leaders
    story.append(Paragraph("The day's edge leaders", heading))
    story.append(Paragraph(
        escape(f"Top {min(25, len(facts['stocks']))} stocks by candles tracked. Each signal is "
               "tracked separately: 'OI/Vol/Flow/Struct' shows that signal's best and average "
               "sub-score (0-100) for the day; '-' means the signal was unavailable. "
               "'OI dir' is the last OI direction seen, and 'OI% last' / 'OI% avg' are the "
               "signed % change in open interest since the previous close - the number NSE "
               "publishes - for the largest reading of the day and the average of them. "
               "Days recorded before 2026-12-12 carry no raw OI% and read '-'."),
        small))
    story.append(Spacer(1, 4))
    data = [_signal_header(small)]
    for e in facts["stocks"][:25]:
        data.append(_signal_row(e, small))
    story += [_signal_table(data, _COL_WIDTHS, small), Spacer(1, 10)]

    # ---------------------------------------------------------- per-stock summary
    story.append(Paragraph("Per-stock edge summary", heading))
    story.append(Paragraph(
        escape(f"All {facts['symbols']} stocks tracked at least once, by candles covered. "
               "The four signals are tracked separately - best and average for each; "
               "'-' means the signal was unavailable for that stock. 'OI% last' is the "
               "signed change in open interest at its largest point that day, 'OI% avg' "
               "the average of the readings; both are '% since the previous close'."),
        small))
    story.append(Spacer(1, 4))
    data = [_signal_header(small)]
    for e in facts["stocks"]:
        data.append(_signal_row(e, small))
    story += [_signal_table(data, _COL_WIDTHS, small)]

    doc = SimpleDocTemplate(str(path), pagesize=(511, 723),
                            leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36)
    doc.build(story)
    return path


def build_json(day, path=None, facts=None):
    """Write the edge-signal JSON for `day`; returns the path."""
    facts = facts or summarize(day)
    payload = {
        "schema": "m16-edge-1",
        "kind": "edge",
        "date": day,
        "generated": datetime.now().astimezone().isoformat(timespec="seconds"),
        "coverage": {
            "candles_scored": facts["recorded"],
            "candles_expected": facts["expected"],
            "first": facts["first"],
            "last": facts["last"],
            "symbols_scored": facts["symbols"],
            "oi_candles": facts["oi_candles"],
        },
        "stocks": [
            dict(symbol=e["symbol"], sector=e.get("sector"), group=e.get("group"),
                 candles=e["candles"], oi_direction=e.get("last_oi_dir"),
                 oi_pct=e.get("last_oi_pct"), oi_pct_avg=e.get("avg_oi_pct"),
                 signals={
                     "oi": dict(best=e.get("best_oi"), avg=e.get("avg_oi")),
                     "volume": dict(best=e.get("best_volume"), avg=e.get("avg_volume")),
                     "flow": dict(best=e.get("best_flow"), avg=e.get("avg_flow")),
                     "structure": dict(best=e.get("best_structure"), avg=e.get("avg_structure")),
                 })
            for e in facts["stocks"]
        ],
    }
    path = Path(path) if path else json_path(day)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return path
