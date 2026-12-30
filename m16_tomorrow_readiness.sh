#!/usr/bin/env bash
# Offline proof that tomorrow's session can actually start.
#
# Replays the 2026-12-10 failure and its fix without touching the network, the
# live state or Telegram:
#
#   phase 1  a fresh checkout (git archive HEAD): data/history is empty, exactly
#            as every live runner saw it this morning. `readiness_check` must say
#            ready=false and name the missing history and the drain.
#   phase 2  stage the prior-day series the way the bootstrap cache does, then
#            assert the checkout has full F&O coverage and that readiness no
#            longer fails *for the history reason*.
#
# What it cannot prove offline: the calendar/state-rollover parts of readiness
# need the real next session, and the Yahoo/NSE feeds need the network. Those are
# reported, not asserted.
#
# Usage:  ./m16_tomorrow_readiness.sh [YYYY-MM-DD]
# Exit:   0 when both phases behave, 1 when the fix has regressed.
set -u

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$ROOT" || exit 2
TARGET="${1:-auto}"
PY=${PYTHON:-python3}
[ -x "$ROOT/.venv/bin/python" ] && PY="$ROOT/.venv/bin/python"

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
fail=0
say() { printf '\n=== %s\n' "$*"; }

# ---------------------------------------------------------------- phase 1: blind
say "phase 1 - fresh checkout, no history (the 2026-12-10 shape)"
git archive HEAD | tar -x -C "$WORK"
mkdir -p "$WORK/data/history"
cd "$WORK" || exit 2
"$ROOT/m16_history_cache.sh" status || true
"$ROOT/m16_history_cache.sh" status > /dev/null && {
  echo "FAIL: an empty history directory was reported as ready"; fail=1; }
if M16_HISTORY_STRICT=1 "$ROOT/m16_history_cache.sh" verify > /dev/null 2>&1; then
  echo "FAIL: the guard let a blind session start inside the IST window"; fail=1
else
  echo "PASS: the guard fails fast instead of starting blind"
fi
M16_READINESS_PROBE_MOVERS=0 "$PY" -u m16_runner.py --readiness-check "$TARGET" > readiness_blind.json 2> readiness_blind.err || true
"$PY" - <<'PY' || fail=1
import json, sys
text = open("readiness_blind.json", encoding="utf-8").read()
data = json.loads(text[text.index("{"):])
u, w = data["universe"], data["workflow"]
problems = []
if data["ready"]:
    problems.append("readiness said ready with no history at all")
if not u["missing_history"]:
    problems.append("readiness did not report any missing history")
if "m16_history_cache.sh verify" in " ".join(w["issues"]):
    problems.append("readiness reports its own guard as missing (the workflow is not patched)")
print(f"  readiness.ready = {data['ready']}")
print(f"  missing_history = {len(u['missing_history'])} symbol(s)")
print(f"  history_ok      = {u['history_ok']}/{u['active_symbols']} active")
print(f"  workflow issues = {w['issues'] or 'none'}")
if problems:
    print("FAIL: " + "; ".join(problems)); sys.exit(1)
print("PASS: readiness refuses to call a blind checkout ready")
PY

# --------------------------------------------------------------- phase 2: staged
say "phase 2 - history staged the way the bootstrap cache delivers it"
cd "$ROOT" || exit 2
cd "$WORK" || exit 2
"$PY" - "$WORK/data/history" "$TARGET" <<'PY' || fail=1
"""Write one prior-session file per bootstrap symbol into the scratch checkout.

Synthetic bars are enough here: readiness and symbol_history() care about the
date and the header, not the prices, and this keeps the check offline. Counts
come from the same source the live bootstrap uses (bootstrap_symbols()), so the
check fails if that universe and the guard ever disagree.
"""
import pathlib, sys
import pandas as pd

target = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "data/history")
import live_runner as L

syms = L.bootstrap_symbols()
target.mkdir(parents=True, exist_ok=True)
import m16_runner as R

# The prior session the calendar expects for the target day - the same date
# readiness compares against - so a Monday or a holiday weekend does not make
# this check fail for the wrong reason.
target_day = R.next_regular_session_day(pd.Timestamp.now(tz="Asia/Kolkata")) if not sys.argv[2:3] or sys.argv[2] == "auto" else sys.argv[2]
prior = pd.Timestamp(R.previous_regular_session_day(target_day), tz="Asia/Kolkata")
day = prior
rows = []
for i in range(75):
    ts = (day + pd.Timedelta(hours=9, minutes=15 + 5 * i)).tz_convert("UTC").strftime("%Y-%m-%d %H:%M:%S")
    rows.append(dict(dt=ts, open=100.0, high=101.0, low=99.0, close=100.5, volume=1000))
frame = pd.DataFrame(rows)
for sym in syms:
    frame.to_csv(target / f"{sym}.csv", index=False)
print(f"  staged {len(syms)} file(s) for {day.date()} into {target}")
PY
M16_HISTORY_DIR="$WORK/data/history" "$ROOT/m16_history_cache.sh" status || {
  echo "FAIL: a fully staged history still fails the coverage guard"; fail=1; }
