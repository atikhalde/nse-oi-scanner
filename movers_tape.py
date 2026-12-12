"""The NSE top-gainers/losers tape: one snapshot every five minutes, 09:15-15:15.

M16 already reads the exchange's four published lists every five minutes — for the
entry gate and for the per-candle telemetry block. What this module adds is the
**day**, kept as a file instead of a per-process memory:

    {"t": "09:15", "at": "...09:15:07+05:30", "status": "OK", "source": "NSE",
     "nse_ts": "01-Dec-2026 09:15:00",
     "F&O": {"gainers": [{"rank": 1, "symbol": "POWERINDIA", "ltp": 32395.0, ...}, ...],
             "losers":  [...]},
     "ALL": {"gainers": [...], "losers": [...]}}

One line per five-minute bucket, wall-clock labelled (09:15, 09:20 ... 15:15 — 73
buckets), appended as the session runs and **committed** between handoffs as
`movers_tape_<date>.jsonl.gz` so a shift that spans several workflow runs still ends
the day with one file. `movers_report.py` turns that file into the EOD PDF.

Honesty rules, same as the gate:

* an exchange snapshot is recorded as `source: NSE` and the exchange's own stamp;
* the own-bars ranking is recorded as `source: own-bars` and never dressed up as
  the published list;
* a bucket with no usable list is recorded as `status: unavailable`/`stale` with
  its reason, so the report can show a gap instead of quietly skipping the minute.

Sampling is idempotent per bucket: the live loop may call `sample()` as often as it
likes (it does, every poll) and only the first call inside a five-minute bucket
writes. `M16_MOVERS_TAPE=0` turns the tape off.
"""
import gzip
import json
import os
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIRST = "09:15"
LAST = "15:15"          # the last bucket the user asked to see
BUCKET_MIN = 5
TOP = 10                # rows per list on the report's glance pages
LISTS = ("gainers", "losers")
CATS = ("F&O", "ALL")
SOURCE_EXCHANGE = "NSE"

_sampled = {}           # (day, label) -> True, so a poll storm costs one dict lookup


def enabled():
    """`M16_MOVERS_TAPE=0` stops the sampling (nothing else reads the tape live)."""
    return os.getenv("M16_MOVERS_TAPE", "1") != "0"


def now_ist():
    import m16_movers
    return m16_movers.now_ist()


def day_of(now=None):
    return (now or now_ist()).strftime("%Y-%m-%d")


def reports_dir():
    """Where the tape lives: `<state dir>/reports/M16`.

    Derived from the state file, like every other M16 document
    (`m16_runner.reports_dir`), so a test or a replay that redirects STATE
    redirects the tape with it. Falling back to ROOT keeps a `python
    movers_tape.py --summary` run from a bare checkout working, and keeps the
    long-standing patch seam in the tape tests.
    """
    try:
        import m16_runner
        return m16_runner.reports_dir()
    except Exception:                                # pragma: no cover - defensive
        return ROOT / "reports" / "M16"


def path(day):
    return reports_dir() / f"movers_tape_{day}.jsonl"


def packed_path(day):
    return reports_dir() / f"movers_tape_{day}.jsonl.gz"


def _minutes(hhmm):
    hh, mm = str(hhmm).split(":")[:2]
    return int(hh) * 60 + int(mm)


def bucket(now=None):
    """The wall-clock five-minute bucket a moment belongs to: 09:17 -> '09:15'."""
    now = now or now_ist()
    return f"{now.hour:02d}:{(now.minute // BUCKET_MIN) * BUCKET_MIN:02d}"


def in_window(label):
    return _minutes(FIRST) <= _minutes(label) <= _minutes(LAST)


def labels():
    """Every bucket from 09:15 to 15:15 inclusive — the report's denominator."""
    out, minute = [], _minutes(FIRST)
    while minute <= _minutes(LAST):
        out.append(f"{minute // 60:02d}:{minute % 60:02d}")
        minute += BUCKET_MIN
    return out


# ------------------------------------------------------------------ storage
def load(day):
    """The tape for a day, one record per bucket, sorted by bucket label.

    The plain file wins over the gzip twin for a duplicate bucket: the plain file
    is the one the running session appended to last.
    """
    rows = {}
    for source in (packed_path(day), path(day)):
        if not source.exists():
            continue
        try:
            text = (gzip.open(source, "rt", encoding="utf-8").read() if source.suffix == ".gz"
                    else source.read_text(encoding="utf-8"))
        except (OSError, EOFError, UnicodeDecodeError):
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            label = str(record.get("t") or "")
            if not label:
                continue
            rows[label] = record
    return [rows[label] for label in sorted(rows)]


