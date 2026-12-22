#!/usr/bin/env python3
"""Paired M17 F19 baseline versus opt-in hybrid-SL backtest.

Input is a CSV of completed candles with naive-IST candle-start timestamps and
columns: timestamp,symbol,timeframe,open,high,low,close,volume.  No live runner,
Telegram delivery, order placement, or production configuration is used.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import date, datetime
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from m17 import ENGINE_COMMIT, F19_NAME, pdf_f19_config
from m17.backtest import run_backtest
from m17.config import StrategyConfig
from m17.hybrid_sl import validate_hybrid_sl_risk_pct

REQUIRED_COLUMNS = [
    "timestamp",
    "symbol",
    "timeframe",
    "open",
    "high",
    "low",
    "close",
    "volume",
]
COMPARISON_METRICS = [
    "trades",
    "total_signals",
    "win_rate",
    "tp1_hit_rate",
    "expectancy_pct",
    "expectancy_r",
    "total_net_r",
    "profit_factor",
    "max_drawdown",
    "avg_risk_pct",
    "stop_rate",
    "avg_holding_bars",
]


def load_bars(path: str | Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    missing = [column for column in REQUIRED_COLUMNS if column not in frame.columns]
    if missing:
        raise ValueError(f"input CSV is missing required columns: {', '.join(missing)}")
    if frame.empty:
        raise ValueError("input CSV has no completed candles")
    frame = frame.copy()
    try:
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="raise")
    except (TypeError, ValueError) as exc:
        raise ValueError("input CSV contains an invalid candle timestamp") from exc
    if frame["timestamp"].dt.tz is not None:
        raise ValueError("input timestamps must be naive IST candle-start times, not timezone-aware values")
    for column in ("open", "high", "low", "close", "volume"):
        try:
            frame[column] = pd.to_numeric(frame[column], errors="raise")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"input CSV contains a non-numeric {column} value") from exc
    numeric = frame[["open", "high", "low", "close", "volume"]].to_numpy(dtype=float)
    if not np.isfinite(numeric).all():
        raise ValueError("input CSV contains missing or non-finite OHLCV values")
    if frame[["symbol", "timeframe"]].isna().any().any():
        raise ValueError("input CSV contains a blank symbol or timeframe")
    blank_symbol = (frame["symbol"].astype(str).str.strip() == "").any()
    blank_timeframe = (frame["timeframe"].astype(str).str.strip() == "").any()
    if blank_symbol or blank_timeframe:
        raise ValueError("input CSV contains a blank symbol or timeframe")
    if frame.duplicated(subset=["symbol", "timeframe", "timestamp"]).any():
        raise ValueError("input CSV contains duplicate symbol/timeframe/timestamp candles")
    if (frame[["open", "high", "low", "close"]] <= 0).any().any() or (frame["volume"] < 0).any():
        raise ValueError("input CSV contains a nonpositive price or negative volume")
    if (frame["high"] < frame[["open", "close", "low"]].max(axis=1)).any():
        raise ValueError("input CSV contains a high below open/close/low")
    if (frame["low"] > frame[["open", "close"]].min(axis=1)).any():
        raise ValueError("input CSV contains a low above open/close")
    return frame


def _number(value):
    if value is None or isinstance(value, (bool, np.bool_)):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _max_risk(trades: pd.DataFrame):
    return _number(trades["risk_pct"].max()) if len(trades) else None


def comparison_summary(
    baseline_trades: pd.DataFrame,
    baseline_metrics: dict,
    hybrid_trades: pd.DataFrame,
    hybrid_metrics: dict,
    risk_cap_pct: float,
) -> dict:
    metrics = {}
    for key in COMPARISON_METRICS:
        baseline = _number(baseline_metrics.get(key))
        hybrid = _number(hybrid_metrics.get(key))
        metrics[key] = {
            "baseline": baseline,
            "hybrid": hybrid,
            "delta_hybrid_minus_baseline": (
                hybrid - baseline if baseline is not None and hybrid is not None else None
            ),
        }
    return {
        "formula": "max(structural_candle_low_stop, entry * (1 - hybrid_sl_risk_pct))",
        "hybrid_sl_risk_pct": float(risk_cap_pct),
        "existing_signal_and_actual_fill_rejections_preserved": True,
        "baseline_max_risk_pct": _max_risk(baseline_trades),
        "hybrid_max_risk_pct": _max_risk(hybrid_trades),
        "sl_cap_applied_trades": int(hybrid_metrics.get("sl_cap_applied_trades", 0)),
        "metrics": metrics,
    }


def compare_bars(
    bars: pd.DataFrame,
    config: StrategyConfig | None = None,
    *,
    risk_cap_pct: float = 0.025,
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    cap = validate_hybrid_sl_risk_pct(risk_cap_pct)
    if cap is None:
        raise ValueError("a hybrid comparison requires a non-None risk cap")
    cfg = config or pdf_f19_config()
    baseline_cfg = replace(cfg, hybrid_sl_risk_pct=None)
    hybrid_cfg = replace(cfg, hybrid_sl_risk_pct=cap)
    baseline_trades, baseline_metrics = run_backtest(bars, baseline_cfg)
    hybrid_trades, hybrid_metrics = run_backtest(bars, hybrid_cfg)
    payload = {
        "variant": F19_NAME,
        "engine_commit": ENGINE_COMMIT,
        "summary": comparison_summary(
            baseline_trades,
            baseline_metrics,
            hybrid_trades,
            hybrid_metrics,
            cap,
        ),
        "baseline_metrics": baseline_metrics,
        "hybrid_metrics": hybrid_metrics,
    }
    return baseline_trades, hybrid_trades, payload


def _json_default(value):
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    raise TypeError(f"not JSON serializable: {type(value).__name__}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", help="completed-candle OHLCV CSV in naive IST")
    parser.add_argument("--output-dir", required=True, help="directory for paired CSV/JSON artifacts")
    parser.add_argument(
        "--risk-cap-percent",
        type=float,
        default=2.5,
        help="hybrid actual-entry risk cap in percent (default: 2.5)",
    )
    args = parser.parse_args(argv)
    cap = validate_hybrid_sl_risk_pct(args.risk_cap_percent / 100.0)
    source = Path(args.csv)
    output = Path(args.output_dir)
    bars = load_bars(source)
    baseline, hybrid, payload = compare_bars(bars, risk_cap_pct=cap)
    payload["input"] = {
        "path": str(source),
        "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "rows": int(len(bars)),
        "symbols": int(bars["symbol"].nunique()),
    }
    output.mkdir(parents=True, exist_ok=True)
    baseline.to_csv(output / "baseline_trades.csv", index=False)
    hybrid.to_csv(output / "hybrid_sl_trades.csv", index=False)
    (output / "comparison.json").write_text(
        json.dumps(payload, indent=2, default=_json_default) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(payload["summary"], indent=2, default=_json_default))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
