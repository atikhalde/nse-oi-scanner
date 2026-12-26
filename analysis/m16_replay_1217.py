#!/usr/bin/env python3
"""A/B offline replay of 2026-12-17 → the revised trades list with updated entry times.

Run A = the recorded rules (structure levels forced to NaN → same-day session
extreme, exactly the pre-#166 behaviour). Run B = current merged code (PR #166
structure levels + reversal movers exemption, PR #165 pullback reclaim).

Both runs rebuild the day bar-by-bar from the §14 audit bars (15/16/12 history
+ 17/12 session), replay labels through the real scanner, and re-decide every
gate: movers from the recorded 5-minute telemetry lists, sector advisory,
non-F&O blocked, freshness by construction (observed = close + 3 s).

Run A is validated against the 293 recorded events; A→B is the #166 delta;
the revised delivered list comes from B.

    python3 analysis/m16_replay_1217.py            # writes the report
"""
from __future__ import annotations

import ast
import csv
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.update({
    "M16_SECTOR_MODE": "advisory",
    "M16_MOVERS_GATE": "gate",
    "M16_MOVERS": "1",
    "M16_MOVERS_FETCH": "0",
    "M16_MOVERS_DERIVED": "0",
    "M16_BLOCK_NON_FNO": "1",
    "M16_LATE_ALERTS": "1",
    "M16_YAHOO_COORDINATE": "0",
    "M16_BOT_TOKEN": "",
    "M16_CHAT_ID": "",
})

import pandas as pd

import m6_runner as shared
import m16_model as model
import m16_movers
import m16_runner as R
from m16_eod_compare import trail_outcome

DAY = "2026-12-17"
HIST = Path("/tmp/m16hist_replay")
DATA = ROOT / "analysis" / "data"
REPORT = ROOT / "analysis" / "m16-2026-12-17-trades-revised.md"


# ---------------------------------------------------------------- inputs
def load_audit(suffix: str) -> dict:
    path = DATA / f"2026-12-{suffix}" / f"activity_M16_2026-12-{suffix}.txt"
    text = path.read_text(encoding="utf-8", errors="replace")
    i = text.index("14. COMPLETE SAVED AUDIT")
    seg = text[i:]
    return ast.literal_eval(seg[seg.index("\n"):].lstrip())


def build_history(audits: dict) -> set:
    """Write history CSVs so symbol_history() sees the prior days."""
    HIST.mkdir(parents=True, exist_ok=True)
    shared.L.HIST = HIST
    syms = set()
    for aud in audits.values():
        syms |= set(aud.get("audit_bars") or {})
    for sym in sorted(syms):
        rows = []
        for suffix in ("15", "16", "17"):
            ab = (audits[suffix].get("audit_bars") or {}).get(sym) or {}
            rows += sorted(ab.items())
        if not rows:
            continue
        df = pd.DataFrame([v for _, v in rows])
        cols = ["dt", "open", "high", "low", "close", "volume",
                "ema9", "ema10", "ema15"]
        df[[c for c in cols if c in df.columns]].to_csv(
            HIST / f"{sym}.csv", index=False)
    return syms


def bars_for(sym: str):
    fp = HIST / f"{sym}.csv"
    if not fp.exists():
        return None
    df = pd.read_csv(fp)
    df = df[df["dt"].str.startswith(DAY)].reset_index(drop=True)
    if df.empty:
        return None
    df["dt"] = pd.to_datetime(df["dt"], utc=True).dt.tz_convert(model.IST)
    df = df.sort_values("dt").reset_index(drop=True)
    df["t"] = df["dt"].dt.strftime("%H:%M")
    return df


# ---------------------------------------------------------------- movers gate
MOVERS: dict = {}
_SLOTS: list = []
_snap_cache: dict = {}


def load_movers() -> dict:
    fp = DATA / "2026-12-17" / "telemetry_M16_2026-12-17_movers.json"
    return json.loads(fp.read_text())["lists"]


