"""Dedicated M17 Telegram credentials and non-blocking alert delivery."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import threading
import time

import telegram_bot as transport

from .scanner import format_alert


def credentials(env=None) -> tuple[str, str]:
    """Require the dedicated M17 pair; never fall back to M6/M16/shared bots."""

    source = os.environ if env is None else env
    token = str(source.get("M17_BOT_TOKEN", "")).strip()
    chat = str(source.get("M17_CHAT_ID", "")).strip()
    if not token or not chat:
        raise RuntimeError(
            "Configure dedicated M17_BOT_TOKEN and M17_CHAT_ID repository secrets; "
            "M17 has no shared/M6/M16 bot fallback"
        )
    return token, chat


def format_m17_alert(
    signal,
    *,
    rank: int,
    max_per_day: int | None,
    dispatch_latency_s: float,
    setup_timestamp,
) -> str:
    """Label the research model and distinguish setup from confirming candle."""

    text = format_alert(
        signal,
        daily_rank=rank,
        max_trades_per_day=max_per_day,
        latency_s=dispatch_latency_s,
    )
    text = text.replace("📈 NSE MASSIVE VOLUME BREAKOUT", "🅼17 NSE F19 RESEARCH ENTRY", 1)
    text = text.replace("⚡ EARLY 2-BAR CLOSE (ENTER NOW)", "⚡ EARLY 2-BAR CLOSE (PAPER ENTRY)", 1)
    if signal.track == "core_confirm_high":
        text = text.replace("🚀 CORE SURGE (BUY-STOP > HIGH)", "🚀 CORE CONFIRM-HIGH (PAPER ENTRY)", 1)
        text += (
            f"\nCore setup candle: {setup_timestamp.strftime('%Y-%m-%d %H:%M')} IST; "
            "simulated fill requires the next completed 5m bar (no tick-level guarantee)."
        )
    text += (
        "\nM17 pdf_f19 paper-research variant; small same-data sample, not validated performance. "
        "Exit plan is backtest context only; M17 sends no exit alerts or orders."
    )
    return text


class TelegramDelivery:
    """Small async outbox using the repository's failure-visible Telegram transport."""

    def __init__(self, token: str, chat_id: str, *, workers: int = 4, sender=None):
        if not token or not chat_id:
            raise RuntimeError("dedicated M17 Telegram credentials are required")
        self.token = token
        self.chat_id = chat_id
        self.sender = sender or transport.send_message_to
        self._executor = ThreadPoolExecutor(max_workers=max(1, int(workers)), thread_name_prefix="m17-telegram")
        self._closed = False
        self._status_lock = threading.Lock()
        self.sent_count = 0
        self.failed_count = 0

    def send(self, text: str) -> tuple[bool, str]:
        started = time.monotonic()
        try:
            ok = bool(self.sender(self.token, self.chat_id, text))
            detail = "sent" if ok else (transport.last_fail(self.chat_id) or "Telegram returned False")
        except Exception as exc:
            ok = False
            detail = f"{type(exc).__name__}: {exc}"
        with self._status_lock:
            if ok:
                self.sent_count += 1
            else:
                self.failed_count += 1
        return ok, f"{detail}; delivery_s={time.monotonic() - started:.3f}"

    def send_async(self, text: str, callback=None):
        if self._closed:
            raise RuntimeError("M17 Telegram delivery is closed")
        future = self._executor.submit(self.send, text)
        if callback is not None:
            future.add_done_callback(lambda done: callback(done))
        return future

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._executor.shutdown(wait=True, cancel_futures=False)
