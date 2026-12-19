"""The NSE change-in-open-interest tape: one snapshot every five minutes, 09:15-15:15.

M16 already reads NSE's OI-spurts page for the entry context — once a minute, for
the symbols it scans, and the reading is gone as soon as the alert is sent. What
this module adds is the **day**, kept as a file, exactly the way `movers_tape.py`
keeps the gainers/losers lists::

    {"t": "09:15", "at": "...09:15:07+05:30", "status": "OK", "source": "NSE",
     "nse_ts": "09:15:00",
     "rows": [{"symbol": "PIIND", "oi": 130675, "prev_oi": 80358,
               "change_oi": 50317, "pct_oi": 62.62, "direction": "rise"}, ...]}

One line per five-minute bucket, wall-clock labelled (09:15, 09:20 … 15:15 — 73
buckets), appended as the session runs and **committed** between handoffs as
`oi_tape_<date>.jsonl.gz` so a shift that spans several workflow runs still ends
the day with one file. `movers_report.py` turns that file into a section of the
same EOD PDF the gainers/losers tape produces.

Deliberately the same skeleton as `movers_tape.py` — same bucket grid, same
idempotent `sample()`, same gzip twin, same "a missing bucket is a visible gap,
not a skipped line". Two tapes that behave the same way are one thing to learn,
and a reader who trusts one coverage line can read the other.

Honesty rules, same as the gate:

* a published snapshot is recorded as `source: NSE` with the exchange's own stamp;
* a bucket with no usable feed is recorded as `status: unavailable`/`stale` with
  its reason, so the report shows a gap instead of quietly skipping the minute;
* **no OI reading is ever invented.** A symbol absent from the page is absent,
  not zero — that is precisely the bug this tape exists to expose, because the
  alert path's point-in-time reading and the session figure are different
  numbers and only a full-day trail can show both.

`M16_OI_TAPE=0` turns the tape off. It never gates an entry; the gate reads
`gate.nse_oi_data()` exactly as before.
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
TOP = 10                # rows per section on the report's glance page
SOURCE_EXCHANGE = "NSE"

_sampled = {}           # (day, label) -> True, so a poll storm costs one dict lookup


def enabled():
    """`M16_OI_TAPE=0` stops the sampling (nothing else reads the tape live)."""
    return os.getenv("M16_OI_TAPE", "1") != "0"


def now_ist():
    import m16_movers
    return m16_movers.now_ist()


def day_of(now=None):
    return (now or now_ist()).strftime("%Y-%m-%d")


def reports_dir():
    """Where the tape lives: `<state dir>/reports/M16`.

    Derived from the state file, not from a module constant, so a test or a
    replay that redirects STATE redirects the tape with it. This is the
    convention every other M16 document already follows (`m16_runner.reports_dir`)
    and the reason `movers_report.build()` writes through the runner's path: the
    tape and the PDF must never land in the checkout, however the runner is
    launched.
    """
    try:
        import m16_runner
        return m16_runner.reports_dir()
    except Exception:                                # pragma: no cover - defensive
        return ROOT / "reports" / "M16"


#: Set by `--out`: a one-shot directory for a hand run, never for the session.
_OVERRIDE_DIR = None


def path(day):
    return (_OVERRIDE_DIR or reports_dir()) / f"oi_tape_{day}.jsonl"


def packed_path(day):
    return (_OVERRIDE_DIR or reports_dir()) / f"oi_tape_{day}.jsonl.gz"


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
def record_from_data(data, label, meta=None, at=None):
    """A tape line from a `gate.oi_sample()` result, compacted to one row set."""
    at = at or now_ist()
    meta = meta or {}
    out = dict(t=label, at=at.isoformat(),
               nse_ts=meta.get("nse_ts") or at.strftime("%H:%M:%S"))
    if not data:
        # A failed *fetch* is not the same statement as an empty *page*: the
        # report has to be able to say "no feed" rather than imply nothing moved.
        status = str(meta.get("status") or "unavailable")
        out["status"] = "OK" if status.upper().startswith("OK") else "unavailable"
        for key in ("source", "reason"):
            if meta.get(key):
                out[key] = meta[key]
        return out
    out["status"] = meta.get("status") or "OK"
    # `source` is the single word the coverage counts key on, exactly as the
    # movers tape does it; which host and transport answered goes in `via`.
    out["source"] = SOURCE_EXCHANGE
    if meta.get("source"):
        out["via"] = meta["source"]
    out["rows"] = [dict(symbol=sym, oi=row.get("oi"), prev_oi=row.get("prev_oi"),
                        change_oi=row.get("change_oi"), pct_oi=row.get("pct_oi"),
                        direction=row.get("direction"))
                   for sym, row in sorted(data.items()) if sym]
    return out


def sample(day=None, now=None, force=False, data=None, meta=None):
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
    if data is None:
        import gate
        try:
            data, meta = gate.oi_sample()
        except Exception as exc:                     # pragma: no cover - defensive
            data, meta = {}, dict(status="error", reason=f"{type(exc).__name__}: {exc}"[:120])
    record = record_from_data(data, label, meta, at)
    append(day, record)
    _sampled[(day, label)] = True
    return record


# ------------------------------------------------------------------ summary
def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def summary(day, tape=None):
    """Everything the report needs, computed once: coverage, leaders, persistence."""
    tape = load(day) if tape is None else sorted(tape, key=lambda row: str(row.get("t")))
    expected = labels()
    seen = {row.get("t") for row in tape}
    sources, statuses = {}, {}
    reported, rows_seen = [], 0
    for row in tape:
        statuses[str(row.get("status"))] = statuses.get(str(row.get("status")), 0) + 1
        if row.get("status") != "OK":
            continue
        key = str(row.get("source") or SOURCE_EXCHANGE)
        sources[key] = sources.get(key, 0) + 1
        values = row.get("rows") or []
        if values:
            reported.append(row)
            rows_seen += len(values)
    per_symbol, last_row = {}, None
    for row in reported:
        label = row.get("t")
        last_row = row
        for item in row.get("rows") or []:
            symbol = item.get("symbol")
            pct = _num(item.get("pct_oi"))
            if not symbol or pct is None:
                continue
            entry = per_symbol.setdefault(symbol, dict(
                symbol=symbol, snapshots=0, first=None, last=None,
                first_pct=None, last_pct=None, extreme=None, extreme_t=None,
                rises=0, falls=0))
            entry["snapshots"] += 1
            entry["first"] = entry["first"] or label
            entry["last"] = label
            entry["last_pct"] = pct
            if entry["first_pct"] is None:
                entry["first_pct"] = pct
            entry["rises" if pct > 0 else "falls" if pct < 0 else "rises"] += (pct != 0)
            if entry["extreme"] is None or abs(pct) > abs(entry["extreme"]):
                entry["extreme"], entry["extreme_t"] = pct, label
    ordered = sorted(per_symbol.values(),
                     key=lambda e: (-abs(e["extreme"] if e["extreme"] is not None else 0),
                                    e["symbol"]))
    closing = []
    if last_row is not None:
        closing = [dict(item, t=last_row.get("t")) for item in last_row.get("rows") or []]
        closing.sort(key=lambda item: -abs(_num(item.get("pct_oi")) or 0))
        closing = closing[:TOP]
    return dict(date=day, expected=len(expected),
                missing=[t for t in expected if t not in seen],
                recorded=len(tape), reported=len(reported), sources=sources,
                statuses=statuses, rows_seen=rows_seen,
                first=tape[0].get("t") if tape else None,
                last=tape[-1].get("t") if tape else None,
                last_at=last_row.get("t") if last_row else None,
                closing=closing, symbols=ordered, tape=tape)


def coverage_line(facts):
    """One line for the alert-free EOD caption and the PDF header."""
    top = (f"; widest {facts['symbols'][0]['symbol']} "
           f"{facts['symbols'][0]['extreme']:+.2f}%") if facts["symbols"] else ""
    # Buckets that WERE recorded but never answered are not "missing" — on
    # 2026-12-18 the caption read "73/73 ... 10 OK, 0 missing" while 63
    # buckets were unavailable (NSE WAF 403). Say so, with the reason.
    statuses = facts.get("statuses") or {}
    unavail = int(statuses.get("unavailable", 0) or 0)
    unavail_s = ""
    if unavail:
        reason = ""
        for row in facts.get("tape") or []:
            if str(row.get("status")) != "OK" and row.get("reason"):
                reason = str(row.get("reason")).rsplit(": ", 1)[-1][:60]
                break
        unavail_s = f", {unavail} unavailable" + (f" ({reason})" if reason else "")
    return (f"{facts['recorded']}/{facts['expected']} five-minute OI snapshots "
            f"({facts['first'] or '-'} to {facts['last'] or '-'}); "
            f"{facts['sources'].get('NSE', 0)} OK{unavail_s}, "
            f"{len(facts['missing'])} missing{top}")


def main(argv):
    import argparse
    parser = argparse.ArgumentParser(description="NSE change-in-open-interest five-minute tape")
    parser.add_argument("--session", action="store_true", help="sample every five minutes until 15:16 IST")
    parser.add_argument("--once", action="store_true", help="sample this bucket now (cron/CI use)")
    parser.add_argument("--date", default=None, help="YYYY-MM-DD for --summary/--pack/--restore")
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--pack", action="store_true", help="write the committed .gz twin")
    parser.add_argument("--restore", action="store_true", help="unpack the .gz twin into the plain file")
    parser.add_argument("--out", default=None,
                        help="directory for the tape (default: beside the state file)")
    args = parser.parse_args(argv)
    day = args.date or day_of()
    if args.out:
        global _OVERRIDE_DIR
        _OVERRIDE_DIR = Path(args.out)

    if args.restore:
        print(f"oi tape {day}: restored {restore(day)} bucket(s)")
        return 0
    if args.pack:
        target = pack(day)
        print(f"oi tape {day}: packed {target if target else 'nothing (no plain file)'}")
        return 0
    if args.summary:
        facts = summary(day)
        print(f"oi tape {day}: {coverage_line(facts)}")
        print(f"  statuses: {facts['statuses']}")
        return 0
    if args.once:
        record = sample(day, force=True)
        print(f"oi tape {day}: {record.get('t') if record else 'nothing recorded'}"
              + (f" ({record.get('status')}, {record.get('source') or '-'}, "
                 f"{len(record.get('rows') or [])} rows)" if record else ""))
        pack(day)
        return 0
    if args.session:
        restore(day)
        print(f"oi tape {day}: sampling {FIRST}-{LAST} every {BUCKET_MIN} min")
        while True:
            now = now_ist()
            label = bucket(now)
            if _minutes(label) > _minutes(LAST):
                break
            sample(day, now)
            pack(day)
            time.sleep(max(5.0, 60.0 - now.second))
        facts = summary(day)
        print(f"oi tape {day}: done, {coverage_line(facts)}")
        pack(day)
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
