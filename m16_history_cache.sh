#!/usr/bin/env bash
# Move data/history between "2. Bootstrap" and the live runners.
#
# Why this exists
# ---------------
# 2026-12-09: `data/history/*.csv` was purged from git and added to .gitignore
# (commit 4027bef) to shrink the workspace snapshot. Nothing noticed that the
# ONLY way that history reached a runner was `git add data/` in workflow 2,
# which silently skips ignored files. Bootstrap kept succeeding while saving
# nothing, and every live run on 2026-12-10 started from an empty
# data/history:
#
#   0 of 217 histories   ->  0 seeds, 0 cursors
#   135 names "dormant"  ->  every sector basket member missing
#   board refresh fails  ->  "sector board does not match validated current
#                            inputs" on every candle, gate blocks all entries
#   217 unhealthy        ->  M16_UNHEALTHY_EXIT_SECONDS -> outage exit
#   5 session starts burned, zero alerts.
#
# So the history has to travel out of band. This script is that path, and it is
# deliberately the only definition of the cache keys: a save in bootstrap and a
# restore in a live workflow can never disagree about the key, and a test asserts
# both workflows call it.
#
#   ./m16_history_cache.sh save        # after refresh-60d, in bootstrap
#   ./m16_history_cache.sh restore     # inside every live runner, before the session
#   ./m16_history_cache.sh status      # what this checkout actually has
#   ./m16_history_cache.sh seed-if-cold  # recover a cold cache, then verify
#
# Exit status: 0 always for save/restore (a cache miss must never stop a shift -
# the run then behaves exactly like 2026-12-10 and readiness says so loudly);
# `status` returns 1 when the checkout has no usable history.
set -u
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

key_fragment="m16-history-$(date -u +%Y-%m-%d)"
restore_prefix="m16-history-"

# The 406 CSVs live here; m6_runner.L.HIST / live_runner.HIST both point at it.
DATA_DIR="${M16_HISTORY_DIR:-data/history}"

count() {
  if [ -d "$DATA_DIR" ]; then
    find "$DATA_DIR" -maxdepth 1 -name '*.csv' 2>/dev/null | wc -l | tr -d ' '
  else
    echo 0
  fi
}

status() {
  local n
  n=$(count)
  echo "m16 history: ${n} file(s) in ${DATA_DIR}"
  if [ "$n" -eq 0 ]; then
    echo "m16 history: EMPTY - no prior-day series in this checkout."
    echo "m16 history: the sectors cannot validate and no setup can seed; run"
    echo "m16 history: '2. Bootstrap' (it saves the cache this script restores)."
    return 1
  fi
  # A checkout that has files but not the F&O universe is just as broken, so say
  # which names are actually there rather than trusting the count alone.
  #
  # DORMANT NAMES ARE EXEMPT. ICICIPRULI's Yahoo series ended at its rename to
  # ICICILIFE (2026-10-23), so bootstrap can never write the old ticker's file -
  # and bootstrap's own verify already excludes exactly this kind of name.
  # Counting it here made every live run print "216 present, 1 missing" and
  # refuse to start, a guard failing the system it was written to protect. The
  # dormant list (m16_dormant_symbols.txt) now excuses only the OLD ticker in
  # legacy checkouts; a missing ICICILIFE.csv still fails this guard.
  local total=0 missing=0 names=""
  if [ -f fno_universe.csv ]; then
    while IFS= read -r sym; do
      [ -n "$sym" ] || continue
      total=$((total + 1))
      [ -f "$DATA_DIR/$sym.csv" ] && continue
      missing=$((missing + 1))
      names="${names}${sym} "
    done < <(tail -n +2 fno_universe.csv | cut -d, -f1 | tr -d '\r"' | tr '[:lower:]' '[:upper:]')
    if [ "$missing" -eq 0 ]; then
      echo "m16 history: F&O universe coverage ${total}/${total} file(s) present, 0 missing"
      return 0
    fi
    # Which absent names are known-dormant? The rule lives in m16_sector, used by
    # the engine itself, so the guard and the session cannot disagree about who
    # is expected to have history at all.
    local dormant
    dormant=$(python "$SCRIPT_DIR/m16_history_dormant.py" "$DATA_DIR" $names 2>/dev/null || true)
    local still=0
    for sym in $names; do
      case " $dormant " in *" $sym "*) ;; *) still=$((still + 1)) ;; esac
    done
    echo "m16 history: F&O universe coverage $((total - missing))/${total} file(s) present; ${missing} absent, ${still} not dormant"
    if [ "$still" -gt 0 ]; then
      for sym in $names; do
        case " $dormant " in *" $sym "*) echo "m16 history:   dormant (not polled): ${sym}" ;; *) echo "m16 history:   MISSING ${sym}" ;; esac
      done
      return 1
    fi
    for sym in $names; do
      echo "m16 history:   dormant (not polled): ${sym}"
    done
    return 0
  fi
  return 0
}

