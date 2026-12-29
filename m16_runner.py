#!/usr/bin/env python3
"""Independent M16 continuation alerts. Shared M6 feed; dedicated bot/state.

Best-effort polling is NOT a tick feed. Runtime and upstream publication delay
are reported, never disguised as an exact one-second execution guarantee.
"""
from __future__ import annotations
import argparse
import json
import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path
from pprint import pformat

import numpy as np
import pandas as pd
import m6_runner as shared
import master_scanner as scanner
import telegram_bot as tg
import m16_model as model
import m16_opt_pullback
import m16_pullback_3dip
import m16_feed
import feeds
import m16_calendar
import m16_sector
import m16_edge
import m16_conviction
import m6_choch

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state16.json"


def reports_dir():
    """This model's document folder: `<state dir>/reports/M16`.

    Activity TXT, audit PDF, telemetry JSON/JSONL and the movers/edge reports
    all live here, one folder per model, so the checkout root holds only code,
    configuration, state and market data. Derived from STATE (not a module
    constant) so a test or a replay that redirects STATE redirects every
    document with it.
    """
    return STATE.parent / "reports" / "M16"


MAX_LAG = 30
# Discovery rotation: the universe is fetched in this many rotating slices so a
# single bucket no longer fires one full-universe wave at the provider.
DEFAULT_DISCOVERY_SLICES = 3
# A live setup is re-read once right after each candle closes. Without this a
# tracked symbol only got fresh bars when its discovery slice came round (every
# 3 candles), so a CLOSE_CONFIRMED/DIRECT_BOS alert landed up to 15 min after
# the candle it described: DMART +11.5m, ARVIND +11.3m, TORNTPHARM +6.9m on
# 30-Nov. The sweep is one request per live setup per candle (~0.2/s).
SWEEP_MIN_AGE_DEFAULT = 2.0     # seconds after the candle boundary
SWEEP_MAX_AGE_DEFAULT = 120.0   # give up after two minutes; slices cover the rest
FAST_POLL_SECONDS_DEFAULT = 3.0  # armed/intrabar re-read; 1s was pure 429 fuel

def sweep_window():
    """(min_age, max_age) seconds after a candle close for the post-close sweep."""
    lo = max(0., float(os.getenv("M16_SWEEP_MIN_AGE_SECONDS", str(SWEEP_MIN_AGE_DEFAULT))))
    hi = max(lo + 1., float(os.getenv("M16_SWEEP_MAX_AGE_SECONDS", str(SWEEP_MAX_AGE_DEFAULT))))
    return lo, hi


def fast_poll_seconds():
    """Minimum gap between two live reads of an armed/intrabar name."""
    return max(.5, float(os.getenv("M16_FAST_POLL_SECONDS", str(FAST_POLL_SECONDS_DEFAULT))))


def telemetry_enabled():
    """Whole-session stock + sector telemetry. `M16_TELEMETRY=0` turns it off."""
    return os.getenv("M16_TELEMETRY", "1") != "0"


def telemetry_path(day):
    return reports_dir() / f"telemetry_M16_{day}.jsonl"


def telemetry_window_close():
    """Last minute a board refresh may start: 15:20 recording, else 12:35.

    The final candle of the session is the 15:10 bar, which closes at 15:15, so
    the window has to stay open a few minutes past the bell to catch it. The
    12:35 default is the post-cutoff for the alert path, which is unchanged.
    """
    return "15:20:00" if telemetry_enabled() else "12:35:00"


def sample_movers_tape(st, now=None):
    """One line per five-minute bucket in the day's gainers/losers tape.

    Cheap by construction: `movers_tape.sample()` returns immediately outside
    09:15-15:15 or when this bucket is already written, so the poll loop can call
    it on every iteration. The file is what `movers_report.py` turns into the EOD PDF.
    """
    import movers_tape
    try:
        record = movers_tape.sample(st.get("date"), now)
    except Exception as exc:
        st.setdefault("diagnostics", []).append(
            dict(at=(now or shared.now_ist()).isoformat(),
                 reason=f"movers tape: {type(exc).__name__}: {exc}"[:160]))
        return None
    if record is not None:
        health = st.setdefault("telemetry_health", {})
        tape = health.get("movers_tape") if isinstance(health.get("movers_tape"), dict) else {}
        tape.update(at=record.get("at"), last=record.get("t"),
                    status=record.get("status"), source=record.get("source"),
                    captured=int(tape.get("captured") or 0) + 1)
        health["movers_tape"] = tape
    return record


def sample_oi_tape(st, now=None):
    """One line per five-minute bucket in the day's change-in-OI tape.

    The twin of `sample_movers_tape`: `oi_tape.sample()` returns immediately
    outside 09:15-15:15 or when this bucket is already written, so the poll loop
    can call it every iteration for the cost of a dict lookup. `oi_tape.py`
    turns the file into a section of the EOD movers PDF.

    A failed fetch is recorded on the tape as a gap with its reason, not dropped:
    a missing bucket that leaves no trace is the thing this tape exists to stop.
    """
    import oi_tape
    try:
        record = oi_tape.sample(st.get("date"), now)
    except Exception as exc:
        st.setdefault("diagnostics", []).append(
            dict(at=(now or shared.now_ist()).isoformat(),
                 reason=f"oi tape: {type(exc).__name__}: {exc}"[:160]))
        return None
    if record is not None:
        health = st.setdefault("telemetry_health", {})
        tape = health.get("oi_tape") if isinstance(health.get("oi_tape"), dict) else {}
        tape.update(at=record.get("at"), last=record.get("t"),
                    status=record.get("status"), source=record.get("source"),
                    rows=len(record.get("rows") or []),
                    captured=int(tape.get("captured") or 0) + 1)
        health["oi_tape"] = tape
    return record


def movers_gate_notice(st, now):
    """One line per session if the gate is armed but has no list to judge by.

    Silence was the problem on 2026-12-01/02: every alert said "no own-bars
    reference yet" and nothing said the gate was therefore passing everything.
    """
    import m16_movers
    if st.get("movers_gate_notice") or not m16_movers.enabled() or m16_movers.gate_mode() == "off":
        return None
    if model.before(now, "09:50:00"):
        return None
    health = m16_movers.health(now)
    if health["gate"]["enforceable"]:
        return None
    policy = m16_movers.unavailable_policy()
    outcome = ("entries block until a list is available" if policy == "block"
               else "entries pass unchecked")
    text = ("M16 movers gate: still no usable gainers/losers list today (no NSE list and no "
            f"own-bars ranking); {outcome} under policy {policy}.")
    st["movers_gate_notice"] = dict(at=model.stamp(now).isoformat(), text=text)
    st.setdefault("diagnostics", []).append(dict(at=model.stamp(now).isoformat(),
                                                 reason="movers gate unchecked", detail=text))
    print(text)
    return text


def record_telemetry(st, snapshot):
    """Append the candle to the JSONL trail, return the state-sized snapshot.

    Per-stock rows are ~349 x 10 numbers per candle: keeping them in state16.json
    would make every save megabytes wide, so they live in the JSONL only.
    """
    import m16_telemetry
    health = st.setdefault("telemetry_health", {})
    label = m16_telemetry.bar_label(snapshot.get("close"))
    # One line per candle is enough: the board is refreshed several times inside
    # the same 5-minute candle, and a later, *smaller* board (a retry that lost
    # sectors) must never replace the complete one on read-back.
    size = len(snapshot.get("sectors") or {})
    if health.get("last") == label and size <= int(health.get("last_size") or -1):
        return m16_telemetry.strip(snapshot)
    try:
        import m16_movers
        movers = m16_movers.block() if m16_movers.enabled() else {"status": "disabled"}
    except Exception as exc:
        movers = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"[:120]}
    try:
        m16_telemetry.append(telemetry_path(st["date"]),
                             m16_telemetry.record(snapshot, movers=movers))
    except Exception as exc:
        # Even a failed append must not leave the per-stock block in the state.
        health["reason"] = f"{type(exc).__name__}: {exc}"
        return m16_telemetry.strip(snapshot)
    labels = sorted(set(st.get("telemetry_candles") or []) | {label})
    st["telemetry_candles"] = labels
    health.update(ok=True, candles=len(labels), last=label, last_size=size,
                  at=model.stamp(snapshot.get("close")).isoformat())
    return m16_telemetry.strip(snapshot)


def telemetry_audit_block(st):
    """The day's alert outcome, so a JSON read months later still explains itself."""
    kinds = {}
    for event in st.get("events", []):
        kinds[event.get("kind")] = kinds.get(event.get("kind"), 0) + 1
    setups = st.get("setups", {})
    phases = {}
    for setup in setups.values():
        phases[setup.get("phase")] = phases.get(setup.get("phase"), 0) + 1
    health = st.get("feed_health") or {}
    movers = {}
    try:
        import m16_movers
        verdicts = [e.get("movers") or {} for e in st.get("events", [])]
        movers = dict(m16_movers.health(),
                      verdicts={status: sum(1 for v in verdicts if v.get("status") == status)
                                for status in ("OK", "stale", "unavailable")},
                      on_list=sum(1 for v in verdicts if v.get("on_list")),
                      checked=len([v for v in verdicts if v.get("status") == "OK"]),
                      enabled=m16_movers.enabled())
    except Exception as exc:
        movers = dict(error=f"{type(exc).__name__}: {exc}"[:120])
    try:
        import m16_audit
        delivery = m16_audit.delivery_counts(st)
    except Exception as exc:
        delivery = dict(error=f"{type(exc).__name__}: {exc}"[:120])
    return dict(date=st.get("date"), alerts=len(st.get("events", [])), kinds=kinds, movers=movers,
                delivery=delivery,
                counts_note="`alerts` and `entries` count every recorded observation, blocked and "
                            "historical included; `delivery.delivered` is what reached the chats and "
                            "`entries` counts observations of entry kinds, not delivered entries",
                entries=kinds.get("CLOSE_CONFIRMED", 0) + kinds.get("CLOSE_ONLY", 0)
                        + kinds.get("DIRECT_BOS_CONFIRMED", 0),
                tracked_setups=len(setups), setup_phases=phases,
                sector_snapshots=len(st.get("sector_snapshots") or []),
                telemetry_candles=len(st.get("telemetry_candles") or []),
                sector_mode=sector_mode(), sector_refresh_failures=len(st.get("sector_refresh_failures") or []),
                # `record_feed_success` writes `last_success`/`ok`; the old
                # predicate read a `last_ok` key nothing ever set, so this
                # counter was 0 in every file ever delivered (2026-12-24 and
                # 2026-12-28 both ship `symbols_with_feed: 0` with 350 symbols).
                symbols_with_feed=sum(1 for rec in health.values()
                                      if rec.get("last_success") or rec.get("ok")),
                symbols=len(health),
                audit_files=[f"reports/M16/activity_M16_{st.get('date')}.txt",
                             f"reports/M16/audit_M16_{st.get('date')}.pdf",
                             f"reports/M16/telemetry_M16_{st.get('date')}_stocks.json",
                             f"reports/M16/telemetry_M16_{st.get('date')}_sectors.json"])


def attach_movers_day_tape(audit, coverage):
    """The day's tape is the evidence when the review runs after the bell.

    `audit.movers` is `m16_movers.health()` — the live process's view at review
    time. On 2026-12-28 the review was rebuilt from committed state at 19:30, so
    it read `ok=false, fetched=false, source=null` while the same document's
    `movers_lists` showed 62 of 62 buckets taken from the exchange that session.
    A reader had two contradictory claims about one day in one file.
    """
    movers = audit.get("movers")
    if not isinstance(movers, dict) or not isinstance(coverage, dict):
        return audit
    counted = int(coverage.get("candles_with_list") or 0)
    movers["ok_at_review"] = bool(movers.get("ok"))
    if counted and not movers.get("ok"):
        movers["day_tape"] = dict(candles_with_list=counted,
                                  sources=coverage.get("sources") or {},
                                  pct=coverage.get("pct"),
                                  match=coverage.get("match"))
        movers["ok"] = True
        movers["source"] = "exchange tape (recorded during the session)"
        movers["note"] = ("ok/source describe the live process at review time; when "
                          "day_tape is present the tape is the day's evidence and a "
                          "post-session review has no live list to show")
    return audit


def deliver_telemetry(st):
    """Build and send the three EOD JSON reports; independent retry per file."""
    import m16_telemetry
    records = m16_telemetry.load(telemetry_path(st["date"]))
    if not records:
        st["telemetry_health"] = dict(ok=False, reason="no telemetry candles recorded")
        save(st)
        print("M16 telemetry: no candles recorded today, no JSON to send")
        return True
    extras = {sym for sym, _ in extra_universe()}
    groups = {sym: ("NON-F&O" if sym in extras else "F&O") for sym in shared.L.SYMS}
    stocks, sectors = m16_telemetry.build(st["date"], records, groups)
    movers = m16_telemetry.build_movers(st["date"], records)
    audit = telemetry_audit_block(st)
    audit["movers_lists"] = movers["coverage"]
    attach_movers_day_tape(audit, movers["coverage"])
    reports = {}
    for payload, kind, caption in (
            (stocks, "stocks", f"M16 telemetry {st['date']} - 349 stocks, every 5 min (JSON)"),
            (sectors, "sectors", f"M16 telemetry {st['date']} - 30 sectors, every 5 min (JSON)"),
            (movers, "movers", f"M16 telemetry {st['date']} - F&O and all-securities "
                               "gainers/losers, every 5 min (exchange list when reachable, "
                               "else our own bars) (JSON)")):
        payload["audit"] = audit
        path = reports_dir() / f"telemetry_M16_{st['date']}_{kind}.json"
        try:
            written = m16_telemetry.write(payload, path)
            if kind in ("stocks", "movers"):
                # Multi-megabyte cell history: the repository keeps the gzipped twin.
                m16_telemetry.write_gzip(written)
            reports[kind] = (written, caption)
        except Exception as exc:
            st.setdefault("diagnostics", []).append(
                dict(reason=f"telemetry {kind} JSON failed: {type(exc).__name__}: {exc}"))
            save(st)
    ok = True
    for kind, (path, caption) in reports.items():
        ledger = st.setdefault(f"eod_telemetry_{kind}_deliveries", {})
        ok = deliver_targets(st, ledger,
                             lambda token, chat, path=path, caption=caption:
                             tg.send_document_to(token, chat, str(path), caption=caption),
                             retry_pause=5) and ok
    st["telemetry_health"] = dict(ok=ok, candles=len(records),
                                  files=[str(path) for path, _ in reports.values()])
    save(st)
    return ok


def sector_gap_seconds(advisory=None):
    """Minimum gap between sector-board refreshes.

    Advisory mode has nothing to wait for, and a refresh re-reads ~21 index
    series plus up to 60 basket equities. Refreshing it every 2.5 s was the
    biggest request source on 26-Nov: 1742 of 2001 diagnostics were HTTP 429,
    128 of 210 symbols lost their feed and 13 automatic restarts followed -
    every cooldown of which also stalled the alerts that were waiting on it.
    """
    advisory = model.advisory() if advisory is None else advisory
    default = "30" if advisory else "2.5"
    return max(2.5, float(os.getenv("M16_SECTOR_REFRESH_SECONDS", default)))


def sector_mode():
    return model.sector_mode()


def sector_advisory():
    return model.advisory()


def suppress_duplicates():
    return model.suppress_duplicates()


def signal_tier(name):
    return model.signal_tier(name)


ENTRY_KINDS = model.ALL_ENTRY_KINDS


EXTRA_UNIVERSE = ROOT / "m16_extra_universe.csv"


def extra_universe():
    """Optional stock universe beyond the F&O map (NSE names with no F&O contract).

    `m16_extra_universe.csv` lists the major liquid NSE names that have no F&O
    contract, so M16 could never see them at all (defence names such as GRSE or
    PARAS were the first case). They are added to the SCANNED universe only: the
    sector baskets and the M6 board stay exactly as they are, so no sector score
    changes because of this file.
    """
    if str(os.getenv("M16_EXTRA_UNIVERSE", "1")).strip().lower() in {"0", "false", "no", "off"}:
        return []
    if not EXTRA_UNIVERSE.exists():
        return []
    rows, seen = [], set()
    for line in EXTRA_UNIVERSE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.lower().startswith("symbol,"):
            continue
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            continue
        symbol, sector = parts[0].upper(), parts[1].upper()
        if symbol in seen:
            continue
        seen.add(symbol)
        rows.append((symbol, sector))
    return rows


def install_extra_universe():
    """Extend this process's scan list; never the sector baskets."""
    added = []
    for symbol, sector in extra_universe():
        if symbol not in shared.SECTOR_OF:
            shared.SECTOR_OF[symbol] = sector
        if symbol not in shared.L.SYMS:
            shared.L.SYMS.append(symbol)
            added.append(f"{symbol}({sector})")
    if added:
        sectors = sorted({sector for _, sector in extra_universe()})
        print(f"M16 extra universe: {len(added)} symbol(s) added to scanning only across "
              f"{len(sectors)} sector labels ({', '.join(sectors)})")
    return added


def credentials():
    # Deliberately no fallback to any M2/M6/default bot.
    token, chat = os.getenv("M16_BOT_TOKEN", "").strip(), os.getenv("M16_CHAT_ID", "").strip()
    if not token or not chat:
        raise RuntimeError("Configure dedicated M16_BOT_TOKEN and M16_CHAT_ID repository secrets; no shared bot fallback")
    return token, chat


def _optional_bot(prefix, label, hint, targets):
    """An extra destination from `<prefix>_BOT_TOKEN` + `<prefix>_CHAT_ID`.

    A half-configured pair is ignored with a warning, never fatal, and a pair
    that repeats an existing destination is deduplicated so one alert never
    produces two identical sends.
    """
    token = os.getenv(f"{prefix}_BOT_TOKEN", "").strip()
    chat = os.getenv(f"{prefix}_CHAT_ID", "").strip()
    if bool(token) != bool(chat):
        print(f"M16 {label} incomplete: configure both {prefix}_BOT_TOKEN and "
              f"{prefix}_CHAT_ID; {hint}")
        return None
    if token and (token, chat) not in targets:
        return (token, chat)
    return None


def telegram_targets(event_kind=None):
    """Existing destinations, plus the optional scoped bots for entry alerts.

    The primary and mirror keep their original behaviour and receive everything.
    Two extra destinations may be configured, each scoped by the kind of the
    event being delivered:

      * `M16_PULLBACK_BOT_*`  — the pullback re-entry kinds (including the
        additive 3-dip sector entry);
      * `M16_BOS_BOT_*`       — every BOS alert: the running break, the close
        outcomes (confirmed, only, failed, unavailable) and the direct BOS
        confirmation.

    Both are considered only while delivering an alert of their own kind, so
    reports, health notices, self-tests and every other alert kind never reach
    them. With no `event_kind` (reports, probes, self-tests) the list is exactly
    what it was before either bot existed.
    """
    targets = [credentials()]
    token = os.getenv("M16_BOT_TOKEN_2", "").strip()
    chat = os.getenv("M16_CHAT_ID_2", "").strip()
    if bool(token) != bool(chat):
        print("M16 mirror incomplete: configure both M16_BOT_TOKEN_2 and M16_CHAT_ID_2; mirror ignored")
    elif token and (token, chat) not in targets:
        targets.append((token, chat))
    if event_kind in model.PULLBACK_ALERT_KINDS:
        extra = _optional_bot("M16_PULLBACK", "pullback bot", "pullback-only bot ignored", targets)
        if extra:
            targets.append(extra)
    if event_kind in model.BOS_ALERT_KINDS:
        extra = _optional_bot("M16_BOS", "BOS bot", "BOS-only bot ignored", targets)
        if extra:
            targets.append(extra)
    return targets


def target_id(token, chat):
    # No tokens/chat IDs in persisted state or TXT reports.
    import hashlib
    return hashlib.sha256((token + "\0" + chat).encode()).hexdigest()[:24]


def deliver_targets(st, ledger, sender, can_send=lambda: True, retry_pause=0, event_kind=None):
    """Persist per-destination acknowledgements; retry failed targets only.

    `sending` after a crash is uncertain and is not blindly resent. This does
    not prevent delivery/retry to the OTHER destination.

    A target that answers False records *why* in `st["delivery_fail_reasons"]`
    (read from telegram_bot.last_fail) so the audit PDF and the EOD notice can
    name the error instead of a bare `failed` (2026-12-16: the mirror rejected
    every EOD document and the HTTP status never left the run log).

    `retry_pause` re-attempts a False target once inside the same call, after
    the pause: EOD documents use it so a transient blip does not cost a
    destination its whole report for the day. The alert path keeps the default
    0 — its sends live inside the 30-second freshness window.
    """
    # Keep the original lookup untouched for reports, health and every other
    # alert kind; only a reclaim entry opts into the additional bot.
    targets = (telegram_targets(event_kind=event_kind) if event_kind is not None
               else telegram_targets())
    for token, chat in targets:
        key = target_id(token, chat)
        if ledger.get(key) in {"sent", "sending"}:
            continue
        if not can_send():
            ledger[key] = "expired_unsent"
            save(st)
            continue
        ledger[key] = "sending"
        save(st)
        error, ok = None, False
        for attempt in range(2 if retry_pause else 1):
            if attempt:
                time.sleep(retry_pause)
            try:
                ok = bool(sender(token, chat))
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                ok = False
            if ok:
                break
        if ok:
            ledger[key] = "sent"
            reasons = st.get("delivery_fail_reasons")
            if isinstance(reasons, dict):
                reasons.pop(key, None)
        else:
            ledger[key] = "failed"
            reason = error or tg.last_fail(chat) or "sender returned False"
            st.setdefault("delivery_fail_reasons", {})[key] = reason
            print(f"TG_FAIL target={key}: {reason}")
        save(st)
    return all(ledger.get(target_id(*target)) == "sent" for target in targets)


def _delivery_ledgers(st):
    """Every per-destination acknowledgement map in the state, wherever it lives."""
    found = []

    def walk(node, depth=0):
        if depth > 3 or not isinstance(node, dict):
            return
        for key, value in node.items():
            if isinstance(value, dict):
                if "deliveries" in str(key):
                    found.append(value)
                walk(value, depth + 1)

    walk(st)
    return found


def broken_destinations(st):
    """Configured Telegram destinations whose last recorded delivery failed."""
    try:
        configured = telegram_targets()
    except Exception:
        return []
    if len(configured) < 2:
        return []
    failed = set()
    for ledger in _delivery_ledgers(st):
        for key, status in ledger.items():
            if status == "failed":
                failed.add(key)
    return [target_id(tok, chat) for tok, chat in configured
            if target_id(tok, chat) in failed]


def announce_delivery_health(st):
    """Say out loud, once per run, which Telegram destination is unreachable.

    2026-12-10: the mirror destination answered HTTP 404 on every message while
    the primary worked, so every EOD document recorded `failed` for the mirror
    and nobody found out - the only trace was a greppable `TG_FAIL` line buried
    in a several-thousand-line run log. A delivery path that is configured but
    broken is worse than one that is absent: it looks like a mirror and delivers
    nothing.

    Prints a workflow annotation (visible on the run summary), never sends
    anything, never touches the delivery ledgers. The only state it writes is the
    `delivery_alerts` list, so a five-minute loop warns once instead of 75 times.
    """
    broken = broken_destinations(st)
    if not broken:
        return []
    already = set(st.get("delivery_alerts") or [])
    if set(broken) - already:
        configured = len(telegram_targets())
        print(f"::warning title=M16 mirror Telegram unreachable::{len(broken)} of "
              f"{configured} destination(s) recorded as failed "
              f"({', '.join(broken)}); documents and alerts reached the primary only. "
              f"Check M16_BOT_TOKEN_2 / M16_CHAT_ID_2 - a wrong chat id answers "
              f"HTTP 404 'chat not found'.")
        st["delivery_alerts"] = sorted(already | set(broken))
    return broken


def announce_eod_failure(st):
    """One Telegram notice per day when EOD documents missed a destination.

    2026-12-16 the mirror's (token, chat) pair had changed mid-session and
    rejected every EOD document; the only traces were `failed` rows in the
    ledgers and an annotation that never printed (no cycle runs after the EOD
    sends, so announce_delivery_health had its chance only during the session).
    The destination that DID receive the reports is told exactly what failed
    and why, once per day, and the state flag stops the retry cron from
    repeating it.
    """
    ledgers = {name: led for name, led in st.items()
               if isinstance(led, dict) and name.startswith("eod_") and name.endswith("_deliveries")}
    failed = {}
    for name, led in ledgers.items():
        for key, status in led.items():
            if status == "failed":
                failed.setdefault(key, []).append(name)
    if st.get("eod_failure_notice") == st.get("date"):
        return False
    reasons = st.get("delivery_fail_reasons") or {}
    lines = [f"⚠️ M16 EOD delivery incomplete — {st.get('date')}"]
    for key, names in failed.items():
        labels = sorted({(name[4:-len('_deliveries')] or 'txt').replace('_', '-') for name in names})
        reason = str(reasons.get(key) or "unknown (see TG_FAIL lines in the run log)")[:240]
        lines.append(f"• {key}: {len(names)} document(s) failed — {', '.join(labels)}")
        lines.append(f"  reason: {reason}")
    if failed:
        lines.append("Check M16_BOT_TOKEN_2 / M16_CHAT_ID_2 if this destination should receive reports.")
    else:
        lines.append("• an EOD report could not be built or sent; details are in 'diagnostics' of the audit PDF")
    text = "\n".join(lines)
    healthy = []
    try:
        healthy = [(tok, chat) for tok, chat in telegram_targets()
                   if ledgers.get("eod_deliveries", {}).get(target_id(tok, chat)) == "sent"]
        if not healthy:
            healthy = [credentials()]
    except Exception:
        pass
    attempted = 0
    for tok, chat in healthy:
        try:
            tg.send_message_to(tok, chat, text)
            attempted += 1
        except Exception as exc:
            print(f"TG_FAIL eod-notice chat={chat}: {type(exc).__name__}: {exc}")
    st["eod_failure_notice"] = st.get("date")
    save(st)
    print(f"M16 EOD incomplete-day notice attempted for {attempted} destination(s)")
    return bool(attempted)


