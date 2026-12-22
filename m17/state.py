"""Fail-closed persistent M17 entry claims, pending setups, and delivery state."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import threading

from .models import Signal


class StateError(RuntimeError):
    """M17 state is corrupt or cannot be persisted; alerts must not proceed."""


def signal_to_dict(signal: Signal) -> dict:
    out = signal.as_dict()
    out["timestamp"] = signal.timestamp.isoformat()
    return out


def signal_from_dict(data: dict) -> Signal:
    try:
        out = dict(data)
        out["timestamp"] = datetime.fromisoformat(str(out["timestamp"]))
        return Signal(**out)
    except Exception as exc:
        raise StateError(f"invalid persisted M17 signal: {exc}") from exc


class EntryBook:
    """Atomic daily entry cap and one-entry-per-symbol/day gate.

    A claim is persisted before Telegram dispatch.  Claimed/sent/failed delivery
    states are audit evidence, not orders.  Corrupt JSON or a failed atomic write
    raises StateError; M17 never falls back to an in-memory clean slate.
    """

    def __init__(self, path, day: str):
        self.path = Path(path) if path else None
        self.day = str(day)
        self._lock = threading.RLock()
        self._data = {"date": self.day, "entries": {}, "setups": {}, "provisional": {}}
        if self.path and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise StateError(f"cannot read {self.path}: {exc}; refusing to alert") from exc
            if not isinstance(loaded, dict) or not isinstance(loaded.get("entries"), dict) or not isinstance(loaded.get("setups"), dict):
                raise StateError(f"invalid {self.path} structure; refusing to alert")
            if "provisional" in loaded and not isinstance(loaded["provisional"], dict):
                raise StateError(f"invalid {self.path} provisional structure; refusing to alert")
            if loaded.get("date") == self.day:
                self._data = loaded
                self._data.setdefault("provisional", {})
            # A prior-day file is replaced on the first new-day save.  The
            # append-only report artifact retains the prior day's audit trail.
        # Validate all persisted signals before any feed work or alert dispatch.
        for record in self._data["entries"].values():
            if not isinstance(record, dict) or "signal" not in record:
                raise StateError("invalid persisted M17 entry record")
            signal_from_dict(record["signal"])
        for record in self._data["provisional"].values():
            if not isinstance(record, dict) or "signal" not in record:
                raise StateError("invalid persisted M17 provisional record")
            signal_from_dict(record["signal"])
        self.load_setups()

    def _save_locked(self) -> None:
        if not self.path:
            return
        temporary = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump(self._data, handle, indent=2, sort_keys=True, default=str)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except Exception as exc:
            try:
                temporary.unlink(missing_ok=True)
            except Exception:
                pass
            raise StateError(f"cannot persist {self.path}: {exc}; alert aborted") from exc

    def snapshot(self) -> dict:
        with self._lock:
            return deepcopy(self._data)

    def daily_count(self) -> int:
        with self._lock:
            return len(self._data["entries"])

    def claim_provisional(
        self,
        key: str,
        symbol: str,
        signal: Signal,
        *,
        setup_timestamp: datetime,
        forming_timestamp: datetime,
        observed_at: str,
    ) -> dict | None:
        """Deduplicate a notice without touching entry caps or entry keys."""

        with self._lock:
            records = self._data["provisional"]
            if key in records:
                return None
            record = {
                "key": key,
                "symbol": symbol.upper(),
                "setup_timestamp": setup_timestamp.isoformat(),
                "forming_timestamp": forming_timestamp.isoformat(),
                "observed_at": observed_at,
                "signal": signal_to_dict(signal),
                "status": "provisional_claimed",
                "delivery": {"attempts": 0, "send_attempted_at": None},
            }
            records[key] = record
            try:
                self._save_locked()
            except Exception:
                records.pop(key, None)
                raise
            return deepcopy(record)

    def has_provisional(self, key: str) -> bool:
        with self._lock:
            return key in self._data["provisional"]

    def send_attempted_at(self, key: str, *, provisional: bool = False) -> str | None:
        with self._lock:
            collection = self._data["provisional" if provisional else "entries"]
            record = collection.get(key)
            if record is None:
                raise StateError(f"send timestamp requested for unknown M17 alert {key}")
            return record.get("delivery", {}).get("send_attempted_at")

    def mark_send_attempt(self, key: str, attempted_at: str, *, provisional: bool = False) -> None:
        """Persist the transport attempt timestamp, not its earlier queue time."""

        with self._lock:
            collection = self._data["provisional" if provisional else "entries"]
            record = collection.get(key)
            if record is None:
                raise StateError(f"send attempt for unknown M17 alert {key}")
            delivery = record.setdefault("delivery", {})
            delivery["send_attempted_at"] = attempted_at
            self._save_locked()

    def claim(
        self,
        key: str,
        symbol: str,
        signal: Signal,
        *,
        setup_timestamp: datetime,
        claimed_at: str,
        max_per_day: int | None,
    ) -> dict | None:
        """Atomically claim one entry; return its record or None if suppressed."""

        symbol = symbol.upper()
        with self._lock:
            entries = self._data["entries"]
            if key in entries:
                return None
            if any(str(rec.get("symbol", "")).upper() == symbol for rec in entries.values()):
                return None
            if max_per_day is not None and len(entries) >= int(max_per_day):
                return None
            record = {
                "key": key,
                "symbol": symbol,
                "rank": len(entries) + 1,
                "setup_timestamp": setup_timestamp.isoformat(),
                "claimed_at": claimed_at,
                "signal": signal_to_dict(signal),
                "status": "claimed",
                "delivery": {"attempts": 0},
            }
            entries[key] = record
            try:
                self._save_locked()
            except Exception:
                entries.pop(key, None)
                raise
            return deepcopy(record)

    def mark_delivery(
        self,
        key: str,
        *,
        sent: bool | None,
        detail: str,
        finished_at: str,
        delivery_latency_s: float,
        provisional: bool = False,
        send_attempted_at: str | None = None,
    ) -> None:
        with self._lock:
            collection = self._data["provisional" if provisional else "entries"]
            record = collection.get(key)
            if record is None:
                kind = "provisional alert" if provisional else "entry"
                raise StateError(f"delivery callback for unknown M17 {kind} {key}")
            delivery = record.setdefault("delivery", {})
            delivery["attempts"] = int(delivery.get("attempts", 0)) + 1
            delivery.update(
                detail=detail,
                finished_at=finished_at,
                delivery_latency_s=round(float(delivery_latency_s), 6),
            )
            if send_attempted_at is not None:
                delivery["send_attempted_at"] = send_attempted_at
            else:
                delivery.setdefault("send_attempted_at", None)
            record["status"] = "sent" if sent is True else ("failed" if sent is False else "dry_run")
            self._save_locked()

    def replace_setup(self, symbol: str, signal: Signal | None) -> None:
        """Persist the single unconfirmed core setup for a symbol, if any."""

        symbol = symbol.upper()
        with self._lock:
            setups = self._data["setups"]
            previous = setups.get(symbol)
            serialized = signal_to_dict(signal) if signal is not None else None
            if serialized is None and previous is None:
                return
            if serialized is not None and previous == serialized:
                return
            if serialized is None:
                setups.pop(symbol, None)
            else:
                setups[symbol] = serialized
            try:
                self._save_locked()
            except Exception:
                if previous is None:
                    setups.pop(symbol, None)
                else:
                    setups[symbol] = previous
                raise

    def load_setups(self) -> dict[str, Signal]:
        with self._lock:
            out = {}
            for symbol, data in self._data["setups"].items():
                if not isinstance(data, dict):
                    raise StateError(f"invalid persisted setup for {symbol}")
                out[str(symbol).upper()] = signal_from_dict(data)
            return out
