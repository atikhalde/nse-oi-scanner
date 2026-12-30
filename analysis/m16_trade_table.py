#!/usr/bin/env python3
"""The day's trade list, cut to the locked 361-name universe.

    python analysis/m16_trade_table.py 2026-11-30                 # chronological
    python analysis/m16_trade_table.py 2026-11-30 --sort best     # best excursion first
    python analysis/m16_trade_table.py 2026-11-30 --sort close    # by close
    python analysis/m16_trade_table.py 2026-11-30 --csv /tmp/new/m16-2026-11-30-trades.csv
    python analysis/m16_trade_table.py 2026-11-30 --state state16.json   # + sector score/rank

Reads the day's audit split (`analysis/m16-<date>-trades.csv`, produced by
`analysis/m16_trade_split.py activity_M16_<date>.txt`) and prints one row per
entry candle, F&O and non-F&O apart, with the columns the desk reads:

    symbol | grp | side | type | BOS level | entry | vs BOS | breakout |
    first alert (delay) | best | worst | close

Anything that is no longer in the locked universe (m16_verify_universe.py: 224 F&O
+ 137 extras) is listed at the bottom as excluded - a live run today would not
have scanned it, so it must not sit in the list.

`--state` joins the day's real M6 sector boards (`state16.json`) and prints the score
and rank the alert carried: the board that closed with the alert candle, `persist_bull`
for a BUY / `persist_bear` for a SELL, ranked against every sector on that board. `15m`
is that score's change over the previous three boards and `>70` is the board breadth, the
two numbers the alert itself prints.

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
import json
import pathlib
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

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
BOARD_KEY = {"BUY": "persist_bull", "SELL": "persist_bear"}
SLOPE_BARS = 3           # m16_sector.SCORE_SLOPE_BARS: 15 minutes of 5m boards


def boards_from(path):
    """The day's sector boards, earliest first."""
    state = json.loads(Path(path).read_text())
    return sorted(state.get("sector_snapshots", []), key=lambda s: str(s["close"]))


_UNIVERSE_READY = []


def sector_map():
    """SECTOR_OF including the extras, exactly as the live runner had it."""
    import m6_runner as shared
    if not _UNIVERSE_READY:
        import m16_runner as R
        R.install_extra_universe()
        _UNIVERSE_READY.append(True)
    return shared.SECTOR_OF


def sector_at(boards, symbol, side, as_of):
    """Score, rank, 15-minute slope and breadth at the moment the alert left.

    `as_of` is the alert time: the board M16 annotates is the one that closed at
    that time's 5-minute floor (`m16_sector.decision`), which for a close-confirmed
    alert is the alert candle itself and for an intrabar running break is the
    candle before it - exactly what the live alert carried.
    """
    sector = sector_map().get(symbol)
    if not sector:
        return dict(sector="?", score=None, rank=None, of=None, slope=None, breadth=None, board=None)
    key = BOARD_KEY[side]
    now = pd.Timestamp(f"{as_of}").tz_localize(None)
    # m16_sector.decision(): only boards already observed when the alert left.
    usable = [b for b in boards
              if pd.Timestamp(str(b.get("observed", b["close"]))).tz_localize(None) <= now]
    if not usable:
        return dict(sector=sector, score=None, rank=None, of=None, slope=None, breadth=None, board=None)
    snap = usable[-1]
    metrics = snap.get("sectors", {}).get(sector)
    if not metrics or key not in metrics:
        return dict(sector=sector, score=None, rank=None, of=None, slope=None, breadth=None,
                    board=str(snap["close"])[11:16])
    score = float(metrics[key])
    # Same ordering rule as m16_sector._context: score only, stable on the board's own order.
    ranked = sorted(snap["sectors"], key=lambda s: -float(snap["sectors"][s].get(key, 0.)))
    prior = None
    for older in reversed(usable):
        if pd.Timestamp(str(older["close"])).tz_localize(None) <= pd.Timestamp(str(snap["close"])).tz_localize(None) - pd.Timedelta(minutes=5 * SLOPE_BARS):
            prior = older
            break
    slope = None
    if prior and sector in prior.get("sectors", {}) and key in prior["sectors"][sector]:
        slope = round(score - float(prior["sectors"][sector][key]), 2)
    breadth = sum(1 for s in snap["sectors"] if float(snap["sectors"][s].get(key, 0.)) > 70)
    return dict(sector=sector, score=score, rank=ranked.index(sector) + 1, of=len(ranked),
                slope=slope, breadth=breadth, board=str(snap["close"])[11:16])


HEAD = ("| symbol | grp | side | type | BOS level | entry | vs BOS | breakout | "
        "first alert (delay) | best | worst | close |")
SEP = "|---|---|---|---|---|---|---|---|---|---|---|---|"
BOARD_HEAD = ("| symbol | grp | side | type | BOS level | entry | vs BOS | breakout | "
              "first alert (delay) | sector | score | rank | 15m | >70 | best | worst | close |")
BOARD_SEP = "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"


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


