"""EOD PDF for the five-minute NSE gainers/losers tape (`movers_tape.py`).

One document, three parts:

1. **The day at a glance** — coverage (how many of the 73 five-minute buckets were
   captured and from where), then for each of the four published lists the closing
   top ten: F&O gainers, F&O losers, all-securities gainers, all-securities losers.
2. **Persistence** — every symbol that was ever on a list, how many snapshots it
   stayed there, first/last appearance, best rank and the change it carried.
3. **The tape** — one page per snapshot, all four lists, all twenty rows each, in
   the exchange's own order. `--no-full` drops this part for a short read.

A bucket with no usable list is printed as such (with the reason) rather than
skipped, and the own-bars fallback is labelled `own bars` everywhere it appears.
Nothing here is an execution record: these are published lists, not fills.
"""
import os
from pathlib import Path
from xml.sax.saxutils import escape

import movers_tape
import oi_tape

ROOT = Path(__file__).resolve().parent
#: The first session the change-in-OI tape ran for. Before this the report says
#: so instead of implying a feed failure on a day nothing was ever sampled.
TAPE_START = "2026-11-21"
CAPTION = ("NSE top gainers/losers tape + change in OI {day} - every 5 min, "
           "09:15-15:15, F&O and all securities (PDF)")


def reports_dir():
    """Where this model's EOD documents live: `ROOT/reports/M16` (see report.py).

    Derived from ROOT so a patched ROOT redirects the PDF as well.
    """
    return ROOT / "reports" / "M16"


def report_path(day):
    return reports_dir() / f"movers_report_{day}.pdf"


def _font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for candidate in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                      "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"):
        if Path(candidate).exists():
            if "MoversTape" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("MoversTape", candidate))
            return "MoversTape"
    return "Helvetica"


def _pct(value):
    number = movers_tape._num(value)
    return "-" if number is None else f"{number:+.2f}%"


def _price(value):
    number = movers_tape._num(value)
    return "-" if number is None else f"{number:,.2f}"


def _label_source(record):
    source = record.get("source") or ""
    if source == movers_tape.SOURCE_EXCHANGE:
        return "exchange"
    if source == "own-bars":
        return "own bars"
    return source or "-"


def _list_table(rows, font, title=None, limit=20):
    """One published list as a reportlab Table: rank, symbol, last, %chg."""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, Table, TableStyle

    style = ParagraphStyle("cell", fontName=font, fontSize=6, leading=7)
    head = ParagraphStyle("head", parent=style, fontSize=6, leading=7, textColor=colors.white)
    def order(row):
        rank = movers_tape._num(row.get("rank"))
        change = movers_tape._num(row.get("per_change"))
        return (rank is None, rank if rank is not None else 0,
                -(abs(change) if change is not None else 0))

    rows = sorted(list(rows or []), key=order)
    data = []
    if title:
        data.append([Paragraph(f"<b>{escape(title)}</b>", head), "", "", ""])
    data.append([Paragraph("<b>#</b>", head), Paragraph("<b>symbol</b>", head),
                 Paragraph("<b>last</b>", head), Paragraph("<b>%chg</b>", head)])
    for row in (rows or [])[:limit]:
        data.append([Paragraph(escape(str(row.get("rank") or "")), style),
                     Paragraph(escape(str(row.get("symbol") or "")), style),
                     Paragraph(escape(_price(row.get("ltp"))), style),
                     Paragraph(escape(_pct(row.get("per_change"))), style)])
    if not rows:
        data.append([Paragraph("-", style), Paragraph("no list", style), "", ""])
    table = Table(data, colWidths=[12, 54, 52, 44], repeatRows=2 if title else 1, hAlign='LEFT')
    commands = [("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2)]
    if title:
        commands += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#164e63")),
                     ("SPAN", (0, 0), (-1, 0))]
    commands += [("BACKGROUND", (0, 1 if title else 0), (-1, 1 if title else 0), colors.HexColor("#e2e8f0"))]
    table.setStyle(TableStyle(commands))
    return table


def _snapshot_story(record, font, styles):
    """One page: the four lists as the exchange published them at that minute."""
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Spacer, PageBreak
    at = str(record.get("at") or "")
    recorded = at[11:19] if len(at) > 19 else ""
    head = (f"{escape(str(record.get('t')))} - {escape(_label_source(record))}"
            + (f" (NSE stamp {escape(str(record.get('nse_ts')))})" if record.get("nse_ts") else ""))
    story = [Paragraph(escape(f"recorded {recorded} IST" if recorded else ""), styles["small"]),
             Paragraph(head, styles["heading"]), Spacer(1, 4)]
    if record.get("status") != "OK":
        story.append(Paragraph(
            escape(f"No published list at this snapshot - {record.get('status')}"
                   + (f": {record.get('reason')}" if record.get("reason") else "")
                   + ". The bucket is recorded so the gap is visible, not silent."),
            styles["normal"]))
        return story
    # Two by two: four 21-row tables side by side would not fit one page at 6pt,
    # and one page per snapshot is what makes the tape readable in sequence.
    cells = [[_list_table(((record.get(cat) or {}).get(side) or []), font,
                          f"{cat} {side.upper()}", limit=20)
              for side in movers_tape.LISTS] for cat in movers_tape.CATS]
    from reportlab.platypus import Table, TableStyle
    story.append(Table(cells, colWidths=[262, 262],
                       style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                                         ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                         ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                         ("TOPPADDING", (0, 0), (-1, -1), 0),
                                         ("BOTTOMPADDING", (0, 0), (-1, -1), 6)])))
    return story


