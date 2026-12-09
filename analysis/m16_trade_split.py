#!/usr/bin/env python3
"""Split one M16 audit report into "what happened after each entry" tables.

Input is the text of an M16 audit (pdftotext of audit_M16_<date>.pdf, or the
activity_M16_<date>.txt dump, which carries the same sections). Two CSVs are
written next to the audit:

  m16-<date>-observations.csv  one row per alert observation (audit section 7
                               joined with section 8's later-price record)
  m16-<date>-trades.csv        one row per entry candle (symbol/side/candle,
                               final confirmation preferred over RUNNING_BREAK)

Timing columns: `bos_set_at` is when the pre-breakout extreme that became the BOS
was printed (audit section 5), `bar` is the breakout candle (its 5-minute window
is the breakout window), `alert_sent` is when the final (confirming) alert left the
engine and `delay_min` = alert_sent - end of the breakout candle (negative =
detected intrabar, positive = after the candle closed). `first_sent` /
`first_kind` / `first_delay_min` describe the very first alert for that candle
(usually the provisional RUNNING_BREAK), which is when the tap actually fired.

`best`/`worst`/`last` come from the audit's own later-price record: the event
candle is excluded (no same-candle look-ahead), extrema are directional
(favourable / adverse), `last` is the final recorded candle of the day. No
fills, stops, targets or fees are implied.

`breakout_type` separates the three ways a signal can become an entry:
DIRECT_BOS_CONFIRMED (the final indicator label itself lands on a qualifying BOS
close), CLOSE_CONFIRMED (a pulled-back setup breaks its frozen BOS and closes
beyond it - `intrabar` marks the ones where a provisional RUNNING_BREAK was seen
inside the candle first) and CLOSE_ONLY (no intrabar cross was observed, the
entry exists only at the close).

Entries are CLOSE_CONFIRMED / DIRECT_BOS_CONFIRMED / CLOSE_ONLY. CLOSE_FAILED
is a risk update — the engine labels it "CANDLE CLOSE - BOS FAILED (not an
entry)" — so those rows stay in the file with is_entry=0 instead of vanishing.

Usage:
  python analysis/m16_trade_split.py activity_M16_2026-11-30.txt [outdir]
"""
from __future__ import annotations

import ast
import csv
import datetime as dt
import re
import sys
from pathlib import Path

FINAL = {"CLOSE_CONFIRMED", "CLOSE_FAILED", "CLOSE_ONLY", "DIRECT_BOS_CONFIRMED"}
BEHAVIOUR = re.compile(
    r"^(\S+) (\w+) at (\S+) ref ([\d.]+) \| later candles (\d+) \| "
    r"directional best ([+-][\d.]+)%, worst ([+-][\d.]+)%, last ([+-][\d.]+)%")
OBS_COLS = ["symbol", "group", "side", "bar", "bar_end", "kind", "observed", "delay_min",
            "price", "bos", "bos_set_at", "live", "late", "duplicate_of", "sector", "score",
            "status", "n", "best", "worst", "last"]
TRADE_COLS = ["symbol", "group", "side", "bar", "bar_end", "bos", "bos_set_at", "kind", "kinds",
              "breakout_type", "intrabar",
              "late", "price", "observed", "delay_min", "first_sent", "first_kind", "first_delay_min",
              "best", "worst", "last", "is_entry", "label", "sector", "live", "dup", "stop_dist", "n"]
SETUP = re.compile(
    r"SETUP (?P<sym>[^:\s]+):(?P<seed>\S+?):(?P<code>\d+)\n.*?\nPhase .*?\n"
    r"Anchor .*?; extreme (?P<ext>[\d.]+|None) at (?P<ext_at>\S+); BOS (?P<bos>[\d.]+|None)")


def _sections(text):
    a = "\n7. Running / closing alert observations"
    b = "\n8. Later price behavior"
    c = "\n9. Bot delivery"
    if c not in text:
        # Newer audits insert a movers section before delivery.
        import re as _re
        m = _re.search(r"\n9\. ", text[text.index(b):])
        if not m:
            raise SystemExit("no section 9 after section 8 - unexpected audit layout")
        c = text[text.index(b) + m.start():text.index(b) + m.end() + 40]
    return text[text.index(a):text.index(b)], text[text.index(b):text.index(c)]


def _observations(block):
    out, cur = [], []
    for line in block.splitlines():
        if line.startswith("{'bar'"):
            if cur:
                out.append(ast.literal_eval("\n".join(cur)))
            cur = [line]
        elif cur:
            cur.append(line)
    if cur:
        out.append(ast.literal_eval("\n".join(cur)))
    return out


def _bos_set_times(block):
    """{(symbol, bos level): time the pre-breakout extreme was printed}."""
    out = {}
    for m in SETUP.finditer(block):
        if m.group("bos") == "None":
            continue
        out[(m.group("sym"), round(float(m.group("bos")), 2))] = m.group("ext_at")[11:16]
    return out