M16_HISTORY_STRICT=1 M16_HISTORY_DIR="$WORK/data/history" \
  "$ROOT/m16_history_cache.sh" verify > /dev/null 2>&1 &&
  echo "PASS: the guard accepts a fully staged checkout" ||
  { echo "FAIL: the guard rejects a fully staged checkout"; fail=1; }

# ------------------------------------------- phase 2b: a retired name absent
# ICICIPRULI was renamed ICICILIFE on 2026-10-23 and left the universe in the
# 30-Dec-2026 F&O update, so a current checkout never carries it. On
# 2026-12-10 the guard counted the then-present ICICIPRULI as a gap and
# refused to start every live workflow - the guard itself was the outage.
# This phase stages that exact legacy shape in the scratch checkout only (old
# fno_universe row present, no history file for it), proves the curated-dormant
# exemption still excuses it by name, then proves the guard still catches a
# live name going missing. The scratch universe file is restored afterwards.
say "phase 2b - a retired (renamed) name absent from a legacy checkout"
cp -a "$WORK/data/history" "$WORK/data/history_full"
cp "$WORK/fno_universe.csv" "$WORK/fno_universe.orig"
grep -qx "ICICIPRULI,18652" "$WORK/fno_universe.csv" || echo "ICICIPRULI,18652" >> "$WORK/fno_universe.csv"
rm -f "$WORK/data/history/ICICIPRULI.csv"
M16_HISTORY_STRICT=1 M16_HISTORY_DIR="$WORK/data/history" \
  "$ROOT/m16_history_cache.sh" verify > /tmp/m16_p2b.log 2>&1 &&
  echo "PASS: a retired name does not block the session" ||
  { echo "FAIL: a retired name still blocks the session"; sed 's/^/  /' /tmp/m16_p2b.log; fail=1; }
grep -q "dormant (not polled): ICICIPRULI" /tmp/m16_p2b.log &&
  echo "PASS: the guard says which name it skipped" ||
  { echo "FAIL: the guard skipped a name without saying so"; fail=1; }

# The dangerous direction: a live name missing must still stop the run.
rm -f "$WORK/data/history/RELIANCE.csv"
if M16_HISTORY_STRICT=1 M16_HISTORY_DIR="$WORK/data/history" \
     "$ROOT/m16_history_cache.sh" verify > /tmp/m16_p2c.log 2>&1; then
  echo "FAIL: a missing live name (RELIANCE) was excused - the guard is decorative"
  fail=1
else
  grep -q "MISSING RELIANCE" /tmp/m16_p2c.log &&
    echo "PASS: a missing live name still stops the session" ||
    { echo "FAIL: refused, but did not name RELIANCE"; fail=1; }
fi
mv "$WORK/fno_universe.orig" "$WORK/fno_universe.csv"
rm -rf "$WORK/data/history"
mv "$WORK/data/history_full" "$WORK/data/history"

say "phase 3 - what readiness still says with history present"
cd "$WORK" || exit 2
M16_READINESS_PROBE_MOVERS=0 "$PY" -u m16_runner.py --readiness-check "$TARGET" > readiness_staged.json 2> readiness_staged.err || true
"$PY" - <<'PY' || fail=1
import json
text = open("readiness_staged.json", encoding="utf-8").read()
data = json.loads(text[text.index("{"):])
u, w = data["universe"], data["workflow"]
history_blockers = []
if u["missing_history"]:
    history_blockers.append(f"{len(u['missing_history'])} symbol(s) still have no history")
if u["stale_prior_day"]:
    history_blockers.append(f"{len(u['stale_prior_day'])} symbol(s) stale before the prior session")
print(f"  readiness.ready        = {data['ready']}")
print(f"  history_ok             = {u['history_ok']}/{u['active_symbols']} active")
print(f"  sector basket missing  = {len(data['sector_board']['basket_missing_history'])}")
print(f"  empty baskets          = {len(data['sector_board']['empty_baskets'])}")
print(f"  state rollover ok      = {data['state_rollover']['ok']} "
      f"(on disk {data['state_rollover']['on_disk_date']} -> {data['state_rollover']['rolled_date']})")
print(f"  workflow issues        = {w['issues'] or 'none'}")
remaining = [k for k in ("calendar", "state_rollover", "workflow")
             if not data[k]["ok"]]
if history_blockers:
    print("FAIL: " + "; ".join(history_blockers)); raise SystemExit(1)
if remaining:
    print("NOTE: still not ready for non-history reasons: " + ", ".join(remaining) +
          " (the calendar/rollover checks need the real next session; this script asserts only the history path)")
print("PASS: history is no longer a blocker for the next session")
PY

say "result"
if [ "$fail" -eq 0 ]; then
  echo "PASS: the history transport is wired and tomorrow's checkout can seed"
else
  echo "FAIL: see the lines above"
fi
exit "$fail"
