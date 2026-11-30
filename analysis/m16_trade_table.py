#!/usr/bin/env python3
"""The day's trade list, cut to the locked 349-name universe.

    python analysis/m16_trade_table.py 2026-11-30                 # chronological
    python analysis/m16_trade_table.py 2026-11-30 --sort best     # best excursion first
    python analysis/m16_trade_table.py 2026-11-30 --sort close    # by close
    python analysis/m16_trade_table.py 2026-11-30 --csv /tmp/new/m16-2026-11-30-trades.csv

Reads the day's audit split (`analysis/m16-<date>-trades.csv`, produced by
`analysis/m16_trade_split.py activity_M16_<date>.txt`) and prints one row per
entry candle, F&O and non-F&O apart, with the columns the desk reads:

    symbol | grp | side | type | BOS level | entry | vs BOS | breakout |
    first alert (delay) | best | worst | close

Anything that is no longer in the locked universe (m16_verify_universe.py: 210 F&O
+ 139 extras) is listed at the bottom as excluded - a live run today would not
have scanned it, so it must not sit in the list.

`vs BOS` = how far the entry price sits beyond its frozen BOS, signed by side.
`breakout` = the 5-minute candle that broke the level. `first alert` = the first
alert the engine fired for that candle (RB running break, CC close confirmed, DB
direct BOS, CO close only) with its delay to the end of the breakout candle - the
tap latency, not a fill. `best`/`worst`/`close` are directional extrema and the
last recorded close after the event candle (event candle excluded), straight from
the audit's later-price record: excursions, never a P&L.
"""
from __future__ import annotations

import csv
import importlib.util
import pathlib
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent

SORTS = {
    "time": ("chronological by breakout candle", lambda r: int(r["bar"].replace(":", ""))),
    "best": ("best excursion, highest first", lambda r: (-r["best"], -r["last"])),
    "close": ("close, highest first", lambda r: (-r["last"], -r["best"])),
    "worst": ("worst excursion, least damage first", lambda r: (-r["worst"], -r["best"])),
    "vs_bos": ("furthest past its BOS first", lambda r: (-r["vs_bos"], r["symbol"])),
}
KIND = {"RUNNING_BREAK": "RB", "CLOSE_CONFIRMED": "CC", "DIRECT_BOS_CONFIRMED": "DB",
        "CLOSE_ONLY": "CO", "CLOSE_FAILED": "CF"}
GRP = {"F&O": "F&O", "NON-F&O": "N-F&O"}
HEAD = ("| symbol | grp | side | type | BOS level | entry | vs BOS | breakout | "
        "first alert (delay) | best | worst | close |")
SEP = "|---|---|---|---|---|---|---|---|---|---|---|---|"