def _coverage_rows(facts, oi, day, movers_line):
    """The coverage table: both tapes, side by side, on one page.

    Extracted from `build()` so the facts can be asserted without parsing a
    PDF. The two tapes cover the same minutes and can fail independently, so a
    reader must be able to tell "no gainers list" from "no OI feed" at a glance
    - and cannot, if the two lines live in different documents.
    """
    missing = facts["missing"]
    shown = ", ".join(missing[:8]) + ("..." if len(missing) > 8 else "")
    symbols = {s for tag in facts["lists"].values() for s in tag["symbols"]}
    appears = sum(1 for tag in facts["lists"].values() for _ in tag["symbols"])
    # An empty OI tape has two quite different reasons, and the row says which:
    # a date before the tape existed has no record at all, while a covered day
    # the feed could not fill is a failure.
    if str(day) < TAPE_START:
        oi_note = " - before the OI tape started"
    elif not oi["recorded"]:
        oi_note = " - no OI section below: nothing was captured"
    else:
        oi_note = ""
    return [
        ["snapshots captured", f"{facts['recorded']} of {facts['expected']} (09:15-15:15)"],
        ["window", f"{facts['first'] or '-'} to {facts['last'] or '-'}"],
        ["from the exchange", f"{facts['sources'].get('NSE', 0)}"],
        ["from our own bars", f"{facts['sources'].get('own-bars', 0)}"],
        ["missing buckets", f"{len(missing)} ({(shown + ')') if missing else ''}"],
        ["symbols seen", f"{appears} list appearances, {len(symbols)} distinct"],
        ["change in OI", oi_tape.coverage_line(oi) + oi_note],
    ]


def _oi_snapshot_story(record, font, styles):
    """One page: what NSE's OI page said at this minute, as it said it."""
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle
    at = str(record.get("at") or "")
    recorded = at[11:19] if len(at) > 19 else ""
    head = (f"{escape(str(record.get('t')))} - OI"
            + (f" (stamp {escape(str(record.get('nse_ts')))})" if record.get("nse_ts") else ""))
    story = [Paragraph(escape(f"recorded {recorded} IST" if recorded else ""), styles["small"]),
             Paragraph(head, styles["heading"]), Spacer(1, 4)]
    if record.get("status") != "OK":
        story.append(Paragraph(
            escape(f"No usable OI feed at this snapshot - {record.get('status')}"
                   + (f": {record.get('reason')}" if record.get("reason") else "")
                   + ". The bucket is recorded so the gap is visible, not "
                     "mistaken for a minute when open interest did not move."),
            styles["normal"]))
        return story
    items = sorted(record.get("rows") or [],
                   key=lambda item: -abs(movers_tape._num(item.get("pct_oi")) or 0))
    rows = [[Paragraph(f"<b>{h}</b>", styles["small"])
             for h in ("symbol", "OI now", "OI prev", "change", "% change", "dir")]]
    for item in items:
        rows.append([
            Paragraph(escape(str(item.get("symbol"))), styles["small"]),
            Paragraph(escape(_oi_abs(item.get("oi"))), styles["small"]),
            Paragraph(escape(_oi_abs(item.get("prev_oi"))), styles["small"]),
            Paragraph(escape(_oi_abs(item.get("change_oi"), signed=True)), styles["small"]),
            Paragraph(escape(_pct(item.get("pct_oi"))), styles["small"]),
            Paragraph(escape(str(item.get("direction") or "-")), styles["small"]),
        ])
    table = Table(rows, colWidths=[80, 78, 78, 78, 62, 44], repeatRows=1)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                               ("TOPPADDING", (0, 0), (-1, -1), 1),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    story.append(table)
    return story


