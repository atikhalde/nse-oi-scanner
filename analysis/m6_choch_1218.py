#!/usr/bin/env python3
"""How many stocks fire a CHoCH entry alert on 2026-12-18? (gap-guarded rerun)

Rebuilds the offline backtest from the saved M16 activity audits:

  bars   = audit_bars of reports/M16/activity_M16_2026-12-{14..18}.txt joined
           per symbol (the same 5 sessions the reference chart shows);
  seeds  = signal_audit rows of the 12-18 file (every engine signal, 90/290
           previews included; code < 200 -> BUY, >= 200 -> SELL);
  funnel = non-F&O drop -> m6_choch.check (structure + EMA9/EMA15/VWAP/ORH15,
           with the frame-integrity gap guard) -> pre-09:26 drop -> alert.

Three runs are printed:

  1. replication  — 2-day frames, guard OFF: reproduces the pre-loss backtest
                    exactly (345 seeds -> 111 non-F&O -> 201 no_event -> 33
                    ok -> 8 pre-09:26 -> 25 alerts) and proves this port is
                    the same code that produced that list;
  2. deliverable  — full 5-session frames, guard ON: the gap-corrupted seeds
                    (truncated previous session or missing 5-min bar) are
                    stage=gap and never evaluated — this is the answer;
  3. cross-check  — 2-day frames, guard ON: must agree with run 2 (it does:
                    22 alerts under both conventions).

Run: python analysis/m6_choch_1218.py
"""
import ast
import json
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
# mirrors m6_runner.CHOCH_MIN_TIME/MAX_TIME: entry window 09:40..11:35,
# both boundaries inclusive (09:40 = SUNPHARMA reference seed; 11:35 = last
# allowed entry bar).
CHOCH_MIN_TIME = "09:40"
CHOCH_MAX_TIME = "11:35"
sys.path.insert(0, str(ROOT))

import m6_choch as C            # noqa: E402
import live_runner as L         # noqa: E402

DAYS = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
DAY = "2026-12-18"
HEADER = "14. COMPLETE SAVED AUDIT"


def _match(text: str, start: int, open_ch: str, close_ch: str) -> str:
    """Quote-aware bracket matcher over a Python-repr literal.

    `start` points AT the opening bracket, which the scan pushes itself, so
    the stack begins empty and empties again on the matching close.
    """
    stack = []
    i = start
    in_str = None
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == in_str:
                in_str = None
        elif ch in "'\"":
            in_str = ch
        elif ch in "{[(":
            stack.append({"{": "}", "[": "]", "(": ")"}[ch])
        elif ch in "})]":
            if ch != stack[-1]:
                raise ValueError(f"bracket mismatch at {i}: {ch} vs {stack[-1]}")
            stack.pop()
            if not stack:
                return text[start:i + 1]
        i += 1
    raise ValueError("unterminated literal")


