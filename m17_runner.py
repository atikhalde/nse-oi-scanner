#!/usr/bin/env python3
"""M17 PDF/F19 full-NSE-EQ entry alerts on the M6 feed (paper research only).

Early entries are detected at their completed signal bar's close+0.3 seconds
by default. Core setups are not entries: authoritative entries are detected
only when the next completed 5m bar confirms the signal high. Optional,
disabled-by-default Core forming-candle notices and the separate accumulation
warning are explicitly provisional and never claim entries. Every symbol is
evaluated as its feed future completes,
but claims wait for the boundary's bounded retries and then use a deterministic
entry-time/RVOL order. Missing bars alone get targeted retries.

The official NSE EQ universe is mandatory.  Neither the target's 214-symbol
fallback nor this repository's 352-symbol F&O/M16 subset is ever read.  No
orders, exit alerts, shared Telegram credentials, or M6/M16 state are used.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import json
import math
import os
from pathlib import Path
import threading
import time as monotonic_time
from zoneinfo import ZoneInfo

import pandas as pd

import feeds
from m17 import F19_NAME, live_f19_config
from m17.accumulation import (
    AccumulationError,
    accumulation_event_key,
    build_accumulation_watch,
    observe_accumulation_trigger,
    select_accumulation_watches,
)
from m17.daily import (
    completed_bars,
    compute_daily_context_from_daily_bars,
    compute_daily_context_from_intraday_bars,
    is_daily_eligible,
    merge_intraday_bars,
    require_expected_bar,
)
from m17.execution import (
    ConfirmationError,
    confirm_core_signal,
    entry_candidate_sort_key,
    entry_event_key,
    intrabar_trigger_key,
    observe_core_trigger,
)
from m17.feed import M6Feed, load_security_ids
from m17.scanner import prepare_scan_features, scan_prepared_features
from m17.state import EntryBook, StateError
from m17.telegram import (
    TelegramDelivery,
    credentials,
    format_accumulation_alert,
    format_m17_alert,
    format_provisional_alert,
)
from m17 import transport as yahoo_transport
from m17.universe import ABSOLUTE_MINIMUM_EQ, UniverseError, load_universe

ROOT = Path(__file__).resolve().parent
IST = ZoneInfo("Asia/Kolkata")
PREPARATION_START = time(8, 45)  # Matches workflow 17's scheduled start.
FIRST_CLOSE = time(9, 20)
LAST_CLOSE = time(15, 25)       # M6-compatible 74 closes; entry window ends earlier
CANDLE_MINUTES = 5


class PreparationError(RuntimeError):
    """Universe/feed coverage is insufficient; fail closed before scanning."""


def now_ist() -> datetime:
    """Naive Asia/Kolkata clock, matching the pinned engine's timestamps."""

    return datetime.now(IST).replace(tzinfo=None)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return float(default)


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, default)))
    except (TypeError, ValueError):
        return int(default)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return bool(default)
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true/false, 1/0, yes/no, or on/off")


def session_closes(day: date, first=FIRST_CLOSE, last=LAST_CLOSE) -> list[datetime]:
    """M6's 74 naive-IST close boundaries, 09:20 through 15:25 inclusive."""

    out = []
    current = datetime.combine(day, first)
    end = datetime.combine(day, last)
    while current <= end:
        out.append(current)
        current += timedelta(minutes=CANDLE_MINUTES)
    return out


def session_skip_reason(now: datetime, stop_after_ist: str | None = None) -> str | None:
    """Return why a live session should do no work, or ``None`` if it may start.

    Manual runs outside the scheduled preparation window are successful no-ops,
    not feed-coverage failures.  Explicit prepare-only/universe probes do not
    call this helper and remain available at any time.
    """

    if now.weekday() >= 5:
        return "weekend"
    if stop_after_ist:
        try:
            cutoff = datetime.strptime(stop_after_ist, "%H:%M").time()
        except ValueError as exc:
            raise ValueError("stop-after-ist must use HH:MM (24-hour IST)") from exc
        if now.time() > cutoff:
            return f"after {stop_after_ist} IST stop"
    if now.time() < PREPARATION_START:
        return "before 08:45 IST preparation window"
    return None


def next_wake_time(now: datetime, offset: float = 0.3, allow_rollover: bool = False):
    """Return (wake, candle_close), with wake exactly close+offset seconds."""

    for close in session_closes(now.date()):
        wake = close + timedelta(seconds=float(offset))
        if wake > now:
            return wake, close
    if not allow_rollover:
        return None, None
    day = now.date() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    close = session_closes(day)[0]
    return close + timedelta(seconds=float(offset)), close


class AuditLog:
    """Thread-safe local JSONL audit; credentials are never accepted as fields."""

    def __init__(self, path=None, clock=now_ist):
        self.path = Path(path) if path else None
        self.clock = clock
        self._lock = threading.Lock()
        self.records: list[dict] = []

    def append(self, record: dict) -> None:
        item = dict(record)
        item.setdefault("logged_at_ist", self.clock().isoformat())
        with self._lock:
            self.records.append(item)
            if not self.path:
                return
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(item, default=str, sort_keys=True) + "\n")
                    handle.flush()
            except Exception as exc:
                raise StateError(f"cannot write M17 audit log {self.path}: {exc}") from exc


@dataclass(frozen=True)
class EntryEvent:
    signal: object
    setup_timestamp: datetime


@dataclass
class SymbolResult:
    symbol: str
    bars: pd.DataFrame
    events: list[EntryEvent]
    new_setup: object | None
    source: str
    provisional: list[object] | None = None
    accumulation_watch: object | None = None


class ProvisionalMonitor:
    """Bounded forming-row polling for latest Core setups and accumulation watches.

    The monitor never scans authoritative entries or writes completed-bar
    buffers. It uses the same feed and global request pacing as the runner.
    ``stop`` prevents late dispatch after the next boundary; in-flight HTTP
    calls retain their existing timeouts.
    """

    def __init__(self, runner, boundary: datetime, *, poll_seconds: float | None = None):
        self.runner = runner
        self.boundary = pd.Timestamp(boundary)
        self.expected = self.boundary - pd.Timedelta(minutes=CANDLE_MINUTES)
        self.poll_seconds = float(runner.provisional_poll_seconds if poll_seconds is None else poll_seconds)
        if not math.isfinite(self.poll_seconds) or self.poll_seconds <= 0:
            raise ValueError("provisional poll interval must be finite and positive")
        self._stop_event = threading.Event()
        self._lifecycle_lock = threading.RLock()
        self._thread = threading.Thread(target=self.run, name="m17-provisional", daemon=True)
        setups = runner.book.load_setups()
        self.setups = {
            symbol: setup for symbol, setup in setups.items()
            if setup.track == "core_confirm_high"
            and pd.Timestamp(setup.timestamp) == self.expected
        }
        self.accumulation = {
            symbol: watch
            for symbol, watch in runner.accumulation_watch.items()
            if runner.accumulation_alerts and pd.Timestamp(watch.forming_timestamp) == self.boundary
        }
        self.symbols = sorted(set(self.setups) | set(self.accumulation))
        self.accumulation_watch_total = len(self.accumulation)

    def start(self) -> None:
        if self.symbols:
            self._thread.start()

    def stop(self) -> None:
        with self._lifecycle_lock:
            self._stop_event.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread.is_alive():
            self._thread.join(timeout)

    def _outside_window(self, observed_at: datetime) -> bool:
        ts = pd.Timestamp(observed_at)
        return ts < self.boundary or ts >= self.boundary + pd.Timedelta(minutes=CANDLE_MINUTES)

    def _poll_once(self) -> int:
        if not self.symbols or self._stop_event.is_set() or self.runner._stop.is_set():
            return 0
        poll_started = self.runner.clock()
        if self._outside_window(poll_started):
            return 0
        attempted = len(self.symbols)
        errors = 0
        triggers = 0
        accumulation_triggers = 0
        started = monotonic_time.monotonic()
        # Feed calls are parallel but share the runner's process-wide pacing.
        with ThreadPoolExecutor(
            max_workers=min(self.runner.workers, attempted),
            thread_name_prefix="m17-provisional-poll",
        ) as pool:
            futures = {
                pool.submit(self.runner.feed.intraday, symbol, poll_started): symbol
                for symbol in self.symbols
            }
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    incoming, source = future.result()
                except Exception as exc:
                    errors += 1
                    self.runner._audit(
                        "provisional_feed_error",
                        symbol=symbol,
                        boundary=self.boundary.isoformat(),
                        error=f"{type(exc).__name__}: {exc}",
                    )
                    continue
                if self._stop_event.is_set() or self.runner._stop.is_set():
                    break
                observed_at = self.runner.clock()
                if self._outside_window(observed_at):
                    continue
                try:
                    core_found = []
                    if symbol in self.setups:
                        core_found = self.runner._observe_provisional(
                            symbol,
                            self.setups[symbol],
                            incoming,
                            self.expected.to_pydatetime(),
                        )
                    accumulation_found = None
                    if symbol in self.accumulation:
                        accumulation_found = self.runner._observe_accumulation(
                            symbol, self.accumulation[symbol], incoming
                        )
                    with self._lifecycle_lock:
                        if self._stop_event.is_set() or self.runner._stop.is_set():
                            break
                        for trigger in core_found:
                            triggers += int(self.runner._dispatch_provisional(trigger))
                        if accumulation_found is not None:
                            claimed = int(self.runner._dispatch_accumulation(accumulation_found))
                            triggers += claimed
                            accumulation_triggers += claimed
                            # One warning per symbol/day: do not refetch or
                            # recompute this forming row after claim/dedup.
                            self.accumulation.pop(symbol, None)
                            if symbol not in self.setups:
                                self.symbols = [item for item in self.symbols if item != symbol]
                except Exception as exc:
                    # Feed/shape errors are visible and non-authoritative; state
                    # and delivery failures remain fatal to the whole runner.
                    if isinstance(exc, (StateError, RuntimeError)):
                        self.runner._fatal_error = exc
                        self.runner._stop.set()
                        self.runner._audit(
                            "provisional_monitor_fatal",
                            symbol=symbol,
                            error=f"{type(exc).__name__}: {exc}",
                        )
                        break
                    errors += 1
                    self.runner._audit(
                        "provisional_observation_error",
                        symbol=symbol,
                        source=source,
                        error=f"{type(exc).__name__}: {exc}",
                    )
        self.runner._audit(
            "provisional_poll",
            boundary=self.boundary.isoformat(),
            attempted=attempted,
            core_watch=len(self.setups),
            accumulation_watch=self.accumulation_watch_total,
            accumulation_remaining=len(self.accumulation),
            triggers=triggers,
            accumulation_triggers=accumulation_triggers,
            errors=errors,
            elapsed_s=monotonic_time.monotonic() - started,
            observed_at=self.runner.clock().isoformat(),
            feed_stats=feeds.feed_stats(),
        )
        return triggers

    def run(self) -> None:
        try:
            while not self._stop_event.is_set() and not self.runner._stop.is_set():
                if not self.symbols:
                    break
                started = monotonic_time.monotonic()
                self._poll_once()
                remaining = self.poll_seconds - (monotonic_time.monotonic() - started)
                if self._stop_event.wait(max(0.0, remaining)):
                    break
        except Exception as exc:
            self.runner._fatal_error = exc
            self.runner._stop.set()
            try:
                self.runner._audit(
                    "provisional_monitor_error",
                    boundary=self.boundary.isoformat(),
                    error=f"{type(exc).__name__}: {exc}",
                )
            except Exception:
                pass