def locked():
    """The locked universe, straight from the verifier so the cut can never drift."""
    spec = importlib.util.spec_from_file_location(
        "m16_verify_universe", str(ROOT / "analysis" / "m16_verify_universe.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fno = set(mod.fno_symbols())
    extras = {sym for sym, _ in mod.extra_rows()}
    return fno, extras, mod


def load(day, csv_path=None):
    path = pathlib.Path(csv_path) if csv_path else ROOT / "analysis" / f"m16-{day}-trades.csv"
    if not path.exists():
        raise SystemExit(f"missing {path.relative_to(ROOT)} - run "
                         f"`python analysis/m16_trade_split.py activity_M16_{day}.txt analysis` first")
    rows = list(csv.DictReader(path.open()))
    for r in rows:
        for k in ("price", "bos", "best", "worst", "last", "first_delay_min", "delay_min", "stop_dist"):
            r[k] = float(r[k]) if r[k] not in ("", None) else float("nan")
        sign = 1 if r["side"] == "BUY" else -1
        r["vs_bos"] = sign * (r["price"] / r["bos"] - 1) * 100 if r["bos"] else float("nan")
        r["is_entry"] = r["is_entry"] == "1"
    return rows


def clock(day, hhmm):
    return datetime.strptime(f"{day} {hhmm}", "%Y-%m-%d %H:%M")


def order(day, r):
    return (clock(day, r["bar"]), r["symbol"], r["side"])


def render(day, rows, fno, extras, sort="time", tag=""):
    if sort not in SORTS:
        raise SystemExit(f"unknown sort {sort!r}; pick one of {', '.join(SORTS)}")
    label, keyf = SORTS[sort]
    universe = fno | extras
    entries = sorted([r for r in rows if r["is_entry"] and r["symbol"] in universe],
                     key=lambda r: (keyf(r), order(day, r)))
    dropped = sorted([r for r in rows if r["is_entry"] and r["symbol"] not in universe], key=lambda r: order(day, r))
    non_entry = [r for r in rows if not r["is_entry"]]

    out = [f"# M16 trade list - {day} - locked universe 349 = 210 F&O + 139 non-F&O", ""]
    lead = "Chronological by breakout candle" if sort == "time" else f"Sorted {label}"
    out += [f"{len(entries)} entries: {sum(1 for r in entries if r['symbol'] in fno)} F&O / "
            f"{sum(1 for r in entries if r['symbol'] in extras)} non-F&O. {lead} "
            f"(each group separately, never interleaved).", ""]
    for title, want in (("## F&O", True), ("## Non-F&O", False)):
        block = [r for r in entries if (r["symbol"] in fno) == want]
        out += [f"{title} - {len(block)} entries", ""]
        if not block:
            out += ["No entry.", ""]
            continue
        out += [HEAD, SEP]
        for r in block:
            delay = r["first_delay_min"]
            alert = f"{r['first_sent']} {KIND.get(r['first_kind'], r['first_kind'])}"
            if pd.notna(delay):
                alert += f" ({delay:+g}m)"
            out.append("| " + " | ".join([
                f"**{r['symbol']}**", GRP.get(r["group"], r["group"]), r["side"], r["breakout_type"],
                f"{r['bos']:,.2f}", f"{r['price']:,.2f}",
                "n/a" if pd.isna(r["vs_bos"]) else f"{r['vs_bos']:+.2f}%",
                f"{r['bar']}-{r['bar_end']}", alert,
                f"{r['best']:+.2f}%", f"{r['worst']:+.2f}%", f"{r['last']:+.2f}%",
            ]) + " |")
        out.append("")

    if entries:
        green = [r for r in entries if r["last"] > 0]
        vs = pd.Series([r["vs_bos"] for r in entries]).median()
        types = pd.Series([r["breakout_type"] for r in entries]).value_counts()
        out += ["### Summary", ""]
        out += [f"* **{len(entries)} entries** - {len(green)} green / {len(entries) - len(green)} red by close; "
                f"median entry **{vs:+.2f}%** past its BOS."]
        out += ["* types: " + ", ".join(f"{k} {v}" for k, v in types.items()) + "."]
        best = sorted(entries, key=lambda r: -r["last"])[:3]
        worst = sorted(entries, key=lambda r: r["last"])[:3]
        out += ["* best close: " + ", ".join(f"{r['symbol']} {r['last']:+.2f}%" for r in best) + "."]
        out += ["* worst close: " + ", ".join(f"{r['symbol']} {r['last']:+.2f}%" for r in worst) + "."]
        held = sum(1 for r in entries if r["last"] > 0)
        out += [f"* held green to the close: {held}/{len(entries)} ({held / len(entries):.0%}).", ""]

    if dropped:
        out += ["### Excluded - no longer in the locked 349", ""]
        for r in dropped:
            out += [f"* **{r['symbol']}** ({r['group']}, {r.get('sector', '?')}) {r['side']} "
                    f"{r['bar']} {r['breakout_type']}, close {r['last']:+.2f}% - dropped from the "
                    f"universe after this session (2.5% range floor), so it is not in today's list."]
        out.append("")
    if non_entry:
        names = sorted({r["symbol"] for r in non_entry})
        out += [f"### Not entries ({len(non_entry)} CLOSE_FAILED risk updates)", "",
                "BOS failed at the close - labelled \"not an entry\" by the engine and kept out of the list: "
                + ", ".join(f"**{s}**" for s in names) + ".", ""]

    out += ["`best`/`worst`/`close` are directional extrema and the last recorded close after the entry",
            "candle (event candle excluded) - raw excursions, not a P&L. `first alert` is the first alert the",
            "tap fired for that candle: RB running break, CC close confirmed, DB direct BOS, CO close only.",
            ""]
    md = "\n".join(out)
    suffix = "" if sort == "time" else f"-by-{sort}"
    suffix += f"-{tag}" if tag else ""
    (ROOT / "analysis" / f"m16-{day}-day-trades-349{suffix}.md").write_text(md, encoding="utf-8")
    return md


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    day = args[0] if args else "2026-11-30"
    sort = "time"
    for i, a in enumerate(argv):
        if a == "--sort" and i + 1 < len(argv):
            sort = argv[i + 1]
        elif a.startswith("--sort="):
            sort = a.split("=", 1)[1]
    csv_path = None
    for i, a in enumerate(argv):
        if a == "--csv" and i + 1 < len(argv):
            csv_path = argv[i + 1]
        elif a.startswith("--csv="):
            csv_path = a.split("=", 1)[1]
    tag = ""
    for i, a in enumerate(argv):
        if a == "--tag" and i + 1 < len(argv):
            tag = argv[i + 1]
        elif a.startswith("--tag="):
            tag = a.split("=", 1)[1]
    fno, extras, _ = locked()
    rows = load(day, csv_path)
    print(render(day, rows, fno, extras, sort, tag))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