def _oi_section(facts, font, styles):
    """The change-in-open-interest part of the report.

    Same three questions the gainers/losers tape answers, asked of OI: how much
    of the day did we capture, who moved the most, and who persisted. OI% is the
    signed change since the previous close - the number NSE publishes - so it is
    shown as a signed percentage everywhere, never as a rank or a score.

    A bucket with no feed is printed with its reason rather than skipped: a
    silently missing OI minute looks identical to a quiet one, which is the exact
    confusion this tape exists to remove.
    """
    from reportlab.lib import colors
    from reportlab.platypus import PageBreak, Paragraph, Spacer, Table, TableStyle

    if not facts["recorded"]:
        # A whole page saying "nothing here" is noise, and there are two
        # different reasons for it: a date before the tape existed has no record
        # at all, while a covered day the feed could not fill is a failure. The
        # coverage page states whichever applies in one row; no section page.
        return []
    story = [PageBreak(), Paragraph("Change in open interest", styles["heading"])]

    coverage = [
        ["OI snapshots captured", f"{facts['recorded']} of {facts['expected']} (09:15-15:15)"],
        ["window", f"{facts['first'] or '-'} to {facts['last'] or '-'}"],
        ["usable snapshots", f"{facts['sources'].get(oi_tape.SOURCE_EXCHANGE, 0)}"],
        ["last snapshot", f"{len(facts['closing'])} symbols at {facts['last_at'] or '-'}"],
        ["rows logged", f"{facts['rows_seen']} symbol-readings"],
        ["missing buckets", f"{len(facts['missing'])}"
                            + (f" ({', '.join(facts['missing'][:8])}...)" if len(facts["missing"]) > 8
                               else (f" ({', '.join(facts['missing'])})" if facts["missing"] else ""))],
    ]
    body = [[Paragraph(escape(a), styles["small"]), Paragraph(escape(b), styles["small"])]
            for a, b in coverage]
    table = Table(body, colWidths=[130, 380])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                               ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
                               ("TOPPADDING", (0, 0), (-1, -1), 2),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    story += [table, Spacer(1, 8)]

    if facts["closing"]:
        story.append(Paragraph(
            escape(f"At {facts['last_at']}, the snapshot the report closes on. Signed % "
                   "change in open interest since the previous close."), styles["small"]))
        story.append(Spacer(1, 3))
        rows = [[Paragraph(f"<b>{h}</b>", styles["small"])
                 for h in ("symbol", "OI now", "OI prev", "change", "% change", "dir")]]
        for item in facts["closing"]:
            rows.append([
                Paragraph(escape(str(item.get("symbol"))), styles["small"]),
                Paragraph(escape(_oi_abs(item.get("oi"))), styles["small"]),
                Paragraph(escape(_oi_abs(item.get("prev_oi"))), styles["small"]),
                Paragraph(escape(_oi_abs(item.get("change_oi"), signed=True)), styles["small"]),
                Paragraph(escape(_pct(item.get("pct_oi"))), styles["small"]),
                Paragraph(escape({"rise": "rise", "fall": "fall"}.get(
                    str(item.get("direction")), "-")), styles["small"]),
            ])
        table = Table(rows, colWidths=[80, 78, 78, 78, 62, 44], repeatRows=1)
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                                   ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                                   ("TOPPADDING", (0, 0), (-1, -1), 1),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
        story += [table, Spacer(1, 8)]

    if facts["symbols"]:
        story.append(Paragraph(
            escape(f"{len(facts['symbols'])} symbols appeared on the OI page. Sorted by the "
                   "largest signed change seen, 'when' is the bucket it happened in; "
                   "'first'/'last' are the change carried on entry and on the final snapshot."),
            styles["small"]))
        story.append(Spacer(1, 3))
        rows = [[Paragraph(f"<b>{h}</b>", styles["small"])
                 for h in ("symbol", "snaps", "first", "last", "widest", "when", "dirs")]]
        for entry in facts["symbols"]:
            rows.append([
                Paragraph(escape(entry["symbol"]), styles["small"]),
                Paragraph(escape(str(entry["snapshots"])), styles["small"]),
                Paragraph(escape(_pct(entry["first_pct"])), styles["small"]),
                Paragraph(escape(_pct(entry["last_pct"])), styles["small"]),
                Paragraph(escape(_pct(entry["extreme"])), styles["small"]),
                Paragraph(escape(str(entry["extreme_t"] or "-")), styles["small"]),
                Paragraph(escape(f"{entry['rises']}r/{entry['falls']}f"), styles["small"]),
            ])
        table = Table(rows, colWidths=[92, 48, 66, 66, 66, 52, 60], repeatRows=1)
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                                   ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                                   ("TOPPADDING", (0, 0), (-1, -1), 1),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
        story.append(table)

    # Every bucket, with its reason when it has no data: the coverage page the
    # gainers/losers tape already has, so the two gaps can be read together.
    story += [Spacer(1, 10), Paragraph("Every five-minute OI bucket", styles["heading"])]
    lines = []
    for label in oi_tape.labels():
        record = next((r for r in facts["tape"] if r.get("t") == label), None)
        if record is None:
            lines.append(f"{label}  missing")
        elif record.get("status") == "OK":
            lines.append(f"{label}  {len(record.get('rows') or [])} rows"
                         + (f"  {_via_tag(record.get('via'))}" if record.get("via") else ""))
        else:
            reason = str(record.get("reason") or "")[:34]
            lines.append(f"{label}  {record.get('status')}" + (f"  {reason}" if reason else ""))
    columns = [lines[i:i + 20] for i in range(0, len(lines), 20)]
    if columns:
        data = [[Paragraph("<br/>".join(escape(x) for x in col), styles["small"])
                 for col in columns]]
        table = Table(data, colWidths=[130] * len(columns))
        table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                                   ("TOPPADDING", (0, 0), (-1, -1), 0),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
        story.append(table)
    return story