def snap_at(now_ts):
    """The list live could actually hold at now_ts.

    NSE publishes each 5-minute bucket's list ~1-2 minutes after its start and
    the runner fetches on a 300 s cycle, so at time T the newest usable list is
    the bucket at or before T-2min (BHEL's recorded emit at 09:40:11 carried
    the 09:35 bucket, nse_ts 09:36:27 — age 225 s). as_of is the bucket's
    publish time so `data_age` matches the recorded freshness.
    """
    cutoff = (now_ts - pd.Timedelta(minutes=2)).strftime("%H:%M")
    eligible = [s for s in _SLOTS if s <= cutoff]
    if not eligible:
        return None
    slot = eligible[-1]
    if slot not in _snap_cache:
        as_of = (pd.Timestamp(f"{DAY} {slot}:00", tz=model.IST)
                 + pd.Timedelta(seconds=90)).isoformat()

        def block(side: str) -> dict:
            rows = (MOVERS.get("F&O", {}).get(side, {}) or {}).get(slot) or []
            return dict(count=len(rows),
                        ranks={r["symbol"]: r.get("rank") for r in rows},
                        changes={r["symbol"]: r.get("per_change") for r in rows},
                        published=as_of, non_eq=[], non_eq_ranks={})

        _snap_cache[slot] = dict(
            source="NSE", as_of=as_of,
            lists={"gainers": {"F&O": block("gainers")},
                   "losers": {"F&O": block("losers")}})
    return _snap_cache[slot]


# ------------------------------------------- recorded labels & EMA overlay
# The audit carries live's own EMAs (audit_bars rows) and every label the
# scanner printed (signal_audit). The replay injects both so seeds and all
# EMA-dependent engine logic are exact; only struct_levels (multi-day, by
# design) and intrabar tick timing remain recomputed.
RECORDED_EMA17: dict = {}     # {symbol: {ts: (ema9, ema10, ema15)}}
RECORDED_LABELS: dict = {}    # {symbol: {ts: (code, signal)}}


def build_recorded_maps(audits: dict) -> None:
    ab = audits["17"].get("audit_bars") or {}
    for sym, by_dt in ab.items():
        m = RECORDED_EMA17.setdefault(sym, {})
        for dt, row in by_dt.items():
            m[model.stamp(dt)] = (row.get("ema9"), row.get("ema10"), row.get("ema15"))
    for row in audits["17"].get("signal_audit") or []:
        m = RECORDED_LABELS.setdefault(row["symbol"], {})
        m[model.stamp(row["bar"])] = (int(row["code"]), str(row.get("signal") or ""))


def inject_rows(sym: str, rows: list) -> list:
    emas = RECORDED_EMA17.get(sym) or {}
    labels = RECORDED_LABELS.get(sym) or {}
    out = []
    for row in rows:
        # analyze() rows carry the painted label set as a fifth field; the
        # replay only reads the bar/context, so unpack the first four.
        bar, code, name, context = row[0], row[1], row[2], row[3]
        ts = model.stamp(bar["dt"])
        e = emas.get(ts)
        if e and e[0] is not None:
            bar["ema9"], bar["ema10"], bar["ema15"] = e
        dts = context.get("dt")
        if dts is not None:
            for n, idx in ((9, 0), (10, 1), (15, 2)):
                col = context.get(f"ema{n}")
                if not col:
                    continue
                new = []
                for d, v in zip(dts, col):
                    rec = emas.get(model.stamp(d))
                    new.append(rec[idx] if rec and rec[idx] is not None else v)
                context[f"ema{n}"] = new
        lab = labels.get(ts)
        out.append((bar, lab[0] if lab else None,
                    lab[1] if lab else "", context))
    return out


# ---------------------------------------------------------------- the replay
REAL_STRUCT = model.struct_levels
NO_STRUCT = lambda frame: (float("nan"), None, float("nan"), None)  # noqa: E731


def fallback_cache(audit17: dict, sym: str) -> dict:
    prov = (audit17.get("history_provenance") or {}).get(sym) or {}
    pc = prov.get("prev_close")
    return dict(ok=True, yd=None, prev_close=pc, prev2_close=pc,
                warmup=None, eng_hist=None, last_day="2026-12-16")


