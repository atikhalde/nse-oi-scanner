"""Render and optionally deliver the combined M16/M6 paper comparison at EOD.

This is deliberately a separate reports-only path.  It does not modify either
live runner, either live state file, or the existing Telegram notifier.  The
only delivery destination is the M16 primary pair::

    M16_BOT_TOKEN / M16_CHAT_ID

Automatic runs are triggered after the M16 workflow completes.  They refuse to
send a stale session, an M6 session that has not closed, or a tape without a
late M16 bar.  A small receipt is persisted beside the PDF; ``sent`` prevents
repeat delivery and ``sending`` is treated as uncertain rather than blindly
resent after a crash.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

# Support both ``python -m analysis.paper_report_eod`` and the direct
# ``python analysis/paper_report_eod.py`` entry point used by the workflow.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import telegram_bot as tg
from analysis import paper_report_sample as paper

IST = ZoneInfo("Asia/Kolkata")
DESTINATION = "M16 primary"
LATE_BAR = dt.time(15, 20)
EOD_TIME = dt.time(15, 30)


class SkipReport(Exception):
    """An automatic run has no safe, current report to send."""


def parse_now(value=None):
    if value is None:
        return dt.datetime.now(IST)
    parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    return parsed.astimezone(IST)


def load_state(path):
    try:
        with open(path, encoding="utf-8") as fh:
            value = json.load(fh)
    except FileNotFoundError as exc:
        raise SkipReport(f"missing state file {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{path} does not contain a JSON object")
    return value


def target_id(token, chat):
    """Hash the destination pair; never persist the token or raw chat ID."""
    return hashlib.sha256((token + "\0" + chat).encode()).hexdigest()[:24]


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_revision(explicit=None):
    if explicit:
        return explicit
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True,
            stderr=subprocess.DEVNULL).strip()
    except Exception:
        return "unknown"


def has_late_session_bar(state):
    """Whether the recorded M16 tape reaches the late-session bars.

    M6's last candle is 15:25 IST.  M16 audit tapes can end at 15:20 or 15:25,
    depending on the feed, so 15:20 is the completeness threshold.  Individual
    missing symbols remain visible in the report's recorded-only/data-quality
    sections; this check only prevents sending a morning tape as a full EOD.
    """
    bars_by_symbol = state.get("audit_bars", {})
    if not isinstance(bars_by_symbol, dict):
        return False
    for bars in bars_by_symbol.values():
        if not isinstance(bars, dict):
            continue
        for key, bar in bars.items():
            value = bar.get("dt", key) if isinstance(bar, dict) else key
            try:
                when = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except (TypeError, ValueError):
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=IST)
            when = when.astimezone(IST)
            if (when.date().isoformat() == state.get("date")
                    and when.time() >= LATE_BAR):
                return True
    return False


def validate_session(state16, state6, now, mode, expected_date=None):
    """Return the session date, or raise ``SkipReport`` with a safe reason."""
    today = now.date().isoformat()
    date = expected_date or today
    if date != today:
        raise SkipReport(f"requested session {date} is not the current IST date {today}")
    if state16.get("date") != date:
        raise SkipReport(
            f"M16 state is {state16.get('date')!r}, not the current session {date}")
    if state6.get("date") != date:
        raise SkipReport(
            f"M6 state is {state6.get('date')!r}, not the current session {date}")
    if mode in {"auto", "manual"} and now.time() < EOD_TIME:
        raise SkipReport(f"EOD has not closed yet ({now.strftime('%H:%M')} IST)")
    if not state6.get("eod_done"):
        raise SkipReport("M6 session has not completed; no combined EOD report was sent")
    # Do not require M16 eod_done here: a failed mirror can leave that flag
    # false after the primary received the EOD bundle.  The independent late-bar
    # check below protects against sending a morning tape as a complete day.
    if mode != "dry-run" and not has_late_session_bar(state16):
        raise SkipReport("M16 tape has no late-session bar; refusing an incomplete EOD report")
    return date


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n",
                         encoding="utf-8")
    temporary.replace(path)


def read_receipt(path, date):
    if not Path(path).exists():
        return None
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read delivery receipt {path}: {exc}") from exc
    if not isinstance(value, dict) or value.get("date") != date:
        raise ValueError(f"delivery receipt {path} does not belong to {date}")
    if value.get("destination") not in {None, DESTINATION}:
        raise ValueError(f"delivery receipt {path} names an unexpected destination")
    return value


def render_report(state16, state6, output, revision, fno_universe=None):
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    trades, funnel, recorded = paper.build_report_trades(
        state16, state6, fno_universe=fno_universe)
    paper.render(trades, funnel, state16, Path(output), revision,
                 recorded_only=recorded)
    return len(trades), len(recorded), funnel


def deliver_pdf(output, receipt_path, receipt, now):
    token = os.environ.get("M16_BOT_TOKEN", "").strip()
    chat = os.environ.get("M16_CHAT_ID", "").strip()
    if not token or not chat:
        raise ValueError(
            "Configure M16_BOT_TOKEN and M16_CHAT_ID; the M16 primary report was not sent")

    key = target_id(token, chat)
    receipt.update(target_id=key, status="sending", updated_at=now.isoformat())
    write_json(receipt_path, receipt)
    caption = (f"M16/M6 paper-trade comparison — {receipt['date']}\n"
               "Reports only; no live order. "
               f"Source {receipt['source_revision'][:12]}.")
    error = None
    try:
        ok = bool(tg.send_document_to(token, chat, str(output), caption=caption))
    except Exception as exc:  # the notifier normally returns False instead
        ok = False
        error = f"{type(exc).__name__}: {exc}"
    if not ok:
        error = error or tg.last_fail(chat) or "sender returned False"

    receipt["status"] = "sent" if ok else "failed"
    receipt["updated_at"] = now.isoformat()
    if ok:
        receipt["sent_at"] = now.isoformat()
        receipt.pop("error", None)
    else:
        receipt["error"] = error
    write_json(receipt_path, receipt)
    print(f"M16 paper comparison {receipt['status']} target={key} "
          f"pdf={output} receipt={receipt_path}")
    if not ok:
        print(f"TG_FAIL M16 primary paper comparison: {error}", file=sys.stderr)
    return ok


def run(args):
    mode = args.mode
    now = parse_now(args.now)
    state16_path, state6_path = Path(args.state16), Path(args.state6)
    state16, state6 = load_state(state16_path), load_state(state6_path)
    date = validate_session(state16, state6, now, mode, args.expected_date)

    output = Path(args.output) if args.output else Path(
        "reports/M16") / f"paper_trades_compare_{date}.pdf"
    receipt_path = Path(args.receipt) if args.receipt else Path(
        "reports/M16") / f"paper_compare_delivery_{date}.json"
    previous = read_receipt(receipt_path, date) if mode != "dry-run" else None
    if previous and previous.get("status") == "sent":
        print(f"SKIP: M16 primary already sent this session's report ({receipt_path})")
        return 0
    if previous and previous.get("status") == "sending":
        raise SkipReport(
            f"previous M16 primary send is uncertain ({receipt_path}); not blindly resending")

    revision = source_revision(args.source_revision)
    if mode == "dry-run":
        # A dry run must not require credentials, write a receipt, or send.
        count, recorded, funnel = render_report(
            state16, state6, output, revision, fno_universe=args.fno_universe)
        print(f"[DRY] {output} rows={count} recorded_only={recorded} "
              f"m6_entries={funnel.get('m6_entries', 0)} source={revision}")
        return 0

    # Check credentials before doing the relatively expensive PDF render.
    if not os.environ.get("M16_BOT_TOKEN", "").strip() or not os.environ.get(
            "M16_CHAT_ID", "").strip():
        raise ValueError(
            "Configure M16_BOT_TOKEN and M16_CHAT_ID; the M16 primary report was not sent")

    count, recorded, funnel = render_report(
        state16, state6, output, revision, fno_universe=args.fno_universe)
    receipt = {
        "date": date,
        "report": "M16/M6 paper-trade comparison",
        "destination": DESTINATION,
        "status": "sending",
        "source_revision": revision,
        "state16_sha256": file_sha256(state16_path),
        "state6_sha256": file_sha256(state6_path),
        "pdf": str(output),
        "pdf_sha256": file_sha256(output),
        "attempt": int((previous or {}).get("attempt", 0)) + 1,
        "updated_at": now.isoformat(),
        "rows": count,
        "recorded_only": recorded,
        "m6_entries": funnel.get("m6_entries", 0),
    }
    return 0 if deliver_pdf(output, receipt_path, receipt, now) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state16", default="state16.json")
    parser.add_argument("--state6", default="state6.json")
    parser.add_argument("--output", default=None)
    parser.add_argument("--receipt", default=None)
    parser.add_argument("--mode", choices=["auto", "manual", "dry-run"], default="auto")
    parser.add_argument("--expected-date", default=None,
                        help="test/recovery override; it still must equal the current IST date")
    parser.add_argument("--now", default=None,
                        help="ISO timestamp for deterministic offline tests")
    parser.add_argument("--source-revision", default=None)
    parser.add_argument("--fno-universe", default=str(paper.DEFAULT_FNO_UNIVERSE),
                        help="CSV containing the explicit F&O eligibility universe")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except SkipReport as exc:
        print(f"SKIP: {exc}")
        return 0 if args.mode == "auto" else 2
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
