"""Dedicated M17 Telegram credentials and non-blocking alert delivery."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os
import threading
import time
from zoneinfo import ZoneInfo

import telegram_bot as transport

from .scanner import format_alert

IST = ZoneInfo("Asia/Kolkata")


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
    provisional_followup: bool = False,
    accumulation_followup: bool = False,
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
    hybrid_cap = getattr(signal, "hybrid_sl_risk_pct", None)
    if hybrid_cap is not None:
        structural_stop = getattr(signal, "structural_stop_price", None)
        structural_text = (
            f"₹{structural_stop:.2f}" if structural_stop is not None else "unavailable"
        )
        text += (
            f"\nHybrid SL cap: {hybrid_cap * 100:.2f}% of actual entry; "
            f"structural stop {structural_text}, "
            f"final stop ₹{signal.stop_price:.2f}, "
            f"cap applied={bool(getattr(signal, 'sl_cap_applied', False))}."
        )
    if accumulation_followup and signal.track == "early_2bar_close":
        text += (
            "\nAUTHORITATIVE COMPLETED-BAR FOLLOW-UP: this confirmed paper entry follows the "
            "earlier provisional accumulation warning; the forming projection was not an entry."
        )
    elif provisional_followup and signal.track == "core_confirm_high":
        text += (
            "\nAUTHORITATIVE COMPLETED-BAR FOLLOW-UP: this confirmed paper entry supersedes "
            "any earlier provisional forming-candle notice for the same setup."
        )
    elif provisional_followup:
        text += (
            "\nAUTHORITATIVE COMPLETED-BAR FOLLOW-UP: this confirmed paper entry follows an "
            "earlier provisional forming-candle notice; that notice was not an entry."
        )
    text += (
        "\nM17 pdf_f19 paper-research variant; small same-data sample, not validated performance. "
        "Exit plan is backtest context only; M17 sends no exit alerts or orders."
    )
    return text


def format_provisional_alert(trigger) -> str:
    """Format a clearly non-authoritative forming-candle Core observation."""

    signal = trigger.signal
    return "\n".join(
        [
            "🟡 M17 CORE PROVISIONAL — FORMING CANDLE, NOT CONFIRMED",
            f"Symbol: {signal.symbol} ({signal.timeframe})",
            f"Setup candle: {trigger.setup_timestamp.strftime('%Y-%m-%d %H:%M')} IST",
            f"Forming candle: {trigger.forming_timestamp.strftime('%Y-%m-%d %H:%M')} IST",
            f"Observed at: {trigger.observed_at.isoformat(timespec='microseconds')} IST",
            f"Observed high ₹{trigger.observed_high:.2f} broke setup high ₹{trigger.setup_high:.2f}",
            f"Indicative paper fill ₹{signal.entry_price:.2f} | SL ₹{signal.stop_price:.2f} | TP1 ₹{signal.tp1_price:.2f}",
            "This is not an entry claim, order, or completed-bar confirmation; price and risk can change.",
            "The normal completed-bar alert is authoritative and will be sent separately if confirmation still qualifies.",
            "Chart: https://www.tradingview.com/chart/?symbol=NSE:" + signal.symbol,
        ]
    )


def format_accumulation_alert(trigger) -> str:
    """Format an immediate, non-authoritative forming-base warning."""

    signal = trigger.signal
    watch = trigger.watch
    return "\n".join(
        [
            "🟡 M17 ACCUMULATION WARNING — FORMING 5m, NOT CONFIRMED",
            f"Symbol: {signal.symbol} (5m)",
            f"Completed base anchor: {trigger.setup_timestamp.strftime('%Y-%m-%d %H:%M')} IST",
            f"Forming candle: {trigger.forming_timestamp.strftime('%Y-%m-%d %H:%M')} IST",
            f"Observed at: {trigger.observed_at.isoformat(timespec='microseconds')} IST "
            f"(+{trigger.elapsed_seconds:.1f}s)",
            f"Last ₹{trigger.observed_close:.2f} broke previous high ₹{watch.previous_high:.2f} "
            f"and trigger line ₹{watch.trigger_line:.2f}",
            f"Base range {watch.base_range_pct * 100:.2f}% | coil {watch.coil_spread_pct * 100:.3f}%",
            f"Observed volume {trigger.observed_volume:,.0f}; elapsed-time projected full-bar volume "
            f"{trigger.projected_volume:,.0f} (estimate, not final)",
            f"Projected RVOL {trigger.projected_rvol:.1f}x | projected turnover ₹{trigger.projected_turnover_cr:.2f}Cr",
            f"Indicative price ₹{signal.entry_price:.2f} | SL ₹{signal.stop_price:.2f} | TP1 ₹{signal.tp1_price:.2f}",
            "This is an early warning only—not an entry claim, order, or completed-bar confirmation.",
            "Price, volume, stop and targets can change; no daily entry-cap slot was consumed.",
            "The normal completed-bar alert remains authoritative and follows separately if still qualified.",
            "Chart: https://www.tradingview.com/chart/?symbol=NSE:" + signal.symbol,
        ]
    )


class TelegramDelivery:
    """Small async outbox using the repository's failure-visible Telegram transport."""

    def __init__(self, token: str, chat_id: str, *, workers: int = 4, sender=None, clock=None):
        if not token or not chat_id:
            raise RuntimeError("dedicated M17 Telegram credentials are required")
        self.token = token
        self.chat_id = chat_id
        self.sender = sender or transport.send_message_to
        self.clock = clock or (lambda: datetime.now(IST).replace(tzinfo=None))
        self._executor = ThreadPoolExecutor(max_workers=max(1, int(workers)), thread_name_prefix="m17-telegram")
        self._closed = False
        self._status_lock = threading.Lock()
        self.sent_count = 0
        self.failed_count = 0

    def send(self, text: str, *, on_attempt=None) -> tuple[bool, str]:
        """Send once and report the exact worker-side attempt wall clock.

        ``on_attempt`` runs after the transport call (including failures), so
        state persistence cannot move the captured timestamp away from the
        actual send attempt.  A state/callback exception remains visible to the
        future and is never swallowed as a successful delivery.
        """

        started = time.monotonic()
        attempted_at = self.clock().isoformat(timespec="microseconds")
        try:
            ok = bool(self.sender(self.token, self.chat_id, text))
            detail = "sent" if ok else (transport.last_fail(self.chat_id) or "Telegram returned False")
        except Exception as exc:
            ok = False
            detail = f"{type(exc).__name__}: {exc}"
        delivery_s = time.monotonic() - started
        if on_attempt is not None:
            on_attempt(attempted_at)
        with self._status_lock:
            if ok:
                self.sent_count += 1
            else:
                self.failed_count += 1
        return ok, f"{detail}; send_attempted_at={attempted_at}; delivery_s={delivery_s:.3f}"

    def send_async(self, text: str, callback=None, *, on_attempt=None):
        if self._closed:
            raise RuntimeError("M17 Telegram delivery is closed")
        future = self._executor.submit(self.send, text, on_attempt=on_attempt)
        if callback is not None:
            future.add_done_callback(lambda done: callback(done))
        return future

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._executor.shutdown(wait=True, cancel_futures=False)
