#!/usr/bin/env bash
# The M16 offline regression suite, exactly as the live workflow runs it.
#
# Why this file exists
# --------------------
# 2026-12-02: the live workflow's regression step carried its own env prefix.
# A change to that prefix (adding M16_MOVERS_FETCH=0) made three fetch-ladder
# tests fail *only in CI* while the same suite was green locally, and every
# session start from 09:00 to 11:15 died at that step. Twelve runs never reached
# the market, so the movers tape has no bucket before 11:30 that day.
#
# A second, worse problem: **no workflow ran these tests on a pull request**.
# PR #108 could therefore merge with a broken regression step, and the failure
# only appeared at the next session start.
#
# Both are fixed by having ONE definition of the suite that pins its own
# environment, and by calling it from two places:
#   * .github/workflows/16_live_m16.yml  (before every session start)
#   * .github/workflows/16_m16_checks.yml (on every pull request / push to main)
#
# Do not duplicate the unit-test command line back into a workflow step; call
# this script instead. `test_m16_runner.py::OperationalHygieneTests` asserts
# that both workflows do exactly that, and that the environment below is not
# inherited from whatever the caller happens to export.
#
# Usage:
#   ./m16_regressions.sh            # verbose (-v), like the live step
#   ./m16_regressions.sh --quiet    # quiet (the PR job)
#
# Exit status is the suite's: 0 only when every test passed.

set -u

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$ROOT" || exit 2

VERBOSITY="-v"
if [ "${1:-}" = "--quiet" ]; then
  VERBOSITY="-q"
fi

# One list, used by the live step, the PR job and this script's own checks.
MODULES="test_m16_transport test_m16_sector test_m16_rally test_m16_calendar \
test_m16_feed test_m16_runner test_m16_structure test_m16_audit test_m16_telemetry test_m16_movers \
test_m16_movers_tape test_m16_eod_compare test_m16_oi test_m16_oi_tape \
test_m16_pullback test_m16_pullback_3dip test_m16_opt_pullback test_m16_chart_seeds test_m16_seed_drift \
test_m16_alert_movers test_m16_opt_alert_detail test_m16_paper_report test_m16_paper_eod"

# `env -u ...` is the point: the suite's behaviour must not depend on what the
# caller exported. The live job gets M16_MOVERS_FETCH=0 from nowhere else, and
# an inherited value used to change three results.
#
#  * M16_MOVERS_FETCH=0 is NOT set. It returns from fetch() before the transport
#    ladder that test_m16_movers.FetchLadderTests exercises (three failures), and
#    those tests inject their own fake transports, so no network is used anyway.
#  * Empty Telegram credentials: no test may be able to send a real message.
#  * The gate is pinned to the live setting so a default change cannot pass here
#    and then behave differently at 09:20.
exec env \
  -u M16_MOVERS_FETCH \
  -u M16_MOVERS \
  -u M16_MOVERS_GATE \
  -u M16_MOVERS_GATE_UNAVAILABLE \
  -u M16_MOVERS_GATE_SOURCE \
  -u M16_MOVERS_DERIVED \
  -u M16_MOVERS_TAPE \
  -u M16_OI_TAPE \
  -u M16_LATE_ALERTS \
  -u M16_SECTOR_MODE \
  -u M16_STRUCTURE_TAGS \
  -u M16_STRUCTURE_UNION \
  -u M16_READINESS_PROBE_MOVERS \
  -u M16_BOT_TOKEN \
  -u M16_CHAT_ID \
  -u M16_BOT_TOKEN_2 \
  -u M16_CHAT_ID_2 \
  -u M16_PULLBACK_BOT_TOKEN \
  -u M16_PULLBACK_CHAT_ID \
  -u M16_BOS_BOT_TOKEN \
  -u M16_BOS_CHAT_ID \
  M16_YAHOO_COORDINATE=0 \
  M16_MOVERS_GATE=gate \
  M16_MOVERS_GATE_UNAVAILABLE=block \
  M16_MOVERS_GATE_SOURCE=any \
  M16_BOT_TOKEN= \
  M16_CHAT_ID= \
  M16_BOT_TOKEN_2= \
  M16_CHAT_ID_2= \
  M16_PULLBACK_BOT_TOKEN= \
  M16_PULLBACK_CHAT_ID= \
  M16_BOS_BOT_TOKEN= \
  M16_BOS_CHAT_ID= \
  python3 -m unittest $VERBOSITY $MODULES