def sample_alert_event(symbol="AXISBANK", price=1259.70):
    """A labelled fake event: its alert text exercises the real symbol/chart markup."""
    now = pd.Timestamp.now(tz="Asia/Kolkata")
    return dict(symbol=symbol, side="BUY", price=float(price), bos=round(float(price) * 0.99, 2),
                pullback=f"FIB_{model.FIB_BAND[0]:.3f}_{model.FIB_BAND[1]:.3f} + EMA9 + EMA10",
                signal="CLOSE_CONFIRMED",
                seed=now, bar=now, observed=now, kind="CLOSE_CONFIRMED",
                sector_gate={"status": "disabled"})


def sample_alert_text():
    """Exactly what a live alert looks like, prefixed so it can never read as a signal."""
    return ("🧪 M16 SAMPLE ALERT — format check only, not a trade.\n"
            "Tap the stock name for its chart, then 'Chart' to open the Dhan app.\n\n"
            + alert_text(sample_alert_event(), markup=True))


def probe_app_links(symbol="AXISBANK", dry_run=False):
    """Send candidate Dhan app chart routes, each wrapped in Dhan's https app link.

    Telegram only follows http(s) links, so a raw `dhan://…` anchor is dead on
    the phone; every candidate therefore travels as dhan.go.link?adj_deeplink=…
    """
    sid = security_id(symbol)
    candidates = tg.app_link_candidates(symbol, sid)
    control = tg.app_url(symbol, sid, deeplink="dhan://Login")
    lines = ["🔎 Dhan app chart-link probe (v2)",
             f"Each link opens the Dhan app for {symbol} via Dhan's own https entry link.",
             "Tap them one at a time; reply with the number that shows the chart\n"
             "(or the number that errors, if any).\n",
             f'0. Login (control — known to open the app) · <a href="{_html_escape_url(control)}">open 0</a>\n']
    for i, (label, route) in enumerate(candidates, 1):
        url = tg.app_url(symbol, sid, deeplink=route)
        lines.append(f'{i}. {label} · <a href="{_html_escape_url(url)}">open {i}</a>')
    lines.append("\nIf every number only opens the app home, reply 'none' — "
                 "the app does not accept chart routes from links yet.")
    text = "\n".join(lines)
    if dry_run:
        print("[DRY] app-link probe\n" + text)
        return True
    results = []
    for token, chat in telegram_targets():
        try:
            results.append(bool(tg.send_message_to(token, chat, text)))
        except Exception:
            results.append(False)
    print(f"M16 app-link probe: {sum(results)}/{len(results)} destination(s) sent")
    return all(results)


def esc_attr_display(url):
    import html
    return html.escape(str(url), quote=False)


def test_alert(dry_run=False):
    if dry_run:
        print("[DRY] M16 dedicated-bot self-test")
        print(sample_alert_text())
        return True
    results = []
    for token, chat in telegram_targets():
        try:
            ok = bool(tg.send_message_to(token, chat,
                "M16 bot connected — continuation alerts only; no orders."))
            # The sample proves the links on the phone, which a plain ping cannot.
            ok = bool(tg.send_message_to(token, chat, sample_alert_text())) and ok
            results.append(ok)
        except Exception:
            results.append(False)
    print(f"M16 self-test: {sum(results)}/{len(results)} destination(s) confirmed")
    return all(results)


def probe_bots(dry_run=False):
    """Prove every configured destination really delivers — scoped bots included.

    The self-test stays on the primary and mirror on purpose: a sample signal
    must not reach an alert-only bot, or the promise that it receives BOS (or
    pullback) alerts and nothing else would be false. That left no way to
    confirm a scoped bot works before its first live entry, so this probe sends
    one clearly-labelled connectivity message to each configured destination and
    names the scope it is being verified for. Manual use only: no session path
    calls it, and it writes nothing to state.
    """
    now = shared.now_ist()
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    destinations = []
    token, chat = credentials()
    destinations.append(("primary (M16_BOT_TOKEN / M16_CHAT_ID)",
                         "everything: entries, risk updates, reports, self-test",
                         token, chat))
    token, chat = os.getenv("M16_BOT_TOKEN_2", "").strip(), os.getenv("M16_CHAT_ID_2", "").strip()
    if bool(token) != bool(chat):
        print("M16 mirror incomplete: configure both M16_BOT_TOKEN_2 and M16_CHAT_ID_2; "
              "mirror not probed")
    elif token:
        destinations.append(("mirror (M16_BOT_TOKEN_2 / M16_CHAT_ID_2)",
                             "everything: entries, risk updates, reports, self-test",
                             token, chat))
    for prefix, label, scope in (
            ("M16_PULLBACK", "pullback bot", "PULLBACK_* re-entries only"),
            ("M16_BOS", "BOS bot",
             "every BOS alert: RUNNING_BREAK, CLOSE_CONFIRMED, CLOSE_ONLY, "
             "CLOSE_FAILED, CLOSE_UNAVAILABLE, DIRECT_BOS_CONFIRMED")):
        token = os.getenv(f"{prefix}_BOT_TOKEN", "").strip()
        chat = os.getenv(f"{prefix}_CHAT_ID", "").strip()
        if bool(token) != bool(chat):
            print(f"M16 {label} incomplete: configure both {prefix}_BOT_TOKEN and "
                  f"{prefix}_CHAT_ID; {label} not probed")
        elif token:
            destinations.append((f"{label} ({prefix}_BOT_TOKEN / {prefix}_CHAT_ID)",
                                 scope, token, chat))
    results, seen = [], {}
    for name, scope, token, chat in destinations:
        key = target_id(token, chat)
        if key in seen:
            print(f"M16 bot probe: {name} repeats {seen[key]}; one message only")
            continue
        seen[key] = name
        text = (f"M16 bot probe {stamp} IST\n"
                f"destination: {name}\n"
                f"will receive: {scope}\n"
                "Connectivity check only — not a signal, no entry, no order.")
        if dry_run:
            print(f"[DRY] " + text.replace("\n", " | "))
            continue
        reason = ""
        try:
            ok = bool(tg.send_message_to(token, chat, text))
            if not ok:
                reason = tg.last_fail(chat) or "no failure detail"
        except Exception as exc:
            ok, reason = False, f"{type(exc).__name__}: {exc}"
        results.append(ok)
        print(f"M16 bot probe: {name} {'OK' if ok else 'FAILED'}"
              + ("" if ok else f" ({reason})"))
    if dry_run:
        print(f"[DRY] M16 bot probe: {len(seen)} destination(s) would be contacted")
        return True
    print(f"M16 bot probe: {sum(results)}/{len(results)} destination(s) confirmed")
    return all(results)


def load(day):
    if not STATE.exists():
        return model.fresh_state(day)
    st = json.loads(STATE.read_text(encoding="utf-8"))
    if not isinstance(st, dict) or "date" not in st:
        raise ValueError("Invalid M16 state; refusing to overwrite")
    if st["date"] != day:
        return model.fresh_state(day)
    for key, default in model.fresh_state(day).items():
        if key not in st:
            st[key] = default
        elif type(st[key]) is not type(default):
            raise ValueError(f"Invalid M16 state field: {key}; refusing to overwrite")
    return st


def save(st, dry_run=False):
    if not dry_run:
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, separators=(",", ":"), ensure_ascii=False, allow_nan=False), encoding="utf-8")
        tmp.replace(STATE)


def normalize(bars, day):
    b = shared._prep(bars)
    if b is None:
        return None
    b = shared._today_only(b, day)
    b["volume"] = pd.to_numeric(b["volume"], errors="coerce").replace([np.inf, -np.inf], 0).fillna(0).clip(lower=0)
    for col in ("open", "high", "low", "close"):
        b[col] = pd.to_numeric(b[col], errors="coerce")
    mask = np.isfinite(b[["open", "high", "low", "close"]]).all(axis=1)
    mask &= (b[["open", "high", "low", "close"]] > 0).all(axis=1)
    mask &= (b["high"] >= b[["open", "close", "low"]].max(axis=1))
    mask &= (b["low"] <= b[["open", "close", "high"]].min(axis=1))
    mask &= (b["dt"].dt.minute % 5 == 0) & (b["dt"].dt.second == 0)
    mask &= b["t"].between("09:15", "15:25")
    return b[mask].reset_index(drop=True)


_WORKER_HISTORY: dict[tuple[str, str], dict] = {}


def _resolve_worker_cache(symbol, cache):
    if not isinstance(cache, dict) or not cache.get("ok"):
        return cache or {}
    if "eng_hist" in cache or not cache.get("day"):
        return cache
    key = (symbol, str(cache["day"]))
    hit = _WORKER_HISTORY.get(key)
    if hit is None:
        hit = shared.symbol_history(symbol, str(cache["day"]))
        _WORKER_HISTORY[key] = hit
    frozen = (shared.frozen_prev_close(str(cache["day"])) or {}).get(str(symbol).strip().upper())
    if frozen and hit.get("prev_close") != frozen:
        hit = dict(hit, prev_close=float(frozen))
    return hit


def inactive_symbols(cache, stale_days=7):
    """Symbols whose local history last_day trails peers (delisted/dormant on Yahoo).

    An extra-universe name with no history file at all is dormant too: it cannot
    produce a seed (analyze() needs a valid prior-day cache), so polling it would
    only spend the shared provider budget. It joins the rotation by itself once
    the next bootstrap writes its history.
    """
    dormant = set(m16_sector.dormant_members(cache, stale_days=stale_days))
    dormant |= {sym for sym, _ in extra_universe() if not (cache.get(sym) or {}).get("ok")}
    return dormant


def _scanner_closed(symbol, yahoo_closed, cursor, now):
    """Broker-data path for the scanner (root cause #1, 2026-12-17).

    Yahoo's intraday aggregation diverges from the chart's broker bars: on
    2026-12-17 seven of thirteen verdict symbols carried labels the chart never
    printed, because `master_scanner` — a line-by-line port of the chart's own
    v6.3 — was fed Yahoo bars instead of the broker's. When a Dhan token is
    configured the closed bars come from Dhan, the same broker the chart uses;
    Yahoo stays the fallback so one broker miss never kills the cycle.

    Spent only when the feed already shows a new closed bar (cursor gate): one
    broker call per symbol per 5-minute bar, never one per polling cycle.
    """
    if yahoo_closed is None or getattr(yahoo_closed, "empty", True):
        return yahoo_closed
    sid = shared.L.SID.get(symbol)
    if not sid or not feeds.dhan_ok():
        return yahoo_closed
    try:
        if cursor and model.stamp(yahoo_closed["dt"].max()) <= model.stamp(cursor):
            return yahoo_closed         # nothing new: never spend a broker call
        now_ts = model.stamp(now)
        day = now_ts.strftime("%Y-%m-%d")
        df = feeds.fetch_bars_dhan(sid, f"{day} 09:15:00",
                                   now_ts.strftime("%Y-%m-%d %H:%M:%S"), "5")
    except Exception as exc:
        print(f"M16 {symbol}: dhan bars {type(exc).__name__}: {exc} — yahoo fallback")
        return yahoo_closed
    if df is None or getattr(df, "empty", True) or "dt" not in getattr(df, "columns", ()):
        return yahoo_closed
    df = df.copy()
    df["dt"] = pd.to_datetime(df["dt"], utc=True)
    df = df[[model.stamp(v) + pd.Timedelta(minutes=5) <= now_ts for v in df["dt"]]]
    df = normalize(df, day)            # tz, dedupe, OHLC quality, 5-min grid, session
    if df is None or df.empty:
        return yahoo_closed
    if model.stamp(df["dt"].max()) < model.stamp(yahoo_closed["dt"].max()):
        return yahoo_closed            # broker behind the feed we already hold
    return df


# ------------------------------------------------------------------ structure
# The chart's SMC engine (m6_choch, the port of the LuxAlgo script) is
# *positional*: a pivot registers only when the leg flips, and the leg/bias/
# crossed state is carried in from every bar before it. So the same prices can
# print a break in one frame and nothing in another. 2026-12-29, BEL: the 10:00
# candle closed 406.50 through the 09:25 low 406.55 — the exact line the
# reference chart draws as a bearish BOS — yet the live annotation recorded no
# BOS at all, so the structure gate refused the direct entry that the chart
# shows, and the alert only came at 11:20 on the leg extreme (401.65).
#
# Two decisions keep the annotation reproducible and chart-faithful:
#
#   * the frame is a FIXED window — the last STRUCTURE_SESSIONS *complete*
#     sessions plus the session being annotated — instead of "whatever the
#     history cache happens to hold". A session that stops mid-day corrupts
#     every pivot registered after it (m6_choch.frame_complete), so incomplete
#     older sessions are dropped whole rather than silently shortening a leg
#     window.
#   * the day's own bars are evaluated separately and the two views are
#     UNIONED per bar. An intraday pivot the multi-session leg state lost is
#     still annotated, and every disagreement is recorded on the bar
#     (`src`: "dw" both views, "w" window only, "d" day only) so the audit can
#     count drift instead of it disappearing. On 29/12 the two views disagreed
#     on 352 of 18,476 bars across 350 symbols — 100 inside the 09:20-11:30
#     entry window.
#
# The tag (BOS vs CHoCH) is NOT a stable fact either: it is a function of the
# carried bias, and the reference app's bias depends on how many bars it has
# loaded. The bar-level breakout LEVEL is stable. The gate therefore accepts
# any same-direction structure break and records which flavour it was.
STRUCTURE_SESSIONS = 10


def _structure_frame(frame):
    """Normalize a frame (DatetimeIndex or 'dt' column) to a dt-column frame."""
    f = frame
    if "dt" not in getattr(f, "columns", ()):
        f = f.rename_axis("dt").reset_index()
    f = f.copy()
    f["dt"] = pd.to_datetime(f["dt"], utc=True).dt.tz_convert(model.IST)
    cols = [c for c in ("dt", "open", "high", "low", "close", "volume") if c in f.columns]
    return (f[cols].dropna(subset=["dt"]).drop_duplicates("dt")
            .sort_values("dt").reset_index(drop=True))


def structure_window(frame, sessions=STRUCTURE_SESSIONS):
    """Last `sessions` COMPLETE sessions of `frame`, plus the session it ends in.

    Complete means a contiguous 09:15..15:25 day (the single trailing 15:30 bar
    Yahoo mirrors into the history feed is tolerated, exactly as
    `m6_choch._session_times_ok` does). The final session is kept as the
    partial prefix it is: that is the session being annotated, and deleting its
    bars would delete the decision itself.
    """
    f = _structure_frame(frame)
    if f.empty:
        return f
    days = f["dt"].dt.strftime("%Y-%m-%d")
    last = days.iloc[-1]
    complete = []
    for day in sorted(set(days)):
        if day == last:
            continue
        times = f.loc[days == day, "dt"].dt.strftime("%H:%M").tolist()
        if m6_choch._session_times_ok(times, m6_choch._expected_times("09:15", "15:25")):
            complete.append(day)
    keep = set(complete[-(max(1, sessions) - 1):]) | {last}
    return f[days.isin(keep)].reset_index(drop=True)


def _structure_events_by_bar(frame):
    """{bar stamp: {'bos': dirs, 'choch': dirs, 'levels': {...}}} or None.

    Runs the SMC port once over `frame` (which must already be the frame the
    caller wants — see :func:`structure_window`) and groups the events per bar.

    Returns **None** when the frame is too short for the engine to register a
    pivot at all (fewer than `INTERNAL_SIZE + 2` bars) *or* the engine raised:
    the bar stays UNANNOTATED and the gate stays open. A frame the engine could
    run on is authoritative — a bar missing from the dict printed no break.
    """
    f = _structure_frame(frame)
    if len(f) <= m6_choch.INTERNAL_SIZE + 1:
        return None
    try:
        events = m6_choch.structure_events(f)
    except Exception:
        return None
    out = {}
    for ev in events:
        key = model.stamp(ev["bar"])
        entry = out.setdefault(key, {"bos": set(), "choch": set(), "levels": {}})
        entry["bos" if ev.get("tag") == "BOS" else "choch"].add(int(ev["dir"]))
        try:
            entry["levels"][str(ev["layer"])] = round(float(ev["level"]), 2)
        except (TypeError, ValueError):
            pass
    return out


def structure_union_enabled():
    """`M16_STRUCTURE_UNION=0` annotates from the fixed window only."""
    return (os.getenv("M16_STRUCTURE_UNION") or "1").strip().lower() not in {"0", "false", "no", "off"}


def structure_annotation(frame, day_frame):
    """Per-bar structure annotation for the decision, from two unioned views.

    `frame` is the history cache + today's closed prefix (the multi-session
    view, trimmed to the fixed window by :func:`structure_window`); `day_frame`
    is the same session's own bars. A break either view prints is annotated, so
    a chart-visible break cannot be deleted by leg state the cache dragged in —
    and the bar records which view(s) saw it.

    Returns ``{bar stamp: {"dirs", "bos", "choch", "levels", "src"}}``; the
    values are JSON-safe (tuples/lists, a short source tag). `None` means
    neither view was runnable, and the bar therefore stays unannotated.
    """
    multi = _structure_events_by_bar(structure_window(frame))
    day = _structure_events_by_bar(day_frame) if structure_union_enabled() else None
    if multi is None and day is None:
        return None
    merged = {}
    for tag, view in (("w", multi), ("d", day)):
        if not view:
            continue
        for key, entry in view.items():
            slot = merged.setdefault(key, dict(bos=set(), choch=set(), levels={}, src=set()))
            slot["bos"] |= entry["bos"]
            slot["choch"] |= entry["choch"]
            slot["levels"].update(entry["levels"])
            slot["src"].add(tag)
    return {key: {"dirs": tuple(sorted(slot["bos"] | slot["choch"])),
                  "bos": tuple(sorted(slot["bos"])),
                  "choch": tuple(sorted(slot["choch"])),
                  "levels": slot["levels"],
                  "src": "".join(sorted(slot["src"]))}
            for key, slot in merged.items()}


def annotate_structure_bar(frame, day_frame, stamp_key):
    """(available, `smc_break` value, `smc_bos` value) for one bar.

    `available=False` means neither structure view was runnable: the caller
    must OMIT both keys so the gate stays open. When available, a `None` break
    value means "the engine printed no break on this candle" (the gate blocks).
    """
    index = structure_annotation(frame, day_frame)
    if index is None:
        return False, None, None
    entry = index.get(stamp_key)
    return True, entry, (entry["bos"] if entry else None)


def smc_bos_index(frame):
    """{bar Timestamp: tuple of BOS dirs} — the pre-2026-12-29 compatibility view.

    Kept for callers and tests that only want BOS breaks from one frame. The
    decision path uses :func:`structure_annotation`, which also keeps CHoCH,
    the levels and the two-view provenance.
    """
    index = _structure_events_by_bar(frame)
    if index is None:
        return None
    return {key: tuple(sorted(entry["bos"])) for key, entry in index.items() if entry["bos"]}


_LABEL_CODE = {name: code for code, name in scanner.SCAN_CODE_NAME.items()}


def painted_label_set(row):
    """Every label Pine paints on this candle, in plotshape order.

    Returns ``(code, name, painted)``. ``code``/``name`` are the scanner TABLE
    cell (``scan_code``/``scan_name``) and stay the compatibility pair;
    ``painted`` is the list of ``(code, name)`` pairs the chart actually draws
    on this bar, or ``None`` when the frame has no ``scan_labels`` column at all
    (older engine doubles), which asks callers to keep the single-cell
    behaviour.

    Why this exists: ``scan_code`` holds exactly ONE code per bar, chosen by the
    engine's evaluation order, while a chart paints EVERY label whose condition
    fired. On 2026-12-24 TRENT's chart stacks BUY-REVERSAL2 + BUY-REVERSAL3 +
    BUY-EX10 + BUY-EX11 on one candle, yet the tape kept a single BUY-EX11 on
    09:40 - the only setup of the day, and it expired. The collapsed cell is the
    reason a recorded label and bar need not be one the chart draws; seeding the
    painted set is what ``m6_runner._choch_painted_seeds`` already does for the
    CHoCH path.

    Codes 90/290 (ENTRY BUY/SELL) are measurement-only previews, never Pine
    labels, so they are absent from ``scan_labels``; a bar whose cell carries
    one comes back as ``painted=[(code, name)]`` and ``m16_model.seed`` rejects
    it exactly as before.
    """
    raw_code = row.get("scan_code") if hasattr(row, "get") else None
    code = int(raw_code) if raw_code is not None and pd.notna(raw_code) else None
    name = str(row.get("scan_name") or "") if hasattr(row, "get") else ""
    if code == 0:
        code, name = None, ""
    if not hasattr(row, "get") or "scan_labels" not in row:
        return code, name, None
    raw = row.get("scan_labels")
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        raw = ""
    painted = []
    for part in str(raw).split(","):
        label = part.strip()
        label_code = _LABEL_CODE.get(label)
        if label and label_code is not None:
            painted.append((label_code, label))
    if not painted:
        return code, name, ([(code, name)] if code is not None else [])
    return code, name, painted


def analyze(job):
    """Independent worker: causal indicator evaluation, every EX switch enabled.

    Only the current prefix's last row can create a seed. In particular a
    full-day engine run is never used to infer historical labels. That row can
    carry several simultaneous labels; the whole painted set is returned so no
    setup is stamped on a bar the chart does not show it on.
    """
    symbol, bars, cache, cursor, now = job
    cache = _resolve_worker_cache(symbol, cache)
    closed = shared._closed_bars(bars, now)
    closed = _scanner_closed(symbol, closed, cursor, now)
    if closed is None or closed.empty or not cache.get("ok"):
        return symbol, []
    output = []
    structure_ready = False
    structure_index = None
    for i, row in closed.iterrows():
        t = model.stamp(row["dt"])
        if not structure_ready:
            structure_ready = True
            try:
                _idx_frame = shared.engine_frame(cache, closed)
                structure_index = structure_annotation(_idx_frame, closed)
            except Exception:
                structure_index = None
        if cursor and t <= model.stamp(cursor):
            continue
        prefix = closed.iloc[:i+1]
        frame = shared.engine_frame(cache, prefix)
        ema9 = frame["close"].ewm(span=9, adjust=False).mean().iloc[-1]
        ema10 = frame["close"].ewm(span=10, adjust=False).mean().iloc[-1]
        # EMA15 exists only for the pullback-reclaim entry, which is defined on
        # the pair a chart draws as EMA9/EMA15. The BOS engine keeps reading
        # EMA9/EMA10 and is unchanged by this column.
        ema15 = frame["close"].ewm(span=15, adjust=False).mean().iloc[-1]
        code, name, painted = None, "", None
        if model.before(t + pd.Timedelta(minutes=5), "11:00:00"):
            res = scanner.run_symbol(frame, scanner.Params())
            if res is not None and not res.empty:
                code, name, painted = painted_label_set(res.iloc[-1])
                if code is None and not painted:
                    code, name, painted = None, "", None
        bar = {k: float(row[k]) for k in ("open", "high", "low", "close", "volume")}
        bar.update(dt=t.isoformat(), ema9=float(ema9), ema10=float(ema10), ema15=float(ema15))
        # SMC structure asof this bar: the most recent confirmed pivot over the
        # engine history + today's prefix (root cause #2). NaN sends momentum/
        # arm back to the same-day swing extreme, unchanged.
        s_buy, s_buy_at, s_sell, s_sell_at = model.struct_levels(frame)
        bar.update(struct_buy=float(s_buy), struct_buy_at=s_buy_at,
                   struct_sell=float(s_sell), struct_sell_at=s_sell_at)
        # SMC structure on this exact candle, from the fixed-window and the
        # day-only views unioned (see structure_annotation). `structure_index
        # is None` means neither view was runnable: the keys are OMITTED
        # (unannotated -> gate stays open). Otherwise a missing bar (None) means
        # "no break printed on this candle", which BLOCKS the entry (2026-12-22).
        # `smc_break` carries both tags, the levels and the view provenance;
        # `smc_bos` is kept as the BOS-only compatibility view.
        if structure_index is not None:
            entry = structure_index.get(t)
            bar["smc_break"] = entry
            bar["smc_bos"] = entry["bos"] if entry else None
        # Closed session context only; includes pre-label pattern evidence for
        # original signals that first appear on the BOS breakout itself.
        pattern = prefix.tail(24).copy()
        pattern["ema9"] = frame["close"].ewm(span=9, adjust=False).mean().tail(len(pattern)).to_numpy()
        pattern["ema10"] = frame["close"].ewm(span=10, adjust=False).mean().tail(len(pattern)).to_numpy()
        pattern["ema15"] = frame["close"].ewm(span=15, adjust=False).mean().tail(len(pattern)).to_numpy()
        pattern["dt"] = pattern["dt"].map(lambda v: model.stamp(v).isoformat())
        context = pattern[["dt", "open", "high", "low", "close", "volume", "ema9", "ema10", "ema15"]].to_dict("list")
        # Five-field row: the painted set rides along with the table cell so
        # apply() can seed every label the chart shows on this candle.
        output.append((bar, code, name, context, painted))
    return symbol, output