def restore(day):
    """Unpack the committed gzip twin when the plain file is gone (new runner)."""
    plain, pack = path(day), packed_path(day)
    if plain.exists() or not pack.exists():
        return 0
    plain.parent.mkdir(parents=True, exist_ok=True)
    try:
        plain.write_bytes(gzip.decompress(pack.read_bytes()))
    except (OSError, EOFError):
        return 0
    return len(load(day))


def pack(day):
    """Write the gzip twin the repository keeps; the plain JSONL stays ignored."""
    plain, target = path(day), packed_path(day)
    if not plain.exists():
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(gzip.compress(plain.read_bytes(), mtime=0))
    return target


def append(day, record):
    plain = path(day)
    plain.parent.mkdir(parents=True, exist_ok=True)
    with plain.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n")
        handle.flush()
    return record


# ----------------------------------------------------------------- sampling
def record_from_block(block, label, at=None):
    """A tape line from an `m16_movers.block()` — already the four lists, compacted."""
    at = at or now_ist()
    out = dict(t=label, at=at.isoformat(), status=block.get("status") or "unavailable")
    for key in ("source", "nse_ts", "as_of", "age_seconds", "reason"):
        if block.get(key) is not None:
            out[key] = block[key]
    if out["status"] == "OK":
        for cat in CATS:
            out[cat] = {}
            for side in LISTS:
                rows = (block.get(cat) or {}).get(side) or []
                out[cat][side] = [row for row in rows if row.get("symbol")]
    return out


def sample(day=None, now=None, force=False, block=None):
    """Record this five-minute bucket once. Returns the record, or None.

    Cheap enough to call on every poll: outside the window, or in a bucket already
    written, it returns without touching the disk or the network.
    """
    if not enabled():
        return None
    at = now or now_ist()
    day = day or day_of(at)
    label = bucket(at)
    if not in_window(label):
        return None
    if not force and _sampled.get((day, label)):
        return None
    if not force and any(row.get("t") == label for row in load(day)):
        _sampled[(day, label)] = True
        return None
    if block is None:
        import m16_movers
        try:
            block = m16_movers.block(at)
        except Exception as exc:                     # pragma: no cover - defensive
            block = dict(status="error", reason=f"{type(exc).__name__}: {exc}"[:120])
    record = record_from_block(block, label, at)
    append(day, record)
    _sampled[(day, label)] = True
    return record


def from_telemetry(day):
    """Import a session's movers telemetry into the tape (the pre-tape archive).

    `telemetry_M16_<day>_movers.json` already carries what the exchange published at
    each recorded candle, so the 2026-12-01 report can exist even though the tape
    only started later. Returns how many buckets were written.
    """
    import m16_telemetry
    candidates = [reports_dir() / f"telemetry_M16_{day}_movers.json",
                  reports_dir() / f"telemetry_M16_{day}_movers.json.gz"]
    payload = None
    for candidate in candidates:
        if not candidate.exists():
            continue
        try:
            payload = (json.load(gzip.open(candidate, "rt", encoding="utf-8"))
                       if candidate.suffix == ".gz"
                       else json.loads(candidate.read_text(encoding="utf-8")))
        except (OSError, EOFError, json.JSONDecodeError):
            continue
        break
    if not payload:
        return 0
    written = 0
    for label, lists in sorted(((payload.get("lists") or {}).get("F&O", {}).get("gainers") or {}).items()):
        record = dict(t=label, at=f"{day}T{label}:00+05:30", status="OK",
                      source=SOURCE_EXCHANGE, origin="telemetry")
        for cat in CATS:
            record[cat] = {}
            for side in LISTS:
                rows = ((payload.get("lists") or {}).get(cat, {}).get(side) or {}).get(label) or []
                record[cat][side] = [row for row in rows if row.get("symbol")]
        append(day, record)
        written += 1
    return written