save() {
  local n
  n=$(count)
  if [ "$n" -eq 0 ]; then
    echo "::error title=M16 history::nothing to save - bootstrap produced no CSVs in ${DATA_DIR}, so every live run today starts blind"
    return 1
  fi
  echo "m16 history: saving ${n} file(s) under key ${key_fragment}-${GITHUB_RUN_ID:-local}"
  {
    echo "key=${key_fragment}-${GITHUB_RUN_ID:-local}"
    echo "path=${DATA_DIR}"
  } >> "${GITHUB_OUTPUT:-/dev/null}"
  return 0
}

restore() {
  local n
  n=$(count)
  echo "m16 history: ${n} file(s) in ${DATA_DIR} before restore"
  echo "m16 history: restore key prefix ${restore_prefix}"
  {
    echo "key=${restore_prefix}"
    echo "path=${DATA_DIR}"
  } >> "${GITHUB_OUTPUT:-/dev/null}"
  return 0
}

# `seed-if-cold` is the recovery half of the guard. A cold cache must cost a
# model minutes, not its whole day: 2026-12-10 every model started blind, hit
# the strict guard and lost the session. On a cold cache each live workflow calls
# this, gets the F&O history directly, and only then meets `verify`.
#
# The F&O universe (224 names, ~2.5s each) and not the full 361-name scan
# universe: the baskets and every validated seed need the F&O names before the
# first close, and 361 would not finish in time.
#
# Never fatal. A failure here leaves the checkout empty and `verify` fails it
# loudly, which is the correct outcome for a genuinely unavailable history.
seed_if_cold() {
  local n
  n=$(count)
  if [ "$n" -gt 0 ]; then
    echo "m16 history: ${n} file(s) already present; no direct seed needed"
    return 0
  fi
  echo "::warning title=M16 history cold::cache restore produced no CSVs; seeding the F&O universe directly"
  M16_BOOTSTRAP_ONLY_FNO=1 python -u live_runner.py --bootstrap refresh-60d 2>&1 | tail -30 || true
  n=$(count)
  echo "m16 history: ${n} file(s) after the direct seed"
  [ "$n" -gt 0 ]
}

# `verify` is the pre-session guard. Inside the IST session window an empty
# history is a hard failure (the run cannot produce a single alert, so failing in
# seconds beats burning a session start and an outage exit); outside the window a
# manual dispatch only warns, because nothing would have run anyway.
verify() {
  local ist_min strict=0
  ist_min=$(( (10#$(date -u +%H) * 60 + 10#$(date -u +%M) + 330) % 1440 ))
  if [ "${M16_HISTORY_STRICT:-auto}" = "1" ]; then
    strict=1
  elif [ "${M16_HISTORY_STRICT:-auto}" = "auto" ] && [ "$ist_min" -ge 530 ] && [ "$ist_min" -le 945 ]; then
    strict=1                      # 08:50-15:45 IST: a session would run
  fi
  if status; then
    return 0
  fi
  if [ "$strict" -eq 1 ]; then
    echo "::error title=M16 history missing::data/history is empty (or missing F&O names) after the cache restore. Run '2. Bootstrap', which saves the cache this workflow restores. Every model seeds from prior-day history: without it there are no seeds, no sector board and no alerts."
    return 1
  fi
  echo "::warning title=M16 history missing::outside the session window, so this is only a warning; a live run now would produce nothing."
  return 0
}

case "${1:-status}" in
  save)         save ;;
  seed-if-cold) seed_if_cold ;;
  restore) restore ;;
  status)  status ;;
  verify)  verify ;;
  *) echo "usage: $0 {save|restore|status|seed-if-cold|verify}" >&2; exit 2 ;;
esac