def _via_tag(via):
    """A two- or three-word tag for which transport/host answered.

    The full string is kept on the tape (`via`), but the bucket list is a
    four-column grid at 6pt: a 54-character URL wrapped every entry onto three
    lines and made the grid unreadable. The host and the transport are the only
    parts a reader acts on, so those are what it shows.
    """
    text = str(via or "")
    host = "nse.in" if "nseindia.in" in text else ("nse" if "nseindia.com" in text else "-")
    transport = "cffi" if "curl_cffi" in text else ("http" if "requests" in text else "")
    return f"{host}/{transport}" if transport else host


def _oi_abs(value, signed=False):
    number = movers_tape._num(value)
    if number is None:
        return "-"
    return f"{number:+,.0f}" if signed else f"{number:,.0f}"


def build(day, path=None, full=True, facts=None, oi=None):
    """Write the PDF for `day` from the tapes; returns the path.

    One document, two five-minute trails: the published gainers/losers lists
    (required - an empty gainers tape still produces a PDF saying so) and the
    change in open interest (`oi=`, defaulted from the OI tape beside it). They
    are sent together because they answer the same question about the same
    minute, and a reader comparing an alert's OI reading against the session
    needs both in one place.
    """
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import (PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    facts = facts or movers_tape.summary(day)
    oi = oi if oi is not None else oi_tape.summary(day)
    font = _font()
    normal = ParagraphStyle("normal", fontName=font, fontSize=8, leading=11, spaceAfter=3, wordWrap="CJK")
    small = ParagraphStyle("small", parent=normal, fontSize=6.5, leading=8.5)
    heading = ParagraphStyle("heading", parent=normal, fontSize=11, leading=14, spaceAfter=6,
                             textColor=colors.HexColor("#164e63"))
    title = ParagraphStyle("title", parent=heading, fontSize=16, leading=20, alignment=TA_CENTER)
    styles = dict(normal=normal, small=small, heading=heading, title=title)

    story = [Paragraph("NSE TOP GAINERS / LOSERS - FIVE-MINUTE TAPE", title),
             Paragraph(escape(str(day)) + " - IST, published lists (not fills)", normal),
             Spacer(1, 8)]

    coverage = _coverage_rows(facts, oi, day, movers_tape.coverage_line(facts))
    body = [[Paragraph(escape(a), small), Paragraph(escape(b), small)] for a, b in coverage]
    table = Table(body, colWidths=[110, 400])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                               ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
                               ("TOPPADDING", (0, 0), (-1, -1), 2),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    story += [Paragraph("Coverage", heading), table, Spacer(1, 8)]

    story.append(Paragraph("The close, by list", heading))
    if not facts["recorded"]:
        story.append(Paragraph("The tape is empty for this date - nothing to report.", normal))
    for cat in movers_tape.CATS:
        for side in movers_tape.LISTS:
            tag = facts["lists"][f"{cat}.{side}"]
            title_text = f"{cat} {side.upper()}"
            if tag.get("top_at"):
                title_text += f" - top {min(10, len(tag['top']))} at {tag['top_at']}"
            story.append(_list_table(tag["top"], font, title_text, limit=10))
            story.append(Spacer(1, 5))

    # ------------------------------------------------------- open interest
    story.extend(_oi_section(oi, font, styles))

    # ---------------------------------------------------------- persistence
    rows = []
    for tag, stat in facts["lists"].items():
        for entry in stat["symbols"].values():
            rows.append(dict(entry, tag=tag))
    merged = {}
    for row in rows:
        key = row["symbol"]
        entry = merged.setdefault(key, dict(symbol=key, tags=set(), snapshots=0, first=None,
                                            last=None, best_rank=None, first_change=None,
                                            last_change=None, extreme=None))
        entry["tags"].add(row["tag"])
        entry["snapshots"] += row["snapshots"]
        entry["first"] = min(filter(None, [entry["first"], row["first"]])) if (entry["first"] or row["first"]) else None
        entry["last"] = max(filter(None, [entry["last"], row["last"]])) if (entry["last"] or row["last"]) else None
        if row["best_rank"]:
            entry["best_rank"] = row["best_rank"] if entry["best_rank"] is None else min(entry["best_rank"], row["best_rank"])
        if row["first_change"] is not None and entry["first_change"] is None:
            entry["first_change"] = row["first_change"]
        if row["last_change"] is not None:
            entry["last_change"] = row["last_change"]
        if row["extreme"] is not None and (entry["extreme"] is None or abs(row["extreme"]) > abs(entry["extreme"])):
            entry["extreme"] = row["extreme"]
    ordered = sorted(merged.values(), key=lambda e: (-e["snapshots"], -(abs(e["extreme"] or 0))))

    if ordered:
        story.append(PageBreak())
        story.append(Paragraph("Persistence", heading))
        story.append(Paragraph(
            escape(f"{len(ordered)} symbols were on at least one published list. "
                   "Sorted by how many snapshots they held a place; 'best' is the highest "
                   "rank they reached, 'first'/'last' the change they carried on entry and exit."),
            small))
        story.append(Spacer(1, 4))
        data = [[Paragraph("<b>symbol</b>", styles["small"]), Paragraph("<b>lists</b>", styles["small"]),
                 Paragraph("<b>snaps</b>", styles["small"]), Paragraph("<b>first</b>", styles["small"]),
                 Paragraph("<b>last</b>", styles["small"]), Paragraph("<b>best</b>", styles["small"]),
                 Paragraph("<b>chg on</b>", styles["small"]), Paragraph("<b>chg off</b>", styles["small"]),
                 Paragraph("<b>peak</b>", styles["small"])]]
        tags_short = {"F&O.gainers": "F+", "F&O.losers": "F-", "ALL.gainers": "A+", "ALL.losers": "A-"}
        for entry in ordered:
            data.append([Paragraph(escape(entry["symbol"]), styles["small"]),
                         Paragraph(escape(" ".join(tags_short.get(t, t) for t in sorted(entry["tags"]))), styles["small"]),
                         Paragraph(escape(str(entry["snapshots"])), styles["small"]),
                         Paragraph(escape(str(entry["first"] or "-")), styles["small"]),
                         Paragraph(escape(str(entry["last"] or "-")), styles["small"]),
                         Paragraph(escape(str(entry["best_rank"] or "-")), styles["small"]),
                         Paragraph(escape(_pct(entry["first_change"])), styles["small"]),
                         Paragraph(escape(_pct(entry["last_change"])), styles["small"]),
                         Paragraph(escape(_pct(entry["extreme"])), styles["small"])])
        table = Table(data, colWidths=[62, 58, 40, 44, 44, 36, 56, 56, 56], repeatRows=1)
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                                   ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                                   ("TOPPADDING", (0, 0), (-1, -1), 1),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
        story.append(table)

    # ------------------------------------------------------------- coverage
    story.append(PageBreak())
    story.append(Paragraph("Every five-minute bucket", heading))
    lines = []
    for label in movers_tape.labels():
        record = next((r for r in facts["tape"] if r.get("t") == label), None)
        if record is None:
            lines.append(f"{label}  missing")
        elif record.get("status") == "OK":
            lines.append(f"{label}  {_label_source(record)}"
                         + (f"  stamp {record.get('nse_ts')}" if record.get("nse_ts") else ""))
        else:
            lines.append(f"{label}  {record.get('status')}")
    columns = [lines[i:i + 20] for i in range(0, len(lines), 20)]
    data = [[Paragraph("<br/>".join(escape(x) for x in col), styles["small"]) for col in columns]]
    table = Table(data, colWidths=[130] * len(columns))
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("TOPPADDING", (0, 0), (-1, -1), 0),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    story.append(table)

    # ----------------------------------------------------------- the tape
    if full:
        for record in facts["tape"]:
            story.append(PageBreak())
            story.extend(_snapshot_story(record, font, styles))
        # One page per OI bucket, in the same order, so the two trails can be
        # read side by side minute by minute.
        for record in oi["tape"]:
            story.append(PageBreak())
            story.extend(_oi_snapshot_story(record, font, styles))

    path = Path(path or report_path(day))
    path.parent.mkdir(parents=True, exist_ok=True)

    def footer(canvas, doc):
        canvas.setFont(font, 6.5)
        canvas.drawString(36, 18, f"NSE movers + OI tape {day} | published numbers, not fills")
        canvas.drawRightString(A4[0] - 36, 18, f"Page {doc.page}")

    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=36, rightMargin=36,
                      topMargin=34, bottomMargin=32,
                      title=f"NSE movers tape {day}", author="M16").build(
        story, onFirstPage=footer, onLaterPages=footer)
    return path