def phase_snapshot(st):
    return {key: s.get("phase") for key,s in st["setups"].items()}


def record_transitions(st, before, now, source):
    for key,s in st["setups"].items():
        if before.get(key) != s.get("phase"):
            st.setdefault("transitions", []).append(dict(
                at=model.stamp(now).isoformat(), source=source, setup=key, symbol=s["symbol"],
                previous=before.get(key), phase=s.get("phase"),
                reason=s.get("invalid_reason", s.get("waiting_reason", "")),
                bos=s.get("bos"), rally=s.get("rally_evidence", {})))


def expire_setups(st, now):
    previous = phase_snapshot(st)
    model.expire(st, now)
    record_transitions(st, previous, now, "deadline")


def trim_diagnostics(st):
    excess = max(0, len(st["diagnostics"])-2000)
    if excess:
        st["diagnostics_omitted"] = st.get("diagnostics_omitted", 0)+excess
        st["diagnostics"] = st["diagnostics"][-2000:]


def _edge_lag_minutes(edge_bar, event_bar):
    """Minutes between the candle the edge numbers describe and the signal's.

    Returns None when either stamp is missing; 0.0 means the reading is the
    signal's own candle. Purely informational — nothing gates on it.
    """
    if not edge_bar or not event_bar:
        return None
    try:
        return round(abs((model.stamp(event_bar) - model.stamp(edge_bar)).total_seconds()) / 60.0, 1)
    except Exception:
        return None


def annotate_gap_sensitivity(st, symbol, bar):
    """Record whether the 09:15 gap put `cond19` on the knife edge.

    Report-only and cached per symbol: it writes one small dict on the 09:15
    close and never touches a phase, a cursor or the outbox. `cond19` compares
    the first-5m range against the previous CLOSE, so a large overnight gap can
    fail it for the whole session and make every exception entry unreachable —
    with no other symptom in the report. This is the number that was missing
    when SWIGGY produced no label on 2026-12-11.
    """
    try:
        t = model.stamp(bar.get("dt"))
        if t.strftime("%H:%M") not in {"09:15", "09:20"}:
            return
        if symbol in st.setdefault("gap_sensitivity", {}):
            return
        prov = (st.get("history_provenance") or {}).get(symbol) or {}
        pc = prov.get("prev_close")
        if not pc:
            return
        size = (max(float(bar["high"]), pc) - min(float(bar["low"]), pc)) / pc * 100.0
        st["gap_sensitivity"][symbol] = dict(
            prev_close=round(float(pc), 4), first5m_size_pct=round(size, 3),
            cond19="fail" if size >= 4.0 else "pass", margin_pct=round(4.0 - size, 3),
            at=t.isoformat())
    except Exception:
        # A diagnostic must never break a cycle.
        return


def row_labels(row):
    """The ``(code, name)`` labels one ``analyze()`` row asks to seed.

    Rows emitted by :func:`analyze` carry the painted set as a fifth field; the
    older four-field rows (``test_*`` harnesses, audit scripts, replay) carry
    one label - the table cell - and keep their exact meaning.
    """
    code, name = row[1], row[2]
    painted = row[4] if len(row) > 4 else None
    if painted is None:
        return [(code, name)] if code is not None else []
    return list(painted)


def apply(st, symbol, rows, now):
    for row in rows:
        bar, code, name, context = row[0], row[1], row[2], row[3]
        labels = row_labels(row)
        if st["cursors"].get(symbol) and model.stamp(bar["dt"]) <= model.stamp(st["cursors"][symbol]):
            continue
        previous = phase_snapshot(st)
        # Preserve all processed completed candles, including post-cutoff
        # observations. No forming-bar history is invented from final OHLC.
        st.setdefault("audit_bars", {}).setdefault(symbol, {})[bar["dt"]] = dict(bar)
        # A board that published after this candle closed is M16's own delay,
        # not the signal's: credit it so the observation is not mislabelled.
        credit = board_publication_credit(st, bar)
        model.closed_bar(st, symbol, bar, now, MAX_LAG + credit)
        # The pullback-reclaim re-entry is evaluated on the same completed
        # candle as the BOS engine, after it, so an entry signalled on this bar
        # in the same run can never seed its own reclaim.
        #
        # `fresh` is the BOS freshness test verbatim: `now` is when the data
        # actually arrived, so feed latency is not mistaken for a late signal,
        # while a genuinely backfilled bar still fails it. It is computed here,
        # BEFORE `expire_setups` runs at the end of the cycle -- after that the
        # setup is terminal and no longer carries its dip.
        reclaim_fresh = 0 <= (model.stamp(now)
                              - model.stamp(bar["dt"]) - pd.Timedelta(minutes=5)
                              ).total_seconds() <= model.FRESH_TOLERANCE_SECONDS
        model.pullback_reclaim(st, symbol, bar, now, reclaim_fresh)
        # The 1--3 dip sector entry is a third, independent re-entry.  It has
        # separate p3_* state and its own mandatory sector/movers policy; the
        # original pullback above has already run with its unchanged pb_* state.
        m16_pullback_3dip.evaluate(st, symbol, bar, now, reclaim_fresh)
        # The optimized re-entry (m16_opt_pullback) is a SECOND, independent
        # pullback alert. It is ON by default (M16_OPT_PULLBACK=0 silences it)
        # and keeps its own po_* state and its own kind, so the live re-entry
        # above is unaffected either way.
        m16_opt_pullback.evaluate(st, symbol, bar, now, reclaim_fresh)
        if credit:
            for produced in st["events"]:
                if (produced.get("symbol") == symbol and not produced.get("board_wait")
                        and produced.get("bar") == model.stamp(bar["dt"]).isoformat()):
                    produced["board_wait"] = credit
                    if produced["id"] in st["outbox"]:
                        st["outbox"][produced["id"]]["event"] = produced
        # One frame per candle: seeding, the direct-BOS test and the level watch
        # all read the same completed history.
        frame = pd.DataFrame(context)
        # Seed every label the chart paints on this candle, in paint order.
        # Simultaneous BUY/BUY or SELL/SELL labels are separate setups with
        # their own ids (`symbol:bar:code`); m16_model.emit() already collapses
        # them for notification, so this only makes the tracked set match the
        # chart. A bar with one painted label behaves exactly as before.
        for seed_code, seed_name in labels:
            key = model.seed(st, symbol, seed_code, seed_name, bar, frame)
            if key:
                model.direct_original_bos(st, key, bar, frame, now, MAX_LAG + credit)
                # A label whose close fell just short of its level is not dropped:
                # the level stays under watch for the next closes (see m16_model).
                model.arm_swing_watch(st, key, bar, frame)
            setup = st["setups"].get(key, {})
            st.setdefault("signal_audit", []).append(dict(
                symbol=symbol, bar=bar["dt"], code=seed_code, signal=seed_name, setup=key,
                observed=model.stamp(now).isoformat(),
                historical=(model.stamp(now)-model.stamp(bar["dt"])-pd.Timedelta(minutes=5)).total_seconds() > MAX_LAG,
                decision=setup.get("phase", "excluded"),
                reason=setup.get("invalid_reason", "original signal confirmed directly on BOS" if setup.get("direct_bos") else
                                 "tracked final label" if key else "preview/unsupported code or outside seed window")))
        # Ask every watched level again on this close: POWERINDIA cleared its
        # 32,350 swing high at 10:05 and used to wait until 11:55 to say so.
        model.watch_swing_bos(st, symbol, bar, frame, now, MAX_LAG + credit)
        # Ruled 2026-12-15: a setup whose first DIRECT_BOS_CONFIRMED fired on
        # the 09:40-09:45 candle or earlier may fire exactly one more BOS on a
        # later close - asked on every candle, labelled or not (see m16_model).
        model.second_bos(st, symbol, bar, frame, now, MAX_LAG + credit)
        record_transitions(st, previous, now, "closed candle "+bar["dt"])
        st["cursors"][symbol] = bar["dt"]
        annotate_gap_sensitivity(st, symbol, bar)
    queue_late_entries(st, symbol, rows, now)


def observe_running(st, symbol, bars, now, cache=None):
    """Process prior closes FIRST; never mislabel an old break as a new one."""
    if bars is None or bars.empty:
        return
    current = bars.iloc[-1]
    cursor = st["cursors"].get(symbol)
    required = model.stamp(current["dt"])-pd.Timedelta(minutes=5)
    if not cursor or model.stamp(cursor) < required:
        return
    previous = phase_snapshot(st)
    # SMC structure BOS for the forming candle: same gate as closed bars.
    # A running break is only a BOS alert if the structure engine prints a
    # same-direction BOS on this (partially formed) candle too.
    if cache is not None and current is not None:
        try:
            frame = shared.engine_frame(cache, bars)
            if len(frame) >= 2:
                available, entry, bos = annotate_structure_bar(
                    frame, bars, model.stamp(current["dt"]))
                if available:
                    bar = current.to_dict() if hasattr(current, "to_dict") else dict(current)
                    bar["smc_break"] = entry
                    bar["smc_bos"] = bos
                    current = bar
        except Exception:
            pass
    model.running_bar(st, symbol, current, now)
    record_transitions(st, previous, now, "running candle")


# Short, plain names for the original entry when a re-entry quotes it. Not the
# alert headers above -- these are read inside a sentence ("10:00 direct BOS").
ORIGINAL_KIND_LABELS = {
    "DIRECT_BOS_CONFIRMED": "direct BOS",
    "CLOSE_CONFIRMED": "close-confirmed BOS",
    "CLOSE_ONLY": "close-only BOS",
    "RUNNING_BREAK": "running BOS (unconfirmed)",
}


def alert_text(e, markup=False):
    """One alert message. `markup=True` bolds the trigger line and links the symbol to its chart.

    Everything else is escaped, so symbols such as M&M or GVT&D cannot break
    Telegram's HTML parser. One field per line, emoji-led, no section headers:

        🟢/🔴 M16 BUY/SELL · SYMBOL @ price · Tier A/B
        ✅/⚠️/⏳/🔁 TRIGGER — status
        🎯 setup · entry        📊 sector · 📈 movers · ⚡ edge · 🏆 conviction/combo
        🔁 original/this entry (re-entries only)
        🛡️ risk notes · ℹ️ notes
        🕐 candle/observed · 📱 Chart · disclaimer
    """
    # A reclaim that was not delivered is an audit record, not an entry. Say it
    # in the status line the same way CLOSE_FAILED does, so a reader (or a replay
    # of the archive) can never mistake one for a trade.
    reclaim_late = bool(e.get("kind") in {
        model.PULLBACK_RECLAIM_KIND, model.OPT_PULLBACK_KIND,
        model.PULLBACK_3DIP_SECTOR_KIND,
    } and (e.get("pullback_reclaim") or e.get("opt_pullback"))
                        and not e.get("live"))
    labels = dict(DIRECT_BOS_CONFIRMED="ORIGINAL SIGNAL ON BOS — CLOSE CONFIRMED",
                  RUNNING_BREAK="RUNNING BOS — unconfirmed",
                  CLOSE_CONFIRMED="CANDLE CLOSE — BOS CONFIRMED",
                  CLOSE_FAILED="CANDLE CLOSE — BOS FAILED (not an entry)",
                  CLOSE_ONLY="CANDLE CLOSE — BOS confirmed; running crossing was not observed",
                  PULLBACK_EMA_RECLAIM=("PULLBACK RE-ENTRY — EMA9 RECLAIMED (not an entry)"
                                        if reclaim_late else
                                        "PULLBACK RE-ENTRY — EMA9 RECLAIMED"),
                  PULLBACK_OPT_RECLAIM=("OPTIMIZED RE-ENTRY — 10:30-11:35 WINDOW (not an entry)"
                                        if reclaim_late else
                                        "OPTIMIZED RE-ENTRY — 10:30-11:35 WINDOW"))
    labels[model.PULLBACK_3DIP_SECTOR_KIND] = (
        "3-DIP SECTOR RE-ENTRY — RANK ≤5 / PERSIST ≥70 (not an entry)"
        if reclaim_late else
        "3-DIP SECTOR RE-ENTRY — RANK ≤5 / PERSIST ≥70")
    coincident = e.get("coincident_original_signals", [])
    extra = "".join(f"Coincident final labels: {x['signal']}\n" for x in coincident[:1])
    ext = entry_extension_pct(e)
    entry_line = f"entry {ext:+.2f}% beyond BOS" if ext is not None else "entry level unavailable"
    pullback = e.get("pullback_reclaim")
    opt = e.get("opt_pullback") if e.get("kind") == model.OPT_PULLBACK_KIND else None
    if opt:
        # The optimized re-entry is defined by its own numbers, not by a BOS:
        # the dip extreme, the leg, the R:R the filter used and the execution
        # levels the alert is for. It does NOT require clearing the dip extreme
        # (the live rule does), so say what it did require.
        dip = opt.get("dip") or {}
        # The dip is the pullback's own extreme: a LOW on a BUY, a HIGH on a SELL.
        side_word = "low" if e["side"] == "BUY" else "high"
        # The live re-entry alert says what the dip candle CLOSED at and which
        # EMA that was past; the extreme alone cannot be read as a close.
        dip_line = f"Dip {str(dip.get('bar') or '')[11:16]} {side_word} {float(dip.get('ext') or 0):.2f}"
        if dip.get("close") is not None:
            dip_line = (f"Dip {str(dip.get('bar') or '')[11:16]} {side_word} "
                        f"{float(dip.get('ext') or 0):.2f}, closed {float(dip['close']):.2f}")
            if dip.get("below"):
                ref = dip.get("ema15") if dip["below"] == "EMA15" else dip.get("ema9")
                if ref is not None:
                    dip_line += (f" {'below' if e['side'] == 'BUY' else 'above'} "
                                 f"{dip['below']} {float(ref):.2f}")
        # Gap is the dip-to-reclaim distance in minutes; the leg is measured from
        # the seed, so the two answer different questions and both are quoted.
        gap = (f" · gap {float(opt['gap_min']):.0f} min" if opt.get("gap_min") else "")
        swing = (f" (swing target {float(opt['target_swing']):.2f})"
                 if opt.get("target_swing") else "")
        entry_line = (
            f"{dip_line} · reclaimed by the next close {float(e['price']):.2f} back "
            f"{'above' if e['side'] == 'BUY' else 'below'} "
            f"EMA9 {float(opt.get('ema9') or 0):.2f} · "
            f"leg {float(opt.get('leg_min') or 0):.0f} min{gap} · "
            f"swing R:R {float(opt.get('rr') or 0):.2f}{swing} · "
            f"SL {float(opt.get('sl') or 0):.2f} / TP {float(opt.get('target') or 0):.2f} "
            f"(1R, {float(opt.get('risk_pct') or 0):.2f}% risk)")
    elif pullback:
        # No BOS to measure against on a re-entry: report the reclaim itself.
        dip = pullback.get("dip") or {}
        side_word = "below" if e["side"] == "BUY" else "above"
        entry_line = (f"Dip {str(dip.get('bar', ''))[11:16]} closed "
                      f"{float(dip.get('close') or 0):.2f} {side_word} "
                      f"{dip.get('below') or 'EMA9/EMA15'} · reclaimed by the next close "
                      f"{float(e['price']):.2f} back {'above' if e['side'] == 'BUY' else 'below'} EMA9")
        if e.get("kind") == model.PULLBACK_3DIP_SECTOR_KIND:
            count = pullback.get("dip_count") or dip.get("count") or 1
            sector = pullback.get("sector") or {}
            entry_line = (f"{count} consecutive dip close(s) · {entry_line}"
                          f" · sector rank {sector.get('rank', '?')} / "
                          f"persistence {float(sector.get('score') or 0):.2f}")
        # Ruled 2026-12-16: the reclaim also had to clear the dip's own
        # extreme (by close or by wick) and close beyond the session VWAP —
        # the alert states that evidence (format addendum confirmed by the
        # user). When the WICK, not the close, cleared the dip extreme the
        # line names the reclaim's own high/low so it never implies the
        # close did. Events recorded before the ruling carry no VWAP and
        # keep the original line verbatim.
        vwap = pullback.get("vwap")
        if vwap is not None:
            buy = e["side"] == "BUY"
            ext = dip.get("high") if buy else dip.get("low")
            label = "dip high" if buy else "dip low"
            wick_label = "reclaim high" if buy else "reclaim low"
            if ext is None:
                target = ""
            else:
                cleared = (float(e["price"]) > float(ext)) if buy else (float(e["price"]) < float(ext))
                wick = pullback.get("reclaim_ext")
                if cleared or wick is None:
                    target = f"{label} {float(ext):.2f} and "
                else:
                    target = (f"{label} {float(ext):.2f} "
                              f"({wick_label} {float(wick):.2f}) and ")
            entry_line += f" · {'above' if buy else 'below'} {target}VWAP {float(vwap):.2f}"
    elif ext is not None and ext > 0.2:
        entry_line += " · EXTENDED — a retest of BOS is the better entry"
    if model.stamp(e["bar"]).strftime("%H:%M") < "10:15":
        entry_line += " · early window (wider noise)"
    gate = e.get("sector_gate_at_send") or e.get("sector_gate") or {}
    sector_line, risk_line = sector_context_lines(gate)
    movers_line, movers_risk = movers_context_line(e)
    if movers_risk:
        risk_line = ((risk_line + "\n") if risk_line else "") + movers_risk
    # Edge-score context line (alerts-only): composite + sub-scores + OI
    # direction. Mirrors the sector-persistence line; never affects the gate.
    edge_line, edge_risk = m16_edge.alert_edge_line(e)
    if edge_risk:
        risk_line = ((risk_line + "\n") if risk_line else "") + edge_risk
    # Conviction-rank line: the setup's priority among all active setups.
    # Alerts-only — never affects the gate or delivery decision.
    conviction_line = m16_conviction.conviction_line(e)
    # Best-combo-rank line: separate ranking (dir_day_chg + persist_bull + OI).
    # Shown alongside conviction so both can be compared. Alerts-only.
    best_combo_line = m16_conviction.best_combo_line(e)
    perf_line = " · ".join(ln for ln in (conviction_line, best_combo_line) if ln)
    if e.get("ema_undercut"):
        risk_line = ((risk_line + "\n") if risk_line else "") + (
            f"Pullback undercut EMA9/10 by {float(e['ema_undercut']):.2f}% "
            f"(tolerance {model.ema_tolerance_pct():.2f}%) — watched, not invalidated.")
    # Late discovery keeps the label that fired but states the delay: the entry
    # price was the discovery price, not the candle's close. The signal stays an
    # audit record (live=False), never a fill.
    late = e.get("late") or {}
    if late:
        extra += (f"Delayed discovery: breakout candle closed {late['delay_minutes']:.1f} min before "
                  f"detection; price {late['extension_pct']:.2f}% beyond BOS "
                  f"(breakout candle close {late['original_price']:.2f}). Entry level is the discovery "
                  "price, not the BOS close.\n")
        status_text = (f"DELAYED — {labels.get(e['kind'], e['kind'])} "
                       f"(found {late['delay_minutes']:.1f} min late)")
        status_emoji = "⚠️"
    else:
        status_text = labels.get(e["kind"], e["kind"])
        if reclaim_late or e.get("kind") == "CLOSE_FAILED":
            status_emoji = "⚠️"
        elif e.get("kind") == "RUNNING_BREAK":
            status_emoji = "⏳"
        elif e.get("kind") in {model.PULLBACK_RECLAIM_KIND, model.OPT_PULLBACK_KIND,
                               model.PULLBACK_3DIP_SECTOR_KIND}:
            status_emoji = "🔁"
        else:
            status_emoji = "✅"
    seed_time = model.stamp(e["seed"]).strftime("%H:%M")
    direct = e.get("direct_kind")
    # Tier rides in the header; the seed is spelled out ("seed HH:MM") because
    # a bare 10:20 reads as an entry time.
    if opt:
        anchor_hhmm = str(opt.get("anchor_bar") or e.get("seed") or e.get("bar"))[11:16]
        # The same EMA pair the live re-entry quotes: the stop is measured in
        # this geometry, so both numbers belong next to the level.
        ema_pair = (f"EMA9 {float(opt.get('ema9') or 0):.2f} / "
                    f"EMA15 {float(opt.get('ema15') or 0):.2f}")
        # Say only what happened: the floor widened the stop, or the natural stop
        # was already inside it and the floor bound nothing.
        stop = (f"natural stop {float(opt.get('natural_sl') or 0):.2f} "
                f"({float(opt.get('natural_risk_pct') or 0):.2f}%)")
        stop += (" widened to the 0.75% floor" if opt.get("floored")
                 else " — inside the 0.75% floor, not widened")
        bos_line = (f"Optimized re-entry after the {anchor_hhmm} original entry · {ema_pair} · "
                    f"{stop} · "
                    f"VWAP {float(opt.get('vwap') or 0):.2f} · {e.get('signal') or 'no label'}")
    elif pullback:
        # A re-entry has no BOS and no fib band: it is defined by the EMA pair
        # and the original entry it followed, so that is what the line says.
        # The original entry IS the indicator signal -- the BOS seed -- so one
        # time is all that is needed here. When the confirmation happened to be
        # delivered is a different clock entirely and does not belong in this
        # line.
        anchor_hhmm = str(pullback.get("anchor_bar") or e.get("seed") or e.get("bar"))[11:16]
        rule_name = ("3-dip sector pullback" if e.get("kind") == model.PULLBACK_3DIP_SECTOR_KIND
                     else "Pullback")
        bos_line = (f"{rule_name} after the {anchor_hhmm} original entry · "
                    f"EMA9 {float(pullback.get('ema9') or 0):.2f} / "
                    f"EMA15 {float(pullback.get('ema15') or 0):.2f} · "
                    f"{e.get('signal') or 'no label'}")
    elif direct == "SWING_BOS_WATCH":
        # The label's own candle closed short of the level and the close that
        # cleared it came later; say how much later, since that is the entry lag.
        lag_minutes = (model.stamp(e["bar"]) - model.stamp(e["seed"])).total_seconds() / 60
        bos_line = (f"BOS {e['bos']:.2f} · level cleared {lag_minutes:.0f} min after the "
                    f"{seed_time} label · {e['signal']}")
    elif direct == "SWING_BOS":
        bos_line = (f"BOS {e['bos']:.2f} · first swing break, no pullback · {e['signal']} · seed {seed_time}")
    else:
        bos_line = (f"BOS {e['bos']:.2f} · pullback {e['pullback']} · {e['signal']} · seed {seed_time}")

    # A re-entry alert is asked to carry the same detail a BOS alert does.
    # The Context block (sector / movers / edge / conviction / combo) and the
    # Risk notes already ride on the same event, so what is missing is the
    # ORIGINAL entry's own numbers and a like-for-like comparison of this
    # entry against it. Both are description only: the re-entry is decided
    # before either is built.
    original_lines, entry_lines = [], []
    # Both re-entry kinds carry an `original` + `dip` block. The optimized alert
    # used to stop at its own definition line, so it was the only entry alert
    # that never said which original it followed, whether that original was ever
    # delivered, or how this price compared with it.
    reentry = pullback or opt
    if reentry:
        orig = reentry.get("original") or {}
        o_bar = str(orig.get("bar") or "")[11:16]
        o_price = orig.get("price")
        o_obs = str(orig.get("observed") or "")
        # Name the entry by its kind when one was delivered, otherwise by the
        # signal that seeded it -- never the bare word "entry", which says
        # nothing about which of the two entries this was.
        o_kind = (ORIGINAL_KIND_LABELS.get(orig.get("kind"))
                  or orig.get("kind")
                  or f"{orig.get('signal') or e.get('signal') or 'signal'} seed")
        bits = [f"{o_bar} {o_kind}".strip()]
        # 0.0 is the "no level computed" sentinel on a setup, not a BOS at
        # zero -- never print it as if it were a real level.
        if orig.get("bos"):
            bits.append(f"BOS {float(orig['bos']):.2f}")
        if orig.get("pullback"):
            bits.append(f"pullback {orig['pullback']}")
        if o_price is not None:
            bits.append(f"entry {float(o_price):.2f}")
        original_lines.append(" · ".join(bits))
        if o_obs and len(o_obs) >= 16:
            original_lines.append(f"Sent {o_obs[11:19]} IST at {float(o_price):.2f}"
                                  f" · seed {str(orig.get('seed') or e.get('seed'))[11:16]}"
                                  f" · {orig.get('signal') or e.get('signal') or 'no label'}"
                                  f" · tier {signal_tier(orig.get('signal') or e.get('signal'))}")
        else:
            # No delivery record: the seed was never alerted. Still say what
            # the original was -- but never invent a send time.
            original_lines.append(f"Not delivered — the seed was never alerted"
                                  f" · seed {str(orig.get('seed') or e.get('seed'))[11:16]}")
        # Like-for-like against the original entry price, and the dip depth in
        # the currency the reader cares about: percent below the EMA it broke.
        dip = reentry.get("dip") or {}
        try:
            if o_price:
                delta = (float(e["price"]) - float(o_price)) / float(o_price) * 100.0
                # "Better by 0.24%" is ambiguous on its own: a SELL wants the
                # higher price, so a lower re-entry is the worse one. Name the
                # direction in the parentheses and the verdict cannot be read
                # backwards.
                better = (delta < 0) if e["side"] == "BUY" else (delta > 0)
                move = "lower" if delta < 0 else ("higher" if delta > 0 else "flat")
                entry_lines.append(
                    f"{'Better' if better else 'Worse'} than the original entry by "
                    f"{abs(delta):.2f}% ({float(o_price):.2f} → {float(e['price']):.2f}, {move})")
        except (TypeError, ValueError, ZeroDivisionError):
            pass
        try:
            broke = dip.get("below") or ""
            ref = dip.get("ema15") if broke == "EMA15" else dip.get("ema9")
            if ref and dip.get("close"):
                depth = (float(dip["close"]) - float(ref)) / float(ref) * 100.0
                entry_lines.append(
                    f"Dip closed {abs(depth):.2f}% {'below' if e['side'] == 'BUY' else 'above'} "
                    f"{broke or 'the EMA'} it broke")
        except (TypeError, ValueError, ZeroDivisionError):
            pass

    header = (f"{'🟢' if e['side'] == 'BUY' else '🔴'} M16 {e['side']} · "
              f"{e['symbol']} @ {e['price']:.2f} · Tier {signal_tier(e.get('signal'))}")
    bar_time = model.stamp(e["bar"]).strftime("%H:%M")
    obs_time = model.stamp(e["observed"]).strftime("%H:%M:%S")
    # Assemble the alert: header, trigger, context, entries, risk, notes, timing.
    lines = [
        header,
        f"{status_emoji} {status_text}",
        f"🎯 {bos_line} · {entry_line}",
    ]
    for emoji, ln in (("📊", sector_line), ("📈", movers_line),
                      ("⚡", edge_line), ("🏆", perf_line)):
        if ln:
            lines.append(f"{emoji} {ln}")
    if original_lines:
        lines.append(f"🔁 Original entry · {original_lines[0]}")
        lines.extend(f"🔁 {ln}" for ln in original_lines[1:])
    if entry_lines:
        lines.append(f"🔁 This entry · {entry_lines[0]}")
        lines.extend(f"🔁 {ln}" for ln in entry_lines[1:])
    for ln in (risk_line or "").splitlines():
        if ln.strip():
            # The ⚠ marker is redundant next to the shield emoji.
            lines.append("🛡️ " + ln.strip().removeprefix("⚠ "))
    for ln in extra.splitlines():
        if ln.strip():
            lines.append("ℹ️ " + ln.strip())
    lines.append(f"🕐 {('Reclaim candle' if (pullback or opt) else 'Breakout candle')} {bar_time} · "
                 f"observed {obs_time} IST")
    disclaimer = ("Feed-polled observation, not a guaranteed tick-time fill. "
                  "Alerts only; no live order.")
    sid = security_id(e["symbol"])
    if not markup:
        app = tg.app_url(e["symbol"], sid) if tg.app_link_enabled() else None
        footer = f"📱 Chart: {app} · {disclaimer}" if app else f"📱 Chart · {disclaimer}"
        return "\n".join(lines) + "\n" + footer
    parts = []
    for i, t in enumerate(lines):
        t = tg.esc(t)
        if i == 1:                     # the trigger line is the one to read first
            t = f"<b>{t}</b>"
        parts.append(t)
    text = "\n".join(parts)
    # The bold symbol is a chart deep link: one tap opens the stock's chart on
    # Dhan's own charts. F&O names carry their Dhan security id; the extras only
    # have their NSE ticker, which is TradingCharts' published instrument.
    esc_sym = tg.esc(str(e["symbol"]))
    text = text.replace(f"{esc_sym} @", f"{tg.chart_link(e['symbol'], sid)} @", 1)
    if tg.app_link_enabled():
        footer = (f'📱 <a href="{_html_escape_url(tg.app_url(e["symbol"], sid))}">Chart</a>'
                  f" · {disclaimer}")
    else:
        footer = f"📱 Chart · {disclaimer}"
    return text + "\n" + footer