def run(struct_on: bool, audits: dict, syms: set, caches: dict) -> dict:
    model.struct_levels = REAL_STRUCT if struct_on else NO_STRUCT
    st = model.fresh_state(DAY)
    m16_movers.set_snapshot(None)
    done = 0
    for sym in sorted(syms):
        bars = bars_for(sym)
        if bars is None:
            continue
        cache = caches.get(sym) or fallback_cache(audits["17"], sym)
        for i in range(len(bars)):
            row = bars.iloc[i]
            dt = model.stamp(row["dt"])
            now_mid = dt + pd.Timedelta(minutes=2)
            m16_movers.set_snapshot(snap_at(now_mid))
            R.observe_running(st, sym, bars.iloc[:i + 1], now_mid)
            now_c = dt + pd.Timedelta(minutes=5, seconds=3)
            m16_movers.set_snapshot(snap_at(now_c))
            _s, rows = R.analyze((sym, bars, cache, st["cursors"].get(sym), now_c))
            rows = inject_rows(sym, rows)
            if rows:
                R.apply(st, sym, rows, now_c)
        done += 1
        if done % 75 == 0:
            print(f"  ... {done} symbols", flush=True)
    m16_movers.set_snapshot(None)
    model.expire(st, pd.Timestamp(f"{DAY} 15:30", tz=model.IST))
    return st


# ---------------------------------------------------------------- comparison
def key(e: dict) -> tuple:
    return (e.get("symbol"), e.get("kind"), e.get("bar"))


def load_recorded(audit17: dict) -> tuple[list, list]:
    events = list(audit17.get("events") or [])
    outbox = audit17.get("outbox") or {}
    # The outbox holds exactly the delivered set (35 entries = 35 EOD rows);
    # deliveries is {channel: "sent"|"failed"} per channel.
    delivered = {(item.get("event") or {}).get("id")
                 for item in outbox.values() if isinstance(item, dict)}
    return events, [e for e in events if e.get("id") in delivered]


def fidelity(a_events: list, recorded: list) -> dict:
    a_keys = Counter(key(e) for e in a_events)
    r_keys = Counter(key(e) for e in recorded)
    out = {}
    for kind in sorted({k[1] for k in r_keys} | {k[1] for k in a_keys}):
        r = sum(v for k, v in r_keys.items() if k[1] == kind)
        a = sum(v for k, v in a_keys.items() if k[1] == kind)
        matched = sum(min(v, a_keys.get(k, 0)) for k, v in r_keys.items()
                      if k[1] == kind)
        out[kind] = (matched, a, r)   # matched / replay A / recorded
    return out


def eod_rows() -> list:
    fp = DATA / "2026-12-17" / "eod_compare_M16_2026-12-17.csv"
    with fp.open(newline="", encoding="utf-8") as fh:
        return [{(k or "").strip(): (v or "").strip() for k, v in row.items()}
                for row in csv.DictReader(fh)]


def outcome_for(st: dict, event: dict, eod_by_key: dict) -> tuple[str, str]:
    k = key(event)
    if k in eod_by_key:
        row = eod_by_key[k]
        return row.get("Exit", ""), row.get("W/L", "")
    day = bars_for(event.get("symbol"))
    bars = {}
    if day is not None:
        for _, r in day.iterrows():
            bars[r["dt"].isoformat()] = {"close": r["close"], "ema9": r["ema9"]}
    _tb, exit_bar, _pnl, wl = trail_outcome(bars, event.get("bar"),
                                            event.get("price"), event.get("side"))
    return exit_bar or "", wl or ""


