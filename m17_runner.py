#!/usr/bin/env python3
"""M17 PDF/F19 full-NSE-EQ entry alerts on the M6 feed (paper research only).

Early entries dispatch at their completed signal bar's close+1 second.  Core
setups are not entries: they dispatch only when the next completed 5m bar
confirms the signal high, at that confirming bar's close+1 second.  Every
symbol is evaluated as its feed future completes; there is no end-of-batch
wait and no artificial alert sleep.  Missing bars alone get targeted retries.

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
from m17 import F19_NAME, pdf_f19_config
from m17.daily import (
    completed_bars,
    compute_daily_context_from_daily_bars,
    compute_daily_context_from_intraday_bars,
    is_daily_eligible,
    merge_intraday_bars,
    require_expected_bar,
)
from m17.execution import ConfirmationError, confirm_core_signal, entry_event_key
from m17.feed import M6Feed, load_security_ids
from m17.scanner import scan_bars
from m17.state import EntryBook, StateError
from m17.telegram import TelegramDelivery, credentials, format_m17_alert
from m17.universe import ABSOLUTE_MINIMUM_EQ, UniverseError, load_universe

ROOT = Path(__file__).resolve().parent
IST = ZoneInfo("Asia/Kolkata")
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


def session_closes(day: date, first=FIRST_CLOSE, last=LAST_CLOSE) -> list[datetime]:
    """M6's 74 naive-IST close boundaries, 09:20 through 15:25 inclusive."""

    out = []
    current = datetime.combine(day, first)
    end = datetime.combine(day, last)
    while current <= end:
        out.append(current)
        current += timedelta(minutes=CANDLE_MINUTES)
    return out


def next_wake_time(now: datetime, offset: float = 1.0, allow_rollover: bool = False):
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