def _html_escape_url(url):
    """Escape a URL for a quoted attribute (only & has to change, but be strict)."""
    import html
    return html.escape(str(url), quote=True)


def security_id(symbol):
    """Dhan security id for `symbol`, or None when the universe file has none."""
    try:
        sid = shared.L.SID.get(symbol)
    except Exception:
        return None
    if sid is None:
        return None
    sid = str(sid).strip()
    return int(float(sid)) if sid not in {"", "nan", "None"} else None


def movers_context_line(event):
    """Where this stock stood on the movers list, plus any gate note as risk.

    Returns (line, risk): the alert's line carries no source lead-in (the audit
    is where the exchange-list/own-bars provenance is spelled out) and reads
    "· day ±x%" instead of ", day ±x%". The gate's own words ride separately as
    a risk note, so they render under the shield emoji with the other risks.
    """
    import m16_movers
    event = event or {}
    value = event.get("movers")
    line = m16_movers.line(value) if value else ""
    for lead in ("NSE movers: ", "Movers (own bars): ", "Movers: "):
        if line.startswith(lead):
            line = line[len(lead):]
            break
    line = line.replace(", day ", " · day ")
    if line[:1].islower():
        line = line[0].upper() + line[1:]
    gate = event.get("movers_gate") or {}
    action = gate.get("action")
    note = ""
    if event.get("movers_exempt_3dip_sector") and action in {
            "pass_unchecked", "block_unchecked", "block", "advisory"}:
        note = ("Movers membership replaced by the mandatory 3-dip sector gate; "
                "this verdict is context only")
    elif action == "pass_unchecked":
        note = f"Movers gate: passed unchecked — {gate.get('reason')}"
    elif action == "block_unchecked":
        note = f"Movers gate: would be blocked — {gate.get('reason')}"
    elif action == "advisory":
        note = "Movers gate: advisory — the list says no; the alert is kept and marked"
    return line, note


def sector_context_lines(gate):
    """Two lines of sector context; never a claim of a fresh board we do not have."""
    status = (gate or {}).get("status")
    if status == "disabled":
        return "", ""
    sector, score = gate.get("sector"), gate.get("score")
    if not sector or score is None:
        if status == "unknown":
            reason = gate.get("reason") or "sector board not available"
            if sector and score is None:
                # Grouped but not a board sector (TEXTILE, SUGAR, SHIPPING): say
                # which one, so the line is a fact and not a shrug.
                reason = f"{sector} is grouped but has no board ({reason})"
            return f"Sector context unavailable ({reason}) — sector unverified", ""
        return "", ""
    slope, rank, breadth = gate.get("slope15"), gate.get("known_rank"), gate.get("boards_above70")
    first = f"{sector} {float(score):.2f}"
    if slope is not None:
        arrow = '↓' if slope < -0.5 else ('↑' if slope > 0.5 else '→')
        first += f" ({float(slope):+.1f} {arrow})"
    bits = [first]
    if rank:
        bits.append(f"rank {rank}")
    if breadth is not None:
        bits.append(f"{breadth} sector{'' if breadth == 1 else 's'} above 70")
    if status == "unknown":
        if (gate.get("rule") == "PULLBACK_EMA_RECLAIM_3DIP_SECTOR"
                and gate.get("reason")):
            bits.append(f"{gate['reason']} — sector unverified")
        else:
            bits.append("board not published — sector unverified")
    elif status == "block":
        bits.append(("below the 3-dip sector gate — not delivered"
                     if gate.get("rule") == "PULLBACK_EMA_RECLAIM_3DIP_SECTOR"
                     else "below the old gate — advisory only"))
    line = " · ".join(bits)
    risk = ""
    if slope is not None and slope <= -1:
        risk = ("⚠ Sector score is falling — the sector move is already behind it; "
                "late-cycle, not a fresh rotation.")
    elif slope is not None and slope >= 1 and breadth is not None and breadth <= 3:
        risk = "Sector score rising on a narrow board — the early-rotation shape."
    elif breadth is not None and breadth >= 4 and slope is not None and slope < 0.5:
        risk = "⚠ Broad board and a flat sector — crowded; expect chop."
    return line, risk


def entry_extension_pct(event):
    """How far beyond the frozen BOS the alert price already is, in trade direction."""
    try:
        sign = 1 if event["side"] == "BUY" else -1
        return sign * (float(event["price"]) - float(event["bos"])) / float(event["bos"]) * 100.
    except (TypeError, ValueError, ZeroDivisionError, KeyError):
        return None


def board_publication_credit(st, bar):
    """Credit for the board's own publication lag, from a raw candle dict."""
    if not st.get("sector_gate_required") or sector_advisory():
        return 0.
    observed = (st.get("sector_snapshots") or [{}])[-1].get("observed")
    if not observed:
        return 0.
    end = model.stamp(bar["dt"]) + pd.Timedelta(minutes=5)
    cap = max(0., float(os.getenv("M16_BOARD_WAIT_SECONDS", "60")))
    return float(max(0., min(cap, (model.stamp(observed)-end).total_seconds())))


def board_wait_seconds(st, event):
    """How much of a close alert's window was spent waiting for the sector board.

    The 30s window measures how stale an observation is, not how long M16 spent
    waiting for its own gate. A board that publishes 20-40s after the candle
    close (the normal publication lag) pushed confirmations past 30s and made
    them look "found late" when nothing had been missed. The wait is credited
    back below, capped, and only for the gate the alert actually needed.
    """
    if event.get("kind") not in {"CLOSE_CONFIRMED", "CLOSE_ONLY", "DIRECT_BOS_CONFIRMED"}:
        return 0.
    return board_publication_credit(st, dict(dt=event["bar"]))


def price_at_level(event, price):
    """Trade side of the frozen BOS, within the delayed-alert extension limit."""
    try:
        sign = 1 if event["side"] == "BUY" else -1
        extension = sign * (float(price) - float(event["bos"])) / float(event["bos"]) * 100.
    except (TypeError, ValueError, ZeroDivisionError, KeyError):
        return False
    return 0 < extension <= late_alert_max_extension_pct()


def event_fresh(event, now, grace=0.):
    now = model.stamp(now)
    start = model.stamp(event["bar"])
    age = (now-model.stamp(event["observed"])).total_seconds()
    # Time spent waiting for our own gate is not staleness of the observation.
    allowance = grace + float(event.get("board_wait", 0.))
    if now.strftime("%Y-%m-%d") != start.strftime("%Y-%m-%d") or not 0 <= age <= MAX_LAG + allowance:
        return False
    # A delayed re-entry is fresh from the moment we discovered it; the staleness
    # of the BOS candle itself is bounded by late_entry_candidate, and the send
    # still has to happen inside the same 30s observation budget.
    if event.get("late"):
        return event["kind"] != "RUNNING_BREAK" and model.before(now, "11:35:00")
    end = start+pd.Timedelta(minutes=5)
    if event["kind"] == "RUNNING_BREAK":
        return start <= now < end  # NEVER send a provisional alert after close
    # A gate that published late extends only its own alert's window.
    # The close-window matches the model's own live stamp
    # (m16_model.FRESH_TOLERANCE_SECONDS, the same `now - close` check): on
    # 2026-12-16 delivery expired at 30s while the model stamped live at 120s
    # and 13 alerts died in between (discovered 31-107s after the close).
    # The age bound above still forces the send within 30s of the observation.
    return 0 <= (now-end).total_seconds() <= model.FRESH_TOLERANCE_SECONDS + allowance


def sector_send_ok(st, event, now):
    if event.get("kind") == model.PULLBACK_3DIP_SECTOR_KIND:
        # This rule's sector test is mandatory in both advisory and gate mode.
        # Recheck the latest published board at send time as well as detection;
        # never let the legacy advisory switch turn it into an annotation only.
        if st is None:
            return False
        current = m16_sector.pullback_entry_decision(
            st, event.get("symbol"), event.get("side"), now)
        event["sector_gate_at_send"] = current
        return ((event.get("sector_gate") or {}).get("status") == "pass"
                and current.get("status") == "pass")
    if sector_advisory():
        # Advisory: the board is context in the message, never a reason to drop
        # a fresh signal after it was accepted for delivery.
        return True
    if not st.get("sector_gate_required") or event["kind"] in {"CLOSE_FAILED", "CLOSE_UNAVAILABLE"}:
        return True
    # Never resurrect an old pre-gate outbox item or a failed detection.
    return (event.get("sector_gate", {}).get("status") == "pass" and
            m16_sector.decision(st, event["symbol"], event["side"], now)["status"] == "pass")


def flush(st, now, dry_run=False):
    """Durable per-event outbox. Uncertain crash sends are not blindly repeated."""
    batch_started = time.monotonic()
    batch_now = model.stamp(now)
    promote_stranded_duplicates(st)
    # Rank every pending setup by conviction score before the send loop so
    # each alert can show its rank among the active setups. Alerts-only:
    # the ranking never affects the entry gate or delivery decision.
    m16_conviction.attach_rank(st)
    for item in st["outbox"].values():
        if item["status"] not in {"pending", "failed"}:
            continue
        now = batch_now + pd.Timedelta(seconds=time.monotonic()-batch_started)
        if item.get("retry_after") and model.stamp(now) < model.stamp(item["retry_after"]):
            continue
        e = item["event"]
        # Attach the latest edge-score context (alerts-only, never gated) from
        # the rolling per-symbol store refreshed each candle. The stored
        # snapshot strips the stocks block, so the edge fields ride here instead.
        edge_ctx = (st.get("edge_latest") or {}).get(e.get("symbol")) or {}
        if edge_ctx and not e.get("edge_signals"):
            e["edge_signals"] = edge_ctx.get("edge_signals")
            e["edge_detail"] = edge_ctx.get("edge_detail")
            e["edge_available"] = edge_ctx.get("edge_available")
            # Say which candle the numbers came from. A reading from an older
            # candle still beats no context, but the reader must be able to see
            # it is not this one's.
            e["edge_bar"] = edge_ctx.get("bar")
            e["edge_stale_minutes"] = _edge_lag_minutes(edge_ctx.get("bar"), e.get("bar"))
        # While the gate for this very candle is still unpublished, waiting is
        # legitimate up to the board cap; the promotion below pins the real wait.
        grace = max(0., float(os.getenv("M16_BOARD_WAIT_SECONDS", "60"))) if (
            item.get("awaiting_sector") and not sector_advisory()) else 0.
        if not event_fresh(e, now, grace):
            item["status"] = "expired_unsent"
            continue
        if item.get("awaiting_sector") and sector_advisory():
            # A state file written by gate mode (or a board that arrived late)
            # is context now: refresh it for the message and send.
            item["awaiting_sector"] = False
            e["sector_gate_at_send"] = m16_sector.decision(st, e["symbol"], e["side"], now)
            for saved in st["events"]:
                if saved["id"] == e["id"]:
                    saved.update(e)
        if item.get("awaiting_sector"):
            gate = m16_sector.decision(st, e["symbol"], e["side"], now)
            item["sector_last_check"] = gate
            if gate["status"] == "block":
                item["status"] = "sector_rejected"
                item["awaiting_sector"] = False
                continue
            if gate["status"] == "pass":
                e["sector_gate_at_detection"] = e["sector_gate"]
                e["sector_gate"] = gate
                e["sector_eligible_at"] = now.isoformat()
                e["board_wait"] = board_wait_seconds(st, e)
                item["awaiting_sector"] = False
                # The waiting grace above kept the item alive; now that the real
                # board timestamps are known, the true window applies. A close
                # whose board arrived past the credited wait expires unsent.
                if not event_fresh(e, now):
                    item["status"] = "expired_unsent"
                    continue
                e["live"] = True
                # JSON persistence duplicates event objects; update both copies.
                for saved in st["events"]:
                    if saved["id"] == e["id"]:
                        saved.update(e)
        end = model.stamp(e["bar"]) + pd.Timedelta(minutes=5)
        late_but_gated = (e.get("board_wait") and not sector_advisory() and
                          (model.stamp(now)-end).total_seconds() > MAX_LAG)
        if late_but_gated and not price_at_level(e, e["price"]):
            # The wait was ours, but the level is gone: never dress a stale
            # price up as a live entry.
            item["status"] = "expired_unsent"
            item["awaiting_sector"] = False
            st.setdefault("diagnostics", []).append(dict(
                at=model.stamp(now).isoformat(), symbol=e["symbol"],
                reason=f"board published {e['board_wait']:.0f}s after the close and the price left the BOS"))
            continue
        if not sector_send_ok(st, e, now):
            item["sector_blocked"] = True
            continue
        # Final choke point: a non-F&O entry must never reach Telegram, even if
        # it slipped into the outbox via the delayed or stranded-duplicate
        # paths that bypass emit()'s live gate. Risk updates are exempt.
        if non_fno_blocked(e):
            item["status"] = "non_fno_blocked"
            item["awaiting_sector"] = False
            st.setdefault("diagnostics", []).append(dict(
                at=model.stamp(now).isoformat(), symbol=e.get("symbol"),
                reason="non-F&O block: alert suppressed at send"))
            continue
        # The list is re-read for the message line either way; the verdict is
        # what decides delivery, so read it once.
        verdict = movers_gate_ok(st, e, now)
        if not verdict:
            # Never send an entry that is not currently on its top-gainer /
            # top-loser list. This is the final choke point before Telegram,
            # covering the normal, delayed and stranded-duplicate paths.
            item["status"] = "movers_rejected"
            item["awaiting_sector"] = False
            st.setdefault("diagnostics", []).append(dict(
                at=model.stamp(now).isoformat(), symbol=e.get("symbol"),
                reason="movers gate blocked at send: "
                       + str((e.get("movers_gate_at_send") or {}).get("reason")
                             or "no definitive list pass")))
            continue
        if dry_run:
            print("[DRY] " + alert_text(e))
            item["status"] = "dry_run"
            continue
        item["status"] = "failed"  # per-target ledger protects acknowledged sends
        ledger = item.setdefault("deliveries", {})
        # Recheck between bot sends too: a slow/failing first bot must not
        # make the mirror send an already-closed "running candle" alert.
        refused = {}     # destination key -> why it was refused between sends

        def can_send():
            current = batch_now + pd.Timedelta(seconds=time.monotonic()-batch_started)
            if not event_fresh(e, current):
                refused["freshness"] = "the candle closed past the send window"
                return False
            if not sector_send_ok(st, e, current):
                refused["sector"] = "the sector board no longer validates the entry"
                return False
            if not movers_gate_ok(st, e, current):
                # A different reason than a stale candle: keep them apart so the
                # audit does not call every expiry a movers rejection.
                item["status"] = "movers_rejected"
                refused["movers"] = str((e.get("movers_gate_at_send") or {}).get("reason")
                                        or "no definitive list pass")
                return False
            return True
        # Only a scoped entry alert passes its kind: a BOS entry unlocks the
        # BOS-only bot, a pullback entry the pullback-only bot, and every other
        # kind keeps the original two destinations.
        scoped = e.get("kind") in model.SCOPED_ALERT_KINDS
        target_kwargs = {"event_kind": e["kind"]} if scoped else {}
        delivered = deliver_targets(st, ledger, lambda token, chat:
                                    tg.send_message_to(token, chat, alert_text(e, markup=True)),
                                    can_send=can_send, **target_kwargs)
        if item["status"] != "movers_rejected":
            item["status"] = "sent" if delivered else "failed"
        if item["status"] == "movers_rejected":
            st.setdefault("diagnostics", []).append(dict(
                at=model.stamp(now).isoformat(), symbol=e.get("symbol"),
                reason="entry suppressed at send: "
                       + refused.get("movers", "movers gate did not pass")))
        elif refused:
            # Sent to one destination and refused the other by freshness or the
            # sector board: never re-flush it as a new alert, but do not
            # mislabel it as a movers rejection (or as a plain send failure) either.
            item["status"] = "partial"
            st.setdefault("diagnostics", []).append(dict(
                at=model.stamp(now).isoformat(), symbol=e.get("symbol"),
                reason="delivery stopped between destinations: "
                       + "; ".join(refused.values())))
        if item["status"] == "failed":
            item["retry_after"] = (model.stamp(now) + pd.Timedelta(seconds=3)).isoformat()
        save(st)
    promote_stranded_duplicates(st)


def promote_stranded_duplicates(st):
    """A suppressed duplicate is only safe while its twin is really going out.

    A twin rejected by the entry gate is final, not "stranded": promoting it
    would make every flush re-queue the same blocked duplicate forever.
    """
    if not model.suppress_duplicates():
        return
    for item in st["outbox"].values():
        if item.get("status") != "duplicate_suppressed":
            continue
        twin = st["outbox"].get(item.get("suppresses"))
        status = twin.get("status") if twin else "missing"
        if status == "movers_rejected":
            item["status"] = "movers_rejected"
            continue
        if twin is None or status in {"failed", "expired_unsent", "sector_rejected"}:
            item["status"] = "pending"
            item["promoted_from_duplicate"] = status
            st.setdefault("diagnostics", []).append(dict(
                at=model.stamp(item["event"].get("observed") or "").isoformat() if item["event"].get("observed") else None,
                symbol=item["event"].get("symbol"),
                reason=f"duplicate of a twin that never went out ({item['promoted_from_duplicate']}); re-queued"))


def deliver_movers_report(st):
    """The day's gainers/losers tape as a PDF, sent per destination.

    Independent of the audit documents: a tape failure leaves the day open (the
    15:35 retry picks it up) but never removes or delays the TXT/audit PDF. An
    empty tape is not a failure - there is simply nothing to send.
    """
    import movers_report
    import movers_tape
    import oi_tape
    day = st["date"]
    movers_tape.restore(day)
    movers_tape.pack(day)
    oi_tape.restore(day)
    oi_tape.pack(day)
    facts = movers_tape.summary(day)
    oi_facts = oi_tape.summary(day)
    health = dict(st.get("telemetry_health") or {})
    if not facts["recorded"] and not oi_facts["recorded"]:
        health["movers_report"] = dict(ok=True, reason="empty tape")
        st["telemetry_health"] = health
        print("M16 movers tape: nothing captured today, no PDF to send")
        return True
    # Either tape alone is enough to send: the document states which parts were
    # captured and which were not, and a missing OI feed is a fact worth
    # receiving, not a reason to withhold the gainers/losers day.
    # Explicit path: the PDF belongs beside this state file (reports_dir()), so a
    # replay or a test that redirects STATE never writes into the checkout.
    path = movers_report.build(day, path=reports_dir() / f"movers_report_{day}.pdf",
                               facts=facts, oi=oi_facts)
    ok = deliver_targets(st, st.setdefault("eod_movers_pdf_deliveries", {}),
                         lambda token, chat: tg.send_document_to(
                             token, chat, str(path),
                             caption=movers_report.CAPTION.format(day=day)),
                         retry_pause=5)
    health["movers_report"] = dict(ok=ok, snapshots=facts["recorded"], file=path.name,
                                   coverage=movers_tape.coverage_line(facts),
                                   oi_snapshots=oi_facts["recorded"],
                                   oi_coverage=oi_tape.coverage_line(oi_facts))
    st["telemetry_health"] = health
    print(f"M16 movers tape PDF {day}: {movers_tape.coverage_line(facts)} | "
          f"OI {oi_tape.coverage_line(oi_facts)} -> {path.name} "
          f"({'sent' if ok else 'NOT sent, retry pending'})")
    return ok


def deliver_edge_report(st):
    """The day's OI / edge-score tape as a PDF + JSON, sent per destination.

    Alerts-only companion to the movers tape: same independent-retry shape. An
    empty trail is not a failure — there is simply nothing to send. The edge
    score never gates entry; this report is an audit of the context the alerts
    carried.
    """
    import m16_edge_tape
    day = st["date"]
    health = dict(st.get("telemetry_health") or {})
    try:
        facts = m16_edge_tape.summarize(day, path=telemetry_path(day))
    except Exception as exc:
        st.setdefault("diagnostics", []).append(
            dict(reason=f"edge report summarize failed: {type(exc).__name__}: {exc}"[:160]))
        health["edge_report"] = dict(ok=False, reason=f"{type(exc).__name__}: {exc}"[:120])
        st["telemetry_health"] = health
        print("M16 edge report failed to summarize; the retry cron will try again")
        return False
    if not facts["symbols"]:
        health["edge_report"] = dict(ok=True, reason="empty tape")
        st["telemetry_health"] = health
        print("M16 edge tape: nothing captured today, no PDF to send")
        return True
    try:
        # Explicit paths, same rule as the movers PDF: beside this state file.
        pdf_path = m16_edge_tape.build(day, path=reports_dir() / f"edge_report_{day}.pdf",
                                       facts=facts)
        json_path = m16_edge_tape.build_json(day, path=reports_dir() / f"edge_report_{day}.json",
                                             facts=facts)
    except Exception as exc:
        st.setdefault("diagnostics", []).append(
            dict(reason=f"edge report build failed: {type(exc).__name__}: {exc}"[:160]))
        health["edge_report"] = dict(ok=False, reason=f"{type(exc).__name__}: {exc}"[:120])
        st["telemetry_health"] = health
        print("M16 edge report PDF build failed; the retry cron will try again")
        return False
    ok = deliver_targets(st, st.setdefault("eod_edge_pdf_deliveries", {}),
                         lambda token, chat: tg.send_document_to(
                             token, chat, str(pdf_path),
                             caption=m16_edge_tape.CAPTION.format(day=day)),
                         retry_pause=5)
    ok_json = deliver_targets(st, st.setdefault("eod_edge_json_deliveries", {}),
                              lambda token, chat: tg.send_document_to(
                                  token, chat, str(json_path),
                                  caption=f"M16 edge tape {day} - OI % change / edge "
                                          "scores, every 5 min (JSON)"),
                              retry_pause=5)
    health["edge_report"] = dict(ok=ok and ok_json, snapshots=facts["recorded"],
                                 symbols=facts["symbols"], oi_candles=facts["oi_candles"],
                                 pdf=pdf_path.name, json=json_path.name)
    st["telemetry_health"] = health
    print(f"M16 edge tape {day}: {facts['recorded']} candles, {facts['symbols']} symbols "
          f"({facts['oi_candles']} with OI) -> {pdf_path.name} "
          f"({'sent' if ok and ok_json else 'NOT sent, retry pending'})")
    return ok and ok_json