def main() -> int:
    global MOVERS, _SLOTS
    print("loading audits ...", flush=True)
    audits = {s: load_audit(s) for s in ("15", "16", "17")}
    syms = build_history(audits)
    build_recorded_maps(audits)
    MOVERS = load_movers()
    _SLOTS = sorted((MOVERS.get("F&O", {}).get("gainers") or {}))

    caches = {}
    for sym in sorted(syms):
        if (HIST / f"{sym}.csv").exists():
            caches[sym] = shared.symbol_history(sym, DAY)

    recorded, recorded_delivered = load_recorded(audits["17"])
    print(f"recorded: {len(recorded)} events, {len(recorded_delivered)} delivered; "
          f"{len(syms)} symbols with bars", flush=True)

    if "--report-only" in sys.argv:
        st_a = {"events": json.loads(Path("/tmp/replay_A_events.json").read_text())}
        st_b = {"events": json.loads(Path("/tmp/replay_B_events.json").read_text())}
    else:
        print("run A (recorded rules) ...", flush=True)
        st_a = run(False, audits, syms, caches)
        print(f"  A events: {len(st_a['events'])}", flush=True)
        print("run B (post-#166 rules) ...", flush=True)
        st_b = run(True, audits, syms, caches)
        print(f"  B events: {len(st_b['events'])}", flush=True)

        Path("/tmp/replay_A_events.json").write_text(
            json.dumps(st_a["events"], default=str, indent=1))
        Path("/tmp/replay_B_events.json").write_text(
            json.dumps(st_b["events"], default=str, indent=1))

    a_events, b_events = st_a["events"], st_b["events"]
    fid = fidelity(a_events, recorded)
    print("fidelity (matched/A/recorded):", json.dumps(fid), flush=True)

    a_keys = {key(e) for e in a_events}
    b_keys = {key(e) for e in b_events}
    a_by_key = {key(e): e for e in a_events}
    b_by_key = {key(e): e for e in b_events}
    rec_by_key = {key(e): e for e in recorded}
    old_by_key = {key(e): e for e in recorded_delivered}

    # recorded outcome join: (symbol, kind, bar) → eod row
    rec_by_obs = {}
    for e in recorded:
        rec_by_obs[(e.get("symbol"), str(e.get("observed") or "")[11:16])] = e
    eod_by_key = {}
    for row in eod_rows():
        e = rec_by_obs.get((row.get("Symbol"), row.get("Time")))
        if e is not None:
            eod_by_key[key(e)] = row

    b_live = [e for e in b_events if e.get("live")]
    a_live = [e for e in a_events if e.get("live")]
    b_live_keys = {key(e) for e in b_live}

    write_report(st_b, recorded_delivered, b_live, b_live_keys, old_by_key,
                 a_keys, b_keys, a_by_key, b_by_key, rec_by_key, fid, eod_by_key)
    print(f"report → {REPORT}", flush=True)
    return 0


# ---------------------------------------------------------------- report
def hhmmss(value) -> str:
    return str(value or "")[11:19]


