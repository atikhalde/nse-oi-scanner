#!/usr/bin/env python3
"""Temporary after-hours M17 transport/cycle load probe; never sends or persists alerts."""
from datetime import datetime, time, timedelta
import json
import time as monotonic_time

from m17_runner import M17Runner, now_ist, session_closes


real_now = now_ist()
if real_now.weekday() >= 5 or real_now.time() < time(15, 30):
    raise SystemExit("This temporary probe requires an after-hours weekday; it is not a live-session substitute")

# Use an entry-window boundary with normally published history, not NSE's close.
boundary = datetime.combine(real_now.date(), time(14, 30))
if boundary not in session_closes(real_now.date()):
    raise SystemExit("invalid replay boundary")

runner = M17Runner(dry_run=True, state_path=None, report_dir="reports/M17")
stats = runner.prepare_session(real_now.date())

# Replay the boundary clock while all network requests remain real. Existing
# completed_bars/require_expected_bar calls truncate every later candle.
origin = boundary + timedelta(seconds=1)
started = monotonic_time.monotonic()
runner.clock = lambda: origin + timedelta(seconds=monotonic_time.monotonic() - started)
fired = runner.run_boundary_cycle(boundary)
wall_s = monotonic_time.monotonic() - started
complete = next(record for record in reversed(runner.audit.records) if record.get("event") == "cycle_complete")
passes = [record for record in runner.audit.records if record.get("event") == "cycle_pass"]
from m17 import transport as yahoo_transport
budget = yahoo_transport.status()
summary = {
    "probe_type": "AFTER-HOURS HISTORICAL-BOUNDARY LOAD REPLAY; NOT LIVE READINESS",
    "boundary": boundary.isoformat(),
    "ready": stats["ready"],
    "request_interval_s": budget["request_interval"],
    "cycle_wall_s": wall_s,
    "cycle_replay_lag_s": (runner.clock() - boundary).total_seconds(),
    "coverage": complete["coverage"],
    "processed": complete["processed"],
    "attempted": complete["attempted"],
    "candidates": complete["candidates"],
    "dry_run_claims": len(fired),
    "passes": [
        {key: record.get(key) for key in ("pass_index", "elapsed_s", "attempted", "processed", "pending", "pass_coverage")}
        for record in passes
    ],
    "yahoo_budget": budget,
    "telegram_sent": False,
    "state_written": False,
}
print("M17_AGENT_CYCLE_PROBE " + json.dumps(summary, sort_keys=True), flush=True)
if complete["coverage"] < 0.80 or wall_s > runner.max_lag_seconds or budget["rate_limit_events"]:
    raise SystemExit(2)