def deliver_eod_compare(st):
    """The day's delivered alerts as one comparable factor table, per destination.

    Alerts-only companion to the audit documents and its own retry ledger, the
    same shape as the movers tape and the edge tape. It reads the finished
    state, so it must run after every alert has been sent; it never gates,
    suppresses or reorders anything. An empty day is not a failure - there is
    simply nothing to compare.
    """
    import m16_eod_compare
    import m16_telemetry
    day = st["date"]
    health = dict(st.get("telemetry_health") or {})
    # Built from the same candle trail the telemetry JSON is built from, so the
    # previous closes and the mover counts are the ones the day actually
    # recorded rather than a second, divergent read of the same file.
    movers_payload = stocks_payload = None
    try:
        records = m16_telemetry.load(telemetry_path(day))
        if records:
            extras = {sym for sym, _ in extra_universe()}
            groups = {sym: ("NON-F&O" if sym in extras else "F&O") for sym in shared.L.SYMS}
            stocks_payload, _sectors = m16_telemetry.build(day, records, groups)
            movers_payload = m16_telemetry.build_movers(day, records)
    except Exception as exc:
        st.setdefault("diagnostics", []).append(
            dict(reason=f"eod compare telemetry rebuild failed: "
                        f"{type(exc).__name__}: {exc}"[:160]))
    try:
        rows, csv_path, md_path = m16_eod_compare.write(
            st, reports_dir(), movers_payload=movers_payload,
            stocks_payload=stocks_payload)
    except Exception as exc:
        st.setdefault("diagnostics", []).append(
            dict(reason=f"eod compare failed: {type(exc).__name__}: {exc}"[:160]))
        health["eod_compare"] = dict(ok=False, reason=f"{type(exc).__name__}: {exc}"[:120])
        st["telemetry_health"] = health
        print("M16 EOD comparison failed; the retry cron will try again")
        return False
    if not rows:
        health["eod_compare"] = dict(ok=True, reason="no alerts delivered", rows=0)
        st["telemetry_health"] = health
        print("M16 EOD comparison: no alerts delivered today, nothing to compare")
        return True
    entries = sum(1 for row in rows if row.get("msg") == "ENTRY")
    ok_text = deliver_targets(
        st, st.setdefault("eod_compare_deliveries", {}),
        lambda token, chat: tg.send_document_to(
            token, chat, str(md_path),
            caption=(f"M16 EOD factor comparison {day} (TXT) - {len(rows)} alerts "
                     f"delivered, {entries} entries")),
        retry_pause=5)
    ok_csv = deliver_targets(
        st, st.setdefault("eod_compare_csv_deliveries", {}),
        lambda token, chat: tg.send_document_to(
            token, chat, str(csv_path),
            caption=f"M16 EOD factor comparison {day} (CSV)"),
        retry_pause=5)
    health["eod_compare"] = dict(ok=ok_text and ok_csv, rows=len(rows), entries=entries,
                                 txt=md_path.name, csv=csv_path.name)
    st["telemetry_health"] = health
    print(f"M16 EOD comparison {day}: {len(rows)} alerts ({entries} entries) -> "
          f"{md_path.name} ({'sent' if ok_text and ok_csv else 'NOT sent, retry pending'})")
    return ok_text and ok_csv


def finish(st, dry_run=False):
    """Full-day TXT + PDF; independent per-format and per-bot retry ledgers."""
    if st.get("eod_done"):
        return
    if dry_run:
        print("[DRY] M16 TXT + PDF + telemetry JSON full-day review")
        return
    # Report-only consistency check: the previous close the 09:15 gap was
    # measured against must be the one the end-of-day report says the engine
    # ran on. A mid-session history refresh used to move it (2026-12-21:
    # 348/350 symbols disagreed) — surface it instead of shipping a report
    # whose own two prev_close numbers contradict each other.
    try:
        _contra = prev_close_contradictions(st.get("gap_sensitivity"),
                                            st.get("history_provenance"))
        if _contra:
            st.setdefault("prev_close_contradictions", _contra)
            st.setdefault("diagnostics", []).append(dict(
                reason="prev_close changed mid-session (gap_sensitivity vs history_provenance)",
                count=len(_contra),
                examples=dict(list(_contra.items())[:5])))
            print(f"M16 prev_close CHANGED MID-SESSION for {len(_contra)} symbol(s): "
                  f"{', '.join(f'{k} {v}' for k, v in list(_contra.items())[:5])}"
                  f"{' …' if len(_contra) > 5 else ''}")
    except Exception as exc:
        print(f"M16 prev_close consistency check failed: {type(exc).__name__}: {exc}")
    import m16_audit
    text = "\n\n".join(name+"\n"+"\n".join(lines) for name,lines in m16_audit.sections(st))
    reports_dir().mkdir(parents=True, exist_ok=True)
    report = reports_dir() / f"activity_M16_{st['date']}.txt"
    report.write_text(text, encoding="utf-8")
    txt_ok = deliver_targets(st, st.setdefault("eod_deliveries", {}), lambda token, chat: tg.send_document_to(
        token, chat, str(report), caption=f"M16 full-day review {st['date']} (TXT)"),
        retry_pause=5)
    pdf_ok = False
    try:
        pdf = m16_audit.build_pdf(st, reports_dir() / f"audit_M16_{st['date']}.pdf")
    except Exception as exc:
        st["diagnostics"].append(dict(reason=f"PDF build failed: {type(exc).__name__}: {exc}"))
        save(st)
        print("M16 PDF build failed; TXT delivery preserved, PDF can retry")
    else:
        pdf_ok = deliver_targets(st, st.setdefault("eod_pdf_deliveries", {}), lambda token, chat: tg.send_document_to(
            token, chat, str(pdf), caption=f"M16 detailed full-day audit {st['date']} (PDF)"),
            retry_pause=5)
    json_ok = True
    if telemetry_enabled():
        try:
            json_ok = deliver_telemetry(st)
        except Exception as exc:
            # The TXT and PDF are already out; a telemetry bug must not take the
            # EOD review down with it, and must not mark the day done either.
            st.setdefault("diagnostics", []).append(
                dict(reason=f"telemetry delivery failed: {type(exc).__name__}: {exc}"[:160]))
            st.setdefault("telemetry_health", {}).update(
                ok=False, reason=f"{type(exc).__name__}: {exc}"[:120])
            json_ok = False
    movers_ok = True
    try:
        movers_ok = deliver_movers_report(st)
    except Exception as exc:
        # The TXT, the audit PDF and the telemetry are already out; the tape is
        # its own document and its own ledger.
        st.setdefault("diagnostics", []).append(
            dict(reason=f"movers tape PDF failed: {type(exc).__name__}: {exc}"[:160]))
        print("M16 movers tape PDF failed; the retry cron will try again")
        movers_ok = False
    edge_ok = True
    try:
        edge_ok = deliver_edge_report(st)
    except Exception as exc:
        # The edge tape is its own document and its own ledger; a failure here
        # never blocks the TXT, audit PDF, telemetry or movers tape.
        st.setdefault("diagnostics", []).append(
            dict(reason=f"edge tape report failed: {type(exc).__name__}: {exc}"[:160]))
        print("M16 edge tape PDF failed; the retry cron will try again")
        edge_ok = False
    compare_ok = True
    try:
        compare_ok = deliver_eod_compare(st)
    except Exception as exc:
        # Its own document and its own ledger, like the tapes: a comparison
        # failure never takes the audit TXT/PDF, the telemetry or the tapes down.
        st.setdefault("diagnostics", []).append(
            dict(reason=f"eod compare failed: {type(exc).__name__}: {exc}"[:160]))
        print("M16 EOD comparison failed; the retry cron will try again")
        compare_ok = False
    st["eod_done"] = txt_ok and pdf_ok and json_ok and movers_ok and edge_ok and compare_ok
    save(st)
    # No cycle runs after the EOD sends, so the session-loop announcement never
    # sees an EOD failure: re-check here and tell the healthy destinations.
    announce_delivery_health(st)
    if not st["eod_done"]:
        announce_eod_failure(st)


def eod_review(dry_run=False):
    """Deliver the day's EOD bundle from the committed state — no session.

    The documents are normally built by the shift itself at 15:31
    (`live_session` -> `finish`). When that run dies before the review, the
    scheduled 15:35 cron is the only retry, and GitHub hands a scheduled run
    over late by tens of minutes on most days: the 16:19/15:59/16:12 IST crons
    of 2026-12-22/23/24 all arrived after the workflow's 15:40 gate and were
    rejected, so the retry has never actually delivered a report. On 2026-12-28
    the shift died at the pre-session gate and the day ended with no documents
    at all.

    The review needs no live session: state, movers tape, OI tape and the
    telemetry trail are all committed, so this rebuilds the same six documents
    (activity TXT, audit PDF, telemetry JSON x3, movers PDF, edge PDF+JSON,
    EOD comparison MD+CSV) from what is on disk and sends them to every
    destination. Idle calls are not failures — only a delivery that was
    attempted and left incomplete is.
    """
    now = shared.now_ist()
    day = now.strftime("%Y-%m-%d")
    if not STATE.exists():
        print("M16 EOD review: no state file in this checkout; nothing to deliver")
        return True
    try:
        raw = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"M16 EOD review: state unreadable ({type(exc).__name__}: {exc}); nothing to deliver")
        return True
    if not isinstance(raw, dict) or raw.get("date") != day:
        print(f"M16 EOD review: state belongs to {raw.get('date') if isinstance(raw, dict) else '?'}, "
              f"today is {day}; nothing to deliver")
        return True
    if raw.get("eod_done"):
        print(f"M16 EOD review: {day} was already delivered (eod_done); nothing to do")
        return True
    if not raw.get("events") and not raw.get("setups"):
        print(f"M16 EOD review: {day} recorded no alerts and no setups; nothing to review")
        return True
    st = load(day)
    # The tapes travel as gzip twins between runs; a fresh checkout has only the
    # twin, and every EOD document reads the plain file.
    import importlib
    for label, module in (("movers tape", "movers_tape"), ("OI tape", "oi_tape"),
                          ("telemetry trail", "m16_telemetry")):
        try:
            if importlib.import_module(module).restore(day):
                print(f"M16 {label}: restored today's committed snapshot file")
        except Exception as exc:
            print(f"M16 {label} restore skipped: {type(exc).__name__}: {exc}")
    if not dry_run:
        credentials()
    print(f"M16 EOD review {day}: rebuilding the report bundle from committed state "
          f"({len(st.get('events') or [])} alerts, {len(st.get('setups') or {})} setups)")
    announce_delivery_health(st)
    finish(st, dry_run)
    done = bool(st.get("eod_done"))
    print(f"M16 EOD review {day}: eod_done={done}")
    return done or dry_run


def cycle(st, now, bars_map, cache, pool=None, dry_run=False):
    """Injectable offline surface; dispatch each symbol result as it finishes."""
    jobs = []
    for sym, raw in bars_map.items():
        bars = normalize(raw, st["date"])
        if bars is None or bars.empty:
            continue
        if not cache.get(sym, {}).get("ok"):
            st["diagnostics"].append(dict(at=model.stamp(now).isoformat(), symbol=sym, reason="history unavailable"))
            continue
        jobs.append((sym, bars, cache[sym], st["cursors"].get(sym), now))
    if pool:
        futures = {pool.submit(analyze, j): j[0] for j in jobs}
        results = ((futures[f], f) for f in as_completed(futures))
    else:
        results = ((j[0], j) for j in jobs)
    for sym, task in results:
        observed = shared.now_ist() if pool else now
        try:
            _, rows = task.result() if pool else analyze(task)
            apply(st, sym, rows, observed)
            bars = normalize(bars_map[sym], st["date"])
            if bars is not None and not bars.empty:
                observe_running(st, sym, bars, observed, cache=cache.get(sym))
            save(st, dry_run)
            flush(st, observed, dry_run)
            announce_delivery_health(st)
        except Exception as exc:
            st["diagnostics"].append(dict(at=model.stamp(observed).isoformat(), symbol=sym,
                                          reason=f"{type(exc).__name__}: {exc}"))
            print(f"M16 {sym}: {type(exc).__name__}: {exc}")
    expire_setups(st, now)
    trim_diagnostics(st)
    save(st, dry_run)


def provider_throttled(reason):
    """True when a failure is provider-wide rate limiting, not symbol data.

    A 429/cooldown is global: retrying the other 200+ symbols cannot fix it and
    only deepens the cooldown. Symbol-level gaps (missing candle, empty body,
    stale publication) stay per-symbol.
    """
    text = str(reason or "").lower()
    return any(token in text for token in ("429", "cooldown", "rate_limited", "too many requests"))


def late_alert_window_seconds():
    """How stale a BOS close may be and still count as a tradable late entry."""
    return max(0., float(os.getenv("M16_LATE_WINDOW_MIN", "15"))) * 60.


def late_alert_max_extension_pct():
    """Maximum distance beyond the frozen BOS that still counts as 'at the level'."""
    return max(0., float(os.getenv("M16_LATE_MAX_EXTENSION_PCT", "0.75")))


def universe_extras(st, latest, cache, now):
    """Per-candle raw metrics for every scanned symbol outside the sector board.

    The sector board covers the F&O baskets. The extra universe is scanned by
    M16 but never entered the telemetry block or the own-bars movers ranking,
    so a non-F&O stock could not be measured like-for-like. Build those rows
    from the same bars the engine already fetched; this is additive context
    only and never changes a sector score.
    """
    import m16_telemetry
    out = {}
    for sym in shared.L.SYMS:
        cached = latest.get(sym)
        if not cached:
            continue
        bars = cached[0]
        if bars is None or bars.empty:
            continue
        prev_close = (cache.get(sym) or {}).get("prev_close")
        try:
            metrics = m16_telemetry.stock_metrics(bars, prev_close, now)
        except Exception:
            metrics = None
        if not metrics:
            continue
        out[sym] = dict(sector=shared.SECTOR_OF.get(sym), **metrics)
    return out


def install_own_movers(snapshot, extra_quotes=None):
    """Install own-bars quotes from the board and the full scanned universe."""
    quotes = dict((snapshot or {}).pop("own_quotes", None) or {})
    quotes.update(extra_quotes or {})
    if not quotes:
        return 0
    import m16_movers
    try:
        m16_movers.note_quotes(quotes, at=(snapshot or {}).get("close"))
    except Exception:
        return 0
    return len(quotes)


def refresh_edge_scores(st, stocks, bars_map, cache, close_ts, at):
    """Fetch NSE OI data once and augment stock rows with the four edge signals.

    Alerts-only: this never gates entry. It adds the four edge signals
    (``edge_signals``) onto each stock row in ``stocks`` so the telemetry trail
    and the entry alert text can show the edge context, exactly like the
    sector-persistence score. The four signals are tracked separately — no
    composite average. Failures are non-fatal — a missing OI feed leaves the
    OI signal ``None`` while the Yahoo-only signals still score.

    ``stocks`` is mutated in place. Also updates ``st["edge_latest"]`` with the
    latest per-symbol edge fields so the outbox flush can attach them to an
    alert event at send time (the stored snapshot strips the stocks block).
    Returns the OI data dict (possibly empty).
    """
    if not stocks:
        return {}
    # The stocks dict is keyed by symbol (the sector board's stock rows carry
    # sector/score/metrics but no "symbol" field), so the symbols are the keys.
    syms = sorted(stocks.keys())
    if not syms:
        return {}
    # Fetch OI at most once per minute; the API is cached server-side and
    # re-pulling every 5-min candle is wasteful. The value is keyed by minute.
    minute_key = (at.strftime("%Y%m%d%H%M") if hasattr(at, "strftime") else str(at))
    cache_key = "edge_oi:" + minute_key
    if cache_key in cache:
        oi_data = cache[cache_key][0]
    else:
        import gate
        oi_data, meta = ({}, {})
        try:
            oi_data, meta = gate.nse_oi_data(syms)
        except Exception:
            oi_data, meta = ({}, {})
        # Cache even a failure for this minute so we don't hammer the API on
        # every poll within the same minute after a failure or empty response.
        cache[cache_key] = (oi_data, meta)
        # An OI outage must be visible while it happens, not only in the EOD
        # audit: announce once per session (2026-12-18: the NSE WAF answered
        # 403 from 09:15 to 14:25 and every alert read OI n/a in silence).
        if not oi_data and (meta or {}).get("status") != "OK" \
                and not cache.get("edge_oi_down"):
            cache["edge_oi_down"] = ((meta or {}).get("reason")
                                     or (meta or {}).get("status") or "no data")
            print(f"  OI feed down: {cache['edge_oi_down']}"
                  f" — alerts will read OI n/a")
        elif oi_data and cache.get("edge_oi_down"):
            cache.pop("edge_oi_down", None)
            print("  OI feed recovered — OI% resumes on alerts")
    oi_data = cache[cache_key][0]
    # Causality: augment_stocks calls closed_frame() per symbol internally,
    # scoring only on bars whose 5-min window has fully closed.
    try:
        m16_edge.augment_stocks(stocks, bars_map, cache, oi_data, close_ts)
    except Exception:
        # Edge scoring must never break the main cycle; worst case the alert
        # simply shows no edge line.
        return oi_data
    # Stash the latest per-symbol edge fields for the alert-text attach step.
    # `bar` records which candle the numbers describe. Without it the attach
    # step could not tell a same-candle reading from one several minutes old:
    # GODREJCP's 09:45 alert carried `Vol 100` while the engine's own 09:45
    # frame scores 0, because the alert took whatever the store last held.
    latest = st.setdefault("edge_latest", {})
    for sym, row in stocks.items():
        if row.get("edge_signals"):
            latest[sym] = dict(edge_signals=row.get("edge_signals"),
                               edge_detail=row.get("edge_detail"),
                               edge_available=row.get("edge_available"),
                               bar=model.stamp(close_ts).isoformat())
    return oi_data


def movers_gate_active():
    """True when the movers gate can actually suppress an entry right now.

    Kept as one function so tests and telemetry read the same switch: a real
    `m16_movers` import, not a patched callable, is not enough.
    """
    import m16_movers
    return bool(m16_movers.enabled() and m16_movers.gate_mode() != "off")


def movers_gate_ok(st, event, now):
    """Entry gate at the moment of sending.

    The original emit-time verdict is not enough: a delayed alert can be queued
    minutes after the setup was first observed, and the list moves. Re-evaluate
    both the saved event verdict and the live list. Only a definitive `pass` may
    reach Telegram; risk updates about an already-sent alert are exempt.
    """
    if event.get("kind") in {"CLOSE_FAILED", "CLOSE_UNAVAILABLE"}:
        return True
    if event.get("kind") == model.PULLBACK_3DIP_SECTOR_KIND:
        # Its directional sector test replaces movers membership at both emit
        # and send time.  The movers verdict remains attached for the audit.
        return True
    # The optimized re-entry is movers-exempt at emit time on evidence (the
    # entries this gate BLOCKED outperformed the ones it passed). Re-checking it
    # here would silently undo that exemption at the moment of sending, which is
    # the only place it can still bite: the gate's verdict has to stay advisory
    # for this kind, not a second gate.
    if (event.get("kind") == model.OPT_PULLBACK_KIND
            and os.getenv("M16_OPT_MOVERS_EXEMPT", "1").strip().lower()
            not in {"0", "false", "no", "off"}):
        return True
    import m16_movers
    # Only `gate` suppresses. `advisory` annotates at detection; re-asking in
    # advisory mode would turn a later list miss into a silent suppression, and
    # off means the operator disabled the gate.
    if not m16_movers.enabled() or m16_movers.gate_mode() != "gate":
        return True
    saved = event.get("movers_gate") or {}
    current = m16_movers.decision(event.get("symbol"), event.get("side"), at=now)
    event["movers_gate_at_send"] = current
    return saved.get("action") == "pass" and current.get("action") == "pass"


def non_fno_blocked(event):
    """True when this event's stock is non-F&O and the block is on.

    Mirrors the check in m16_model.emit() that sets ``live=False``, but is
    usable at send time for the delayed and stranded-duplicate paths that
    bypass emit()'s outbox gate. Risk updates (CLOSE_FAILED / CLOSE_UNAVAILABLE)
    about an alert already sent are exempt, matching emit().
    """
    if event.get("kind") in {"CLOSE_FAILED", "CLOSE_UNAVAILABLE"}:
        return False
    if os.getenv("M16_BLOCK_NON_FNO", "1").strip().lower() in {"0", "false", "no", "off"}:
        return False
    import m16_movers
    return m16_movers.group_of(event.get("symbol", "")) == "NON-F&O"


def late_entry_candidate(st, event, now, discovery_price):
    """Block all delayed ("found late") alerts permanently.

    The freshness tolerance (Option B) in m16_model handles the timely path:
    candles arriving within FRESH_TOLERANCE_SECONDS (120s) of bar_time + 5 min
    are emitted as timely alerts with live=True.

    Any alert that reaches this delayed path — 120s to 15 min late — is
    blocked. No DELAYED label, no delayed re-queue. Only timely alerts are
    delivered. The movers_blocked_at_emit block from PR #120 is a separate
    permanent block at signal time.
    """
    if st.get("mode") == "offline_replay" or os.getenv("M16_LATE_ALERTS", "1") == "0":
        return None
    # All delayed ("found late") alerts are blocked permanently. If the BOS
    # signal was not detected within the freshness tolerance (Option B, 120s)
    # at candle close, the alert is suppressed — never re-queued as a
    # delayed alert later. This covers every delayed path: queue_late_entries()
    # and revive_board_expired() both funnel through this function.
    return None
    if event.get("kind") not in {"CLOSE_CONFIRMED", "CLOSE_ONLY", "DIRECT_BOS_CONFIRMED"}:
        return None
    if event.get("live") or event.get("late") or not event.get("bos") or not discovery_price:
        return None
    # An event that was blocked by the movers gate at signal time is blocked
    # permanently — no delayed re-queue. The stock was not on the gainers/
    # losers list when the BOS fired, and the user wants that to be a hard
    # block, not a "found late" alert minutes later.
    if event.get("movers_blocked_at_emit"):
        return None
    # The delayed path bypasses emit()'s outbox gate, so the non-F&O block
    # must be re-checked here. Without this, a non-F&O stock whose event was
    # correctly kept out of the outbox at emit time would still be re-queued
    # as a delayed alert minutes later.
    if non_fno_blocked(event):
        return None
    # The delayed path measures lateness from the candle's actual close
    # (bar_time + 5 min), not the arrival time. This is the real staleness
    # of the signal — how long after the candle closed the alert is being
    # delivered. The freshness tolerance (Option B) handles the timely path.
    close_time = model.stamp(event["bar"]) + pd.Timedelta(minutes=5)
    delay = (model.stamp(now) - close_time).total_seconds()
    if delay <= MAX_LAG or delay > late_alert_window_seconds():
        return None
    if not model.before(now, "11:35:00"):
        return None
    sign = 1 if event["side"] == "BUY" else -1
    try:
        extension = sign * (float(discovery_price) - float(event["bos"])) / float(event["bos"]) * 100.
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if extension <= 0 or extension > late_alert_max_extension_pct():
        return None
    # A delayed entry is a new delivery decision, not a replay of an old
    # verdict. Never allow a gate-blocked entry through this path.
    import m16_movers
    current_movers = (m16_movers.decision(event["symbol"], event["side"], at=now)
                      if m16_movers.enabled() else dict(mode="off", action="off", reason="movers disabled"))
    if current_movers.get("action") != "pass":
        event["movers_gate_at_send"] = current_movers
        return None
    gate = m16_sector.decision(st, event["symbol"], event["side"], now)
    if not sector_advisory() and gate.get("status") not in {"pass", "disabled"}:
        return None
    return dict(delay_seconds=round(delay, 1), delay_minutes=round(delay / 60., 2),
                extension_pct=round(extension, 3), discovery_price=float(discovery_price),
                original_price=float(event["price"]), gate=gate, movers_gate=current_movers)


def queue_late_entries(st, symbol, rows, now):
    """Queue a clearly-labelled delayed alert for a BOS discovered late."""
    if not rows:
        return
    try:
        discovery_price = float(rows[-1][0]["close"])
    except (TypeError, KeyError, IndexError):
        return
    for event in st["events"]:
        if event.get("symbol") != symbol:
            continue
        existing = st["outbox"].get(event["id"])
        # An event that waited for its sector board and then expired still gets
        # the delayed path: that is the safety net the live window exists for.
        if existing and existing.get("status") != "expired_unsent":
            continue
        info = late_entry_candidate(st, event, now, discovery_price)
        if not info:
            continue
        gate = info.pop("gate")
        movers_gate = info.pop("movers_gate")
        # The delayed candidate is a fresh observation. Keeping the original
        # `observed` timestamp made INOXWIND/TEJASNET expire before flush even
        # though they had been re-queued only seconds earlier.
        event.update(late=info, sector_gate=gate, movers_gate=movers_gate,
                     movers_gate_at_send=movers_gate,
                     sector_eligible_at=now.isoformat() if gate.get("status") == "pass" else None,
                     observed=model.stamp(now).isoformat(),
                     price=info["discovery_price"])
        st["outbox"][event["id"]] = dict(event=event, status="pending")
        print(f"M16 delayed alert queued: {symbol} {event['side']} {event['kind']} "
              f"({info['delay_minutes']:.1f} min late, {info['extension_pct']:.2f}% beyond BOS)")