def load_audit(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    h = text.rindex(HEADER)
    out = {}
    for key, op, cl in (("audit_bars", "{", "}"), ("signal_audit", "[", "]")):
        anchor = f"'{key}': {op}"
        i = text.index(anchor, h)
        j = i + len(f"'{key}': ")
        out[key] = ast.literal_eval(_match(text, j, op, cl))
    return out


def _next_bar(t):
    total = int(t[:2]) * 60 + int(t[3:5]) + 5
    return f"{total // 60:02d}:{total % 60:02d}"


def run(frames, seeds, universe, *, two_day, gap, label, gate=True,
        grace=False):
    funnel, alerts, detail = Counter(), [], []
    real_frame_complete = C.frame_complete
    if not gap:
        C.frame_complete = lambda *a, **k: (True, "")
    try:
        for row in seeds:
            sym, code, name = row["symbol"], int(row["code"]), row["signal"]
            etime = row["bar"][11:16]
            side = "BUY" if code < 200 else "SELL"
            if sym not in universe:
                funnel["non_fno"] += 1
                continue
            funnel["fno"] += 1
            if gate and (etime < CHOCH_MIN_TIME or etime > CHOCH_MAX_TIME):
                funnel["gated"] += 1
                continue
            if sym not in frames:
                funnel["no_bars"] += 1
                continue
            frame = (pd.DataFrame(frames[sym])
                     .drop_duplicates("dt").sort_values("dt")
                     .reset_index(drop=True))
            frame["dt"] = pd.to_datetime(frame["dt"], utc=True)
            if two_day:
                dates = frame["dt"].dt.strftime("%Y-%m-%d")
                keep = sorted(dates.unique())[-2:]
                frame = frame[dates.isin(keep)].reset_index(drop=True)
            v = C.check(side, etime, frame, DAY)
            if grace and v["stage"] == C.STAGE_NO_EVENT:
                # One-bar seed grace, mirroring m6_runner._choch_symbol: the
                # scanner labels the last closed candle, so the seed can sit
                # one bar before the structure completes (ZYDUSLIFE 12-17:
                # seed 10:10, CHoCH 10:15). The alert moves to the event bar.
                et2 = _next_bar(etime)
                if (et2 <= "15:25"
                        and (not gate or CHOCH_MIN_TIME <= et2 <= CHOCH_MAX_TIME)):
                    v2 = C.check(side, et2, frame, DAY)
                    if v2["stage"] != C.STAGE_NO_EVENT:
                        v, etime = v2, et2
            if v["stage"] == C.STAGE_NO_EVENT:
                funnel["no_event"] += 1
                continue
            if v["stage"] == C.STAGE_GAP:
                funnel["gap"] += 1
                detail.append(("GAP", sym, etime, side, name, "", v["why"]))
                continue
            if v["stage"] == C.STAGE_FILTERS:
                funnel["filters"] += 1
                detail.append(("FILTER", sym, etime, side, name, "", v["why"]))
                continue
            funnel["ok"] += 1
            if etime < "09:26":
                funnel["pre_window"] += 1
                detail.append(("PRE", sym, etime, side, name,
                               f"{v['event']['level']:.2f}", "before 09:26"))
                continue
            funnel["alert"] += 1
            alerts.append((etime, side, sym, name,
                           float(v["event"]["level"]), v["event"]["tag"],
                           round(v["ema9"], 2), round(v["ema15"], 2),
                           round(v["vwap"], 2), round(v["orh15"], 2)))
            detail.append(("ALERT", sym, etime, side, name,
                           f"{v['event']['level']:.2f}", "pass"))
    finally:
        C.frame_complete = real_frame_complete

    print(f"\n=== {label}")
    print("FUNNEL:", dict(funnel))
    print(f"ALERTS ({len(alerts)}):")
    print(f"{'time':>5} {'side':4} {'symbol':14} {'signal':16} {'level':>9} "
          f"{'tag':5} {'ema9':>9} {'ema15':>9} {'vwap':>9} {'orh15':>9}")
    for t, side, sym, name, lvl, tag, e9, e15, vw, oh in sorted(alerts):
        print(f"{t:>5} {side:4} {sym:14} {name:16} {lvl:9.2f} {tag:5} "
              f"{e9:9.2f} {e15:9.2f} {vw:9.2f} {oh:9.2f}")
    if any(k != "ALERT" for k, *_ in detail):
        print("NON-ALERT event rows:")
        for kind, sym, etime, side, name, lvl, why in detail:
            if kind != "ALERT":
                print(f"  {kind:6} {etime} {side:4} {sym:14} {name:16} "
                      f"{lvl:>9}  {why}")
    buys = sum(1 for a in alerts if a[1] == "BUY")
    print(f"TOTAL {len(alerts)} alerts · BUY {buys} / SELL {len(alerts) - buys} · "
          f"distinct stocks {len({a[2] for a in alerts})}")
    return alerts


def load_dhan_overlay():
    """{symbol: {dt_iso: bar}} from analysis/data/dhan/dhan_bars_*.json.

    Broker (Dhan) bars fetched by analysis/fetch_dhan_bars.py — the same
    broker the charts use. No files -> {} (recorded Yahoo bars, as-is).
    """
    out = {}
    d = ROOT / "analysis" / "data" / "dhan"
    if not d.is_dir():
        return out
    for fp in sorted(d.glob("dhan_bars_*.json")):
        data = json.loads(fp.read_text(encoding="utf-8"))
        for sym, bars in data.items():
            slot = out.setdefault(sym, {})
            for b in bars:
                slot[b["dt"]] = b
    return out


def _dt_key(v):
    """Match key for dt values whether they are strings or timestamps."""
    return str(v).replace(" ", "T")


def apply_overlay(frames, overlay):
    """Overlay broker bars on the recorded frames.

    Same (symbol, dt): OHLCV replaced (recorded rows keep ema/struct fields).
    Broker bars the recording lacks: appended (fills feed holes the gap
    guard would otherwise reject). Returns frames unchanged when overlay is
    empty, so the replication run stays byte-faithful to the record.
    """
    if not overlay:
        return frames, 0, 0
    out = dict(frames)
    replaced = appended = 0
    for sym, bars in overlay.items():
        rows = list(out.get(sym, ()))
        by_dt = {_dt_key(r["dt"]): i for i, r in enumerate(rows)}
        for dt, b in bars.items():
            i = by_dt.get(_dt_key(dt))
            if i is None:
                rows.append({"dt": dt, "open": b["open"], "high": b["high"],
                             "low": b["low"], "close": b["close"],
                             "volume": b.get("volume", 0)})
                appended += 1
            else:
                r = rows[i]
                if any(r.get(k) != b[k] for k in ("open", "high", "low", "close")):
                    replaced += 1
                rows[i] = {**r, "open": b["open"], "high": b["high"],
                           "low": b["low"], "close": b["close"],
                           "volume": b.get("volume", r.get("volume", 0))}
        out[sym] = rows
    return out, replaced, appended


def main():
    frames, seeds = {}, []
    for day in DAYS:
        fp = ROOT / "analysis" / "data" / day / f"activity_M16_{day}.txt"
        audit = load_audit(fp)
        for sym, bars in audit["audit_bars"].items():
            rows = [{"dt": pd.to_datetime(t, utc=True), **v}
                    for t, v in bars.items()]
            frames.setdefault(sym, []).extend(rows)
        if day == DAY:
            seeds = audit["signal_audit"]
        print(f"{day}: {len(audit['audit_bars'])} symbols with bars · "
              f"{len(audit['signal_audit'])} signal rows")

    universe = set(L.SYMS)
    print(f"M6 F&O universe: {len(universe)} symbols · seeds({DAY}): {len(seeds)}")

    # Broker overlay: sessions recorded from Yahoo bars are corrected with the
    # Dhan bars the charts use (analysis/fetch_dhan_bars.py output). The
    # replication run stays on the record — it must reproduce what the live
    # system actually fired — only the answer runs see broker bars.
    overlay = load_dhan_overlay()
    frames_broker, rep, add = apply_overlay(frames, overlay)
    if overlay:
        print(f"broker overlay active: {len(overlay)} symbols, {rep} bars "
              f"corrected, {add} filled")
    note = " · broker bars" if overlay else ""

    run(frames, seeds, universe, two_day=True, gap=False, gate=False,
        label="replication — 2-day frames, gap guard OFF (pre-loss semantics)")
    run(frames_broker, seeds, universe, two_day=False, gap=True, grace=True,
        label=f"DELIVERABLE — full 5-session frames, gap guard ON{note}")
    run(frames_broker, seeds, universe, two_day=True, gap=True, grace=True,
        label=f"cross-check — 2-day frames, gap guard ON{note}")


if __name__ == "__main__":
    main()