def _later_prices(block):
    out = {}
    for line in block.splitlines():
        m = BEHAVIOUR.match(line.strip())
        if m:
            out[(m.group(1), m.group(2), m.group(3))] = dict(
                n=int(m.group(5)), ref=float(m.group(4)), best=float(m.group(6)),
                worst=float(m.group(7)), last=float(m.group(8)))
    return out


BREAKOUT_TYPE = {"DIRECT_BOS_CONFIRMED": "direct BOS",
                 "CLOSE_CONFIRMED": "BOS close confirmed",
                 "CLOSE_ONLY": "BOS close-only",
                 "CLOSE_FAILED": "BOS close failed (not an entry)"}


def _label(row):
    if not row["is_entry"]:
        return "failed candle"
    if row["best"] >= 1.0 and row["last"] >= 0.5:
        return "held"
    if row["best"] >= 0.5 and row["last"] < 0:
        return "gave back"
    if row["best"] < 0.5 and row["worst"] <= -1:
        return "bled"
    if row["best"] < 0.5:
        return "no follow-through"
    return "mixed"


def build(audit_path, fno_path):
    fno = {r["symbol"].strip().upper() for r in csv.DictReader(fno_path.open())}
    text = Path(audit_path).read_text(encoding="utf-8", errors="replace")
    sec7, sec8 = _sections(text)
    sec5 = text[text.index("\n5. Every tracked setup"):text.index("\n6. Phase-change timeline")]
    bos_set = _bos_set_times(sec5)
    obs, beh = _observations(sec7), _later_prices(sec8)
    if len(obs) != len(beh):
        raise SystemExit(f"section 7 has {len(obs)} observations, section 8 has {len(beh)}")

    observations, by_key = [], {}
    for o in obs:
        b = beh[(o["symbol"], o["kind"], o["bar"])]
        gate = o.get("sector_gate") or {}
        bar_at = dt.datetime.strptime(o["bar"][:16], "%Y-%m-%dT%H:%M")
        sent_at = dt.datetime.strptime(o["observed"][:19], "%Y-%m-%dT%H:%M:%S")
        row = dict(symbol=o["symbol"], group="F&O" if o["symbol"] in fno else "NON-F&O",
                   side=o["side"], bar=o["bar"][11:16], kind=o["kind"],
                   bar_end=(bar_at + dt.timedelta(minutes=5)).strftime("%H:%M"),
                   delay_min=round((sent_at - bar_at - dt.timedelta(minutes=5)).total_seconds() / 60, 1),
                   observed=o["observed"][11:19], price=round(o["price"], 4), bos=o.get("bos"),
                   bos_set_at=bos_set.get((o["symbol"], round(o["bos"], 2)) if o.get("bos") else None),
                   live=bool(o.get("live")), late=bool(o.get("late")),
                   duplicate_of=o.get("duplicate_of") or "",
                   sector=gate.get("sector"), score=gate.get("score"), status=gate.get("status"),
                   n=b["n"], best=b["best"], worst=b["worst"], last=b["last"])
        observations.append(row)
        by_key.setdefault((row["symbol"], row["side"], row["bar"]), []).append(row)

    trades = []
    for rs in by_key.values():
        finals = [r for r in rs if r["kind"] in FINAL]
        pick = dict(finals[0] if finals else rs[0])
        pick["kinds"] = "+".join(r["kind"] for r in rs)
        pick["is_entry"] = int(pick["kind"] != "CLOSE_FAILED")
        pick["dup"] = pick["duplicate_of"]
        first = min(rs, key=lambda r: r["observed"])
        pick["first_sent"] = first["observed"]
        pick["first_kind"] = first["kind"]
        pick["first_delay_min"] = first["delay_min"]
        pick["stop_dist"] = (round((pick["price"] - pick["bos"]) / pick["bos"] * 100, 3)
                             if pick.get("bos") else "")
        pick["breakout_type"] = BREAKOUT_TYPE.get(pick["kind"], pick["kind"])
        pick["intrabar"] = int(any(r["kind"] == "RUNNING_BREAK" for r in rs))
        pick["label"] = _label(pick)
        trades.append(pick)
    observations.sort(key=lambda r: (r["bar"], r["symbol"], r["kind"]))
    trades.sort(key=lambda r: (not r["is_entry"], r["group"], r["bar"], r["symbol"]))
    return observations, trades


def main(argv):
    audit = Path(argv[1])
    outdir = Path(argv[2]) if len(argv) > 2 else audit.parent
    fno_path = Path(__file__).resolve().parent.parent / "fno_universe.csv"
    date = re.search(r"(\d{4}-\d{2}-\d{2})", audit.name)
    date = date.group(1) if date else "unknown"
    observations, trades = build(audit, fno_path)
    outdir.mkdir(parents=True, exist_ok=True)
    for name, cols, rows in ((f"m16-{date}-observations.csv", OBS_COLS, observations),
                             (f"m16-{date}-trades.csv", TRADE_COLS, trades)):
        with (outdir / name).open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
    entries = sum(r["is_entry"] for r in trades)
    print(f"{date}: {len(observations)} observations -> {len(trades)} entry candles "
          f"({entries} entries + {len(trades) - entries} CLOSE_FAILED) in {outdir}")


if __name__ == "__main__":
    main(sys.argv)