def revive_board_expired(st, board_syms, now):
    """Re-queue close alerts that expired waiting for the sector board.

    A close event is created with ``awaiting_sector=True`` while the board
    for that candle is still unpublished. If the board takes longer than the
    board-wait grace to arrive, ``flush()`` expires the item
    (``expired_unsent``). ``queue_late_entries()`` can only re-queue an
    expired event when the symbol is *re-fetched* — which happens on the
    next discovery slice rotation, 5-10 minutes later. That delay turned
    otherwise-timely close confirmations into "found ~10 min late" alerts.

    The moment the board for a candle actually publishes, every expired
    ``awaiting_sector`` event for a symbol on that board is immediately
    re-checked against the now-available sector decision and re-queued (via
    the same late-entry path), so the alert fires as soon as the gate it was
    waiting on resolves — not on the next fetch cycle.

    Advisory mode never waits on the board, so there is nothing to revive.
    """
    if sector_advisory() or not st.get("sector_gate_required"):
        return 0
    revived = 0
    for item in st["outbox"].values():
        if item.get("status") != "expired_unsent":
            continue
        e = item["event"]
        if not item.get("awaiting_sector"):
            continue
        if e.get("symbol") not in board_syms:
            continue
        # The board for this candle has now published; re-check the gate and
        # re-queue through the standard delayed-alert path.
        try:
            discovery_price = float(e.get("price") or e.get("bos") or 0.0)
        except (TypeError, ValueError):
            continue
        if not discovery_price:
            continue
        info = late_entry_candidate(st, e, now, discovery_price)
        if not info:
            continue
        gate = info.pop("gate")
        movers_gate = info.pop("movers_gate")
        e.update(late=info, sector_gate=gate, movers_gate=movers_gate,
                 movers_gate_at_send=movers_gate,
                 sector_eligible_at=now.isoformat() if gate.get("status") == "pass" else None,
                 observed=model.stamp(now).isoformat(),
                 price=info["discovery_price"])
        item["status"] = "pending"
        item["awaiting_sector"] = False
        revived += 1
        print(f"M16 board-arrived revive: {e['symbol']} {e['side']} {e['kind']} "
              f"({info['delay_minutes']:.1f} min late, {info['extension_pct']:.2f}% beyond BOS)")
    return revived


def record_feed_failure(st, symbol, now, reason):
    health = st.setdefault("feed_health", {})
    previous = health.get(symbol, {})
    count = previous.get("failure_count", 0) + 1
    first = previous.get("first_failure", now.isoformat()) if not previous.get("ok", True) else now.isoformat()
    health[symbol] = dict(ok=False, at=now.isoformat(), first_failure=first,
                          failure_count=count, reason=reason,
                          last_success=previous.get("last_success", previous.get("at") if previous.get("ok") else None))
    episodes = st.setdefault("feed_outages", {}).setdefault(symbol, [])
    if not episodes or episodes[-1].get("recovered_at"):
        episodes.append(dict(start=first, count=0))
    episodes[-1].update(last_failure=now.isoformat(), count=episodes[-1]["count"]+1, reason=reason)
    # Persist counts without flooding the audit and evicting outage evidence.
    if previous.get("ok", True) or previous.get("reason") != reason or count % 60 == 0:
        st["diagnostics"].append(dict(at=now.isoformat(), symbol=symbol, reason=reason))


def record_feed_success(st, symbol, now, metadata):
    episodes = st.get("feed_outages", {}).get(symbol, [])
    if episodes and not episodes[-1].get("recovered_at"):
        episodes[-1]["recovered_at"] = now.isoformat()
    st.setdefault("feed_health", {})[symbol] = dict(
        **metadata, at=now.isoformat(), last_success=now.isoformat(), ok=True)


def notify_health(st, now, dry_run=False, due=None):
    """Report real gaps, not the rotation's own schedule.

    `due` is the universe slice this bucket is scheduled to fetch. Symbols
    outside it are legitimately up to one rotation window old and must not be
    reported as feed outages; symbols inside it keep the strict freshness rule.
    """
    if m16_calendar.session_status(now)[0] == "closed":
        return
    # No completed 5m candle is due before 09:20. Allow the normal
    # publication grace before declaring initial discovery unhealthy.
    if model.stamp(now).strftime("%H:%M:%S") < "09:20:30":
        return
    health = st.get("feed_health", {})
    dormant = set(st.get("inactive_symbols", []))
    # A symbol is revisited every `slices` buckets, so one full rotation is the
    # legitimate age of bars outside the current slice (not slices-1 buckets).
    rotation = pd.Timedelta(minutes=5 * max(
        1, int(os.getenv("M16_DISCOVERY_SLICES", str(DEFAULT_DISCOVERY_SLICES)))))
    # A gap in an extra-universe name is not a degraded feed: those names are
    # scanned in addition to the core universe, so one thin or delisted ticker
    # must never raise an operational notice about the alert pipeline.
    extras = {sym for sym, _ in extra_universe()}
    bad, details, watched_symbols = [], {}, []
    for sym in shared.L.SYMS:
        if sym in dormant or sym in extras:
            continue
        rec = health.get(sym, {})
        # Symbols no longer scheduled after discovery are not falsely called stale.
        discovery_missing = not st.get("cursors", {}).get(sym) or model.stamp(st["cursors"][sym]).strftime("%H:%M") < "10:50"
        watched = model.before(now, "11:00:00") or discovery_missing or any(
            x["symbol"] == sym for x in st["setups"].values())
        if watched:
            watched_symbols.append(sym)
        expected = m16_feed.required_closed_bar(now)
        latest = rec.get("latest")
        pending = bool(due is not None and sym not in due)
        lag = rotation if pending else pd.Timedelta(0)
        stale = (model.stamp(latest) + lag < expected) if latest else (
            (not rec.get("at") and not pending) or bool(rec.get("at") and
            (model.stamp(now)-model.stamp(rec["at"])).total_seconds() > 90 + lag.total_seconds()))
        history_bad = st.get("history_health", {}).get(sym) is False
        cursor = st.get("cursors", {}).get(sym)
        analysis_bad = (sym in st.get("history_health", {}) and
                        expected.strftime("%H:%M") >= "09:15" and
                        ((not cursor and not pending) or
                         (bool(cursor) and model.stamp(cursor) + lag < expected)))
        # A symbol outside this bucket's slice is not "failing" merely because
        # its last attempt predates its turn; only an explicit failure older
        # than one rotation is reported while it waits.
        failed = rec.get("ok") is False
        if failed and pending and rec.get("at"):
            failed = (model.stamp(now)-model.stamp(rec["at"])).total_seconds() > rotation.total_seconds()
        if watched and (failed or stale or history_bad or analysis_bad or
                        (not model.before(now, "11:00:00") and discovery_missing)):
            bad.append(sym)
            reasons = []
            if failed: reasons.append(rec.get("reason", "no usable response"))
            elif stale: reasons.append("stale candle coverage")
            if history_bad: reasons.append("indicator history unavailable")
            if analysis_bad: reasons.append("analysis cursor behind expected close")
            if not model.before(now, "11:00:00") and discovery_missing: reasons.append("morning discovery incomplete")
            details[sym] = dict(reasons=reasons, latest=latest, cursor=cursor, expected=expected.isoformat())
    st["monitoring_health"] = dict(at=now.isoformat(), affected=bad, watched=watched_symbols, details=details)
    sector_reason = (m16_sector.decision(st, "__HEALTH__", "BUY", now).get("reason")
                     if st.get("sector_gate_required") and model.before(now, "12:35:00") else None)
    sector_unknown = sector_reason in {"sector board unavailable", "sector board stale"}
    st["monitoring_health"]["sector_gate_unavailable"] = bool(sector_unknown)
    partial_sectors = (st.get("sector_snapshots") or [{}])[-1].get("missing_sectors", []) if st.get("sector_gate_required") and model.before(now, "12:35:00") else []
    st["monitoring_health"]["missing_sectors"] = partial_sectors
    throttle = st.get("provider_throttle") or {}
    st["monitoring_health"]["provider_throttled"] = bool(
        throttle.get("at") and (model.stamp(now)-model.stamp(throttle["at"])).total_seconds() <= 300)
    status = "degraded" if bad or sector_unknown or partial_sectors else "healthy"
    old = st.get("health_notice", {})
    # Session-scoped, persisted dedupe: never repeat operational notices,
    # even after recovery/degradation flapping or a workflow restart.
    notices = st.setdefault("health_notices", {})
    if old.get("status") and old.get("complete"):
        notices.setdefault(old["status"], old)
    key, recovery = status, False
    if status == "healthy" and notices.get("healthy", {}).get("complete"):
        # The healthy state was already announced once. If the last *delivered*
        # notice was a degradation, entry alerts were reported as blocked and
        # silence would otherwise leave the operator unable to tell whether
        # they resumed. Announce that recovery, bounded so flapping is quiet.
        cap = max(0, int(os.getenv("M16_MAX_RECOVERIES", "2")))
        quiet = max(0., float(os.getenv("M16_RECOVERY_QUIET_SECONDS", "120")))
        delivered = int(st.get("health_recoveries", 0))
        age = (model.stamp(now)-model.stamp(old["at"])).total_seconds() if old.get("at") else 0
        # A recovery whose delivery is still unconfirmed retries immediately;
        # the quiet period only stops fresh announcements from flapping.
        pending = (not old.get("complete", True)) and str(old.get("key", "")).startswith("recovered")
        if not pending and (old.get("status") != "degraded" or delivered >= cap or age < quiet):
            st["health_notice"] = dict(notices["healthy"], status=status, affected=bad,
                                      checked_at=now.isoformat())
            return
        key, recovery = f"recovered:{delivered+1}", True
    notice = notices.setdefault(key, dict(complete=False))
    if notice.get("complete"):
        st["health_notice"] = dict(notice, status=status, affected=bad,
                                  checked_at=now.isoformat())
        return
    text = (f"M16 FEED {status.upper()}: {len(bad)} monitored symbols have feed/history/analysis gaps. "
            "Live alerts may be missed or delayed; stale entries will NOT be sent. "
            "Polling is not tick-time execution.") if bad else (
            "M16 feed monitoring healthy on latest poll; polling latency still applies.")
    if recovery:
        text = ("M16 RECOVERED: feed and sector inputs are current again; entry alerts are unblocked. "
                "Stale entries were not sent and polling latency still applies.")
    if partial_sectors and not sector_unknown:
        if not bad:
            text = "Healthy-sector prices are current; sector coverage remains degraded."
        text = "M16 incomplete sectors: "+", ".join(partial_sectors)+". Affected sectors blocked; other alerts require guaranteed top-three rank despite missing sectors. " + text
    if sector_unknown:
        # Name which of the two states it is, when the last good board existed
        # and why the refresh is failing: a 30-second gap and an all-morning
        # outage read identically in the old wording.
        detail = []
        boards = st.get("sector_snapshots") or []
        if boards:
            detail.append("last board " + model.stamp(boards[-1]["close"]).strftime("%H:%M"))
        refresh = st.get("sector_health") or {}
        if refresh.get("reason") and not refresh.get("ok", True):
            detail.append("refresh failing: " + str(refresh["reason"])[:120])
        state = sector_reason.split("board ")[-1] if sector_reason else "unknown"
        text = ("M16 sector board missing/stale: entry alerts blocked until current persistence "
                "data is available (state: " + state +
                ("; " + "; ".join(detail) if detail else "") + "). ") + text
    if st.get("monitoring_health", {}).get("provider_throttled"):
        text += " Provider rate limit (HTTP 429); M16 is pausing requests and resumes automatically."
    if bad:
        text += "\n" + "\n".join(
            f"{sym}: {', '.join(details[sym]['reasons'])[:180]}; latest={details[sym]['latest']}; cursor={details[sym]['cursor']}"
            for sym in bad[:3])
    # Preserve successful destinations when retrying a partial send.
    ledger = notice.setdefault("deliveries", old.get("deliveries", {})
                               if old.get("status") == status else {})
    complete = True if dry_run else deliver_targets(st, ledger,
        lambda token, chat: tg.send_message_to(token, chat, text))
    notice.update(status=status, at=now.isoformat(), affected=bad, key=key,
                  deliveries=ledger, complete=complete)
    if recovery and complete:
        st["health_recoveries"] = int(st.get("health_recoveries", 0)) + 1
    # An unconfirmed recovery keeps the degraded marker so the next cycle
    # re-enters this branch and retries only the destinations still missing.
    st["health_notice"] = dict(notice, status="degraded" if recovery and not complete else status)
    print(text)


def timed_fetch(sym):
    # Conservative snapshot watermark: a request started BEFORE a candle
    # closed cannot prove finality merely by returning AFTER the close.
    started = shared.now_ist()
    bars, health = m16_feed.fetch(sym, shared.L.SID.get(sym), started)
    health["received_at"] = shared.now_ist().isoformat()
    health["request_started"] = started.isoformat()
    bars.attrs["m16_feed"] = health
    return bars, started


def fetch_candidates(symbols, fast, active, requested, busy, lanes, basket=frozenset()):
    """Bound admission by actual executor lane; oldest equal-priority work first."""
    slots = {True: max(0, 8-sum(lanes.values())),
             False: max(0, 16-sum(not lane for lane in lanes.values()))}
    for sym in sorted(symbols, key=lambda s: (s not in fast, s not in active, s not in basket, requested.get(s, -1e10), s)):
        lane = sym in fast
        if sym not in busy and slots[lane]:
            slots[lane] -= 1
            yield sym


def needs_discovery_refresh(cached, target):
    """A pre-close snapshot is not final merely because the loop clock advanced."""
    closed = shared._closed_bars(cached[0], cached[1]) if cached else None
    return closed is None or closed.empty or model.stamp(closed.iloc[-1]["dt"]) < target


def needs_audit_refresh(cached, target, now):
    """Refresh post-cutoff audit symbols without spin-polling Yahoo's omitted 15:15/15:20 bars."""
    if not needs_discovery_refresh(cached, target):
        return False
    clock = model.stamp(now)
    day = clock.normalize()
    closing_gap_start = day + pd.Timedelta(hours=15, minutes=15)
    closing_final = day + pd.Timedelta(hours=15, minutes=25)
    if closing_gap_start <= model.stamp(target) < closing_final and cached:
        grace_done = clock.floor("5min") + pd.Timedelta(seconds=35)
        if model.stamp(cached[1]) >= grace_done:
            return False
    return True


def discovery_retries(symbols, latest, now, due=None, attempted=None):
    """Re-fetch gaps inside the freshness budget, not the whole universe.

    With a rotating slice, a symbol holding usable bars that are one rotation
    old is on schedule and must wait for its slice; retrying it every bucket
    would rebuild the full-universe wave the rotation removes. Three cases are
    still retried at once: symbols in the current slice, symbols that were
    attempted but never produced data, and any symbol with locally cached but
    not-yet-final bars. `due=None` keeps the historical whole-universe behaviour.
    """
    if model.before(now, "09:20:00") or not model.before(now, "11:00:00"):
        return set()
    target = (model.stamp(now)-pd.Timedelta(seconds=1)).floor("5min")-pd.Timedelta(minutes=5)
    attempted = attempted or set()
    due = set(symbols) if due is None else set(due)
    return {sym for sym in symbols
            if (sym in due or (sym not in latest and sym in attempted))
            and needs_discovery_refresh(latest.get(sym), target)}


def discovery_slice(symbols, bucket, slices=DEFAULT_DISCOVERY_SLICES):
    """Deterministic 1-in-N discovery rotation: full coverage every N buckets."""
    ordered = sorted(symbols)
    slices = max(1, int(slices))
    # Nothing to spread when the universe is no larger than the slice count.
    if slices == 1 or len(ordered) <= slices:
        return set(ordered)
    clock = model.stamp(bucket)
    step = (int(clock.hour) * 60 + int(clock.minute)) // 5
    return {sym for i, sym in enumerate(ordered) if i % slices == step % slices}


def candle_sweep(setups, now, close_age, swept, window=None):
    """Symbols due one post-close read, and the candle they are due for.

    Every tracked setup is re-read exactly once per candle: live phases first
    (they can still become entries), terminal ones for the full-day audit. That
    replaces "one read every 5 s while my cache looks stale", which kept ~150
    symbols eligible every 5 s and drowned the provider (1742 HTTP 429s on
    26-Nov, 128 of 210 symbols with feed failures).

    `swept` maps symbol -> the candle key it was already read on, so the same
    symbol is never fetched twice for the same close however often the loop
    runs. Terminal setups are returned separately so a caller can order them
    behind the live ones.
    """
    lo, hi = window or sweep_window()
    if not (lo <= close_age <= hi):
        return set(), None, set()
    key = (model.stamp(now) - pd.Timedelta(seconds=1)).floor("5min") - pd.Timedelta(minutes=5)
    tracked = {s["symbol"] for s in setups.values() if s.get("symbol") and swept.get(s["symbol"]) != key}
    live = {s["symbol"] for s in setups.values()
            if s.get("symbol") and s.get("phase") not in model.TERMINAL and s["symbol"] in tracked}
    return tracked, key, live


def discovery_hold(now, bucket_age, has_close_board, gate_required=True, refresh_pending=False):
    """Bound how long a fresh bucket's board may hold back the discovery wave.

    The board and the discovery wave share one provider budget and one 429
    cooldown. While the board's own refresh is still in flight the wave stays
    queued behind it; the wait is capped so a hung refresh cannot stall
    discovery. With the sector gate disabled there is nothing to protect.

    In advisory mode the board cannot block anything, so it only ever needs a
    short courtesy window (`M16_SECTOR_RUNWAY_ADVISORY_SECONDS`, default 8):
    every second it holds the wave is a second added to a real alert's latency.
    """
    if not gate_required or has_close_board or not refresh_pending:
        return False
    if not model.before(now, "12:35:00"):
        return False
    if model.advisory():
        runway = max(0., float(os.getenv("M16_SECTOR_RUNWAY_ADVISORY_SECONDS", "8")))
    else:
        runway = max(0., float(os.getenv("M16_SECTOR_RUNWAY_SECONDS", "25")))
    return bucket_age < runway


def running_snapshot_usable(bars, started, observed):
    receipt = model.stamp(bars.attrs.get("m16_feed", {}).get("received_at", started))
    return (0 <= (model.stamp(observed)-receipt).total_seconds() <= 5 and
            0 <= (receipt-model.stamp(started)).total_seconds() <= MAX_LAG)


def freeze_session_prev_close(st, cache, dormant=()):
    """Pin each symbol's previous close for the whole session.

    The first session of the day records `history_provenance` closes into
    `st["session_prev_close"]`. Every later session (a restart re-reads an
    updated `data/history` tail — 2026-12-21: 348/350 symbols had a different
    prev_close by the EOD report, LUPIN 2252 at 09:15 vs 2285 at 15:30) reuses
    the frozen set instead, and `m6_runner.symbol_history` returns them as
    `prev_close` for every process it spawns. One previous close per session:
    the 09:15 gap, `cond19`, the sector synthesis base and the own-bars movers
    ranking can no longer be evaluated against a baseline that moved.
    """
    day = str(st.get("date"))
    frozen = {sym: float(v) for sym, v in (st.get("session_prev_close") or {}).items()
              if isinstance(v, (int, float)) and float(v) > 0}
    if not frozen:
        frozen = {sym: round(float(rec["prev_close"]), 4)
                  for sym, rec in cache.items()
                  if sym not in set(dormant or ()) and rec.get("prev_close") is not None}
        if frozen:
            st["session_prev_close"] = frozen
            shared.set_frozen_prev_close(day, frozen)
            print(f"M16 prev_close frozen for {len(frozen)} symbol(s) (session baseline)")
        return frozen
    shared.set_frozen_prev_close(day, frozen)
    changed = {sym: (st.get("history_provenance", {}).get(sym) or {}).get("prev_close")
               for sym in frozen
               if (st.get("history_provenance", {}).get(sym) or {}).get("prev_close") is not None
               and abs(float(st["history_provenance"][sym]["prev_close"]) - frozen[sym]) > 0.002 * abs(frozen[sym])}
    if changed:
        st.setdefault("prev_close_frozen_restores", {}).update(
            {sym: dict(frozen=frozen[sym], history=val) for sym, val in changed.items()})
        print(f"M16 prev_close frozen baseline restored for {len(changed)} symbol(s) "
              f"after restart (history tail had moved)")
    return frozen


def register_session_start(st, automatic=True):
    """Bound automatic chains without preventing an operator recovery start.

    Legacy total counts conservatively consume the automatic allowance. Never
    reset market state or delivery deduplication merely to restart monitoring.
    """
    limit = max(1, int(os.getenv("M16_MAX_SESSION_STARTS", "12")))
    count = st.get("automatic_session_starts", st.get("session_starts", 0))
    if automatic and count >= limit:
        raise SystemExit("M16 automatic restart cap reached; start a manual session to resume monitoring")
    st["automatic_session_starts"] = count + int(automatic)
    st["session_starts"] = st.get("session_starts", 0)+1
    st["last_session_start"] = dict(automatic=automatic, at=shared.now_ist().isoformat())
    print(f"M16 {'automatic' if automatic else 'manual recovery'} session start; "
          f"automatic allowance used {st['automatic_session_starts']}/{limit}; total starts {st['session_starts']}")