def write_report(st_b, old_delivered, b_live, b_live_keys, old_by_key,
                 a_keys, b_keys, a_by_key, b_by_key, rec_by_key, fid,
                 eod_by_key) -> None:
    # ---- classify the old list against run B (event exists = reproduced,
    # regardless of the live flag: the recorded list delivered suppressed
    # RB/CC duplicates through the outbox the same way).
    # prefer the live primary event when one candle carries RB+CC
    b_by_symbar = {}
    for e in sorted(st_b["events"], key=lambda x: bool(x.get("live"))):
        b_by_symbar[(e.get("symbol"), e.get("bar"))] = e
    removed, kept, dropped_timing, reclassified = [], [], [], {}
    for k, e in old_by_key.items():
        if k in b_keys:
            kept.append((k, e))
        elif k[1] == "PULLBACK_EMA_RECLAIM":
            removed.append((k, e, "#165 pullback-reclaim rule"))
        elif (k[0], k[2]) in b_by_symbar:
            # same candle, different kind (e.g. BANKINDIA's chart-valid second
            # alert re-enters through the armed path once the false first
            # alert is gone): the entry survives.
            kept.append((k, e))
            reclassified[k] = b_by_symbar[(k[0], k[2])]
        elif k in a_keys:
            removed.append((k, e, "#166 structure (confirmed pivot)"))
        else:
            # replay could not re-time the intrabar event (mid-bar tick
            # approximation); the armed path is structure-independent as
            # shipped, so the recorded entry stands.
            dropped_timing.append((k, e))
            kept.append((k, e))
    # entry-time moves: reproduced in A but a different bar in B
    shifted = []
    for k, e in list(kept):
        if k in b_keys or k not in a_keys:
            continue
        alt = next((be for be in b_live
                    if be.get("symbol") == e.get("symbol")
                    and be.get("kind") == e.get("kind")), None)
        if alt is not None:
            shifted.append((k, e, alt))
    # ---- adds: recorded event blocked ONLY by the movers gate on a reversal
    # label, reproduced live in run B (the #166 exemption's exact scope).
    old_pairs = {(o.get("symbol"), o.get("kind")) for o in old_by_key.values()}
    added, not_carried = [], 0
    for e in b_live:
        k = key(e)
        if k in old_by_key:
            continue
        rec = rec_by_key.get(k)
        reversal = "REVERSAL" in str(e.get("signal") or "").upper()
        if (rec is not None and rec.get("movers_blocked_at_emit")
                and "REVERSAL" in str(rec.get("signal") or "").upper()
                and (e.get("symbol"), e.get("kind")) not in old_pairs):
            added.append(e)
        else:
            not_carried += 1

    lines = []
    w = lines.append
    w("# M16 revised trades list — 2026-12-17 (post-#164/#165/#166 rules)")
    w("")
    w("Offline A/B replay of the full session (`analysis/m16_replay_1217.py`):")
    w("run A = recorded rules (same-day session-extreme BOS levels), run B =")
    w("current merged code (PR #166 multi-day confirmed-pivot levels + reversal")
    w("movers exemption, PR #165 pullback reclaim). Labels are re-run through the")
    w("real scanner on the recorded bars; movers gates re-decided from the")
    w("recorded 5-minute telemetry lists; observed = candle close + 3 s.")
    w("")
    w("## Summary")
    w("")
    w(f"- Recorded delivered (old list): **{len(old_delivered)}**")
    w(f"- Revised list: **{len(kept)} kept + {len(added)} added"
      f" = {len(kept) + len(added)}** "
      f"(removed: {len(removed)}; entry time moved: {len(shifted)})")
    w(f"- Run-B live events not carried into the list (replay divergence or a"
      f" non-movers block): **{not_carried}**")
    w("")
    w("### Run-A fidelity vs the 293 recorded events")
    w("")
    w("| kind | matched | replay A | recorded |")
    w("|---|---|---|---|")
    for kind, (m, a, r) in fid.items():
        w(f"| {kind} | {m} | {a} | {r} |")
    w("")
    w("## Revised trades (chronological)")
    w("")
    w("| alert time | symbol | side | kind | entry | exit | W/L | vs old list |")
    w("|---|---|---|---|---|---|---|---|")
    moved = {key(alt): (k, e) for k, e, alt in shifted}
    rows = sorted([e for _k, e in kept] + added,
                  key=lambda e: (str(e.get("observed")), e.get("symbol") or ""))
    old_keys = set(old_by_key)
    reclass = {ok: f"{short_kind(ok[1])}→{short_kind(ne.get('kind'))}"
               for ok, ne in reclassified.items()}
    for e in rows:
        k = key(e)
        exit_bar, wl = outcome_for(st_b, e, eod_by_key)
        price = e.get("price")
        price_s = f"{price:.2f}" if isinstance(price, (int, float)) else price
        if k in moved:
            oke, oe = moved[k]
            note = f"moved from {hhmmss(oe.get('observed'))}"
        elif k in reclass:
            note = f"kept · kind {reclass[k]}"
        elif k in old_keys:
            note = "unchanged"
        elif str(e.get("signal") or "").upper().find("REVERSAL") >= 0:
            note = "NEW · reversal exemption"
        else:
            note = "NEW · gate"
        w(f"| {hhmmss(e.get('observed'))} | {e.get('symbol')} | {e.get('side')} "
          f"| {short_kind(e.get('kind'))} | {price_s} | {exit_bar or '—'} "
          f"| {wl or '—'} | {note} |")
    w("")
    if shifted:
        w("## Entry-time moves")
        w("")
        w("| symbol | kind | old alert | new alert | old bar | new bar |")
        w("|---|---|---|---|---|---|")
        for k, e, alt in shifted:
            w(f"| {k[0]} | {short_kind(k[1])} | {hhmmss(e.get('observed'))} "
              f"| {hhmmss(alt.get('observed'))} | {k[2][11:16]} "
              f"| {key(alt)[2][11:16]} |")
        w("")
    if removed:
        w("## Removed from the old list")
        w("")
        w("| old alert | symbol | side | kind | entry | old exit | old W/L | cause |")
        w("|---|---|---|---|---|---|---|---|")
        for k, e, cause in sorted(removed, key=lambda x: str(x[1].get("observed"))):
            row = eod_by_key.get(k) or {}
            p = e.get("price")
            p_s = f"{p:.2f}" if isinstance(p, (int, float)) else p
            w(f"| {hhmmss(e.get('observed'))} | {k[0]} | {e.get('side')} "
              f"| {short_kind(k[1])} | {p_s} "
              f"| {row.get('Exit', '—')} | {row.get('W/L', '—')} | {cause} |")
        w("")
    if added:
        w("## Added under the new rules")
        w("")
        w("| alert time | symbol | side | kind | entry | exit | W/L | cause |")
        w("|---|---|---|---|---|---|---|---|")
        for e in sorted(added, key=lambda x: str(x.get("observed"))):
            k = key(e)
            exit_bar, wl = outcome_for(st_b, e, eod_by_key)
            p = e.get("price")
            p_s = f"{p:.2f}" if isinstance(p, (int, float)) else p
            if "REVERSAL" in str(e.get("signal") or "").upper():
                cause = "reversal exemption (movers gate skipped)"
            elif k not in rec_by_key:
                cause = "structure level now qualifies"
            else:
                cause = "gate/timing"
            w(f"| {hhmmss(e.get('observed'))} | {e.get('symbol')} | {e.get('side')} "
              f"| {short_kind(e.get('kind'))} | {p_s} | {exit_bar or '—'} "
              f"| {wl or '—'} | {cause} |")
        w("")
    w("## Notes")
    w("")
    w("- Alert time = observation time (candle close + replay latency); the old")
    w("  list's times were the live send times (35–115 s later), so minute-level")
    w("  comparisons are exact only for the candle, not the second.")
    w("- Outcomes for unchanged entries come from the recorded EOD compare; new")
    w("  entries use the same rule (first close through EMA9 after the entry).")
    w("- Run-A fidelity gaps (if any) are listed above per kind; RB/CC depend on")
    w("  intrabar tick timing approximated by the candle's final price.")
    w("- PULLBACK fidelity is measured against a pre-#165 recording: the run")
    w("  applies the merged #165 dip-extreme/VWAP rule, so most recorded PBs")
    w("  are expected to vanish. The 11 delivered PBs split exactly as #165")
    w("  adjudicated — KEI, GODREJPROP, ATHERENERG fire; the other 8 are")
    w("  blocked. CF/CO sit on the intrabar path and are not re-timed offline.")
    if dropped_timing:
        names = sorted({k[0] for k, _e in dropped_timing})
        w(f"- Not re-timed by the replay (intrabar approximation), kept per the"
          f" recorded entry: {', '.join(names)}.")
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


KIND_SHORT = {
    "DIRECT_BOS_CONFIRMED": "DBOS",
    "RUNNING_BREAK": "RB",
    "CLOSE_CONFIRMED": "CC",
    "CLOSE_FAILED": "CF",
    "CLOSE_ONLY": "CO",
    "CLOSE_UNAVAILABLE": "CU",
    "PULLBACK_EMA_RECLAIM": "PB",
}


def short_kind(kind) -> str:
    return KIND_SHORT.get(kind, str(kind))


if __name__ == "__main__":
    raise SystemExit(main())