class M17Runner:
    """Prepared full-universe scanner with immediate per-symbol entry dispatch."""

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
        min_coverage: float | None = None,
        min_warmup_bars: int | None = None,
    ):
        self.config = config or pdf_f19_config()
        self.clock = clock
        self.dry_run = bool(dry_run)
        self.feed = feed or M6Feed(load_security_ids(ROOT / "dhan_security_ids.csv"))
        self.universe_provider = universe_provider or load_universe
        self.workers = max(1, int(workers or _env_int("M17_FETCH_WORKERS", 16)))
        self.wake_offset = float(_env_float("M17_WAKE_OFFSET_SECONDS", 1.0) if wake_offset is None else wake_offset)
        self.max_lag_seconds = float(
            _env_float("M17_MAX_ALERT_LAG_SECONDS", 120.0) if max_lag_seconds is None else max_lag_seconds
        )
        self.min_coverage = float(_env_float("M17_MIN_FEED_COVERAGE", 0.80) if min_coverage is None else min_coverage)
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
            raw = os.getenv("M17_RETRY_OFFSETS", "1,5,12,22")
            retry_offsets = tuple(float(x.strip()) for x in raw.split(",") if x.strip())
        self.retry_offsets = tuple(sorted(set(float(x) for x in retry_offsets)))
        if not self.retry_offsets or any(not math.isfinite(x) or x < 0 for x in self.retry_offsets):
            raise ValueError("M17_RETRY_OFFSETS must contain finite non-negative seconds")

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
        daily_frames, daily_errors = self._parallel_daily(self.universe)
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
        )
        print(f"M17 daily context: {len(contexts)}/{len(self.universe)} ({coverage:.1%})", flush=True)
        if coverage < self.min_coverage:
            raise PreparationError(
                f"daily feed coverage {coverage:.1%} below {self.min_coverage:.1%}; refusing a partial-universe scan"
            )

        candidates = sorted(
            symbol for symbol in self.universe
            if symbol in contexts and is_daily_eligible(contexts[symbol], self.config)
        )
        if not candidates:
            raise PreparationError("zero daily-eligible symbols; refusing to start blind")
        now = self.clock()
        warm_frames, warm_sources, warm_errors = self._parallel_warmup(candidates, now)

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
        )
        print(f"M17 warmup: {len(warm_frames)}/{len(candidates)} daily-eligible ({warm_coverage:.1%})", flush=True)
        if warm_coverage < self.min_coverage:
            raise PreparationError(
                f"warmup coverage {warm_coverage:.1%} below {self.min_coverage:.1%}; refusing a partial scan"
            )
        if not warm_frames:
            raise PreparationError("zero symbols with usable intraday history; refusing to start blind")

        self.daily_contexts = contexts
        self.buffers = {
            symbol: frame.tail(500).reset_index(drop=True)
            for symbol, frame in warm_frames.items()
        }
        self.eligible_symbols = sorted(warm_frames)
        self.prepared_date = today
        result = {
            "date": today.isoformat(),
            "universe": len(self.universe),
            "daily_contexts": len(contexts),
            "daily_eligible": len(candidates),
            "ready": len(self.eligible_symbols),
            "daily_coverage": coverage,
            "warmup_coverage": warm_coverage,
            "intraday_contexts": sum(value == "intraday-sum" for value in context_sources.values()),
            "daily_context_fallbacks": sum(value == "daily-bar-fallback" for value in context_sources.values()),
            "elapsed_s": monotonic_time.monotonic() - started,
        }
        self._audit("session_prepared", **result)
        return result

    def _analyze_symbol(self, symbol: str, expected: datetime, now: datetime) -> SymbolResult:
        """Fetch and analyze one symbol independently; no shared mutable writes."""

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

        if not confirmed:
            signals = scan_bars(
                closed,
                self.config,
                daily_context=self.daily_contexts.get(symbol),
                last_bar_only=True,
            )
            for signal in signals:
                if signal.track == "early_2bar_close":
                    context = self.daily_contexts.get(symbol) or {}
                    if context.get("avg_daily_turnover_source") != "intraday-sum":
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
        return SymbolResult(symbol, closed, events, new_setup, source)

    def _delivery_done(self, future, key: str, boundary: datetime, queued_monotonic: float) -> None:
        try:
            ok, detail = future.result()
            finished = self.clock()
            delivery_s = monotonic_time.monotonic() - queued_monotonic
            self.book.mark_delivery(
                key,
                sent=bool(ok),
                detail=str(detail),
                finished_at=finished.isoformat(),
                delivery_latency_s=delivery_s,
            )
            self._audit(
                "telegram_delivery",
                key=key,
                sent=bool(ok),
                detail=str(detail),
                queue_to_complete_s=delivery_s,
                total_after_close_s=(finished - boundary).total_seconds(),
            )
        except Exception as exc:
            self._fatal_error = exc
            self._stop.set()
            try:
                self._audit("delivery_callback_error", key=key, error=f"{type(exc).__name__}: {exc}")
            except Exception:
                pass
            print(f"M17_FAIL delivery callback {key}: {type(exc).__name__}: {exc}", flush=True)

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
        text = format_m17_alert(
            signal,
            rank=rank,
            max_per_day=self.config.max_trades_per_day,
            dispatch_latency_s=latency,
            setup_timestamp=event.setup_timestamp,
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
            stop_price=signal.stop_price,
            tp1_price=signal.tp1_price,
            dispatch_latency_s=latency,
            daily_count=self.book.daily_count(),
        )
        print("\n" + text + "\n", flush=True)
        if self.dry_run:
            self._audit(
                "entry_queued",
                key=key,
                dry_run=True,
                queue_latency_s=(self.clock() - boundary).total_seconds(),
            )
            self.book.mark_delivery(
                key,
                sent=None,
                detail="dry-run; no Telegram message sent",
                finished_at=self.clock().isoformat(),
                delivery_latency_s=0.0,
            )
            return True
        queued = monotonic_time.monotonic()
        self.notifier.send_async(
            text,
            callback=lambda future: self._delivery_done(future, key, boundary, queued),
        )
        self._audit(
            "entry_queued",
            key=key,
            dry_run=False,
            queue_latency_s=(self.clock() - boundary).total_seconds(),
        )
        return True

    def run_boundary_cycle(self, boundary: datetime, retry_offsets=None) -> list:
        """Run close+1 and targeted missing-bar retries with streaming dispatch."""

        if not self._cycle_lock.acquire(blocking=False):
            raise RuntimeError("overlapping M17 boundary cycle refused")
        try:
            self._raise_fatal()
            expected = boundary - timedelta(minutes=CANDLE_MINUTES)
            offsets = self.retry_offsets if retry_offsets is None else tuple(retry_offsets)
            if not offsets:
                raise ValueError("an M17 boundary cycle needs at least one offset")
            pending = list(self.eligible_symbols)
            fired: list = []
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
                claims_before_pass = len(fired)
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
                        for event in result.events:
                            if self._dispatch_event(event, boundary):
                                fired.append(event.signal)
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
                    claimed_this_pass=len(fired) - claims_before_pass,
                    claimed_total=len(fired),
                    feed_stats=feeds.feed_stats(),
                )
                print(
                    f"M17 {expected.strftime('%H:%M')} pass {pass_index} (+{offset:g}s): "
                    f"pending={len(pending)} claimed={len(fired)}",
                    flush=True,
                )
            self.session_cycles_run += 1
            self._audit(
                "cycle_complete",
                boundary=boundary.isoformat(),
                attempted=len(self.eligible_symbols),
                processed=len(processed_symbols),
                coverage=len(processed_symbols) / max(1, len(self.eligible_symbols)),
                missing=len(pending),
                claims=len(fired),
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
        if now.weekday() >= 5:
            self._audit("session_skipped", reason="weekend")
            return
        if stop_after_ist and now.strftime("%H:%M") > stop_after_ist:
            self._audit("session_skipped", reason="after stop", now=now.isoformat())
            return
        stats = self.prepare_session(now.date())
        startup = (
            f"🟢 M17 F19 research scanner online | universe={stats['universe']} NSE EQ | "
            f"ready={stats['ready']} | feed=M6 Yahoo→Dhan fallback | close+1s best effort | "
            "early close + next-bar core confirm | alerts only, no orders"
        )
        print(startup, flush=True)
        self._audit("session_started", **stats)
        if self.notifier and not self.dry_run:
            self.notifier.send_async(startup)

        for close in session_closes(now.date()):
            if stop_after_ist and close.strftime("%H:%M") > stop_after_ist:
                break
            if max_runtime_minutes and (monotonic_time.monotonic() - started) / 60 >= max_runtime_minutes:
                break
            wake = close + timedelta(seconds=self.wake_offset)
            current = self.clock()
            if current > wake + timedelta(seconds=self.max_lag_seconds):
                self._audit("cycle_skipped_stale", boundary=close.isoformat(), now=current.isoformat())
                continue
            self._sleep_until(wake)
            if self._stop.is_set():
                self._raise_fatal()
                break
            offsets = (self.wake_offset,) + tuple(x for x in self.retry_offsets if x > self.wake_offset)
            self.run_boundary_cycle(close, retry_offsets=offsets)
        self._audit(
            "session_complete",
            cycles=self.session_cycles_run,
            claims=self.session_alerts_claimed,
            daily_count=self.book.daily_count(),
        )

    def run_once(self) -> list:
        now = self.clock()
        if now.weekday() >= 5:
            raise PreparationError("weekend: refusing to prepare or replay an M17 session")
        self.prepare_session(now.date())
        eligible = [close for close in session_closes(now.date()) if close + timedelta(seconds=self.wake_offset) <= now]
        if not eligible:
            raise PreparationError("no completed M6 close is available for --once")
        close = eligible[-1]
        if (now - close).total_seconds() > self.max_lag_seconds:
            raise PreparationError(f"latest close {close} is stale; refusing to replay it")
        return self.run_boundary_cycle(close, retry_offsets=(0.0,))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--session", action="store_true", help="Aligned full entry-window session (default)")
    mode.add_argument("--once", action="store_true", help="Prepare and scan only the latest fresh close")
    mode.add_argument("--prepare-only", action="store_true", help="Validate official universe and feed coverage; no scan")
    mode.add_argument("--test-alert", action="store_true", help="Send one dedicated-M17 Telegram self-test")
    mode.add_argument("--check-universe", action="store_true", help="Fetch/validate official NSE EQ universe only")
    parser.add_argument("--dry-run", action="store_true", help="Print entries; never send Telegram or write live state")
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
            dry = bool(args.dry_run)
            if not dry:
                delivery = TelegramDelivery(*credentials())
            feed = M6Feed(load_security_ids(ROOT / "dhan_security_ids.csv"))
            runner = M17Runner(
                feed=feed,
                notifier=delivery,
                dry_run=dry,
                state_path=None if dry else args.state_file,
                report_dir=args.report_dir or None,
                workers=args.workers,
                min_coverage=args.min_coverage,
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
            incomplete = [
                key for key, record in runner.book.snapshot()["entries"].items()
                if record.get("status") in {"claimed", "failed"}
            ]
            if incomplete:
                raise StateError(f"{len(incomplete)} M17 entries have incomplete/failed delivery")
        except StateError as exc:
            print(f"M17_FAIL {exc}", flush=True)
            status = 1
    if delivery is not None and delivery.failed_count:
        print(f"M17_FAIL Telegram delivery failures: {delivery.failed_count}", flush=True)
        status = 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