def live_session(st, cache, max_minutes, dry_run=False):
    """Non-blocking discovery: monitoring never waits for a universe-wide batch.

    Separate active-analysis workers keep the morning seed-discovery queue from
    starving existing setups. Network requests still have upstream latency.
    """
    if m16_calendar.session_status(shared.now_ist())[0] == "closed":
        print("M16 market closed; no regular-session monitoring")
        return
    st["sector_gate_required"] = True
    sector_future, sector_retry = None, 0.0
    started, last_save = time.monotonic(), 0.0
    poll = max(1., float(os.getenv("M16_POLL_SECONDS", "1")))
    last_discovery, fetches, engines, latest, requested = None, {}, {}, {}, {}
    worker_count = max(1, int(os.getenv("M16_ENGINE_WORKERS", "4")))
    next_health, next_heartbeat = 0.0, 0.0
    open_wave_started = None
    outage_since = None
    # Provider-wide throttling (HTTP 429 / shared cooldown) is handled as one
    # global pause. Hammering the universe during a cooldown, escalating every
    # symbol's backoff and then requesting a restart is what cost 2026-11-26:
    # 14 automatic restarts, first usable discovery at 09:46 and no sector
    # board until 11:25.
    provider_pause_until, provider_pause_since, provider_pause_streak = 0.0, None, 0
    discovery_slices = max(1, int(os.getenv("M16_DISCOVERY_SLICES", str(DEFAULT_DISCOVERY_SLICES))))
    sector_gap = sector_gap_seconds()
    fast_poll = fast_poll_seconds()
    swept, sweep_waiting = {}, {}
    provider_pause_base = max(1., float(os.getenv("M16_PROVIDER_PAUSE_SECONDS", "10")))
    provider_pause_cap = max(provider_pause_base, float(os.getenv("M16_PROVIDER_MAX_PAUSE_SECONDS", "120")))
    provider_max_wait = max(60., float(os.getenv("M16_PROVIDER_MAX_WAIT_SECONDS", "1500")))
    (ROOT / ".m16-unhealthy").unlink(missing_ok=True) if not dry_run else None
    failures, retry_at = {}, {}
    fetch_lanes = {}
    dormant = inactive_symbols(cache) | set(st.get("inactive_symbols", []))
    universe_syms = [s for s in shared.L.SYMS if s not in dormant]
    basket_members = frozenset(s for g in shared.MEMBERS.values() for s in g) & frozenset(universe_syms)
    # Two workers: the one-shot warm-up (index history for 19 tickers, network)
    # must never sit in front of the 09:20 board refresh. On 2026-11-26 the
    # single worker was still warming when the first candle closed, so the board
    # only appeared at 11:25 and every morning alert expired waiting for it.
    sector_workers = max(2, int(os.getenv("M16_SECTOR_WORKERS", "2")))
    with ProcessPoolExecutor(max_workers=sector_workers, mp_context=multiprocessing.get_context("spawn")) as sector_pool, ThreadPoolExecutor(max_workers=16) as fetch_pool, ThreadPoolExecutor(max_workers=8) as watch_fetch, \
            ProcessPoolExecutor(max_workers=worker_count, mp_context=multiprocessing.get_context("spawn")) as discovery, ProcessPoolExecutor(max_workers=2, mp_context=multiprocessing.get_context("spawn")) as active_pool:
        warm_future = sector_pool.submit(m16_sector.warm, st["date"])
        while time.monotonic()-started < max_minutes*60:
            now = shared.now_ist()
            if warm_future is not None and warm_future.done():
                try:
                    counts = warm_future.result()
                    st["sector_warmup"] = dict(at=now.isoformat(), counts=counts)
                except Exception as exc:
                    st["sector_warmup"] = dict(at=now.isoformat(), error=str(exc))
                warm_future = None
            if now.strftime("%Y-%m-%d") != st["date"]:
                break
            if not model.before(now, "15:31:00"):
                for future in [f for f in list(engines) if f.done()]:
                    sym = engines.pop(future, None)
                    try:
                        _, rows = future.result()
                        apply(st, sym, rows, shared.now_ist())
                    except Exception as exc:
                        st["diagnostics"].append(dict(at=now.isoformat(), symbol=sym, reason=f"engine: {exc}"))
                audit_symbols = {s["symbol"] for s in st["setups"].values() if s["symbol"] not in dormant}
                final_bar = model.stamp(now).normalize() + pd.Timedelta(hours=15, minutes=25)
                missing_close_bars = {
                    sym for sym in audit_symbols
                    if not st["cursors"].get(sym) or model.stamp(st["cursors"][sym]) < final_bar
                }
                if dry_run or not model.before(now, "15:32:30") or (not missing_close_bars and not fetches and not engines):
                    for future, sym in list(engines.items()):
                        engines.pop(future, None)
                        try:
                            _, rows = future.result(timeout=5)
                            apply(st, sym, rows, shared.now_ist())
                        except Exception as exc:
                            st["diagnostics"].append(dict(at=now.isoformat(), symbol=sym, reason=f"engine: {exc}"))
                    expire_setups(st, now)
                    trim_diagnostics(st)
                    save(st, dry_run)
                    finish(st, dry_run)
                    break
            if model.before(now, "09:15:00"):
                time.sleep(.5)
                continue
            sample_movers_tape(st, now)
            sample_oi_tape(st, now)
            if open_wave_started is None and not model.before(now, "09:20:00"):
                open_wave_started = time.monotonic()
            if sector_future is not None and sector_future.done():
                try:
                    result = sector_future.result()
                    extra_rows = universe_extras(st, latest, cache, model.stamp(result["close"]))
                    extra_quotes = {sym: (row["close"],
                                          (cache.get(sym) or {}).get("prev_close"))
                                    for sym, row in extra_rows.items()
                                    if row.get("close") and (cache.get(sym) or {}).get("prev_close")}
                    st["own_movers_quotes"] = install_own_movers(result, extra_quotes)
                    # The sector board covers F&O baskets; merge the scanned
                    # extras into the telemetry block so the EOD stock report
                    # covers the whole universe and the own-bars reference can
                    # rank them like-for-like.
                    result.setdefault("stocks", {}).update(extra_rows)
                    # Alerts-only edge score (OI spurt + volume / flow /
                    # structure). Mutates the stocks block in place before
                    # telemetry records it, so the edge fields ride along in
                    # the JSONL trail and appear in the entry alert text as
                    # context — never gated on by the entry model.
                    try:
                        edge_bars = {sym: item[0] for sym, item in latest.items()}
                        refresh_edge_scores(st, result["stocks"], edge_bars, cache,
                                            model.stamp(result["close"]), now)
                    except Exception:
                        pass
                    # Candle-close OI snapshot for the day's tape. Same minute,
                    # same endpoint the edge scorer just read, so this costs one
                    # cache lookup - and it is the bucket the alert path sees,
                    # which is what makes the tape's numbers checkable against
                    # the alert text.
                    sample_oi_tape(st, now)
                    snapshot = record_telemetry(st, result)
                    boards = st.setdefault("sector_snapshots", [])
                    if boards and model.stamp(boards[-1]["close"]) == model.stamp(snapshot["close"]):
                        if len(snapshot.get("sectors", {})) >= len(boards[-1].get("sectors", {})):
                            boards[-1] = snapshot
                    else:
                        boards.append(snapshot)
                    st["sector_health"] = dict(
                        ok=True, active=True, complete=snapshot.get("complete", True),
                        missing_sectors=snapshot.get("missing_sectors", []),
                        dormant_members=snapshot.get("dormant_members", []),
                        at=now.isoformat(),
                    )
                    # The board for this candle has just published. Any close
                    # alert that expired waiting for it can now be re-queued
                    # immediately instead of waiting for the symbol's next
                    # discovery fetch (which added 5-10 min of latency).
                    try:
                        revive_board_expired(st, set(result.get("stocks", {}).keys()), now)
                    except Exception:
                        pass
                except Exception as exc:
                    reason = str(exc)
                    if reason != st.get("sector_health", {}).get("reason"):
                        print("M16 sector refresh unavailable: "+reason)
                    # Keep a bounded trail of refresh failures so the EOD state
                    # and notices can say *why* the board was unavailable.
                    trail = st.setdefault("sector_refresh_failures", [])
                    last = trail[-1] if trail else {}
                    if (last.get("reason") != reason or not last.get("at") or
                            (model.stamp(now)-model.stamp(last["at"])).total_seconds() >= 60):
                        trail.append(dict(at=now.isoformat(), reason=str(reason)[:200]))
                        del trail[:-20]
                    st["sector_health"] = dict(ok=False, active=True, reason=reason, at=now.isoformat())
                sector_future = None
            movers_gate_notice(st, now)
            first_close_ready = not model.before(now, "09:20:00")
            current_close = model.stamp(now).floor("5min")
            close_age = (model.stamp(now) - current_close).total_seconds()
            current_board = st.get("sector_snapshots", [])
            has_close_board = bool(current_board and model.stamp(current_board[-1]["close"]) == current_close)
            board_complete = bool(has_close_board and current_board[-1].get("complete", True))
            need_sector = (not has_close_board) or (not board_complete and close_age <= MAX_LAG)
            if (sector_future is None and first_close_ready and need_sector and close_age >= 1.0
                    and time.monotonic() >= sector_retry and time.monotonic() >= provider_pause_until
                    and model.before(now, telemetry_window_close())):
                target_bar = current_close - pd.Timedelta(minutes=5)
                sector_bars = {sym: item[0] for sym, item in latest.items()
                               if sym in basket_members and not needs_discovery_refresh(item, target_bar)}
                frozen_pc = st.get("session_prev_close") or None
                sector_future = (sector_pool.submit(m16_sector.refresh, now, sector_bars, frozen_pc)
                                 if sector_bars else sector_pool.submit(m16_sector.refresh, now, None, frozen_pc))
                sector_retry = time.monotonic() + (sector_gap if has_close_board else 2.0)
            elif sector_future is None and not first_close_ready and st.get("sector_health", {}).get("phase") != "awaiting_first_close":
                st["sector_health"] = dict(ok=True, active=False, phase="awaiting_first_close", at=now.isoformat())
            elif sector_future is None and not model.before(now, telemetry_window_close()) and st.get("sector_health", {}).get("phase") != "post_cutoff":
                st["sector_health"] = dict(
                    ok=True, active=False, phase="post_cutoff",
                    snapshots=len(current_board),
                    last_close=current_board[-1]["close"] if current_board else None,
                    at=now.isoformat(),
                )
            active = {s["symbol"] for s in st["setups"].values() if s["phase"] not in model.TERMINAL}
            fast = {s["symbol"] for s in st["setups"].values() if s["phase"] in {"armed", "intrabar"}}
            # Key discovery off the candle that has actually closed, not the
            # wall-clock bucket: otherwise 09:20:00 and 09:20:01 count as two
            # scans and the whole wave (or two rotation slices) fires twice at
            # the open, exactly when the sector board needs the budget.
            scan_key = (model.stamp(now)-pd.Timedelta(minutes=5)).floor("5min")
            scan = first_close_ready and last_discovery != scan_key and model.before(now, "11:00:00")
            if scan and discovery_hold(now, close_age, has_close_board,
                                       bool(st.get("sector_gate_required")),
                                       sector_future is not None and not sector_future.done()):
                scan = False
            slice_now = discovery_slice(universe_syms, scan_key, discovery_slices)
            symbols = set(slice_now) if scan else set()
            if scan:
                last_discovery = scan_key
            # Re-fetch missing/late discovery bars during the freshness budget.
            # A batch arriving with yesterday's/previous candle's data must not
            # silently lose a morning signal until the next full discovery.
            symbols.update(discovery_retries(universe_syms, latest, now, due=slice_now,
                                             attempted=set(st.get("feed_health", {}))))
            # Terminal/expired seeds stay under slower observation for the
            # full-day research audit, without creating new entries.
            audit_symbols = {s["symbol"] for s in st["setups"].values() if s["symbol"] not in dormant}
            day_last_bar = model.stamp(now).normalize() + pd.Timedelta(hours=15, minutes=25)
            target = min((model.stamp(now)-pd.Timedelta(seconds=1)).floor("5min")-pd.Timedelta(minutes=5), day_last_bar)
            # Rally validation and EOD collection consume completed candles;
            # only armed/running setups need best-effort 1s quote monitoring.
            symbols |= fast
            # Live setups get one prompt read per candle: this, not the 3-slice
            # rotation, is what decides when a confirmation alert can fire.
            sweep_due, sweep_key, sweep_live = candle_sweep(st["setups"], now, close_age, swept)
            if time.monotonic() < provider_pause_until:
                # A provider cooldown is not the moment to add requests; the
                # sweep resumes on the next candle or when the pause lifts.
                sweep_due, sweep_key, sweep_live = set(), None, set()
            symbols |= sweep_due
            if first_close_ready:
                # Live setups are covered by the per-candle sweep; terminal ones
                # only feed the full-day audit, so they get a slow (5-minute)
                # retry instead of the old "every 5 s while stale" firehose.
                settled = {s["symbol"] for s in st["setups"].values()
                           if s.get("phase") in model.TERMINAL}
                symbols |= {sym for sym in audit_symbols
                            if sym in settled and sym not in sweep_due
                            and needs_audit_refresh(latest.get(sym), target, now)
                            and time.monotonic()-requested.get(sym, -1e10) >= 300.}
                if model.before(now, "12:35:00"):
                    symbols |= {sym for sym in basket_members if needs_discovery_refresh(latest.get(sym), target)}
            # Recover missed morning discovery even after the seed cutoff.
            # apply/model still enforce original candle cutoffs and no backdating.
            for sym in universe_syms:
                cursor = st["cursors"].get(sym)
                if not model.before(now, "11:00:00") and (not cursor or model.stamp(cursor).strftime("%H:%M") < "10:50"):
                    symbols.add(sym)
            busy_fetch = set(fetches.values())
            # Admit only work that can run now. Do not hide an entire universe
            # in executor FIFO queues ahead of later urgent candle/quote work.
            clock = time.monotonic()
            provider_paused = clock < provider_pause_until
            eligible = {sym for sym in symbols if not provider_paused and clock >= retry_at.get(sym, 0) and
                        clock-requested.get(sym, -1e10) >= (fast_poll if sym in fast else max(5., poll))}
            priority = fast | sweep_live
            for sym in fetch_candidates(eligible, priority, active, requested, busy_fetch, fetch_lanes, basket_members):
                executor = watch_fetch if sym in priority else fetch_pool
                future = executor.submit(timed_fetch, sym)
                fetches[future] = sym
                fetch_lanes[future] = sym in priority
                requested[sym] = time.monotonic()
                if sweep_key is not None and sym in sweep_due:
                    # Only a response that actually carries the closed candle
                    # counts: a failed or stale read must stay due for a retry.
                    sweep_waiting[future] = (sym, sweep_key)
            for future in list(fetches):
                if not future.done():
                    continue
                sym = fetches.pop(future)
                fetch_lanes.pop(future, None)
                try:
                    raw, received = future.result()
                    bars = normalize(raw, st["date"])
                    if bars is not None and not bars.empty:
                        latest[sym] = (bars, received)
                        waiting = sweep_waiting.pop(future, None)
                        if waiting:
                            closed_now = shared._closed_bars(bars, received)
                            if closed_now is not None and not closed_now.empty and \
                                    model.stamp(closed_now.iloc[-1]["dt"]) >= waiting[1]:
                                swept[waiting[0]] = waiting[1]
                                st["sweep_reads"] = st.get("sweep_reads", 0) + 1
                        failures.pop(sym, None)
                        retry_at.pop(sym, None)
                        provider_pause_streak, provider_pause_since = 0, None
                        record_feed_success(st, sym, now, raw.attrs.get("m16_feed", {}))
                    else:
                        raise ValueError("current-session feed unavailable")
                except Exception as exc:
                    reason = str(exc)
                    record_feed_failure(st, sym, now, reason)
                    if provider_throttled(reason):
                        # Pause the whole request stream instead of replaying a
                        # 210-symbol wave into an active provider cooldown.
                        # Escalate once per pause window: every in-flight symbol
                        # of the same wave must not multiply the backoff.
                        mono = time.monotonic()
                        if mono >= provider_pause_until:
                            provider_pause_streak += 1
                            pause = min(provider_pause_cap,
                                        provider_pause_base * 2 ** min(provider_pause_streak - 1, 4))
                        else:
                            pause = provider_pause_until - mono
                        provider_pause_since = mono if provider_pause_since is None else provider_pause_since
                        provider_pause_until = max(provider_pause_until, mono + pause)
                        st["provider_throttle"] = dict(
                            at=now.isoformat(), streak=provider_pause_streak,
                            pause_seconds=round(pause, 3), reason=reason[:200],
                        )
                        retry_at[sym] = provider_pause_until
                        continue
                    failures[sym] = failures.get(sym, 0)+1
                    max_backoff = 5 if not model.before(now, "15:30:00") else 30
                    retry_at[sym] = time.monotonic()+min(max_backoff, 2**min(failures[sym], 5))
            for future in list(engines):
                if not future.done():
                    continue
                sym = engines.pop(future)
                try:
                    _, rows = future.result()
                    apply(st, sym, rows, shared.now_ist())
                except Exception as exc:
                    st["diagnostics"].append(dict(at=now.isoformat(), symbol=sym, reason=f"engine: {exc}"))
            busy_engine = set(engines.values())
            for sym, (bars, received) in latest.items():
                observed = shared.now_ist()
                if running_snapshot_usable(bars, received, observed):
                    observe_running(st, sym, bars, observed, cache=cache.get(sym))
                # Completion is judged at REQUEST START, not the later loop
                # clock. A cached forming candle must never become a final
                # candle merely because time passed without a fresh response.
                closed = shared._closed_bars(bars, received)
                if closed is None or closed.empty or sym in busy_engine:
                    continue
                cursor = st["cursors"].get(sym)
                if cursor and model.stamp(closed.iloc[-1]["dt"]) <= model.stamp(cursor):
                    continue
                if not cache.get(sym, {}).get("ok"):
                    continue
                executor = active_pool if sym in active else discovery
                worker_cache = dict(ok=True, day=st["date"]) if "eng_hist" in cache[sym] else dict(cache[sym])
                frozen_map = st.get("session_prev_close") or {}
                if sym in frozen_map:
                    worker_cache["prev_close"] = float(frozen_map[sym])
                engines[executor.submit(analyze, (sym, bars, worker_cache, cursor, received))] = sym
            flush(st, shared.now_ist(), dry_run)
            if time.monotonic() >= next_health:
                startup_grace = float(os.getenv("M16_STARTUP_HEALTH_GRACE_SECONDS", "75"))
                clock = time.monotonic()
                in_flight = bool(fetches or engines or sector_future is not None)
                wave_age = clock - (open_wave_started if open_wave_started is not None else started)
                if in_flight and (clock - started < startup_grace or (open_wave_started is not None and wave_age < startup_grace)):
                    next_health = clock + 2
                else:
                    due = slice_now if model.before(now, "11:00:00") else None
                    notify_health(st, now, dry_run, due=due)
                    monitored = st.get("monitoring_health", {})
                    watched = monitored.get("watched", [])
                    bad = monitored.get("affected", [])
                    widespread = len(watched) >= 3 and len(bad)/len(watched) >= .8
                    outage_since = (clock if outage_since is None else outage_since) if widespread and model.before(now, "15:20:00") else None
                    # A provider cooldown is not a stuck session. Restarting
                    # replays the same opening wave into the throttle and clears
                    # the in-process cooldown clock, which is exactly how
                    # 2026-11-26 burned 14 automatic starts before the first
                    # usable candle at 09:46. Wait it out in-process; only ask
                    # for a supervised restart if the throttle outlasts the
                    # provider budget.
                    provider_waiting = (provider_pause_since is not None and
                                        clock - provider_pause_since < provider_max_wait and
                                        (clock < provider_pause_until or provider_pause_streak > 0))
                    if outage_since is not None and provider_waiting:
                        outage_since = clock
                    if outage_since is not None and clock-outage_since >= float(os.getenv("M16_UNHEALTHY_EXIT_SECONDS", "300")):
                        save(st, dry_run)
                        if not dry_run:
                            (ROOT / ".m16-unhealthy").write_text(now.isoformat())
                        for pending in list(engines)+list(fetches):
                            pending.cancel()
                        raise SystemExit("M16 sustained widespread outage; requesting supervised restart")
                    next_health = clock + 30
            if time.monotonic() >= next_heartbeat:
                import m16_transport
                st["yahoo_budget"] = m16_transport.status()
                print("M16 progress " + json.dumps(dict(at=now.isoformat(),
                    processed_symbols=len(st["cursors"]), setups=len(st["setups"]),
                    events=len(st["events"]), pending_fetches=len(fetches), pending_engines=len(engines),
                    unhealthy=len(st.get("monitoring_health", {}).get("affected", [])),
                    yahoo_budget=st["yahoo_budget"],
                    provider_throttle=st.get("provider_throttle"),
                    sector_health=st.get("sector_health"),
                    cursor_times=pd.Series(list(st["cursors"].values()), dtype=str).str.slice(11,16).value_counts().to_dict())))
                next_heartbeat = time.monotonic()+60
            expire_setups(st, shared.now_ist())
            trim_diagnostics(st)
            if time.monotonic()-last_save >= 2:
                save(st, dry_run)
                last_save = time.monotonic()
            time.sleep(.1)
        end_now = shared.now_ist()
        if end_now.strftime("%Y-%m-%d") == st["date"] and not model.before(end_now, "15:31:00") and not st.get("eod_done"):
            for future, sym in list(engines.items()):
                engines.pop(future, None)
                try:
                    _, rows = future.result(timeout=5)
                    apply(st, sym, rows, shared.now_ist())
                except Exception as exc:
                    st["diagnostics"].append(dict(at=end_now.isoformat(), symbol=sym, reason=f"engine: {exc}"))
            expire_setups(st, end_now)
            trim_diagnostics(st)
            save(st, dry_run)
            finish(st, dry_run)
        save(st, dry_run)
        for future in list(engines) + list(fetches):
            future.cancel()


def replay(day, symbols):
    """Disk-only causal replay. Never infers tick timing or sends Telegram."""
    st = model.fresh_state(day)
    st["mode"] = "offline_replay"
    end = pd.Timestamp(day + " 15:30", tz=model.IST)
    for sym in symbols:
        path = shared.L.HIST / f"{sym}.csv"
        if not path.exists():
            st["diagnostics"].append(dict(symbol=sym, reason="history file missing"))
            continue
        bars = normalize(pd.read_csv(path), day)
        if bars is None or bars.empty:
            continue
        cache = shared.symbol_history(sym, day)
        _, rows = analyze((sym, bars, cache, None, end))
        apply(st, sym, rows, end)
    expire_setups(st, end)
    return st


def feed_probe(symbols=None):
    """Read-only Yahoo probe: no state writes, bot messages or trade alerts."""
    report = []
    for sym in list(symbols or shared.L.SYMS[:3]):
        try:
            bars, health = m16_feed.fetch(sym, shared.L.SID.get(sym), shared.now_ist())
            report.append(dict(symbol=sym, ok=True, health=health))
        except Exception as exc:
            report.append(dict(symbol=sym, ok=False, reason=str(exc)))
    print(json.dumps(report, indent=2))
    return report


def sector_probe():
    """Read-only end-to-end board diagnostic; never authorizes live entries."""
    now = model.stamp(shared.now_ist())
    close = min(now.floor('5min'), now.normalize()+pd.Timedelta(hours=15, minutes=30))
    try:
        snapshot = m16_sector.refresh(close)
        report = dict(ok=True, diagnostic_only=True, checked_at=now.isoformat(),
                      source_close=snapshot['close'], sectors=len(snapshot['sectors']), meta=snapshot['meta'],
                      complete=snapshot.get('complete', True),
                      coverage_status='degraded' if snapshot.get('missing_sectors') else 'complete',
                      missing_sectors=snapshot.get('missing_sectors', []),
                      missing_members=snapshot.get('missing_members', []),
                      dormant_members=snapshot.get('dormant_members', []),
                      rank_policy=snapshot.get('rank_policy', 'complete board'))
    except Exception as exc:
        report = dict(ok=False, diagnostic_only=True, checked_at=now.isoformat(), reason=str(exc))
    print(json.dumps(report, indent=2))
    return report['ok']


def next_regular_session_day(now=None):
    """Resolve the active or next open NSE equity session date in IST."""
    clock = model.stamp(now or shared.now_ist())
    probe = clock.normalize() + pd.Timedelta(hours=9, minutes=30)
    if clock.weekday() < 5 and clock.strftime("%H:%M") < "15:40" and m16_calendar.session_status(probe)[0] != "closed":
        return probe.strftime("%Y-%m-%d")
    for offset in range(1, 15):
        cand = probe + pd.Timedelta(days=offset)
        if cand.weekday() < 5 and m16_calendar.session_status(cand)[0] != "closed":
            return cand.strftime("%Y-%m-%d")
    raise RuntimeError("unable to locate next open NSE trading day within 14 days")


def previous_regular_session_day(target_day):
    """Resolve the immediately preceding open NSE equity session date in IST."""
    anchor = pd.Timestamp(f"{target_day} 09:30:00", tz="Asia/Kolkata")
    for offset in range(1, 15):
        cand = anchor - pd.Timedelta(days=offset)
        if cand.weekday() < 5 and m16_calendar.session_status(cand)[0] != "closed":
            return cand.strftime("%Y-%m-%d")
    return None


def expected_prior_session(now=None):
    """The previous open NSE session before `now`'s date — what history ends on.

    Uses the calendar resolver rather than a weekday guess so a holiday does not
    produce a false stale warning.
    """
    day = pd.Timestamp(now or shared.now_ist()).strftime("%Y-%m-%d")
    try:
        return previous_regular_session_day(day)
    except Exception:
        prior = pd.Timestamp(day) - pd.Timedelta(days=1)
        while prior.weekday() >= 5:
            prior = prior - pd.Timedelta(days=1)
        return prior.strftime("%Y-%m-%d")


def history_provenance_warnings(provenance, today):
    """Symbols whose history does not end on the expected prior session.

    Returns a sorted list of symbols. Empty means every recorded history ends
    where it should, so every chart condition that reads `prev_close` is being
    evaluated against yesterday rather than a stale print.
    """
    want = expected_prior_session(today)
    bad = []
    for sym, rec in (provenance or {}).items():
        last = rec.get("last_day")
        # No history at all is "missing", reported separately. This is strictly
        # about a file that parsed fine but ends on the wrong day.
        if last and str(last)[:10] < want:
            bad.append(sym)
    return sorted(bad)


def prev_close_contradictions(gap_sensitivity, provenance, min_ratio=0.002):
    """Symbols whose two recorded previous-close sources disagree.

    `gap_sensitivity[sym]["prev_close"]` is the close the 09:15 gap was measured
    against; `history_provenance[sym]["prev_close"]` is the close the end-of-day
    report says the engine ran on. They are the same number in a consistent
    session. On 2026-12-21 they differed for 348/350 symbols (341/350 on 18/12)
    because a mid-session history-cache refresh moved the prior-day tail under
    the running session — JUBLFOOD 434.3 vs 429.4, COFORGE 2277.7 vs 2330.0.
    Every previous-close condition (`cond19` in particular) is then evaluated
    against a close the report cannot reproduce, and a seed can exist on one
    side of the session and not the other.

    Returns {symbol: "gap=X prov=Y"} for pairs differing by more than
    `min_ratio` (relative). Report-only; never changes the alert path.
    """
    out = {}
    for sym, gap in (gap_sensitivity or {}).items():
        rec = (provenance or {}).get(sym) or {}
        a, b = gap.get("prev_close"), rec.get("prev_close")
        if a is None or b is None or not b:
            continue
        if abs(float(a) - float(b)) / abs(float(b)) > min_ratio:
            out[sym] = f"gap={round(float(a), 4)} prov={round(float(b), 4)}"
    return out


def gap_sensitive_symbols(provenance, first_bars, limit_pct=4.0):
    """Symbols whose 09:15 gap made `cond19` (first-5m size) knife-edge.

    `cond19` is `first5mSizePct_new < 4` where the size is measured against the
    previous day's CLOSE, not the open. A symbol failing it can never reach
    baseActive 21, so no exception entry can fire all session — the exact shape
    of the 2026-12-11 SWIGGY miss. Reporting the number before the open makes
    that visible instead of silent.

    `first_bars` maps symbol -> dict(high=, low=) of the 09:15 candle.
    """
    out = []
    for sym, bar in (first_bars or {}).items():
        pc = (provenance.get(sym) or {}).get("prev_close")
        if not pc or not bar or bar.get("high") is None or bar.get("low") is None:
            continue
        size = (max(bar["high"], pc) - min(bar["low"], pc)) / pc * 100.0
        out.append(dict(symbol=sym, prev_close=pc, first5m_size_pct=round(size, 3),
                        cond19="fail" if size >= limit_pct else "pass",
                        margin_pct=round(limit_pct - size, 3)))
    return sorted(out, key=lambda r: r["margin_pct"])


def history_freshness_report(cache, active_syms, extras, today=None):
    """Per-session summary of history freshness, safe to print before the open.

    Read-only and report-only: it never changes `ready`, because a stale history
    still lets the engine run — it just makes it unable to fire. Print it so the
    run log says which symbols start the session blind.
    """
    provenance = {sym: dict(last_day=(str(rec.get("last_day"))[:10] if rec.get("last_day") else None),
                            prev_close=(round(float(rec["prev_close"]), 4)
                                        if rec.get("prev_close") is not None else None),
                            eng_bars=(int(len(rec["eng_hist"])) if rec.get("eng_hist") is not None else 0))
                  for sym, rec in cache.items() if sym in set(active_syms)}
    # Three states, not two. A symbol with no history at all is MISSING, not
    # fresh: `history_provenance_warnings` skips a null `last_day` by design (a
    # parsed file ending on the wrong day is a different fault), so counting
    # only its warnings reported a cold cache - the 2026-12-10 outage shape -
    # as "every recorded history ends on the expected prior session". The note
    # must never assert freshness from an empty sample.
    stale = history_provenance_warnings(provenance, today)
    stale_set = set(stale)
    missing = sorted(sym for sym, rec in provenance.items()
                     if not rec["last_day"] and sym not in stale_set)
    missing_set = set(missing)
    fresh = sorted(sym for sym in provenance if sym not in stale_set and sym not in missing_set)
    if not provenance:
        state, note = "no symbols", "no recorded history to check for this session"
    elif len(fresh) == len(provenance):
        state, note = "fresh", "every recorded history ends on the expected prior session"
    elif not fresh:
        state = "missing" if not stale else "stale"
        note = f"no history is fresh: {len(missing)} symbol(s) have none at all, " \
               f"{len(stale)} end on a stale print — every previous-close " \
               "condition will be evaluated against the wrong or no data"
    else:
        state = "partial"
        note = f"{len(fresh)} of {len(provenance)} symbol(s) are fresh; " \
               f"the rest cannot fire"
    return dict(expected_prior_session=expected_prior_session(today),
                state=state,
                checked=len(provenance),
                fresh_count=len(fresh),
                stale_count=len(stale),
                stale_symbols=stale,
                missing_count=len(missing),
                missing_symbols=missing,
                active_last_days=sorted({r["last_day"] for r in provenance.values() if r["last_day"]}),
                note=note)