def deliver(day, sender=None):
    """Manual send (CLI): every configured target, no state ledger touched.

    The EOD path in `m16_runner.finish` has its own per-destination ledger and
    retries only what failed; this one exists for "send yesterday's report again".
    """
    import m16_runner
    if sender is None:
        import telegram_bot as ts_mod
        sender = ts_mod.send_document_to
    path = build(day)
    results = {}
    for token, chat in m16_runner.telegram_targets():
        key = m16_runner.target_id(token, chat)
        try:
            results[key] = bool(sender(token, chat, str(path), caption=CAPTION.format(day=day)))
        except Exception:
            results[key] = False
    return dict(ok=bool(results) and all(results.values()), path=str(path), ledger=results)


def main(argv):
    import argparse
    parser = argparse.ArgumentParser(description="EOD PDF for the NSE movers tape")
    parser.add_argument("--date", default=None)
    parser.add_argument("--no-full", action="store_true", help="skip the per-snapshot pages")
    parser.add_argument("--send", action="store_true", help="build and send to the configured bots")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    import movers_tape as tape_mod
    import oi_tape as oi_mod
    day = args.date or tape_mod.day_of()
    tape_mod.restore(day)
    oi_mod.restore(day)
    facts = tape_mod.summary(day)
    oi_facts = oi_mod.summary(day)
    print(f"movers tape {day}: {tape_mod.coverage_line(facts)}")
    print(f"OI tape {day}:     {oi_mod.coverage_line(oi_facts)}")
    if args.send:
        result = deliver(day)
        print(f"movers report {day}: {'sent' if result['ok'] else 'send failed'} -> {result['path']}")
        return 0 if result["ok"] else 1
    print(f"movers report {day}: "
          f"{build(day, args.out, full=not args.no_full, facts=facts, oi=oi_facts)}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