class M17Runner:
    """Prepared full-universe scanner with deterministic boundary-batch dispatch."""

    def __init__(
        self,
        *,
        config=None,
        feed=None,
        universe_provider=None,
        book=None,
        notifier=None,
        audit=None,
        clock=now_ist,
        dry_run: bool = False,
        state_path=None,
        report_dir=None,
        workers: int | None = None,
        wake_offset: float | None = None,
        max_lag_seconds: float | None = None,
        retry_offsets=None,
        provisional_alerts: bool | None = None,
        accumulation_alerts: bool | None = None,
        min_coverage: float | None = None,
        min_warmup_bars: int | None = None,
    ):
        self.config = config or live_f19_config()
        self.clock = clock
        self.dry_run = bool(dry_run)
        if feed is None:
            # Install before M6Feed captures Yahoo and fetch_today so daily,
            # warmup, and live calls all share the same M17 request budget.
            yahoo_transport.install()
            feed = M6Feed(load_security_ids(ROOT / "dhan_security_ids.csv"))
        self.feed = feed
        self.universe_provider = universe_provider or load_universe
        self.workers = max(1, int(workers or _env_int("M17_FETCH_WORKERS", 16)))
        self.wake_offset = float(_env_float("M17_WAKE_OFFSET_SECONDS", 0.3) if wake_offset is None else wake_offset)
        self.max_lag_seconds = float(
            _env_float("M17_MAX_ALERT_LAG_SECONDS", 120.0) if max_lag_seconds is None else max_lag_seconds
        )
        self.min_coverage = float(_env_float("M17_MIN_FEED_COVERAGE", 0.80) if min_coverage is None else min_coverage)
        self.prepare_rate_limit_retries = _env_int("M17_PREPARE_RATE_LIMIT_RETRIES", 1)
        self.prepare_retry_max_wait = _env_float("M17_PREPARE_RETRY_MAX_WAIT", 90.0)
        if self.prepare_rate_limit_retries < 0 or not math.isfinite(self.prepare_retry_max_wait) or self.prepare_retry_max_wait < 0:
            raise ValueError("M17 preparation retry count/wait must be finite and non-negative")
        configured_warmup = int(_env_int("M17_MIN_WARMUP_BARS", 50) if min_warmup_bars is None else min_warmup_bars)
        # F19 names SMA(50), prior ATR(14), and a 12-bar breakout range.
        # Do not let a short response silently turn those into 3/7-bar
        # approximations merely because the pinned engine has graceful minima.
        required_warmup = max(
            1,
            int(self.config.baseline_bars),
            int(self.config.min_baseline_observations) + 1,
            int(self.config.breakout_lookback) + 1,
            int(self.config.atr_period) + 1,
        )
        self.min_warmup_bars = max(configured_warmup, required_warmup)
        if not math.isfinite(self.min_coverage) or not 0 < self.min_coverage <= 1:
            raise ValueError("M17_MIN_FEED_COVERAGE must be finite and in (0, 1]")
        if self.min_warmup_bars < 1 or not math.isfinite(self.max_lag_seconds) or self.max_lag_seconds < 0:
            raise ValueError("invalid M17 warmup/lag configuration")
        if not math.isfinite(self.wake_offset) or self.wake_offset < 0 or self.wake_offset > self.max_lag_seconds:
            raise ValueError("M17 wake offset must be finite and between zero and the freshness budget")
        if retry_offsets is None:
            raw = os.getenv("M17_RETRY_OFFSETS", "0.3,2.5,6,12")
            retry_offsets = tuple(float(x.strip()) for x in raw.split(",") if x.strip())
        self.retry_offsets = tuple(sorted(set(float(x) for x in retry_offsets)))
        if not self.retry_offsets or any(not math.isfinite(x) or x < 0 for x in self.retry_offsets):
            raise ValueError("M17_RETRY_OFFSETS must contain finite non-negative seconds")
        self.provisional_alerts = (
            _env_bool("M17_CORE_PROVISIONAL_ALERTS", False)
            if provisional_alerts is None
            else bool(provisional_alerts)
        )
        self.provisional_poll_seconds = float(_env_float("M17_PROVISIONAL_POLL_SECONDS", 1.0))
        if not math.isfinite(self.provisional_poll_seconds) or self.provisional_poll_seconds <= 0:
            raise ValueError("M17_PROVISIONAL_POLL_SECONDS must be finite and positive")
        self.accumulation_alerts = (
            _env_bool("M17_ACCUMULATION_ALERTS", True)
            if accumulation_alerts is None
            else bool(accumulation_alerts)
        )
        self.accumulation_min_elapsed_seconds = float(
            _env_float(
                "M17_ACCUMULATION_MIN_ELAPSED_SECONDS",
                float(getattr(self.config, "accumulation_min_elapsed_seconds", 60.0)),
            )
        )
        self.accumulation_max_watch = int(
            _env_int(
                "M17_ACCUMULATION_MAX_WATCH",
                int(getattr(self.config, "accumulation_max_watch", 32)),
            )
        )
        if not math.isfinite(self.accumulation_min_elapsed_seconds) or not (
            0 < self.accumulation_min_elapsed_seconds < CANDLE_MINUTES * 60
        ):
            raise ValueError("M17_ACCUMULATION_MIN_ELAPSED_SECONDS must be in (0, 300)")
        if self.accumulation_max_watch < 1:
            raise ValueError("M17_ACCUMULATION_MAX_WATCH must be positive")
        self.accumulation_max_base_range_pct = float(
            getattr(self.config, "accumulation_max_base_range_pct", 0.03)
        )
        self.accumulation_max_breakout_distance_pct = float(
            getattr(self.config, "accumulation_max_breakout_distance_pct", 0.02)
        )
        if not math.isfinite(self.accumulation_max_base_range_pct) or self.accumulation_max_base_range_pct <= 0:
            raise ValueError("accumulation maximum base range must be finite and positive")
        if (
            not math.isfinite(self.accumulation_max_breakout_distance_pct)
            or self.accumulation_max_breakout_distance_pct < 0
        ):
            raise ValueError("accumulation maximum breakout distance must be finite and non-negative")
        self.accumulation_watch: dict[str, object] = {}
        self.session_provisional_alerts = 0
        self.session_accumulation_alerts = 0
        self._provisional_counter_lock = threading.Lock()

        day = self.clock().date().isoformat()
        if book is None:
            book = EntryBook(state_path, day)
        self.book = book
        self.pending_setups = self.book.load_setups()
        self.notifier = notifier
        if not self.dry_run and self.notifier is None:
            raise RuntimeError("live M17 requires its dedicated TelegramDelivery; use --dry-run explicitly")
        report_dir = Path(report_dir) if report_dir else None
        if audit is None:
            audit_path = report_dir / f"session-{day}.jsonl" if report_dir else None
            audit = AuditLog(audit_path, clock=self.clock)
        self.audit = audit
        self.universe: list[str] = []
        self.eligible_symbols: list[str] = []
        self.daily_contexts: dict[str, dict] = {}
        self.buffers: dict[str, pd.DataFrame] = {}
        self.prepared_date: date | None = None
        self.session_cycles_run = 0
        self.session_alerts_claimed = 0
        self._stop = threading.Event()
        self._cycle_lock = threading.Lock()
        self._fatal_error: Exception | None = None

    def _audit(self, event: str, **fields) -> None:
        self.audit.append({"event": event, "model": "M17", "variant": F19_NAME, **fields})

    def stop(self) -> None:
        self._stop.set()

    def _raise_fatal(self) -> None:
        if self._fatal_error is not None:
            raise StateError(f"M17 delivery/state callback failed: {self._fatal_error}") from self._fatal_error

    def _parallel_daily(self, symbols: list[str]) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
        frames: dict[str, pd.DataFrame] = {}
        errors: dict[str, str] = {}
        if not symbols:
            return frames, errors
        with ThreadPoolExecutor(max_workers=min(self.workers, len(symbols)), thread_name_prefix="m17-daily") as pool:
            futures = {pool.submit(self.feed.daily, symbol): symbol for symbol in symbols}
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    frame = future.result()
                    if frame is not None and len(frame):
                        frames[symbol] = frame
                    else:
                        errors[symbol] = "empty daily response"
                except Exception as exc:
                    errors[symbol] = f"{type(exc).__name__}: {exc}"
        return frames, errors

    def _parallel_warmup(self, symbols: list[str], now: datetime) -> tuple[dict[str, pd.DataFrame], dict[str, str], dict[str, str]]:
        frames: dict[str, pd.DataFrame] = {}
        sources: dict[str, str] = {}
        errors: dict[str, str] = {}
        if not symbols:
            return frames, sources, errors
        with ThreadPoolExecutor(max_workers=min(self.workers, len(symbols)), thread_name_prefix="m17-warmup") as pool:
            futures = {pool.submit(self.feed.warmup, symbol, now): symbol for symbol in symbols}
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    frame, source = future.result()
                    completed = completed_bars(frame, now, CANDLE_MINUTES)
                    if len(completed) >= self.min_warmup_bars:
                        # Keep the full response until daily context has been
                        # rebuilt; only the rolling scan buffer is capped.
                        frames[symbol] = completed.reset_index(drop=True)
                        sources[symbol] = source
                    else:
                        errors[symbol] = f"insufficient completed warmup bars: {len(completed)}"
                except Exception as exc:
                    errors[symbol] = f"{type(exc).__name__}: {exc}"
        return frames, sources, errors

    def _wait_for_rate_limit_retry(self, delay: float) -> None:
        if self._stop.wait(max(0.0, delay)):
            raise PreparationError("interrupted during Yahoo rate-limit backoff")

    def _preparation_phase(self, phase: str, symbols: list[str], operation) -> tuple[dict, dict, dict, bool]:
        """Run a feed phase, retrying only missing symbols after a 429 cooldown.

        ``operation`` returns ``(frames, sources, errors)``.  Ordinary symbol
        failures are never retried by this helper.  The process-wide transport
        counters distinguish provider throttling from an ordinary empty bar.
        """

        frames: dict[str, pd.DataFrame] = {}
        sources: dict[str, str] = {}
        errors: dict[str, str] = {}
        pending = list(symbols)
        rate_limited = False
        for attempt in range(self.prepare_rate_limit_retries + 1):
            if not pending:
                break
            before = yahoo_transport.status()
            new_frames, new_sources, new_errors = operation(pending)
            frames.update(new_frames)
            sources.update(new_sources)
            errors.update(new_errors)
            for symbol in new_frames:
                errors.pop(symbol, None)
            pending = [symbol for symbol in pending if symbol not in new_frames]
            after = yahoo_transport.status()
            limited = (
                after["rate_limit_events"] > before["rate_limit_events"]
                or after["blocked_requests"] > before["blocked_requests"]
                or after["cooldown_seconds"] > 0
            )
            if not limited:
                break
            rate_limited = True
            if not pending:
                break
            delay = float(after["cooldown_seconds"])
            can_retry = attempt < self.prepare_rate_limit_retries and delay <= self.prepare_retry_max_wait
            self._audit(
                "yahoo_rate_limit" if can_retry else "yahoo_rate_limit_exhausted",
                phase=phase,
                attempt=attempt + 1,
                max_retries=self.prepare_rate_limit_retries,
                pending=len(pending),
                delay_s=delay,
                max_wait_s=self.prepare_retry_max_wait,
                budget=after,
            )
            if not can_retry:
                for symbol in pending:
                    errors[symbol] = (
                        f"Yahoo rate-limit cooldown {delay:.1f}s; "
                        + errors.get(symbol, "no usable response")
                    )
                print(
                    f"M17 Yahoo rate limit persisted during {phase}; "
                    f"{len(pending)} symbols remain unavailable after bounded retry handling",
                    flush=True,
                )
                break
            # A small margin avoids waking just before a monotonic cooldown ends.
            wait = delay + 0.05
            print(
                f"M17 Yahoo rate limit during {phase}; retrying {len(pending)} missing symbols "
                f"in {delay:.1f}s (retry {attempt + 1}/{self.prepare_rate_limit_retries})",
                flush=True,
            )
            self._wait_for_rate_limit_retry(wait)
        for symbol in pending:
            errors.setdefault(symbol, "no usable response")
        errors = {symbol: error for symbol, error in errors.items() if symbol not in frames}
        sources = {symbol: source for symbol, source in sources.items() if symbol in frames}
        return frames, sources, errors, rate_limited

    def _validate_live_throughput(self, ready_symbols: int) -> float:
        """Reject a ready universe whose request pacing cannot fit freshness.

        This is a necessary planning check, not a latency guarantee: HTTP time,
        retries, and batch dispatch still need headroom inside the same budget.
        """

        interval = float(yahoo_transport.status()["request_interval"])
        paced_seconds = float(ready_symbols) * interval
        if ready_symbols > 0 and paced_seconds >= self.max_lag_seconds:
            self._audit(
                "live_throughput_rejected",
                ready_symbols=ready_symbols,
                request_interval_s=interval,
                paced_seconds=paced_seconds,
                max_lag_s=self.max_lag_seconds,
            )
            raise PreparationError(
                f"live throughput {ready_symbols} symbols at {interval:.3f}s/request needs "
                f"{paced_seconds:.1f}s, which does not fit the {self.max_lag_seconds:.1f}s "
                "freshness budget; HTTP time and retries need additional headroom"
            )
        return paced_seconds

    def prepare_session(self, session_day: date | None = None) -> dict:
        """Attempt every official EQ symbol, then apply only data/eligibility filters."""

        started = monotonic_time.monotonic()
        today = session_day or self.clock().date()
        universe = self.universe_provider()
        self.universe = list(universe.symbols)
        if len(self.universe) < ABSOLUTE_MINIMUM_EQ:
            raise PreparationError(
                f"provider returned only {len(self.universe)} symbols; full-NSE floor is {ABSOLUTE_MINIMUM_EQ}"
            )
        if len(set(self.universe)) != len(self.universe):
            raise PreparationError("provider returned duplicate symbols; refusing to scan")
        self._audit(
            "universe_loaded",
            source=universe.source,
            universe_sha256=universe.sha256,
            universe_count=len(self.universe),
            universe_symbols=self.universe,
        )
        print(
            f"M17 universe: {len(self.universe)} official NSE EQ symbols from {universe.source} "
            f"sha256={universe.sha256}",
            flush=True,
        )

        feeds.reset_feed_stats()

        def daily_operation(symbols):
            daily_frames, daily_errors = self._parallel_daily(symbols)
            return daily_frames, {}, daily_errors

        daily_frames, _, daily_errors, daily_rate_limited = self._preparation_phase(
            "daily context", self.universe, daily_operation
        )
        contexts: dict[str, dict] = {}
        for symbol, frame in daily_frames.items():
            try:
                ctx = compute_daily_context_from_daily_bars(frame, today, self.config)
                if ctx is not None:
                    contexts[symbol] = ctx
                else:
                    daily_errors[symbol] = "fewer than five completed daily sessions"
            except Exception as exc:
                daily_errors[symbol] = f"daily context: {type(exc).__name__}: {exc}"
        coverage = len(contexts) / max(1, len(self.universe))
        self._audit(
            "daily_coverage",
            attempted=len(self.universe),
            usable=len(contexts),
            coverage=coverage,
            minimum=self.min_coverage,
            missing_count=len(daily_errors),
            missing_sample=sorted(daily_errors.items())[:100],
            feed_stats=feeds.feed_stats(),
            yahoo_budget=yahoo_transport.status(),
            rate_limited=daily_rate_limited,
        )
        print(f"M17 daily context: {len(contexts)}/{len(self.universe)} ({coverage:.1%})", flush=True)
        if coverage < self.min_coverage:
            suffix = " after Yahoo rate limiting" if daily_rate_limited else ""
            raise PreparationError(
                f"daily feed coverage {coverage:.1%} below {self.min_coverage:.1%}{suffix}; "
                "refusing a partial-universe scan"
            )

        candidates = sorted(
            symbol for symbol in self.universe
            if symbol in contexts and is_daily_eligible(contexts[symbol], self.config)
        )
        if not candidates:
            raise PreparationError("zero daily-eligible symbols; refusing to start blind")
        now = self.clock()
        warm_frames, warm_sources, warm_errors, warm_rate_limited = self._preparation_phase(
            "warmup", candidates, lambda symbols: self._parallel_warmup(symbols, now)
        )

        # Rebuild context from the same intraday history used by the scanner.
        # This removes the daily-close*volume approximation from final Early
        # turnover decisions whenever enough completed sessions are available.
        context_sources: dict[str, str] = {}
        for symbol, frame in list(warm_frames.items()):
            try:
                exact = compute_daily_context_from_intraday_bars(frame, today, self.config)
                if exact is not None:
                    contexts[symbol] = exact
                    context_sources[symbol] = "intraday-sum"
                else:
                    context_sources[symbol] = "daily-bar-fallback"
            except Exception as exc:
                # A corrupt history must not silently fall back to a different
                # entry rule.  Remove this symbol and let the coverage guard
                # decide whether the remaining universe is usable.
                warm_errors[symbol] = f"intraday context: {type(exc).__name__}: {exc}"
                context_sources[symbol] = "rejected"
                del warm_frames[symbol]
                warm_sources.pop(symbol, None)
        warm_coverage = len(warm_frames) / max(1, len(candidates))
        self._audit(
            "warmup_coverage",
            attempted=len(candidates),
            usable=len(warm_frames),
            coverage=warm_coverage,
            minimum=self.min_coverage,
            missing_count=len(warm_errors),
            missing_sample=sorted(warm_errors.items())[:100],
            sources={name: list(warm_sources.values()).count(name) for name in sorted(set(warm_sources.values()))},
            context_sources={name: list(context_sources.values()).count(name) for name in sorted(set(context_sources.values()))},
            feed_stats=feeds.feed_stats(),
            yahoo_budget=yahoo_transport.status(),
            rate_limited=warm_rate_limited,
        )
        print(f"M17 warmup: {len(warm_frames)}/{len(candidates)} daily-eligible ({warm_coverage:.1%})", flush=True)
        if warm_coverage < self.min_coverage:
            suffix = " after Yahoo rate limiting" if warm_rate_limited else ""
            raise PreparationError(
                f"warmup coverage {warm_coverage:.1%} below {self.min_coverage:.1%}{suffix}; "
                "refusing a partial scan"
            )
        if not warm_frames:
            raise PreparationError("zero symbols with usable intraday history; refusing to start blind")

        # Feed coverage and live work are different quantities.  Once exact
        # intraday context is available, remove only symbols that cannot produce
        # either track; approximate/shallow contexts remain fail-open.  This
        # reduces request count without changing any entry rule or hiding a
        # feed-coverage failure.
        eligible_symbols = sorted(
            symbol for symbol in warm_frames
            if is_daily_eligible(contexts.get(symbol), self.config, exact_turnover=True)
        )
        eligible_set = set(eligible_symbols)
        filtered_symbols = sorted(set(warm_frames) - eligible_set)
        self._audit(
            "exact_context_work_filter",
            usable_before=len(warm_frames),
            ready_after=len(eligible_symbols),
            filtered_count=len(filtered_symbols),
            filtered_sample=filtered_symbols[:100],
            rule="Early exact intraday-sum ADT cap; Core evaluated independently; fallbacks fail open",
        )
        print(
            f"M17 exact-context work filter: {len(warm_frames)} usable -> "
            f"{len(eligible_symbols)} live-ready ({len(filtered_symbols)} ineligible for both tracks)",
            flush=True,
        )
        if not eligible_symbols:
            raise PreparationError("zero symbols eligible for either track after exact-context filtering")

        live_paced_seconds = self._validate_live_throughput(len(eligible_symbols))
        self.daily_contexts = contexts
        self.buffers = {
            symbol: frame.tail(500).reset_index(drop=True)
            for symbol, frame in warm_frames.items()
            if symbol in eligible_set
        }
        self.eligible_symbols = eligible_symbols
        self.prepared_date = today
        result = {
            "date": today.isoformat(),
            "universe": len(self.universe),
            "daily_contexts": len(contexts),
            "daily_eligible": len(candidates),
            "warmup_usable": len(warm_frames),
            "exact_context_filtered": len(filtered_symbols),
            "ready": len(self.eligible_symbols),
            "daily_coverage": coverage,
            "warmup_coverage": warm_coverage,
            "intraday_contexts": sum(value == "intraday-sum" for value in context_sources.values()),
            "daily_context_fallbacks": sum(value == "daily-bar-fallback" for value in context_sources.values()),
            "rate_limited": daily_rate_limited or warm_rate_limited,
            "live_paced_seconds": live_paced_seconds,
            "live_freshness_budget_s": self.max_lag_seconds,
            "live_headroom_s": self.max_lag_seconds - live_paced_seconds,
            "elapsed_s": monotonic_time.monotonic() - started,
        }
        self._audit("session_prepared", **result)
        print(
            f"M17 live pacing estimate: {live_paced_seconds:.1f}s/"
            f"{self.max_lag_seconds:.1f}s freshness budget; "
            f"headroom={self.max_lag_seconds - live_paced_seconds:.1f}s before HTTP/retries",
            flush=True,
        )
        return result

    def _observe_provisional(self, symbol: str, setup, merged: pd.DataFrame, expected: datetime) -> list:
        """Return at most one explicitly provisional trigger for this feed pass.

        No forming row is written to the completed-bar buffer. The exact row
        and observation window are checked so a delayed/future response cannot
        manufacture an early confirmation.
        """

        if not self.provisional_alerts or setup is None or setup.track != "core_confirm_high":
            return []
        boundary = pd.Timestamp(expected) + pd.Timedelta(minutes=CANDLE_MINUTES)
        observed_at = self.clock()
        observed_ts = pd.Timestamp(observed_at)
        if observed_ts < boundary or observed_ts >= boundary + pd.Timedelta(minutes=CANDLE_MINUTES):
            return []
        rows = merged[pd.to_datetime(merged["timestamp"]) == boundary]
        if len(rows) != 1:
            self._audit(
                "provisional_forming_bar_unavailable",
                symbol=symbol,
                forming_timestamp=boundary.isoformat(),
                observed_at=observed_at.isoformat(),
                rows=len(rows),
            )
            return []
        try:
            trigger = observe_core_trigger(
                setup,
                rows.iloc[0],
                self.config,
                observed_at=observed_at,
                interval_minutes=CANDLE_MINUTES,
            )
        except ConfirmationError as exc:
            self._audit(
                "provisional_not_triggered",
                symbol=symbol,
                setup_timestamp=setup.timestamp.isoformat(),
                forming_timestamp=boundary.isoformat(),
                observed_at=observed_at.isoformat(),
                reason=str(exc),
            )
            return []
        return [trigger]

    def _observe_accumulation(self, symbol: str, watch, incoming: pd.DataFrame):
        """Evaluate one exact forming row against a completed-base watch."""

        if not self.accumulation_alerts or watch is None:
            return None
        closed = self.buffers.get(symbol)
        merged = merge_intraday_bars(closed, incoming)
        forming = pd.Timestamp(watch.forming_timestamp)
        rows = merged[pd.to_datetime(merged["timestamp"]) == forming]
        observed_at = self.clock()
        if len(rows) != 1:
            self._audit(
                "accumulation_forming_bar_unavailable",
                symbol=symbol,
                forming_timestamp=forming.isoformat(),
                observed_at=observed_at.isoformat(),
                rows=len(rows),
            )
            return None
        try:
            return observe_accumulation_trigger(
                closed,
                rows.iloc[0],
                self.config,
                watch=watch,
                daily_context=self.daily_contexts.get(symbol),
                observed_at=observed_at,
                min_elapsed_seconds=self.accumulation_min_elapsed_seconds,
            )
        except AccumulationError as exc:
            self._audit(
                "accumulation_not_triggered",
                symbol=symbol,
                setup_timestamp=watch.anchor_timestamp.isoformat(),
                forming_timestamp=forming.isoformat(),
                observed_at=observed_at.isoformat(),
                reason=str(exc),
            )
            return None

    def _analyze_symbol(self, symbol: str, expected: datetime, now: datetime) -> SymbolResult:
        """Fetch and analyze one symbol independently; no entry claim is made."""

        incoming, source = self.feed.intraday(symbol, now)
        merged = merge_intraday_bars(self.buffers.get(symbol), incoming)
        completed = completed_bars(merged, now, CANDLE_MINUTES)
        closed = require_expected_bar(completed, expected, now, CANDLE_MINUTES)
        row = closed[pd.to_datetime(closed["timestamp"]) == pd.Timestamp(expected)].iloc[0]
        events: list[EntryEvent] = []
        new_setup = None
        old_setup = self.pending_setups.get(symbol)
        confirmed = False
        if old_setup is not None:
            try:
                entry = confirm_core_signal(old_setup, row, self.config, interval_minutes=CANDLE_MINUTES)
                events.append(EntryEvent(entry, old_setup.timestamp))
                confirmed = True
            except ConfirmationError:
                # Expiry, gap rejection, no break, and actual-fill risk rejection
                # are all normal no-entry outcomes.  The current bar may setup anew.
                pass

        context = self.daily_contexts.get(symbol)
        features = None
        if not confirmed:
            features = prepare_scan_features(closed, self.config, daily_context=context)
            signals = scan_prepared_features(features, self.config, last_bar_only=True)
            for signal in signals:
                if signal.track == "early_2bar_close":
                    if (context or {}).get("avg_daily_turnover_source") != "intraday-sum":
                        # The Early track has a hard ADT cap.  A daily-bar
                        # approximation is not an exact implementation of
                        # that rule, so suppress rather than guess.
                        self._audit(
                            "entry_rejected_context",
                            symbol=symbol,
                            track=signal.track,
                            timestamp=signal.timestamp.isoformat(),
                            reason="Early ADT requires exact intraday-sum context",
                        )
                        continue
                    events.append(EntryEvent(signal, signal.timestamp))
                elif signal.track == "core_confirm_high":
                    new_setup = signal
                else:
                    raise ValueError(f"unsupported M17 signal track: {signal.track}")
        watch = None
        if self.accumulation_alerts:
            forming_timestamp = expected + timedelta(minutes=CANDLE_MINUTES)
            daily_key = accumulation_event_key(symbol, "5m", forming_timestamp)
            already_claimed = self.book.has_provisional(daily_key)
            if not already_claimed:
                try:
                    if features is None:
                        features = prepare_scan_features(closed, self.config, daily_context=context)
                    watch = build_accumulation_watch(
                        closed,
                        features,
                        self.config,
                        daily_context=context,
                        forming_timestamp=forming_timestamp,
                    )
                except Exception as exc:
                    # Provisional-only feature/watch failures are visible but
                    # cannot suppress an authoritative result. The state check
                    # above and all delivery/state work remain fail-closed.
                    self._audit(
                        "accumulation_watch_error",
                        symbol=symbol,
                        expected=expected.isoformat(),
                        error=f"{type(exc).__name__}: {exc}",
                    )
        provisional = self._observe_provisional(symbol, new_setup, merged, expected)
        return SymbolResult(symbol, closed, events, new_setup, source, provisional, watch)

    def _send_attempt(self, key: str, attempted_at: str, *, provisional: bool = False) -> None:
        """Record the actual transport attempt timestamp in state and audit."""

        self.book.mark_send_attempt(key, attempted_at, provisional=provisional)
        self._audit(
            "telegram_send_attempt",
            key=key,
            alert_kind="provisional" if provisional else "entry",
            send_attempted_at=attempted_at,
            timestamp_semantics="delivery worker immediately before Telegram transport; not queue time",
        )

    def _delivery_failed(self, key: str, exc: Exception, *, provisional: bool = False) -> None:
        self._fatal_error = exc
        self._stop.set()
        try:
            self._audit(
                "delivery_callback_error",
                key=key,
                alert_kind="provisional" if provisional else "entry",
                error=f"{type(exc).__name__}: {exc}",
            )
        except Exception:
            pass
        print(f"M17_FAIL delivery callback {key}: {type(exc).__name__}: {exc}", flush=True)

    def _delivery_done(self, future, key: str, boundary: datetime, queued_monotonic: float) -> None:
        try:
            ok, detail = future.result()
            finished = self.clock()
            delivery_s = monotonic_time.monotonic() - queued_monotonic
            attempted_at = self.book.send_attempted_at(key)
            self.book.mark_delivery(
                key,
                sent=bool(ok),
                detail=str(detail),
                finished_at=finished.isoformat(),
                delivery_latency_s=delivery_s,
                send_attempted_at=attempted_at,
            )
            self._audit(
                "telegram_delivery",
                key=key,
                alert_kind="entry",
                sent=bool(ok),
                detail=str(detail),
                send_attempted_at=attempted_at,
                queue_to_complete_s=delivery_s,
                total_after_close_s=(finished - boundary).total_seconds(),
            )
        except Exception as exc:
            self._delivery_failed(key, exc)

    def _provisional_delivery_done(self, future, key: str, boundary: datetime, queued_monotonic: float) -> None:
        try:
            ok, detail = future.result()
            finished = self.clock()
            delivery_s = monotonic_time.monotonic() - queued_monotonic
            attempted_at = self.book.send_attempted_at(key, provisional=True)
            self.book.mark_delivery(
                key,
                sent=bool(ok),
                detail=str(detail),
                finished_at=finished.isoformat(),
                delivery_latency_s=delivery_s,
                provisional=True,
                send_attempted_at=attempted_at,
            )
            self._audit(
                "telegram_delivery",
                key=key,
                alert_kind="provisional",
                sent=bool(ok),
                detail=str(detail),
                send_attempted_at=attempted_at,
                queue_to_complete_s=delivery_s,
                total_after_close_s=(finished - boundary).total_seconds(),
            )
        except Exception as exc:
            self._delivery_failed(key, exc, provisional=True)

    def _dispatch_provisional(self, trigger) -> bool:
        """Send a separate notice without claiming an entry or daily slot."""

        signal = trigger.signal
        key = intrabar_trigger_key(signal.symbol, signal.timeframe, trigger.setup_timestamp)
        record = self.book.claim_provisional(
            key,
            signal.symbol,
            signal,
            setup_timestamp=trigger.setup_timestamp,
            forming_timestamp=trigger.forming_timestamp,
            observed_at=trigger.observed_at.isoformat(),
        )
        if record is None:
            self._audit("provisional_suppressed", key=key, symbol=signal.symbol, reason="duplicate setup")
            return False
        with self._provisional_counter_lock:
            self.session_provisional_alerts += 1
        self._audit(
            "provisional_claimed",
            key=key,
            symbol=signal.symbol,
            setup_timestamp=trigger.setup_timestamp.isoformat(),
            forming_timestamp=trigger.forming_timestamp.isoformat(),
            observed_at=trigger.observed_at.isoformat(),
            observed_high=trigger.observed_high,
            setup_high=trigger.setup_high,
            indicative_entry_price=signal.entry_price,
            indicative_stop_price=signal.stop_price,
            entry_daily_count=self.book.daily_count(),
            consumes_entry_cap=False,
        )
        text = format_provisional_alert(trigger)
        print("\n" + text + "\n", flush=True)
        if self.dry_run:
            self.book.mark_delivery(
                key,
                sent=None,
                detail="dry-run; no Telegram message sent",
                finished_at=self.clock().isoformat(),
                delivery_latency_s=0.0,
                provisional=True,
                send_attempted_at=None,
            )
            self._audit("provisional_queued", key=key, dry_run=True, send_attempted_at=None)
            return True
        queued = monotonic_time.monotonic()
        self.notifier.send_async(
            text,
            callback=lambda future: self._provisional_delivery_done(future, key, trigger.forming_timestamp, queued),
            on_attempt=lambda attempted_at: self._send_attempt(key, attempted_at, provisional=True),
        )
        self._audit("provisional_queued", key=key, dry_run=False)
        return True

    def _dispatch_accumulation(self, trigger) -> bool:
        """Immediately send one accumulation warning without claiming an entry."""

        signal = trigger.signal
        key = accumulation_event_key(signal.symbol, signal.timeframe, trigger.forming_timestamp)
        record = self.book.claim_provisional(
            key,
            signal.symbol,
            signal,
            setup_timestamp=trigger.setup_timestamp,
            forming_timestamp=trigger.forming_timestamp,
            observed_at=trigger.observed_at.isoformat(),
        )
        if record is None:
            self._audit(
                "accumulation_suppressed",
                key=key,
                symbol=signal.symbol,
                reason="duplicate symbol/day warning",
            )
            return False
        with self._provisional_counter_lock:
            self.session_accumulation_alerts += 1
        self._audit(
            "accumulation_claimed",
            key=key,
            symbol=signal.symbol,
            setup_timestamp=trigger.setup_timestamp.isoformat(),
            forming_timestamp=trigger.forming_timestamp.isoformat(),
            observed_at=trigger.observed_at.isoformat(),
            elapsed_seconds=trigger.elapsed_seconds,
            observed_close=trigger.observed_close,
            observed_volume=trigger.observed_volume,
            projected_volume=trigger.projected_volume,
            projected_rvol=trigger.projected_rvol,
            projected_turnover_cr=trigger.projected_turnover_cr,
            base_range_pct=trigger.watch.base_range_pct,
            coil_spread_pct=trigger.watch.coil_spread_pct,
            indicative_entry_price=signal.entry_price,
            indicative_stop_price=signal.stop_price,
            entry_daily_count=self.book.daily_count(),
            consumes_entry_cap=False,
            volume_projection="observed_volume / (elapsed_seconds / 300); estimate only",
        )
        text = format_accumulation_alert(trigger)
        print("\n" + text + "\n", flush=True)
        if self.dry_run:
            self.book.mark_delivery(
                key,
                sent=None,
                detail="dry-run; no Telegram message sent",
                finished_at=self.clock().isoformat(),
                delivery_latency_s=0.0,
                provisional=True,
                send_attempted_at=None,
            )
            self._audit("accumulation_queued", key=key, dry_run=True, send_attempted_at=None)
            return True
        queued = monotonic_time.monotonic()
        forming_close = trigger.forming_timestamp + timedelta(minutes=CANDLE_MINUTES)
        self.notifier.send_async(
            text,
            callback=lambda future: self._provisional_delivery_done(future, key, forming_close, queued),
            on_attempt=lambda attempted_at: self._send_attempt(key, attempted_at, provisional=True),
        )
        self._audit("accumulation_queued", key=key, dry_run=False)
        return True

    def _dispatch_provisional_candidates(self, candidates: list) -> int:
        # Provisional ordering is independent of entry-candidate/cap ordering.
        claimed = 0
        ordered = sorted(
            candidates,
            key=lambda trigger: (
                trigger.forming_timestamp,
                trigger.observed_at,
                trigger.signal.symbol,
                trigger.setup_timestamp,
            ),
        )
        for trigger in ordered:
            claimed += int(self._dispatch_provisional(trigger))
        return claimed

    def _dispatch_event(self, event: EntryEvent, boundary: datetime) -> bool:
        signal = event.signal
        now = self.clock()
        latency = (now - boundary).total_seconds()
        key = entry_event_key(signal.symbol, signal.timeframe, event.setup_timestamp, signal.track)
        if latency < -0.25 or latency > self.max_lag_seconds:
            self._audit("stale_entry_rejected", key=key, symbol=signal.symbol, latency_s=latency, max_lag_s=self.max_lag_seconds)
            print(f"M17 stale entry rejected {signal.symbol}: {latency:.3f}s after close", flush=True)
            return False
        latency = max(0.0, latency)
        record = self.book.claim(
            key,
            signal.symbol,
            signal,
            setup_timestamp=event.setup_timestamp,
            claimed_at=now.isoformat(),
            max_per_day=self.config.max_trades_per_day,
        )
        if record is None:
            self._audit("entry_suppressed", key=key, symbol=signal.symbol, daily_count=self.book.daily_count())
            return False
        rank = int(record["rank"])
        provisional_key = intrabar_trigger_key(signal.symbol, signal.timeframe, event.setup_timestamp)
        core_followup = self.book.has_provisional(provisional_key)
        accumulation_followup = signal.track == "early_2bar_close" and self.book.has_provisional(
            accumulation_event_key(signal.symbol, signal.timeframe, event.setup_timestamp)
        )
        provisional_followup = core_followup or accumulation_followup
        text = format_m17_alert(
            signal,
            rank=rank,
            max_per_day=self.config.max_trades_per_day,
            dispatch_latency_s=latency,
            setup_timestamp=event.setup_timestamp,
            provisional_followup=provisional_followup,
            accumulation_followup=accumulation_followup,
        )
        self.session_alerts_claimed += 1
        self._audit(
            "entry_claimed",
            key=key,
            symbol=signal.symbol,
            track=signal.track,
            rank=rank,
            setup_timestamp=event.setup_timestamp.isoformat(),
            entry_timestamp=signal.timestamp.isoformat(),
            entry_price=signal.entry_price,
            structural_stop_price=getattr(signal, "structural_stop_price", None),
            structural_risk_pct=getattr(signal, "structural_risk_pct", None),
            stop_price=signal.stop_price,
            risk_pct=signal.risk_pct,
            hybrid_sl_risk_pct=getattr(signal, "hybrid_sl_risk_pct", None),
            sl_cap_applied=bool(getattr(signal, "sl_cap_applied", False)),
            tp1_price=signal.tp1_price,
            provisional_followup=provisional_followup,
            core_provisional_followup=core_followup,
            accumulation_followup=accumulation_followup,
            dispatch_latency_s=latency,
            daily_count=self.book.daily_count(),
        )
        print("\n" + text + "\n", flush=True)
        if self.dry_run:
            self._audit(
                "entry_queued",
                key=key,
                dry_run=True,
                send_attempted_at=None,
                queue_latency_s=(self.clock() - boundary).total_seconds(),
            )
            self.book.mark_delivery(
                key,
                sent=None,
                detail="dry-run; no Telegram message sent",
                finished_at=self.clock().isoformat(),
                delivery_latency_s=0.0,
                send_attempted_at=None,
            )
            return True
        queued = monotonic_time.monotonic()
        self.notifier.send_async(
            text,
            callback=lambda future: self._delivery_done(future, key, boundary, queued),
            on_attempt=lambda attempted_at: self._send_attempt(key, attempted_at),
        )
        self._audit(
            "entry_queued",
            key=key,
            dry_run=False,
            queue_latency_s=(self.clock() - boundary).total_seconds(),
        )
        return True

    def run_boundary_cycle(self, boundary: datetime, retry_offsets=None) -> list:
        """Run bounded retries, then claim fresh candidates in deterministic order."""

        if not self._cycle_lock.acquire(blocking=False):
            raise RuntimeError("overlapping M17 boundary cycle refused")
        cycle_started = monotonic_time.monotonic()
        try:
            self._raise_fatal()
            expected = boundary - timedelta(minutes=CANDLE_MINUTES)
            offsets = self.retry_offsets if retry_offsets is None else tuple(retry_offsets)
            if not offsets:
                raise ValueError("an M17 boundary cycle needs at least one offset")
            pending = list(self.eligible_symbols)
            fired: list = []
            candidates: list[EntryEvent] = []
            provisional_candidates: list = []
            provisional_fired = 0
            watch_candidates: dict[str, object] = {}
            self.accumulation_watch = {}
            processed_symbols: set[str] = set()
            for pass_index, offset in enumerate(offsets, start=1):
                if self._stop.is_set() or not pending:
                    break
                target = boundary + timedelta(seconds=float(offset))
                wait_s = (target - self.clock()).total_seconds()
                if wait_s > 0:
                    self._stop.wait(wait_s)
                self._raise_fatal()
                now = self.clock()
                lag = (now - boundary).total_seconds()
                if lag > self.max_lag_seconds:
                    self._audit("stale_cycle_rejected", boundary=boundary.isoformat(), lag_s=lag, pending=len(pending))
                    print(f"M17 stale cycle {boundary} rejected at +{lag:.1f}s", flush=True)
                    break
                feeds.reset_feed_stats()
                next_pending: list[str] = []
                attempted = len(pending)
                candidates_before_pass = len(candidates)
                provisional_before_pass = len(provisional_candidates)
                pass_started = monotonic_time.monotonic()
                with ThreadPoolExecutor(
                    max_workers=min(self.workers, len(pending)), thread_name_prefix="m17-poll"
                ) as pool:
                    futures = {
                        pool.submit(self._analyze_symbol, symbol, expected, now): symbol
                        for symbol in pending
                    }
                    for future in as_completed(futures):
                        symbol = futures[future]
                        try:
                            result = future.result()
                        except Exception as exc:
                            next_pending.append(symbol)
                            self._audit(
                                "symbol_feed_error",
                                symbol=symbol,
                                expected=expected.isoformat(),
                                pass_index=pass_index,
                                error=f"{type(exc).__name__}: {exc}",
                            )
                            continue
                        self.buffers[symbol] = result.bars
                        processed_symbols.add(symbol)
                        self.book.replace_setup(symbol, result.new_setup)
                        if result.new_setup is None:
                            self.pending_setups.pop(symbol, None)
                        else:
                            self.pending_setups[symbol] = result.new_setup
                        if result.accumulation_watch is not None:
                            watch_candidates[symbol] = result.accumulation_watch
                        # Hold claims until every bounded retry has finished so
                        # feed completion order cannot consume the daily cap.
                        candidates.extend(result.events)
                        provisional_candidates.extend(result.provisional or [])
                        self._audit(
                            "symbol_processed",
                            symbol=symbol,
                            source=result.source,
                            expected=expected.isoformat(),
                            pass_index=pass_index,
                            entries=len(result.events),
                            new_setup=result.new_setup is not None,
                            observed_latency_s=(self.clock() - boundary).total_seconds(),
                        )
                pending = next_pending
                self._audit(
                    "cycle_pass",
                    boundary=boundary.isoformat(),
                    expected=expected.isoformat(),
                    pass_index=pass_index,
                    offset_s=offset,
                    elapsed_s=monotonic_time.monotonic() - pass_started,
                    attempted=attempted,
                    processed=attempted - len(next_pending),
                    pass_coverage=(attempted - len(next_pending)) / max(1, attempted),
                    cumulative_coverage=len(processed_symbols) / max(1, len(self.eligible_symbols)),
                    pending=len(pending),
                    candidates_this_pass=len(candidates) - candidates_before_pass,
                    candidates_total=len(candidates),
                    provisional_this_pass=len(provisional_candidates) - provisional_before_pass,
                    provisional_total=len(provisional_candidates),
                    claimed_this_pass=0,
                    claimed_total=len(fired),
                    dispatch_deferred=True,
                    feed_stats=feeds.feed_stats(),
                )
                print(
                    f"M17 {expected.strftime('%H:%M')} pass {pass_index} (+{offset:g}s): "
                    f"pending={len(pending)} candidates={len(candidates)} "
                    f"provisional={len(provisional_candidates) - provisional_before_pass}",
                    flush=True,
                )
                provisional_fired += self._dispatch_provisional_candidates(
                    provisional_candidates[provisional_before_pass:]
                )
                self._raise_fatal()
            selected_watches = []
            if self.accumulation_alerts:
                try:
                    selected_watches = select_accumulation_watches(
                        watch_candidates.values(), self.accumulation_max_watch
                    )
                except Exception as exc:
                    self._audit(
                        "accumulation_watch_error",
                        boundary=boundary.isoformat(),
                        error=f"{type(exc).__name__}: {exc}",
                        scope="watch ranking; authoritative dispatch continues",
                    )
            self.accumulation_watch = {watch.symbol: watch for watch in selected_watches}
            self._audit(
                "accumulation_watch",
                boundary=boundary.isoformat(),
                forming_timestamp=(boundary).isoformat(),
                enabled=self.accumulation_alerts,
                candidates=len(watch_candidates),
                selected=len(selected_watches),
                omitted=max(0, len(watch_candidates) - len(selected_watches)),
                max_watch=self.accumulation_max_watch,
                symbols=[watch.symbol for watch in selected_watches],
                authoritative_universe_count=len(self.eligible_symbols),
                coverage_scope="best-effort provisional polling only; authoritative scan unchanged",
            )
            self._raise_fatal()
            if candidates and not self._stop.is_set():
                ordered_candidates = sorted(
                    candidates,
                    key=lambda event: entry_candidate_sort_key(
                        entry_timestamp=event.signal.timestamp,
                        setup_timestamp=event.setup_timestamp,
                        relative_volume=event.signal.relative_volume,
                        symbol=event.signal.symbol,
                        timeframe=event.signal.timeframe,
                        track=event.signal.track,
                    ),
                )
                dispatch_started = monotonic_time.monotonic()
                for event in ordered_candidates:
                    # Recheck freshness at actual dispatch; batching never
                    # extends the 120-second entry/cycle freshness ceiling.
                    if self._dispatch_event(event, boundary):
                        fired.append(event.signal)
                self._audit(
                    "cycle_dispatch",
                    boundary=boundary.isoformat(),
                    candidates=len(ordered_candidates),
                    claimed=len(fired),
                    not_claimed=len(ordered_candidates) - len(fired),
                    candidate_order=[event.signal.symbol for event in ordered_candidates],
                    elapsed_s=monotonic_time.monotonic() - dispatch_started,
                    dispatch_latency_s=(self.clock() - boundary).total_seconds(),
                )
                print(
                    f"M17 {expected.strftime('%H:%M')} dispatch: "
                    f"candidates={len(ordered_candidates)} claimed={len(fired)} "
                    f"not_claimed={len(ordered_candidates) - len(fired)}",
                    flush=True,
                )
            elif candidates:
                self._audit(
                    "cycle_dispatch_skipped",
                    boundary=boundary.isoformat(),
                    candidates=len(candidates),
                    reason="runner stopped",
                )
            self.session_cycles_run += 1
            cycle_lag_s = (self.clock() - boundary).total_seconds()
            self._audit(
                "cycle_complete",
                boundary=boundary.isoformat(),
                attempted=len(self.eligible_symbols),
                processed=len(processed_symbols),
                coverage=len(processed_symbols) / max(1, len(self.eligible_symbols)),
                missing=len(pending),
                candidates=len(candidates),
                claims=len(fired),
                provisional_candidates=len(provisional_candidates),
                provisional_claims=provisional_fired,
                accumulation_watch=len(self.accumulation_watch),
                accumulation_session_claims=self.session_accumulation_alerts,
                cycle_wall_s=monotonic_time.monotonic() - cycle_started,
                cycle_lag_s=cycle_lag_s,
                max_lag_s=self.max_lag_seconds,
                within_freshness_budget=-0.25 <= cycle_lag_s <= self.max_lag_seconds,
            )
            self._raise_fatal()
            return fired
        finally:
            self._cycle_lock.release()

    def _sleep_until(self, target: datetime) -> None:
        warmed = False
        while not self._stop.is_set():
            self._raise_fatal()
            remaining = (target - self.clock()).total_seconds()
            if remaining <= 0:
                return
            if not warmed and remaining <= 5.0:
                warmed = True
                # Warm the shared M6 Yahoo cookie/crumb without blocking the wake.
                threading.Thread(target=feeds.warm_yahoo_session, daemon=True, name="m17-yahoo-warm").start()
            self._stop.wait(min(remaining, 1.0 if remaining < 60 else 20.0))

    def run_session(self, *, stop_after_ist: str | None = None, max_runtime_minutes: int | None = None) -> None:
        started = monotonic_time.monotonic()
        now = self.clock()
        skip_reason = session_skip_reason(now, stop_after_ist)
        if skip_reason:
            self._audit("session_skipped", reason=skip_reason, now=now.isoformat())
            print(f"M17 session skipped: {skip_reason}; no feed preparation or alerts", flush=True)
            return
        stats = self.prepare_session(now.date())
        startup = (
            f"🟢 M17 F19 research scanner online | universe={stats['universe']} NSE EQ | "
            f"ready={stats['ready']} | feed=M6 Yahoo→Dhan fallback | close+{self.wake_offset:g}s best effort | "
            f"early close + next-bar core confirm | hybrid SL={self.config.hybrid_sl_risk_pct} | "
            f"provisional Core={'on' if self.provisional_alerts else 'off'} | "
            f"accumulation={'on' if self.accumulation_alerts else 'off'} "
            f"(watch<={self.accumulation_max_watch}) | alerts only, no orders"
        )
        print(startup, flush=True)
        self._audit(
            "session_started",
            **stats,
            core_provisional_enabled=self.provisional_alerts,
            accumulation_enabled=self.accumulation_alerts,
            accumulation_min_elapsed_seconds=self.accumulation_min_elapsed_seconds,
            accumulation_max_watch=self.accumulation_max_watch,
            accumulation_max_base_range_pct=self.accumulation_max_base_range_pct,
            accumulation_max_breakout_distance_pct=self.accumulation_max_breakout_distance_pct,
            authoritative_completed_bar_behavior_unchanged=True,
            orders_enabled=False,
        )
        if self.notifier and not self.dry_run:
            self.notifier.send_async(startup)

        monitor = None
        monitors = []
        try:
            for close in session_closes(now.date()):
                if stop_after_ist and close.strftime("%H:%M") > stop_after_ist:
                    break
                if max_runtime_minutes and (monotonic_time.monotonic() - started) / 60 >= max_runtime_minutes:
                    break
                wake = close + timedelta(seconds=self.wake_offset)
                current = self.clock()
                if current > wake + timedelta(seconds=self.max_lag_seconds):
                    if monitor is not None:
                        monitor.stop()
                        monitor = None
                    self._audit("cycle_skipped_stale", boundary=close.isoformat(), now=current.isoformat())
                    continue
                # The previous monitor runs during this wait, then is stopped
                # before any completed-bar analysis for the new boundary.
                self._sleep_until(wake)
                if monitor is not None:
                    monitor.stop()
                    monitor = None
                if self._stop.is_set():
                    self._raise_fatal()
                    break
                offsets = (self.wake_offset,) + tuple(x for x in self.retry_offsets if x > self.wake_offset)
                self.run_boundary_cycle(close, retry_offsets=offsets)
                if (self.provisional_alerts or self.accumulation_alerts) and not self._stop.is_set():
                    monitor = ProvisionalMonitor(self, close)
                    monitors.append(monitor)
                    monitor.start()
        finally:
            if monitor is not None:
                monitor.stop()
            for item in monitors:
                item.stop()
            # Feed calls use their existing bounded HTTP timeouts. Joining here
            # prevents a late monitor send after TelegramDelivery.close().
            for item in monitors:
                item.join()
        self._raise_fatal()
        self._audit(
            "session_complete",
            cycles=self.session_cycles_run,
            claims=self.session_alerts_claimed,
            provisional_alerts=self.session_provisional_alerts,
            accumulation_alerts=self.session_accumulation_alerts,
            daily_count=self.book.daily_count(),
        )

    def run_once(self) -> list:
        now = self.clock()
        if now.weekday() >= 5:
            raise PreparationError("weekend: refusing to prepare or replay an M17 session")
        # Validate timing before any universe/feed work.  The old order could
        # download the full NSE history and only then discover a closed market.
        eligible = [close for close in session_closes(now.date()) if close + timedelta(seconds=self.wake_offset) <= now]
        if not eligible:
            raise PreparationError("no completed M6 close is available for --once; no feed preparation attempted")
        close = eligible[-1]
        if (now - close).total_seconds() > self.max_lag_seconds:
            raise PreparationError(f"latest close {close} is stale; refusing to replay it without feed preparation")
        self.prepare_session(now.date())
        accumulation_enabled = self.accumulation_alerts
        self.accumulation_alerts = False
        try:
            fired = self.run_boundary_cycle(close, retry_offsets=(0.0,))
        finally:
            self.accumulation_alerts = accumulation_enabled
        self._audit(
            "accumulation_once",
            enabled=accumulation_enabled,
            watches=0,
            forming_monitor=False,
            reason="--once is completed-bar only; use --session for forming warnings",
        )
        return fired


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--session", action="store_true", help="Aligned full entry-window session (default)")
    mode.add_argument(
        "--once",
        action="store_true",
        help="Prepare and scan only the latest fresh close; no forming-candle monitor",
    )
    mode.add_argument("--prepare-only", action="store_true", help="Validate official universe and feed coverage; no scan")
    mode.add_argument("--test-alert", action="store_true", help="Send one dedicated-M17 Telegram self-test")
    mode.add_argument("--check-universe", action="store_true", help="Fetch/validate official NSE EQ universe only")
    parser.add_argument("--dry-run", action="store_true", help="Print entries; never send Telegram or write live state")
    parser.add_argument(
        "--core-provisional-alerts",
        action="store_true",
        default=None,
        help="Opt in to non-authoritative Core forming-candle notices (default: off)",
    )
    parser.add_argument(
        "--accumulation-alerts",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable/disable provisional forming-base warnings (default: on)",
    )
    parser.add_argument("--stop-after-ist", default=None, help="Session cutoff HH:MM; the equal close is included")
    parser.add_argument("--max-runtime-min", type=int, default=None)
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--state-file", default=str(ROOT / "state17.json"))
    parser.add_argument("--report-dir", default=str(ROOT / "reports" / "M17"), help="Empty string disables JSONL audits")
    parser.add_argument("--min-coverage", type=float, default=None)
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    delivery = None
    runner = None
    status = 0
    try:
        if args.test_alert:
            token, chat = credentials()
            delivery = TelegramDelivery(token, chat, workers=1)
            ok, detail = delivery.send(
                "✅ M17 dedicated Telegram connection verified. "
                "F19 full-NSE-EQ paper-research alerts only; no orders."
            )
            print(f"M17 Telegram self-test: {detail}", flush=True)
            status = 0 if ok else 1
        elif args.check_universe:
            universe = load_universe()
            print(
                f"M17 official universe OK: {len(universe.symbols)} EQ symbols | "
                f"{universe.source} | sha256={universe.sha256}",
                flush=True,
            )
        else:
            probe_now = now_ist()
            skip_reason = (
                None
                if args.prepare_only or args.once
                else session_skip_reason(probe_now, args.stop_after_ist)
            )
            if skip_reason:
                # Closed-market manual sessions are successful no-ops.  Do this
                # before credentials/feed construction so no network or alert is
                # possible and a missing bot secret cannot mask the real reason.
                report_dir = Path(args.report_dir) if args.report_dir else None
                audit_path = report_dir / f"session-{probe_now.date().isoformat()}.jsonl" if report_dir else None
                audit = AuditLog(audit_path, clock=lambda: probe_now)
                audit.append(
                    {
                        "event": "session_skipped",
                        "model": "M17",
                        "variant": F19_NAME,
                        "reason": skip_reason,
                        "now": probe_now.isoformat(),
                    }
                )
                print(f"M17 session skipped: {skip_reason}; no feed preparation or alerts", flush=True)
            else:
                dry = bool(args.dry_run)
                if not dry:
                    delivery = TelegramDelivery(*credentials())
                runner = M17Runner(
                    notifier=delivery,
                    dry_run=dry,
                    state_path=None if dry else args.state_file,
                    report_dir=args.report_dir or None,
                    workers=args.workers,
                    min_coverage=args.min_coverage,
                    provisional_alerts=args.core_provisional_alerts,
                    accumulation_alerts=args.accumulation_alerts,
                )
                if args.prepare_only:
                    print(json.dumps(runner.prepare_session(), indent=2, default=str), flush=True)
                elif args.once:
                    fired = runner.run_once()
                    print(f"M17 one-shot complete: {len(fired)} entries claimed", flush=True)
                else:
                    runner.run_session(stop_after_ist=args.stop_after_ist, max_runtime_minutes=args.max_runtime_min)
    except (UniverseError, PreparationError, StateError, RuntimeError, ValueError) as exc:
        print(f"M17_FAIL {type(exc).__name__}: {exc}", flush=True)
        status = 1
    finally:
        if delivery is not None:
            delivery.close()

    # close() drains every async callback before delivery health is evaluated.
    if runner is not None:
        try:
            runner._raise_fatal()
            snapshot = runner.book.snapshot()
            incomplete = [
                key for key, record in snapshot["entries"].items()
                if record.get("status") in {"claimed", "failed"}
            ]
            incomplete += [
                key for key, record in snapshot.get("provisional", {}).items()
                if record.get("status") in {"provisional_claimed", "failed"}
            ]
            if incomplete:
                raise StateError(f"{len(incomplete)} M17 alerts have incomplete/failed delivery")
        except StateError as exc:
            print(f"M17_FAIL {exc}", flush=True)
            status = 1
    if delivery is not None and delivery.failed_count:
        print(f"M17_FAIL Telegram delivery failures: {delivery.failed_count}", flush=True)
        status = 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