def readiness_check(target_day=None, probe_movers=None):
    """Read-only pre-session readiness verification; never mutates state or calls Telegram.

    `probe_movers` adds one bounded attempt at the exchange's movers API (a few
    seconds, never a blocker): the answer decides whether tomorrow's alerts read
    "NSE movers" or "Movers (own bars)", and printing it at 08:45 saves a manual
    probe. `M16_READINESS_PROBE_MOVERS=0` skips it (offline test runs).
    """
    import re
    import yaml

    checked_at = model.stamp(shared.now_ist())
    day = next_regular_session_day(checked_at) if not target_day or target_day == "auto" else str(target_day).strip()
    session_probe = pd.Timestamp(f"{day} 09:30:00", tz="Asia/Kolkata")
    cal_status, cal_reason = m16_calendar.session_status(session_probe)
    calendar_ok = session_probe.weekday() < 5 and cal_status != "closed"
    expected_prior_day = previous_regular_session_day(day)

    cache = {sym: shared.symbol_history(sym, day) for sym in shared.L.SYMS}
    extras = {sym for sym, _ in extra_universe()}
    dormant = sorted(inactive_symbols(cache))
    active_syms = [sym for sym in shared.L.SYMS if sym not in dormant]
    # Extra-universe names are scan-only additions: their history arrives with
    # the next bootstrap, and until then they simply produce no seeds. They must
    # never block readiness (or the session would never start after a universe
    # change), so they are reported separately.
    missing_history = [sym for sym in active_syms if not cache[sym].get("ok") and sym not in extras]
    # Computed from the file, not from active_syms: an extra without history is
    # dormant by design and must still be visible here.
    extra_missing_history = sorted(sym for sym in extras if not (cache.get(sym) or {}).get("ok"))
    stale_prior_day = [
        sym for sym in active_syms if sym not in extras
        and expected_prior_day and str(cache[sym].get("last_day") or "")[:10] < expected_prior_day
    ]
    last_days = sorted({str(cache[sym].get("last_day") or "")[:10] for sym in active_syms if cache[sym].get("last_day")})

    basket_active = sorted({sym for grp in shared.MEMBERS.values() for sym in grp if sym not in dormant})
    basket_missing = [sym for sym in basket_active if not cache[sym].get("ok")]
    empty_baskets = sorted(sec for sec, grp in shared.MEMBERS.items() if not (set(grp) - set(dormant)))

    existing_state_date = None
    existing_eod_done = None
    if STATE.exists():
        try:
            raw_st = json.loads(STATE.read_text(encoding="utf-8"))
            existing_state_date = raw_st.get("date")
            existing_eod_done = raw_st.get("eod_done")
        except Exception:
            existing_state_date = "corrupt"
    rolled = load(day)
    json.dumps(rolled, allow_nan=False)
    cap = max(1, int(os.getenv("M16_MAX_SESSION_STARTS", "12")))
    used_starts = int(rolled.get("automatic_session_starts", rolled.get("session_starts", 0)))
    state_ready = (
        existing_state_date != "corrupt"
        and rolled.get("date") == day
        and not rolled.get("eod_done")
        and used_starts < cap
    )

    wf_path = ROOT / ".github/workflows/16_live_m16.yml"
    workflow_issues = []
    if wf_path.exists():
        wf_text = wf_path.read_text(encoding="utf-8")
        wf = yaml.safe_load(wf_text)
        job = wf["jobs"]["continuation"]
        steps = job["steps"]
        checkout = next((s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")), {})
        if checkout.get("with", {}).get("ref") != "main":
            workflow_issues.append("checkout ref is not main")
        if wf.get("concurrency", {}).get("cancel-in-progress") is not False:
            workflow_issues.append("cancel-in-progress is not false")
        if "actions/upload-artifact@v7" not in wf_text:
            workflow_issues.append("upload-artifact@v7 missing")
        if 'M16_MOVERS: "1"' not in wf_text:
            workflow_issues.append("movers feed is not enabled in the live workflow")
        if "M16_MOVERS_DERIVED" not in wf_text:
            workflow_issues.append("own-bars movers fallback is not configured")
        # The gate defaults are load-bearing: a missing pin would let a future
        # default change silently disarm or over-block the live session.
        if 'M16_MOVERS_GATE: "gate"' not in wf_text:
            workflow_issues.append("the entry gate is not pinned to mode gate in the live workflow")
        if 'M16_MOVERS_GATE_UNAVAILABLE: "block"' not in wf_text:
            workflow_issues.append("a missing movers list is not pinned to block")
        if "M16_MOVERS_GATE_SOURCE" not in wf_text:
            workflow_issues.append("the accepted movers source is not pinned")
        # The suite lives in one script that both workflows call, so readiness
        # checks the script (and that the step still calls it) rather than
        # looking for an inline command line that no longer exists.
        script_path = ROOT / "m16_regressions.sh"
        script = script_path.read_text(encoding="utf-8") if script_path.exists() else ""
        if not script:
            workflow_issues.append("m16_regressions.sh is missing")
        else:
            # Validate the actual module list, not a hardcoded subset of it. A
            # subset let half the suite leave the script unnoticed; deriving the
            # list from the script's own MODULES means a module can only be
            # dropped by editing that line, and every remaining name is checked
            # against the files on disk.
            suite = ""
            if 'MODULES="' in script:
                suite = script.split('MODULES="', 1)[1].split('"', 1)[0]
            modules = suite.replace("\\\n", " ").split()
            if not modules:
                workflow_issues.append("m16_regressions.sh has no MODULES list")
            for module in modules:
                if not (ROOT / f"{module}.py").exists():
                    workflow_issues.append(f"{module} is in m16_regressions.sh but does not exist")
            # The floor is the size of the suite, not a number that has to be
            # remembered: adding a module to the script must not be an edit here
            # too, or the check itself becomes the thing that goes stale.
            # Read from the real suite beside this runner, not from ROOT: a
            # readiness run against a copied tree still has to know how big the
            # suite is, and ROOT there is the copy.
            suite_root = Path(__file__).resolve().parent
            expected = len(list(suite_root.glob("test_m16_*.py"))) or 10
            if len(modules) < expected:
                workflow_issues.append(
                    f"m16_regressions.sh runs only {len(modules)} modules; "
                    f"the suite has {expected}")
            if "-u M16_MOVERS_FETCH" not in script:
                workflow_issues.append(
                    "m16_regressions.sh no longer clears M16_MOVERS_FETCH; an inherited "
                    "value fails three fetch-ladder tests only in CI")
        if "./m16_regressions.sh" not in wf_text:
            workflow_issues.append("the live regression step does not call m16_regressions.sh")
        pr_checks = (ROOT / ".github/workflows/16_m16_checks.yml")
        if not pr_checks.exists() or "./m16_regressions.sh" not in pr_checks.read_text(encoding="utf-8"):
            workflow_issues.append("no pull-request workflow runs m16_regressions.sh")
        if "movers_tape.py --pack" not in wf_text:
            workflow_issues.append("the movers tape is not packed into the commit (it would die at the handoff)")
        # The OI tape has the same handoff constraint and its own twin: a shift
        # spans runs with a fresh checkout every time, so an unpacked tape starts
        # the EOD report from whatever the last segment happened to see.
        if "oi_tape.py --pack" not in wf_text:
            workflow_issues.append("the OI tape is not packed into the commit (it would die at the handoff)")
        if "reports/M16/oi_tape_*.jsonl.gz" not in wf_text:
            workflow_issues.append("the OI tape twin is not committed by the live workflow")
        # The per-candle telemetry trail has the same handoff constraint and its
        # own twin: the plain .jsonl is git-ignored, so without the committed
        # gzip every fresh checkout starts the EOD reports from the last
        # segment only (2026-12-15: stocks/sectors/edge covered 10 of 72
        # candles; the movers tape had the identical bug on 2026-12-01).
        if "m16_telemetry.py --pack" not in wf_text:
            workflow_issues.append("the telemetry trail is not packed into the commit (it would die at the handoff)")
        if "reports/M16/telemetry_M16_*.jsonl.gz" not in wf_text:
            workflow_issues.append("the telemetry trail twin is not committed by the live workflow")
        # The prior-day history is the one input every seed and every sector score
        # depends on, and it is git-ignored (see .gitignore): it reaches this runner
        # only through the cache ladder. On 2026-12-10 the transport was missing and
        # the run started with 0 of 217 histories. Assert the wiring here, where a
        # 08:45 bootstrap run can catch it before the market, not at 09:20.
        if "m16_history_cache.sh verify" not in wf_text:
            workflow_issues.append("the live workflow does not guard data/history with m16_history_cache.sh verify")
        if not re.search(r"actions/cache/(restore|checkout)@", wf_text):
            workflow_issues.append("the live workflow does not restore data/history from the bootstrap cache")
        boot_path = ROOT / ".github/workflows/2_bootstrap.yml"
        boot_text = boot_path.read_text(encoding="utf-8") if boot_path.exists() else ""
        if "actions/cache/save@" not in boot_text:
            workflow_issues.append("bootstrap does not save the data/history cache the live workflows restore")
        if "github.run_id" not in boot_text and "${{ github.run_id }}" not in boot_text:
            workflow_issues.append("the bootstrap history cache key has no run id, so it can never re-save")
        if "reports/M16/movers_report_*.pdf" not in wf_text:
            workflow_issues.append("the movers tape PDF is not kept with the run artifacts")
        if "reports/M16/activity_M16_*.txt" not in wf_text:
            workflow_issues.append("the EOD documents are not committed from reports/M16/ (see report.py)")
        crons = [item.get("cron") for item in (wf.get("on") or wf.get(True)).get("schedule", [])]
        if "25 3 * * 1-5" not in crons:
            workflow_issues.append(f"08:55 IST session cron missing (found {crons})")
        gate = re.search(r'hhmm < "(\d{2}:\d{2})" or hhmm >= "(\d{2}:\d{2})"', wf_text)
        if not gate or gate.groups() != ("08:55", "15:40"):
            workflow_issues.append("market gate window is not 08:55-15:40 IST")
        # The EOD bundle has to be recoverable when the shift dies before its own
        # 15:31 review: the 15:35 cron is handed over late on most days, so a
        # catch-up that is still refused after 15:40 is no catch-up at all
        # (2026-12-28 ended with no documents for exactly this reason).
        if "--eod-review" not in wf_text:
            workflow_issues.append("the workflow cannot rebuild the EOD bundle after a failed shift (no --eod-review)")
        if "eod_only" not in wf_text:
            workflow_issues.append("the market gate never routes a late run to the EOD catch-up (no eod_only)")
        match = re.search(r"--session\s+--max-runtime-min\s+(\d+)", wf_text)
        runtime = int(match.group(1)) if match else 0
        timeout = int(job.get("timeout-minutes", 0))
        if runtime < 215 or timeout - runtime < 10:
            workflow_issues.append(f"invalid shift budget runtime={runtime} timeout={timeout}")
        handoff = next((s for s in steps if "Hand off" in s.get("name", "")), {})
        if "eod_done" not in handoff.get("run", ""):
            workflow_issues.append("handoff missing eod_done guard")
    else:
        workflow_issues.append("workflow file missing")
    workflow_ok = not workflow_issues

    if probe_movers is None:
        probe_movers = os.getenv("M16_READINESS_PROBE_MOVERS", "1") != "0"
    movers_probe = None
    if probe_movers:
        try:
            import m16_movers
            movers_probe = m16_movers.probe()
            print(m16_movers.describe_probe(movers_probe))
        except Exception as exc:
            movers_probe = dict(ok=False, error=f"{type(exc).__name__}: {exc}"[:120])

    ready = bool(
        calendar_ok
        and active_syms
        and not missing_history
        and not stale_prior_day
        and not basket_missing
        and not empty_baskets
        and state_ready
        and workflow_ok
    )
    report = dict(
        ready=ready,
        diagnostic_only=True,
        checked_at=checked_at.isoformat(),
        target_session=day,
        expected_prior_session=expected_prior_day,
        calendar=dict(ok=calendar_ok, status=cal_status, reason=cal_reason, weekday=session_probe.day_name()),
        universe=dict(
            total_symbols=len(shared.L.SYMS),
            active_symbols=len(active_syms),
            dormant_excluded=[sym for sym in dormant if sym not in extras],
            history_ok=sum(1 for sym in active_syms if cache[sym].get("ok")),
            extra_symbols=len(extras),
            missing_history=missing_history,
            extra_missing_history=extra_missing_history,
            stale_prior_day=stale_prior_day,
            active_last_days=last_days,
        ),
        sector_board=dict(
            total_sectors=len(set(shared.FM.OFFICIAL_TICKERS) | set(shared.MEMBERS)),
            official_indices=len(shared.FM.OFFICIAL_TICKERS),
            constituent_sectors=len(shared.MEMBERS),
            active_basket_members=len(basket_active),
            basket_missing_history=basket_missing,
            empty_baskets=empty_baskets,
        ),
        state_rollover=dict(
            ok=state_ready,
            on_disk_date=existing_state_date,
            on_disk_eod_done=existing_eod_done,
            rolled_date=rolled.get("date"),
            rolled_eod_done=bool(rolled.get("eod_done")),
            automatic_starts_used=used_starts,
            automatic_starts_cap=cap,
        ),
        workflow=dict(ok=workflow_ok, issues=workflow_issues),
        history_freshness=history_freshness_report(cache, active_syms, extras, today=day),
        nse_movers=movers_probe,
        movers_gate=movers_gate_report(),
        environment=dict(
            primary_telegram_configured=bool(os.getenv("M16_BOT_TOKEN") and os.getenv("M16_CHAT_ID")),
            mirror_telegram_configured=bool(os.getenv("M16_BOT_TOKEN_2") and os.getenv("M16_CHAT_ID_2")),
            # Scoped destinations: BOS entry alerts and pullback re-entry alerts
            # each have an optional bot of their own. Absent is the normal state.
            bos_telegram_configured=bool(os.getenv("M16_BOS_BOT_TOKEN") and os.getenv("M16_BOS_CHAT_ID")),
            pullback_telegram_configured=bool(os.getenv("M16_PULLBACK_BOT_TOKEN")
                                              and os.getenv("M16_PULLBACK_CHAT_ID")),
        ),
    )
    print(json.dumps(report, indent=2))
    return ready


def movers_gate_report():
    """The gate policy in force, and whether it can judge right now.

    Read-only. `enforceable: false` under the default `block` policy means no
    entry can be delivered today, so readiness should say it out loud before the
    open rather than at the first suppressed alert.
    """
    import m16_movers
    health = m16_movers.health()
    gate = dict(health.get("gate") or {})
    return dict(mode=m16_movers.gate_mode() if m16_movers.enabled() else "off",
                unavailable=m16_movers.unavailable_policy(),
                source=m16_movers.source_policy(),
                enforceable=bool(gate.get("enforceable")),
                own_bars_installed=bool(gate.get("own_bars_installed")),
                exchange_fresh=bool((health.get("exchange") or {}).get("fresh")),
                opening_note=("no usable list yet at readiness: under policy block, entries "
                              "are suppressed until the first board refresh installs the "
                              "own-bars reference"
                              if not gate.get("enforceable")
                              and m16_movers.unavailable_policy() == "block"
                              and m16_movers.gate_mode() != "off" else None))


def start_movers(log=print):
    """Keep the NSE movers lists warm for the whole session (never blocking)."""
    import m16_movers
    if not m16_movers.enabled():
        return None
    return m16_movers.start(log=log)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--test-alert", action="store_true")
    parser.add_argument("--probe-bots", action="store_true",
                        help="Send one labelled connectivity message to every configured "
                             "destination, scoped bots included; no entry, no state")
    parser.add_argument("--probe-app-links", action="store_true")
    parser.add_argument("--probe-symbol", default="AXISBANK")
    parser.add_argument("--feed-probe", action="store_true")
    parser.add_argument("--sector-probe", action="store_true")
    parser.add_argument("--readiness-check", nargs="?", const="auto", default=None,
                        help="Read-only pre-session readiness verification (optional YYYY-MM-DD, default next open session)")
    parser.add_argument("--eod-review", action="store_true",
                        help="Deliver the day's EOD report bundle from committed state; no session, no alerts")
    parser.add_argument("--max-runtime-min", type=float, default=324)
    parser.add_argument("--replay-date", help="Offline YYYY-MM-DD disk replay; no bot or feed calls")
    parser.add_argument("--symbols", nargs="+", default=None, help="Optional replay symbol subset")
    args = parser.parse_args()
    import m16_transport
    m16_transport.install()
    install_extra_universe()
    if args.readiness_check is not None:
        if not readiness_check(args.readiness_check):
            raise SystemExit(1)
        return
    if args.eod_review:
        # Runs after the bell and outside the entry window on purpose: this is
        # the catch-up for a shift that died before its own 15:31 review.
        raise SystemExit(0 if eod_review(args.dry_run) else 1)
    if args.replay_date:
        result = replay(args.replay_date, args.symbols or list(shared.L.SYMS))
        print(pformat(result, width=120))
        return
    if args.sector_probe:
        if not sector_probe():
            raise SystemExit(1)
        return
    if args.feed_probe:
        feed_probe(args.symbols)
        return
    if args.probe_app_links:
        if not probe_app_links(args.probe_symbol or "AXISBANK", args.dry_run):
            raise SystemExit("M16 app-link probe failed for one or more destinations")
    if args.test_alert:
        if not test_alert(args.dry_run):
            raise SystemExit("M16 test alert failed for one or more destinations")
        return
    if args.probe_bots:
        if not probe_bots(args.dry_run):
            raise SystemExit("M16 bot probe failed for one or more destinations")
        return
    now = shared.now_ist()
    status, reason = m16_calendar.session_status(now)
    if status == "open":
        start_movers()
    if status == "closed":
        print(f"M16 market closed: {reason}; no feed requests, entries or degraded notices")
        return
    if status == "unknown":
        print(f"M16 calendar warning: {reason}")
    if now.weekday() >= 5 or now.strftime("%H:%M") < "08:55" or now.strftime("%H:%M") >= "15:40":
        print("M16 outside weekday 08:55–15:40 IST window; no replay alerts")
        return
    if not args.dry_run:
        credentials()
    st = load(now.strftime("%Y-%m-%d"))
    if st.get("eod_done"):
        return
    announce_delivery_health(st)
    if not args.dry_run:
        try:
            import movers_tape
            if movers_tape.restore(st["date"]):
                print("M16 movers tape: restored today's committed snapshot file")
        except Exception as exc:
            print(f"M16 movers tape restore skipped: {type(exc).__name__}: {exc}")
        try:
            import oi_tape
            if oi_tape.restore(st["date"]):
                print("M16 OI tape: restored today's committed snapshot file")
        except Exception as exc:
            print(f"M16 OI tape restore skipped: {type(exc).__name__}: {exc}")
        try:
            import m16_telemetry
            if m16_telemetry.restore(st["date"]):
                print("M16 telemetry trail: restored today's committed snapshot file")
        except Exception as exc:
            print(f"M16 telemetry restore skipped: {type(exc).__name__}: {exc}")
    st["sector_gate_required"] = True
    cache = {sym: shared.symbol_history(sym, st["date"]) for sym in shared.L.SYMS}
    dormant = sorted(inactive_symbols(cache))
    st["inactive_symbols"] = dormant
    for sym in dormant:
        st.get("feed_health", {}).pop(sym, None)
    if dormant:
        extras = {sym for sym, _ in extra_universe()}
        waiting = [sym for sym in dormant if sym in extras]
        market = [sym for sym in dormant if sym not in extras]
        parts = []
        if market:
            parts.append(f"{len(market)} dormant: {', '.join(market)}")
        if waiting:
            parts.append(f"{len(waiting)} extra-universe name(s) waiting for their first bootstrap history")
        print(f"M16 symbols excluded from live polling ({len(dormant)}): " + "; ".join(parts))
    st["history_health"] = {sym: bool(rec.get("ok")) for sym, rec in cache.items() if sym not in dormant}
    # Provenance, not just a boolean. `ok` only says a CSV parsed, so a history
    # file that skips the last session was invisible: SWIGGY 2026-12-11 had no
    # label at all and the report carried no `prev_close` to explain why. Every
    # chart condition that reads the previous close (cond19 first-5m gap size in
    # particular) is only reproducible if these three numbers are on record.
    st["history_provenance"] = {
        sym: dict(last_day=(str(rec.get("last_day"))[:10] if rec.get("last_day") else None),
                  prev_close=(round(float(rec["prev_close"]), 4) if rec.get("prev_close") is not None else None),
                  eng_bars=(int(len(rec["eng_hist"])) if rec.get("eng_hist") is not None else 0))
        for sym, rec in cache.items() if sym not in dormant
    }
    frozen = freeze_session_prev_close(st, cache, dormant)
    for sym, rec in cache.items():
        if sym in frozen:
            rec["prev_close"] = frozen[sym]
    for sym, rec in st["history_provenance"].items():
        if sym in frozen:
            rec["prev_close"] = round(float(frozen[sym]), 4)
    stale_hist = history_provenance_warnings(st["history_provenance"], now.strftime("%Y-%m-%d"))
    if stale_hist:
        st["history_stale_prior_day"] = stale_hist
        st["diagnostics"].append(dict(at=now.isoformat(), reason="history stale prior day",
                                      expected_prior_session=expected_prior_session(now), symbols=stale_hist))
        print(f"M16 history stale prior day for {len(stale_hist)} symbol(s): "
              f"{', '.join(stale_hist[:12])}{' …' if len(stale_hist) > 12 else ''}")
    missing_history = [sym for sym, rec in cache.items() if sym not in dormant and not rec.get("ok")]
    if missing_history:
        st["diagnostics"].append(dict(at=now.isoformat(), reason="history unavailable", symbols=missing_history))
        print(f"M16 history unavailable for {len(missing_history)} symbols; recorded in diagnostics")
    if args.session:
        register_session_start(st, automatic=os.getenv("M16_AUTOMATIC_SESSION", "1") != "0")
        save(st, args.dry_run)
        live_session(st, cache, args.max_runtime_min, args.dry_run)
    else:
        if model.before(now, "09:20:00"):
            st["sector_health"] = dict(ok=True, active=False, phase="awaiting_first_close", at=now.isoformat())
            save(st, args.dry_run)
            print("M16 awaiting first 09:20 IST 5m candle close; state saved without premature feed polling")
            return
        result = None
        if model.before(now, telemetry_window_close()):
            try:
                result = m16_sector.refresh(shared.now_ist(), None, st.get("session_prev_close") or None)
            except Exception as exc:
                st["sector_health"] = dict(ok=False, active=True, reason=str(exc))
        else:
            boards = st.get("sector_snapshots", [])
            st["sector_health"] = dict(
                ok=True, active=False, phase="post_cutoff",
                snapshots=len(boards),
                last_close=boards[-1]["close"] if boards else None,
                at=now.isoformat(),
            )
        bars_map = {}
        active_syms = [s for s in shared.L.SYMS if s not in dormant]
        chosen = active_syms[:max(1, int(os.getenv("M16_DRY_RUN_SYMBOLS", "3")))] if args.dry_run else active_syms
        with ThreadPoolExecutor(max_workers=8) as pool:
            pending = {pool.submit(timed_fetch, sym): sym for sym in chosen}
            for future in as_completed(pending):
                sym = pending[future]
                try:
                    raw, _ = future.result()
                    bars_map[sym] = raw
                    record_feed_success(st, sym, shared.now_ist(), raw.attrs.get("m16_feed", {}))
                except Exception as exc:
                    record_feed_failure(st, sym, shared.now_ist(), str(exc))
        if result is not None:
            latest_once = {sym: (frame, now) for sym, frame in bars_map.items()}
            extra_rows = universe_extras(st, latest_once, cache, model.stamp(result["close"]))
            extra_quotes = {sym: (row["close"],
                                  (cache.get(sym) or {}).get("prev_close"))
                            for sym, row in extra_rows.items()
                            if row.get("close") and (cache.get(sym) or {}).get("prev_close")}
            install_own_movers(result, extra_quotes)
            result.setdefault("stocks", {}).update(extra_rows)
            try:
                refresh_edge_scores(st, result["stocks"], bars_map, cache,
                                    model.stamp(result["close"]), now)
            except Exception:
                pass
            st.setdefault("sector_snapshots", []).append(record_telemetry(st, result))
        cycle(st, now, bars_map, cache, dry_run=args.dry_run)
        if not model.before(shared.now_ist(), "15:31:00"):
            finish(st, args.dry_run)


if __name__ == "__main__":
    main()
