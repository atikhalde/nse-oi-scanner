"""M17-process-only Yahoo pacing and HTTP 429 circuit breaking.

The shared M6 feed is wrapped only when a real M17 runner is constructed.  A
single request budget is shared by daily, warmup, and live-cycle workers so a
provider-wide rate limit cannot turn into one immediate request per symbol.
"""
from __future__ import annotations

import functools
import math
import os
import threading
import time


class YahooBudget:
    """Thread-safe request spacing and cooldown state for one M17 process."""

    def __init__(self, *, clock=time.monotonic, sleeper=time.sleep):
        self.clock = clock
        self.sleeper = sleeper
        self._lock = threading.Lock()
        self._next_request = 0.0
        self._cooldown_until = 0.0
        self._last_429 = float("-inf")
        self._strikes = 0
        self._requests_started = 0
        self._blocked_requests = 0
        self._rate_limit_events = 0

    @staticmethod
    def request_interval() -> float:
        try:
            value = float(os.getenv("M17_YAHOO_REQUEST_INTERVAL", "0.08"))
        except (TypeError, ValueError) as exc:
            raise ValueError("M17_YAHOO_REQUEST_INTERVAL must be a finite non-negative number") from exc
        if not math.isfinite(value) or value < 0:
            raise ValueError("M17_YAHOO_REQUEST_INTERVAL must be a finite non-negative number")
        return value

    def acquire(self) -> float:
        """Reserve a request slot, or return the remaining cooldown immediately.

        Pacing waits happen outside the lock.  Cooldowns deliberately do not
        make every worker sleep: blocked callers return at once so preparation
        can apply one bounded, coordinated retry instead of flooding Yahoo.
        """

        while True:
            with self._lock:
                now = self.clock()
                cooldown = self._cooldown_until - now
                if cooldown > 0:
                    self._blocked_requests += 1
                    return cooldown
                wait = self._next_request - now
                if wait <= 0:
                    self._next_request = now + self.request_interval()
                    self._requests_started += 1
                    return 0.0
            self.sleeper(min(wait, 0.25))

    def trip(self, retry_after=None) -> float:
        """Open/extend the cooldown and return its duration in seconds."""

        try:
            requested = float(retry_after or 0.0)
        except (TypeError, ValueError):
            requested = 0.0
        if not math.isfinite(requested) or requested < 0:
            requested = 0.0
        with self._lock:
            now = self.clock()
            self._rate_limit_events += 1
            if self._cooldown_until > now:
                # Several requests already in flight can fail together.  They
                # are one provider incident, not new strikes that multiply the
                # backoff to five minutes.  A longer Retry-After still wins.
                if requested:
                    self._cooldown_until = max(self._cooldown_until, now + requested)
                return max(0.0, self._cooldown_until - now)
            self._strikes = self._strikes + 1 if now - self._last_429 < 600 else 1
            backoff = min(300.0, 30.0 * 2 ** min(self._strikes - 1, 4))
            delay = max(requested, backoff)
            self._last_429 = now
            self._cooldown_until = max(self._cooldown_until, now + delay)
            return delay

    def status(self) -> dict:
        with self._lock:
            return {
                "requests_started": self._requests_started,
                "blocked_requests": self._blocked_requests,
                "rate_limit_events": self._rate_limit_events,
                "strikes": self._strikes,
                "cooldown_seconds": max(0.0, self._cooldown_until - self.clock()),
                "request_interval": self.request_interval(),
            }


_budget = YahooBudget()


def status() -> dict:
    """Return non-sensitive budget counters for audits and retry decisions."""

    return _budget.status()


def install() -> None:
    """Wrap Yahoo only for the current M17 process; installation is idempotent."""

    import feeds

    original = feeds.fetch_bars_yahoo
    if getattr(original, "_m17_coordinated", False) is True:
        return

    @functools.wraps(original)
    def fetch(symbol, *args, **kwargs):
        callback = kwargs.get("on_error")
        blocked = _budget.acquire()
        if blocked:
            error = {
                "host": "shared-m17-budget",
                "reason": "shared 429 cooldown",
                "http_status": 429,
                "retry_after": blocked,
            }
            if callback:
                callback(error)
            if kwargs.get("raise_errors"):
                raise feeds.YahooFetchError(symbol, error["host"], error["reason"], 429, blocked)
            return None

        def report(error):
            if error.get("http_status") == 429:
                delay = _budget.trip(error.get("retry_after"))
                logger = kwargs.get("log") or print
                logger(
                    f"M17 Yahoo circuit open for {delay:g}s after HTTP 429; "
                    "new requests are paused across all M17 workers"
                )
            if callback:
                callback(error)

        kwargs["on_error"] = report
        return original(symbol, *args, **kwargs)

    fetch._m17_coordinated = True
    feeds.fetch_bars_yahoo = fetch
