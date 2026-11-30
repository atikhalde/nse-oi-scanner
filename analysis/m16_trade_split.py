#!/usr/bin/env python3
"""Split one M16 audit report into "what happened after each entry" tables.

Input is the text of an M16 audit (pdftotext of audit_M16_<date>.pdf, or the
activity_M16_<date>.txt dump, which carries the same sections). Two CSVs are
written next to the audit:

  m16-<date>-observations.csv  one row per alert observation (audit section 7
                               joined with section 8's later-price record)
  m16-<date>-trades.csv        one row per entry candle (symbol/side/candle,
                               final confirmation preferred over RUNNING_BREAK)

`best`/`worst`/`last` come from the audit's own later-price record: the event
candle is excluded (no same-candle look-ahead), extrema are directional
(favourable / adverse), `last` is the final recorded candle of the day. No
fills, stops, targets or fees are implied.

Entries are CLOSE_CONFIRMED / DIRECT_BOS_CONFIRMED / CLOSE_ONLY. CLOSE_FAILED
is a risk update — the engine labels it "CANDLE CLOSE - BOS FAILED (not an
entry)" — so those rows stay in the file with is_entry=0 instead of vanishing.

Usage:
  python analysis/m16_trade_split.py activity_M16_2026-11-30.txt [outdir]
"""
from __future__ import annotations

import ast
import csv
import re
import sys
from pathlib import Path

FINAL = {"CLOSE_CONFIRMED", "CLOSE_FAILED", "CLOSE_ONLY", "DIRECT_BOS_CONFIRMED"}
BEHAVIOUR = re.compile(
    r"^(\S+) (\w+) at (\S+) ref ([\d.]+) \| later candles (\d+) \| "
    r"directional best ([+-][\d.]+)%, worst ([+-][\d.]+)%, last ([+-][\d.]+)%")
OBS_COLS = ["symbol", "group", "side", "bar", "kind", "observed", "price", "bos",
            "live", "late", "duplicate_of", "sector", "score", "status", "n",
            "best", "worst", "last"]
TRADE_COLS = ["symbol", "group", "side", "bar", "kind", "kinds", "late", "price", "bos",
              "best", "worst", "last", "is_entry", "label", "sector", "live", "dup",
              "stop_dist", "n"]


def _sections(text):
    a = "\n7. Running / closing alert observations"
    b = "\n8. Later price behavior"
    c = "\n9. Bot delivery"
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


def _later_prices(block):
    out = {}
    for line in block.splitlines():
        m = BEHAVIOUR.match(line.strip())
        if m:
            out[(m.group(1), m.group(2), m.group(3))] = dict(
                n=int(m.group(5)), ref=float(m.group(4)), best=float(m.group(6)),
                worst=float(m.group(7)), last=float(m.group(8)))
    return out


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
    sec7, sec8 = _sections(Path(audit_path).read_text(encoding="utf-8", errors="replace"))
    obs, beh = _observations(sec7), _later_prices(sec8)
    if len(obs) != len(beh):
        raise SystemExit(f"section 7 has {len(obs)} observations, section 8 has {len(beh)}")

    observations, by_key = [], {}
    for o in obs:
        b = beh[(o["symbol"], o["kind"], o["bar"])]
        gate = o.get("sector_gate") or {}
        row = dict(symbol=o["symbol"], group="F&O" if o["symbol"] in fno else "NON-F&O",
                   side=o["side"], bar=o["bar"][11:16], kind=o["kind"],
                   observed=o["observed"][11:19], price=round(o["price"], 4), bos=o.get("bos"),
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
        pick["stop_dist"] = (round((pick["price"] - pick["bos"]) / pick["bos"] * 100, 3)
                             if pick.get("bos") else "")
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