# ------------------------------------------------------------------ summary
def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def summary(day, tape=None):
    """Everything the PDF needs, computed once: coverage, extremes, persistence."""
    tape = load(day) if tape is None else sorted(tape, key=lambda row: str(row.get("t")))
    expected = labels()
    seen = {row.get("t") for row in tape}
    sources, statuses = {}, {}
    for row in tape:
        statuses[str(row.get("status"))] = statuses.get(str(row.get("status")), 0) + 1
        if row.get("status") == "OK":
            key = str(row.get("source") or SOURCE_EXCHANGE)
            sources[key] = sources.get(key, 0) + 1
    lists = {}
    for cat in CATS:
        for side in LISTS:
            tag = f"{cat}.{side}"
            stat = dict(snapshots=0, symbols={}, top=[], top_at=None)
            for row in tape:
                rows = ((row.get(cat) or {}).get(side) or []) if row.get("status") == "OK" else []
                if not rows:
                    continue
                stat["snapshots"] += 1
                # The exchange ranks 1 = biggest move, on both sides, so rank is the
                # order to keep. A list without ranks (own bars in an old archive)
                # falls back to the size of the move.
                ordered = sorted(rows, key=lambda r: (_num(r.get("rank")) is None,
                                                      _num(r.get("rank")) or 0,
                                                      -abs(_num(r.get("per_change")) or 0)))
                # `top` is the last snapshot that had a list: the closing picture.
                stat["top"] = [dict(item, t=row.get("t"), source=row.get("source"))
                               for item in ordered[:TOP]]
                stat["top_at"] = row.get("t")
                for item in ordered:
                    symbol = item.get("symbol")
                    entry = stat["symbols"].setdefault(symbol, dict(
                        symbol=symbol, snapshots=0, first=None, last=None, best_rank=None,
                        first_change=None, last_change=None, extreme=None, extreme_t=None))
                    entry["snapshots"] += 1
                    entry["first"] = entry["first"] or row.get("t")
                    entry["last"] = row.get("t")
                    rank, change = item.get("rank"), _num(item.get("per_change"))
                    if rank:
                        entry["best_rank"] = rank if entry["best_rank"] is None else min(entry["best_rank"], rank)
                    if change is not None:
                        if entry["first_change"] is None:
                            entry["first_change"] = change
                        entry["last_change"] = change
                        if entry["extreme"] is None or abs(change) > abs(entry["extreme"]):
                            entry["extreme"], entry["extreme_t"] = change, row.get("t")
            lists[tag] = stat
    return dict(date=day, expected=len(expected), missing=[t for t in expected if t not in seen],
                recorded=len(tape), sources=sources, statuses=statuses,
                first=tape[0].get("t") if tape else None,
                last=tape[-1].get("t") if tape else None,
                lists=lists, tape=tape)


def coverage_line(facts):
    """One line for the alert-free EOD caption and the PDF header."""
    return (f"{facts['recorded']}/{facts['expected']} five-minute snapshots "
            f"({facts['first'] or '-'} to {facts['last'] or '-'}); "
            f"{facts['sources'].get('NSE', 0)} from the exchange, "
            f"{facts['sources'].get('own-bars', 0)} from our own bars, "
            f"{len(facts['missing'])} missing")


def main(argv):
    import argparse
    parser = argparse.ArgumentParser(description="NSE top gainers/losers five-minute tape")
    parser.add_argument("--session", action="store_true", help="sample every five minutes until 15:16 IST")
    parser.add_argument("--once", action="store_true", help="sample this bucket now (cron/CI use)")
    parser.add_argument("--date", default=None, help="YYYY-MM-DD for --summary/--pack/--import")
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--pack", action="store_true", help="write the committed .gz twin")
    parser.add_argument("--restore", action="store_true", help="unpack the .gz twin into the plain file")
    parser.add_argument("--import-telemetry", action="store_true",
                        help="rebuild the tape from telemetry_M16_<date>_movers.json")
    args = parser.parse_args(argv)
    day = args.date or day_of()

    if args.restore:
        print(f"movers tape {day}: restored {restore(day)} bucket(s)")
        return 0
    if args.import_telemetry:
        print(f"movers tape {day}: imported {from_telemetry(day)} bucket(s) from telemetry")
        pack(day)
        return 0
    if args.pack:
        target = pack(day)
        print(f"movers tape {day}: packed {target if target else 'nothing (no plain file)'}")
        return 0
    if args.summary:
        facts = summary(day)
        print(f"movers tape {day}: {coverage_line(facts)}")
        print(f"  statuses: {facts['statuses']}")
        return 0
    if args.once:
        record = sample(day, force=True)
        print(f"movers tape {day}: {record.get('t') if record else 'nothing recorded'}"
              + (f" ({record.get('status')}, {record.get('source') or '-'})" if record else ""))
        pack(day)
        return 0
    if args.session:
        restore(day)
        print(f"movers tape {day}: sampling {FIRST}-{LAST} every {BUCKET_MIN} min")
        while True:
            now = now_ist()
            label = bucket(now)
            if _minutes(label) > _minutes(LAST):
                break
            sample(day, now)
            pack(day)
            time.sleep(max(5.0, 60.0 - now.second))
        facts = summary(day)
        print(f"movers tape {day}: done, {coverage_line(facts)}")
        pack(day)
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
