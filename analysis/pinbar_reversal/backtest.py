#!/usr/bin/env python3
"""Backtest the 5-minute bullish-pin-bar -> EMA9/EMA15/VWAP reclaim entry.

Rule (as specified):
  Setup candle i: a bullish pin bar (hammer-shaped rejection wick) whose close
  is below EMA9, EMA15 AND anchored session VWAP (strict mode: its whole
  range/high is below all three).
  Confirmation candle i+1: close above EMA9, EMA15 AND anchored session VWAP.
  Entry: at the CLOSE of the confirmation ("reversal") candle, i+1.

Conventions (chosen to match Pine / TradingView, which the user's chart uses):
  * EMA9 / EMA15 are SMA-seeded EMA of close, alpha = 2/(length+1), the same
    definition as nse_scanner/ta.py `ema()` / Pine `ta.ema`.
  * VWAP is the anchored session VWAP (cumulative typical price * volume /
    cumulative volume from the 09:15 bar of the same trading date).
  * Each trading date is a fresh session: EMA state resets at 09:15. (Switch
    --continuous-ema to carry EMA state overnight; VWAP always resets.)
  * Partial/incomplete bars (volume == 0, or the final bar with a non-5m stamp)
    are dropped so a live snapshot never creates a phantom signal.

Data: CSV files with columns dt,open,high,low,close,volume (IST timestamps).
  * `analysis/pinbar_reversal/data/<SYMBOL>_<YYYY-MM-DD>.csv` (one session/file)
  * `data/history/<SYMBOL>.csv` (multi-session files from the repo bootstrap)
Both are accepted, so the same script can be pointed at the full 361-symbol
history cache when it is populated.

Usage:
  python analysis/pinbar_reversal/backtest.py --data analysis/pinbar_reversal/data
  python analysis/pinbar_reversal/backtest.py --data data/history --strict-below
  python analysis/pinbar_reversal/backtest.py --data ... --json-out results.json \
      --trades-out trades.csv --report report.md
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import costs  # noqa: E402  (repo's Jul-2026 NSE intraday cost + slippage model)


# --------------------------------------------------------------------------- #
# Data loading
# --------------------------------------------------------------------------- #
@dataclass
class Bar:
    dt: datetime
    o: float
    h: float
    l: float
    c: float
    v: float
    ema9: float | None = None
    ema15: float | None = None
    vwap: float | None = None
    vol_avg20: float | None = None
    idx: int = 0


def _parse_dt(s: str) -> datetime:
    s = s.strip().replace("Z", "+00:00")
    return datetime.fromisoformat(s)


def load_sessions(data_dir: Path, date_filter: str | None = None,
                  symbol_filter: str | None = None) -> dict[tuple[str, str], list[Bar]]:
    """Return {(symbol, YYYY-MM-DD): [Bar, ...]} from every CSV under data_dir."""
    sessions: dict[tuple[str, str], list[Bar]] = defaultdict(list)
    files = sorted(p for p in data_dir.rglob("*.csv") if p.is_file())
    for p in files:
        stem = p.stem
        parts = stem.split("_")
        # <SYM>_<YYYY-MM-DD>.csv -> explicit symbol + date
        if len(parts) >= 2 and len(parts[1]) == 10 and parts[1][4] == "-":
            sym, file_date = parts[0].upper(), parts[1]
        else:
            sym, file_date = stem.upper(), None
        if symbol_filter and sym != symbol_filter.upper():
            continue
        with p.open(newline="") as fh:
            for row in csv.DictReader(fh):
                try:
                    dt = _parse_dt(row["dt"])
                    o, h, l, c, v = (float(row[k]) for k in ("open", "high", "low", "close", "volume"))
                except (KeyError, TypeError, ValueError):
                    continue
                if not all(math.isfinite(x) for x in (o, h, l, c, v)):
                    continue
                if h < l or v < 0 or c <= 0:
                    continue
                # Drop 0-volume placeholder / partial bars; keep the last real bar only.
                if v == 0:
                    continue
                day = file_date or dt.strftime("%Y-%m-%d")
                if date_filter and day != date_filter:
                    continue
                sessions[(sym, day)].append(Bar(dt, o, h, l, c, v))
    for key in list(sessions):
        bars = sorted(sessions[key], key=lambda b: b.dt)
        # de-duplicate identical timestamps (keep last)
        dedup = []
        for b in bars:
            if dedup and dedup[-1].dt == b.dt:
                dedup[-1] = b
            else:
                dedup.append(b)
        # Drop a trailing partial bar (not on a 5-min boundary, e.g. 11:08:45).
        while dedup and (dedup[-1].dt.minute % 5 != 0 or dedup[-1].dt.second != 0):
            dedup.pop()
        if len(dedup) >= 15:
            sessions[key] = dedup
        else:
            del sessions[key]
    return dict(sorted(sessions.items()))


# --------------------------------------------------------------------------- #
# Indicators (Pine parity)
# --------------------------------------------------------------------------- #
def ema_sma_seed(values: list[float], length: int) -> list[float | None]:
    """Pine `ta.ema`: SMA of first `length` values, then alpha = 2/(len+1)."""
    out: list[float | None] = [None] * len(values)
    if len(values) < length:
        return out
    alpha = 2.0 / (length + 1.0)
    prev = sum(values[:length]) / length
    out[length - 1] = prev
    for i in range(length, len(values)):
        prev = alpha * values[i] + (1.0 - alpha) * prev
        out[i] = prev
    return out


def compute_indicators(bars: list[Bar], continuous_ema: bool = False,
                       prev_ema: tuple[float, float] | None = None) -> tuple[float, float] | None:
    closes = [b.c for b in bars]
    if continuous_ema and prev_ema is not None and len(bars) >= 1:
        a9, a15 = 2.0 / 10.0, 2.0 / 16.0
        e9, e15 = prev_ema
        for i, b in enumerate(bars):
            e9 = a9 * b.c + (1 - a9) * e9
            e15 = a15 * b.c + (1 - a15) * e15
            b.ema9, b.ema15 = e9, e15
    else:
        e9s, e15s = ema_sma_seed(closes, 9), ema_sma_seed(closes, 15)
        for i, b in enumerate(bars):
            b.ema9, b.ema15 = e9s[i], e15s[i]

    cum_pv = cum_v = 0.0
    for i, b in enumerate(bars):
        tp = (b.h + b.l + b.c) / 3.0
        cum_pv += tp * b.v
        cum_v += b.v
        b.vwap = cum_pv / cum_v if cum_v > 0 else sum((x.h + x.l + x.c) / 3 for x in bars[:i + 1]) / (i + 1)
        b.vol_avg20 = sum(x.v for x in bars[max(0, i - 20):i + 1]) / min(i + 1, 20)
        b.idx = i
    return (bars[-1].ema9, bars[-1].ema15) if bars[-1].ema9 and bars[-1].ema15 else None


# --------------------------------------------------------------------------- #
# Setup / entry rules
# --------------------------------------------------------------------------- #
@dataclass
class Config:
    wick_body: float = 2.0          # lower wick >= 2x real body
    wick_upper: float = 2.0         # lower wick >= 2x upper wick
    body_range: float = 0.35        # body <= 35% of total candle range
    close_pos: float = 0.60         # close in upper 40% of range
    min_range_pct: float = 0.0010   # range >= 0.10% of price
    strict_below: bool = False      # False: close below all 3; True: high below all 3
    require_bullish_entry: bool = False
    stop_mode: str = "pin_low"      # pin_low | entry_low | fixed_pct
    stop_pct: float = 0.0050        # for fixed_pct (0.5%)
    target_r: float = 2.0           # R-multiple target (0 = EOD only)
    square_off: str = "15:15"       # last exit time (HH:MM IST)
    costs: bool = True              # apply costs.py intraday cost + slippage
    continuous_ema: bool = False
    cooldown_bars: int = 0          # min bars between entries in same session


def pin_metrics(b: Bar) -> dict[str, float] | None:
    rng = b.h - b.l
    if rng <= 0:
        return None
    body = abs(b.c - b.o)
    low_wick = min(b.o, b.c) - b.l
    up_wick = b.h - max(b.o, b.c)
    return dict(range=rng, range_pct=rng / b.c, body=body,
                low_wick=low_wick, up_wick=up_wick,
                wick_body=low_wick / body if body > 0 else (99.0 if low_wick > 0 else 0.0),
                wick_upper=low_wick / up_wick if up_wick > 0 else (99.0 if low_wick > 0 else 0.0),
                body_range=body / rng,
                close_pos=(b.c - b.l) / rng)


def is_pin_bar(b: Bar, cfg: Config) -> tuple[bool, dict[str, float] | None]:
    m = pin_metrics(b)
    if m is None:
        return False, None
    ok = (m["range_pct"] >= cfg.min_range_pct
          and m["wick_body"] >= cfg.wick_body
          and m["wick_upper"] >= cfg.wick_upper
          and m["body_range"] <= cfg.body_range
          and m["close_pos"] >= cfg.close_pos)
    return ok, m


def below_all(b: Bar, cfg: Config) -> bool:
    if b.ema9 is None or b.ema15 is None or b.vwap is None:
        return False
    lvl = min(b.ema9, b.ema15, b.vwap)
    px = b.h if cfg.strict_below else b.c
    return px < lvl


def above_all(b: Bar) -> bool:
    if b.ema9 is None or b.ema15 is None or b.vwap is None:
        return False
    return b.c > max(b.ema9, b.ema15, b.vwap)


def cost_drag_pct(entry: float, stop_hit: bool) -> float:
    """Round-trip NSE intraday cost + slippage as % of entry (costs.py schedule).

    Assumes order value > Rs 66,667 so the Rs 20 brokerage cap is not binding
    (one lot of any F&O / liquid cash name). Conservative for small lots.
    """
    eq = costs.EQ
    buy = eq["brk_pct"] + eq["txn"] + eq["stamp_buy"] + eq["sebi"]
    sell = eq["brk_pct"] + eq["txn"] + eq["stt_sell"] + eq["sebi"]
    gst = eq["gst"] * (2 * eq["brk_pct"] + 2 * eq["txn"] + 2 * eq["sebi"])
    slip = costs.STOCK_SLIP["base"] + (costs.STOCK_SLIP["stop"] if stop_hit else costs.STOCK_SLIP["base"])
    return (buy + sell + gst + slip) * 100.0


# --------------------------------------------------------------------------- #
# Trade simulation
# --------------------------------------------------------------------------- #
@dataclass
class Trade:
    symbol: str
    date: str
    setup_time: str
    entry_time: str
    entry: float
    stop: float
    target: float | None
    risk: float
    exit_time: str
    exit: float
    exit_reason: str
    gross_pct: float
    net_pct: float
    r_multiple: float
    mfe_pct: float
    mae_pct: float
    hold_bars: int
    pin_wick_body: float
    pin_wick_upper: float
    pin_close_pos: float
    pin_range_pct: float
    entry_vs_vwap_pct: float
    entry_vs_ema9_pct: float
    entry_vs_ema15_pct: float
    vol_ratio: float
    setup_strict_below: bool
    bar_index: int


def _hhmm(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def simulate_session(symbol: str, day: str, bars: list[Bar], cfg: Config) -> tuple[list[Trade], list[dict]]:
    trades: list[Trade] = []
    candidates: list[dict] = []
    i = 0
    while i < len(bars) - 1:
        setup = bars[i]
        ok, m = is_pin_bar(setup, cfg)
        if not (ok and below_all(setup, cfg)):
            i += 1
            continue
        entry_bar = bars[i + 1]
        confirm = above_all(entry_bar) and (not cfg.require_bullish_entry or entry_bar.c > entry_bar.o)
        candidates.append(dict(
            symbol=symbol, date=day, setup_time=_hhmm(setup.dt),
            setup_o=setup.o, setup_h=setup.h, setup_l=setup.l, setup_c=setup.c,
            ema9=setup.ema9, ema15=setup.ema15, vwap=setup.vwap,
            wick_body=m["wick_body"], wick_upper=m["wick_upper"],
            body_range=m["body_range"], close_pos=m["close_pos"],
            range_pct=m["range_pct"] * 100,
            strict_below=setup.h < min(setup.ema9, setup.ema15, setup.vwap),
            vol_ratio=setup.v / setup.vol_avg20 if setup.vol_avg20 else 0.0,
            confirm=confirm,
            confirm_time=_hhmm(entry_bar.dt), confirm_c=entry_bar.c,
            confirm_ema9=entry_bar.ema9, confirm_ema15=entry_bar.ema15, confirm_vwap=entry_bar.vwap,
        ))
        if not confirm:
            i += 1
            continue
        # No trade can be entered at/after square-off (the confirmation bar's
        # close is the entry, so there is no bar left to exit on).
        square_dt = entry_bar.dt.replace(hour=int(cfg.square_off[:2]), minute=int(cfg.square_off[3:]), second=0)
        if entry_bar.dt >= square_dt:
            i += 1
            continue

        entry = entry_bar.c
        if cfg.stop_mode == "pin_low":
            stop = setup.l
        elif cfg.stop_mode == "entry_low":
            stop = entry_bar.l
        else:
            stop = entry * (1 - cfg.stop_pct)
        risk = entry - stop
        if risk <= 0:
            i += 2
            continue
        target = entry + cfg.target_r * risk if cfg.target_r > 0 else None
        square_dt = entry_bar.dt.replace(hour=int(cfg.square_off[:2]), minute=int(cfg.square_off[3:]), second=0)

        mfe = mae = 0.0
        exit_px = exit = None
        exit_time = reason = ""
        stop_hit = False
        for j in range(i + 2, len(bars)):
            b = bars[j]
            # MFE / MAE on candle extremes before exit
            mfe = max(mfe, (b.h - entry) / entry * 100)
            mae = min(mae, (b.l - entry) / entry * 100)
            hit_sl = b.l <= stop
            hit_tp = target is not None and b.h >= target
            if hit_sl:  # conservative: stop wins same-candle conflicts
                exit_px = min(stop, b.o) if b.o < stop else stop
                exit_time, reason, stop_hit = _hhmm(b.dt), "SL", True
                break
            if hit_tp:
                exit_px = min(target, b.o) if b.o > target else target
                exit_time, reason = _hhmm(b.dt), f"T{cfg.target_r:g}R"
                break
            if b.dt >= square_dt or j == len(bars) - 1:
                exit_px, exit_time, reason = b.c, _hhmm(b.dt), "SQUARE_OFF"
                break
        if exit_px is None:
            last = bars[-1]
            exit_px, exit_time, reason = last.c, _hhmm(last.dt), "SQUARE_OFF"

        gross = (exit_px - entry) / entry * 100
        drag = cost_drag_pct(entry, stop_hit) if cfg.costs else 0.0
        trades.append(Trade(
            symbol=symbol, date=day, setup_time=_hhmm(setup.dt), entry_time=_hhmm(entry_bar.dt),
            entry=round(entry, 2), stop=round(stop, 2),
            target=round(target, 2) if target else None, risk=round(risk, 2),
            exit_time=exit_time, exit=round(exit_px, 2), exit_reason=reason,
            gross_pct=round(gross, 4), net_pct=round(gross - drag, 4),
            r_multiple=round((exit_px - entry) / risk, 3),
            mfe_pct=round(mfe, 4), mae_pct=round(mae, 4),
            hold_bars=next((j - (i + 1) for j, b in enumerate(bars) if _hhmm(b.dt) == exit_time and j > i + 1), 0),
            pin_wick_body=round(m["wick_body"], 2), pin_wick_upper=round(m["wick_upper"], 2),
            pin_close_pos=round(m["close_pos"], 3), pin_range_pct=round(m["range_pct"] * 100, 3),
            entry_vs_vwap_pct=round((entry / entry_bar.vwap - 1) * 100, 3),
            entry_vs_ema9_pct=round((entry / entry_bar.ema9 - 1) * 100, 3),
            entry_vs_ema15_pct=round((entry / entry_bar.ema15 - 1) * 100, 3),
            vol_ratio=round(entry_bar.v / entry_bar.vol_avg20, 2) if entry_bar.vol_avg20 else 0.0,
            setup_strict_below=setup.h < min(setup.ema9, setup.ema15, setup.vwap),
            bar_index=i,
        ))
        i += 1 + cfg.cooldown_bars + 1
    return trades, candidates


def summarize(trades: list[Trade], candidates: list[dict], sessions: int) -> dict:
    n = len(trades)
    wins = sum(1 for t in trades if t.net_pct > 0)
    losses = n - wins
    gp = sum(max(0.0, t.net_pct) for t in trades)
    gl = sum(max(0.0, -t.net_pct) for t in trades)
    cum = 0.0
    peak = 0.0
    mdd = 0.0
    for t in trades:
        cum += t.net_pct
        peak = max(peak, cum)
        mdd = min(mdd, cum - peak)
    return dict(
        sessions=sessions,
        pin_bars_below_all=len(candidates),
        confirmations=sum(1 for c in candidates if c["confirm"]),
        strict_pin_bars=sum(1 for c in candidates if c["strict_below"]),
        trades=n,
        win_rate_pct=round(100 * wins / n, 2) if n else None,
        avg_net_pct=round(sum(t.net_pct for t in trades) / n, 4) if n else None,
        avg_win_pct=round(sum(t.net_pct for t in trades if t.net_pct > 0) / wins, 4) if wins else None,
        avg_loss_pct=round(sum(t.net_pct for t in trades if t.net_pct <= 0) / losses, 4) if losses else None,
        avg_r=round(sum(t.r_multiple for t in trades) / n, 3) if n else None,
        total_net_pct=round(sum(t.net_pct for t in trades), 3),
        profit_factor=round(gp / gl, 3) if gl else None,
        max_dd_pct=round(mdd, 3),
        avg_mfe_pct=round(sum(t.mfe_pct for t in trades) / n, 4) if n else None,
        avg_mae_pct=round(sum(t.mae_pct for t in trades) / n, 4) if n else None,
        exits=dict(Counter(t.exit_reason for t in trades)),
        entry_hours=dict(Counter(t.entry_time[:2] + ":xx" for t in trades)),
    )


def run_backtest(data_dir: Path, cfg: Config, date_filter=None, symbol_filter=None):
    sessions = load_sessions(data_dir, date_filter, symbol_filter)
    all_trades: list[Trade] = []
    all_candidates: list[dict] = []
    last_ema: dict[str, tuple[float, float]] = {}
    for (sym, day), bars in sessions.items():
        compute_indicators(bars, cfg.continuous_ema, last_ema.get(sym))
        if cfg.continuous_ema and bars[-1].ema9 and bars[-1].ema15:
            last_ema[sym] = (bars[-1].ema9, bars[-1].ema15)
        tr, ca = simulate_session(sym, day, bars, cfg)
        all_trades.extend(tr)
        all_candidates.extend(ca)
    all_trades.sort(key=lambda t: (t.date, t.entry_time, t.symbol))
    all_candidates.sort(key=lambda c: (c["date"], c["setup_time"], c["symbol"]))
    return sessions, all_trades, all_candidates, summarize(all_trades, all_candidates, len(sessions))


def fmt_report(summary: dict, trades: list[Trade], cfg: Config, data_dir: Path) -> str:
    L = ["# Bullish Pin Bar -> EMA9/EMA15/VWAP Reclaim — Backtest Report", ""]
    L.append(f"Data: `{data_dir}` · sessions: **{summary['sessions']}**")
    L.append(f"Setup: close below EMA9/15/VWAP, lower wick ≥ {cfg.wick_body:g}× body and ≥ {cfg.wick_upper:g}× upper wick, "
             f"body ≤ {cfg.body_range:.0%} of range, close in upper {(1 - cfg.close_pos):.0%} of range, "
             f"range ≥ {cfg.min_range_pct * 100:.2f}%.")
    L.append(f"Entry: next candle close above all three. Stop: `{cfg.stop_mode}` · "
             f"target: `{cfg.target_r:g}R` · square-off: {cfg.square_off} · costs: "
             f"{'NSE intraday + slippage (costs.py)' if cfg.costs else 'off'} · "
             f"EMA: {'SMA-seeded, continuous' if cfg.continuous_ema else 'SMA-seeded, per-session'} · "
             f"below-all: {'high (strict)' if cfg.strict_below else 'close'}.")
    L += ["", "## Headline", "", "| Metric | Value |", "| --- | --- |"]
    labels = [
        ("sessions", "Sessions tested"), ("pin_bars_below_all", "Pin bars below EMA9/15/VWAP"),
        ("strict_pin_bars", "…of which entire candle below all 3"), ("confirmations", "Reclaim confirmations"),
        ("trades", "Trades taken"), ("win_rate_pct", "Win rate (net of costs) %"),
        ("avg_net_pct", "Average net return per trade %"), ("avg_r", "Average R-multiple (gross)"),
        ("profit_factor", "Profit factor (net)"), ("total_net_pct", "Cumulative net return %"),
        ("max_dd_pct", "Max drawdown % (cumulative)"), ("avg_mfe_pct", "Average MFE %"),
        ("avg_mae_pct", "Average MAE %"), ("exits", "Exit reasons"), ("entry_hours", "Entry hour spread"),
    ]
    for k, lbl in labels:
        v = summary.get(k)
        if isinstance(v, dict):
            v = ", ".join(f"{a}: {b}" for a, b in sorted(v.items())) or "—"
        L.append(f"| {lbl} | {v if v is not None else '—'} |")
    L += ["", "## Trade log", ""]
    if trades:
        cols = ["date", "symbol", "setup_time", "entry_time", "entry", "stop", "target",
                "exit_time", "exit", "exit_reason", "gross_pct", "net_pct", "r_multiple",
                "mfe_pct", "mae_pct", "vol_ratio", "pin_wick_body"]
        L.append("| " + " | ".join(cols) + " |")
        L.append("|" + "|".join(["---"] * len(cols)) + "|")
        for t in trades:
            d = asdict(t)
            L.append("| " + " | ".join(str(d[c]) for c in cols) + " |")
    else:
        L.append("_No trades met the rule on this sample._")
    L.append("")
    return "\n".join(L)


def write_csv(path: Path, rows: list[dict]):
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default="analysis/pinbar_reversal/data", help="CSV directory")
    ap.add_argument("--date", help="restrict to YYYY-MM-DD")
    ap.add_argument("--symbol", help="restrict to one symbol")
    ap.add_argument("--strict-below", action="store_true", help="require entire setup candle (high) below all 3")
    ap.add_argument("--require-bullish-entry", action="store_true")
    ap.add_argument("--wick-body", type=float, default=Config.wick_body)
    ap.add_argument("--wick-upper", type=float, default=Config.wick_upper)
    ap.add_argument("--body-range", type=float, default=Config.body_range)
    ap.add_argument("--close-pos", type=float, default=Config.close_pos)
    ap.add_argument("--min-range-pct", type=float, default=Config.min_range_pct)
    ap.add_argument("--stop-mode", choices=["pin_low", "entry_low", "fixed_pct"], default=Config.stop_mode)
    ap.add_argument("--stop-pct", type=float, default=Config.stop_pct)
    ap.add_argument("--target-r", type=float, default=Config.target_r)
    ap.add_argument("--square-off", default=Config.square_off)
    ap.add_argument("--no-costs", action="store_true")
    ap.add_argument("--continuous-ema", action="store_true")
    ap.add_argument("--cooldown-bars", type=int, default=0)
    ap.add_argument("--json-out", help="write summary JSON")
    ap.add_argument("--trades-out", help="write trade log CSV")
    ap.add_argument("--candidates-out", help="write every setup candidate CSV")
    ap.add_argument("--report", help="write markdown report")
    a = ap.parse_args()
    cfg = Config(strict_below=a.strict_below, require_bullish_entry=a.require_bullish_entry,
                 wick_body=a.wick_body, wick_upper=a.wick_upper, body_range=a.body_range,
                 close_pos=a.close_pos, min_range_pct=a.min_range_pct, stop_mode=a.stop_mode,
                 stop_pct=a.stop_pct, target_r=a.target_r, square_off=a.square_off,
                 costs=not a.no_costs, continuous_ema=a.continuous_ema, cooldown_bars=a.cooldown_bars)
    data_dir = Path(a.data)
    sessions, trades, candidates, summary = run_backtest(data_dir, cfg, a.date, a.symbol)
    print(json.dumps(summary, indent=2, default=str))
    if a.json_out:
        Path(a.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json_out).write_text(json.dumps({"config": asdict(cfg), "summary": summary,
                                                "trades": [asdict(t) for t in trades]}, indent=2))
    if a.trades_out:
        write_csv(Path(a.trades_out), [asdict(t) for t in trades])
    if a.candidates_out:
        write_csv(Path(a.candidates_out), candidates)
    if a.report:
        Path(a.report).parent.mkdir(parents=True, exist_ok=True)
        Path(a.report).write_text(fmt_report(summary, trades, cfg, data_dir))


if __name__ == "__main__":
    main()
