"""Decide whether an absent F&O symbol's history is genuinely unavailable.

The coverage guard must refuse a checkout that is missing a live name, and must
not refuse one forever because of a name the exchange no longer has. On
2026-12-10 `ICICIPRULI` (its Yahoo series ended at the 2026-10-23 rename to
ICICILIFE) made
`m16_history_cache.sh status` report "216 present, 1 missing", so every live
workflow refused to start - the guard failing the system it protects.

Two independent traps, both learned the hard way:

1. "Absent therefore dormant" is far too broad. Deleting RELIANCE would have been
   excused, and the session would have run blind on a live bank. Absence alone
   proves nothing; it has to be corroborated.
2. "Dormant" as defined by `m16_sector.dormant_members()` cannot be reused here:
   that rule marks symbols that HAVE bars which trail their peers, and every
   series in a history cache shares the same last session, so it always returns
   an empty set for this question.

So a name is excused only when the evidence says it cannot be fetched:

* **corroborated by the repo** - it appears in `m16_dormant_symbols.txt`, the
  list maintainers keep for names the exchange retired. Curated on purpose: a
  brand-new name the bootstrap has never seen must NOT auto-qualify, or the
  guard would silently accept a broken refresh.
* **or by the cache itself** - its CSV is present (so somebody did fetch it) and
  its last bar trails the freshest series by more than `stale_days`, which is
  exactly the premise `m16_runner.inactive_symbols()` uses to stop polling it.

Everything else is required. Stdlib only: this runs before `pip install` in some
workflows.

Usage:  python m16_history_dormant.py <history-dir> [absent-symbol ...]
Prints the excused subset, space-separated.
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
STALE_DAYS = 7
CURATED_FILE = "m16_dormant_symbols.txt"


def last_day_of(path):
    """Date of the final bar in one history CSV, or None."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 4096))
            tail = fh.read().decode("utf-8", "replace")
        for line in reversed(tail.strip().splitlines()):
            head = line.split(",")[0].strip()
            if len(head) >= 10 and head[:4].isdigit():
                return datetime.date.fromisoformat(head[:10])
    except Exception:
        return None
    return None


def curated(root=HERE):
    """Names maintainers have confirmed the exchange no longer serves."""
    path = os.path.join(root, CURATED_FILE)
    out = set()
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.split("#", 1)[0].strip().upper()
                if line and not line.startswith("SYMBOL"):
                    out.add(line)
    except FileNotFoundError:
        return set()
    return out


def excused(history_dir, absent, root=HERE, stale_days=STALE_DAYS):
    """Absent symbols whose history is genuinely unavailable, not just missing."""
    known = curated(root)
    fresh, stale = [], []
    try:
        names = os.listdir(history_dir)
    except OSError:
        names = []
    for name in names:
        if not name.endswith(".csv"):
            continue
        day = last_day_of(os.path.join(history_dir, name))
        if day:
            fresh.append(day)
    if not fresh:
        return set()
    freshest = max(fresh)
    out = set()
    for sym in absent:
        if sym.upper() in known:
            out.add(sym)                      # repo says it is retired
            continue
        day = last_day_of(os.path.join(history_dir, f"{sym}.csv"))
        if day is not None and (freshest - day).days > stale_days:
            out.add(sym)                      # we fetched it; it simply stopped
    return out


def main(argv):
    if len(argv) < 2:
        return 0
    hist_dir, absent = argv[1], [s for s in argv[2:] if s]
    if not absent or not os.path.isdir(hist_dir):
        return 0
    found = excused(hist_dir, absent)
    if found:
        print(" ".join(sorted(found)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