def sector_summary(entries):
    """What the board said at each alert, and how those trades ended."""
    have = [r for r in entries if r.get("board", {}).get("score") is not None]
    if not have:
        return ["### Sector board at the alert", "", "No board snapshot covered these alerts.", ""]
    lines = ["### Sector board at the alert", ""]
    gate = [r for r in have if r["board"]["score"] > 70 and r["board"]["rank"] <= 3]
    strong = [r for r in have if r["board"]["score"] > 70]
    lines += [f"* board known for **{len(have)}/{len(entries)}** alerts; "
              f"score > 70 **{len(strong)}**, of those top-3 rank **{len(gate)}** (the old gate's rule)."]
    for name, group in (("all", have), ("gate pass", gate)):
        if not group:
            continue
        lines += [f"* {name}: {len(group)} trades, median close "
                  f"**{pd.Series([r['last'] for r in group]).median():+.2f}%**, "
                  f"green {sum(1 for r in group if r['last'] > 0)}/{len(group)}."]
    buckets = [("<40", lambda s: s < 40), ("40-60", lambda s: 40 <= s < 60),
               ("60-70", lambda s: 60 <= s < 70), (">70", lambda s: s >= 70)]
    lines += ["", "| score at alert | trades | median close | green |", "|---|---|---|---|"]
    for label, test in buckets:
        group = [r for r in have if test(r["board"]["score"])]
        if not group:
            lines.append(f"| {label} | 0 | - | - |")
            continue
        lines.append(f"| {label} | {len(group)} | {pd.Series([r['last'] for r in group]).median():+.2f}% | "
                     f"{sum(1 for r in group if r['last'] > 0)}/{len(group)} |")
    lines += ["", "| rank at alert | trades | median close | green |", "|---|---|---|---|"]
    for label, test in (("top-3", lambda k: k <= 3), ("4-10", lambda k: 4 <= k <= 10), ("11+", lambda k: k > 10)):
        group = [r for r in have if test(r["board"]["rank"])]
        if not group:
            lines.append(f"| {label} | 0 | - | - |")
            continue
        lines.append(f"| {label} | {len(group)} | {pd.Series([r['last'] for r in group]).median():+.2f}% | "
                     f"{sum(1 for r in group if r['last'] > 0)}/{len(group)} |")
    rising = [r for r in have if (r["board"]["slope"] or 0) > 0]
    falling = [r for r in have if (r["board"]["slope"] or 0) < 0]
    if rising or falling:
        lines += ["", "| score 15m | trades | median close | green |", "|---|---|---|---|"]
        for label, group in (("rising", rising), ("flat", [r for r in have if not r["board"]["slope"]]),
                             ("falling", falling)):
            if not group:
                continue
            lines.append(f"| {label} | {len(group)} | {pd.Series([r['last'] for r in group]).median():+.2f}% | "
                         f"{sum(1 for r in group if r['last'] > 0)}/{len(group)} |")
    lines.append("")
    return lines


def order(day, r):
    return (clock(day, r["bar"]), r["symbol"], r["side"])


def render(day, rows, fno, extras, sort="time", tag="", boards=None):
    if sort not in SORTS:
        raise SystemExit(f"unknown sort {sort!r}; pick one of {', '.join(SORTS)}")
    label, keyf = SORTS[sort]
    universe = fno | extras
    entries = sorted([r for r in rows if r["is_entry"] and r["symbol"] in universe],
                     key=lambda r: (keyf(r), order(day, r)))
    dropped = sorted([r for r in rows if r["is_entry"] and r["symbol"] not in universe], key=lambda r: order(day, r))
    non_entry = [r for r in rows if not r["is_entry"]]

    out = [f"# M16 trade list - {day} - locked universe {len(fno)+len(extras)} = {len(fno)} F&O + {len(extras)} non-F&O", ""]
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
        out += [BOARD_HEAD, BOARD_SEP] if boards is not None else [HEAD, SEP]
        for r in block:
            delay = r["first_delay_min"]
            alert = f"{r['first_sent']} {KIND.get(r['first_kind'], r['first_kind'])}"
            if pd.notna(delay):
                alert += f" ({delay:+g}m)"
            cells = [f"**{r['symbol']}**", GRP.get(r["group"], r["group"]), r["side"], r["breakout_type"],
                     f"{r['bos']:,.2f}", f"{r['price']:,.2f}",
                     "n/a" if pd.isna(r["vs_bos"]) else f"{r['vs_bos']:+.2f}%",
                     f"{r['bar']}-{r['bar_end']}", alert]
            if boards is not None:
                sent = r.get("first_sent") or f"{r['bar_end']}:00"
                board = sector_at(boards, r["symbol"], r["side"], f"{day} {sent}")
                r["board"] = board
                cells += [board["sector"],
                          "n/a" if board["score"] is None else f"{board['score']:.0f}",
                          "n/a" if board["rank"] is None else f"{board['rank']}/{board['of']}",
                          "n/a" if board["slope"] is None else f"{board['slope']:+.1f}",
                          "n/a" if board["breadth"] is None else str(board["breadth"])]
            cells += [f"{r['best']:+.2f}%", f"{r['worst']:+.2f}%", f"{r['last']:+.2f}%"]
            out.append("| " + " | ".join(cells) + " |")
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
        out += [f"### Excluded - no longer in the locked {len(fno)+len(extras)}", ""]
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

    if boards is not None and entries:
        out += sector_summary(entries)

    out += ["`best`/`worst`/`close` are directional extrema and the last recorded close after the entry",
            "candle (event candle excluded) - raw excursions, not a P&L. `first alert` is the first alert the",
            "tap fired for that candle: RB running break, CC close confirmed, DB direct BOS, CO close only.",
            ""]
    md = "\n".join(out)
    suffix = "" if sort == "time" else f"-by-{sort}"
    suffix += f"-{tag}" if tag else ""
    (ROOT / "analysis" / f"m16-{day}-day-trades-{len(fno)+len(extras)}{suffix}.md").write_text(md, encoding="utf-8")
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
    state_path = None
    for i, a in enumerate(argv):
        if a == "--state" and i + 1 < len(argv):
            state_path = argv[i + 1]
        elif a.startswith("--state="):
            state_path = a.split("=", 1)[1]
    fno, extras, _ = locked()
    rows = load(day, csv_path)
    boards = boards_from(state_path) if state_path else None
    print(render(day, rows, fno, extras, sort, tag, boards))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
