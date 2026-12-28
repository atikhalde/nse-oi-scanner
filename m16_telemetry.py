"""Per-candle telemetry for M16: every stock and every sector, every 5 minutes.

From the next session M16 records, for each closed 5-minute candle from 09:15 to
15:15, what every one of the locked 352 symbols was doing and what every one of
the 30 sector boards said, then delivers both as JSON at the EOD review next to
the existing TXT and PDF audit.

    telemetry_M16_<date>_stocks.json    349 symbols x 72 candles
    telemetry_M16_<date>_sectors.json   30 sectors x 72 candles

Stock fields per candle: close, change vs previous close, 15-minute momentum,
volume participation, day-range position, distance from VWAP, the M6 composite
score and rank for BOTH sides inside its sector (40 % sector-relative strength,
20 % momentum, 20 % volume, 20 % structure - `m6_runner.rank_sector_stocks`),
its sector's persistence score for each side and that sector's board rank.

Sector fields per candle: `persist_bull`, `persist_bear`, each side's rank over
the whole board, the 15-minute change in each score, breadth (sectors above 70),
day return, member/coverage counts and the sector's leading stock per side.

The live session appends one JSON line per candle (`<date>.jsonl`) as the boards
arrive, so a crashed shift loses nothing; `build()` turns those lines into the
two reports. Persistence scores are M6's own board values, never recomputed.

The plain trail is a working file (git-ignored, like the tapes' JSONL): a shift
spans several workflow runs with a fresh checkout each time, so the committed
gzip twin `telemetry_M16_<date>.jsonl.gz` is the handoff — the same twin
pattern that carries the movers/OI tapes across segments (their 2026-12-01
tail loss is this file's warning). `load()` reads twin then plain (the plain
file wins per candle) and `pack()` writes the twin from that merge, so a
segment can never drop what the earlier ones recorded.
"""
from __future__ import annotations

import gzip
import json
import math
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# EOD documents live in `reports/` (see report.py). The replay CLI resolves its
# inputs from the same directory first and the checkout root second, so an
# archive written before the move still builds.
REPORTS_DIR = "reports"
MODEL_DIR = "M16"
CANDLE_MIN = 5
FIRST_CANDLE = "09:15"
LAST_CANDLE = "15:10"        # the bar that closes at 15:15
SLOPE_BARS = 3               # m16_sector.SCORE_SLOPE_BARS
SIDES = ("BUY", "SELL")
KEY = {"BUY": "persist_bull", "SELL": "persist_bear"}
RANK = {"BUY": "rank_bull", "SELL": "rank_bear"}     # sector fields follow persist_*
SLOPE = {"BUY": "slope_bull_15", "SELL": "slope_bear_15"}
TAG = {"BUY": "buy", "SELL": "sell"}                 # stock fields follow the alert's side
SCHEMA = "m16-telemetry-1"


def candles():
    """Every 5-minute bar of the regular session, labelled by its start."""
    h, m = map(int, FIRST_CANDLE.split(":"))
    out = []
    while True:
        label = f"{h:02d}:{m:02d}"
        out.append(label)
        if label == LAST_CANDLE:
            return out
        m += CANDLE_MIN
        if m >= 60:
            h, m = h + 1, m - 60


def bar_label(bucket):
    """The bar a board stamped `bucket` describes: the candle that just closed."""
    stamp = _ts(bucket)
    return (stamp - _delta(CANDLE_MIN)).strftime("%H:%M")


def _ts(value):
    import pandas as pd
    return pd.Timestamp(value)


def _delta(minutes):
    import pandas as pd
    return pd.Timedelta(minutes=minutes)


def _num(value, digits=4):
    """JSON-safe float: finite or None, never NaN/Infinity."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, digits) if math.isfinite(number) else None


def path_for(day, suffix, root="."):
    return Path(root) / REPORTS_DIR / MODEL_DIR / f"telemetry_M16_{day}{suffix}"


def existing_path(day, suffix, root="."):
    """The report file for `day`, preferring `reports/` over a pre-move copy."""
    root = Path(root)
    moved = path_for(day, suffix, root)
    for legacy in (root / REPORTS_DIR / f"telemetry_M16_{day}{suffix}",
                   root / f"telemetry_M16_{day}{suffix}"):
        if moved.exists() or not legacy.exists():
            return moved
        return legacy
    return moved


def append(path, record):
    """Append one candle. Re-recording a candle replaces its line on read."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n")


def packed_path(day, root="."):
    """The committed gzip twin of the trail — the segment handoff file."""
    return path_for(day, ".jsonl.gz", root)


def load(path):
    """Read a JSONL trail; the last line for a candle wins.

    The committed gzip twin (`<path>.gz`) is read first and the plain file
    overrides it candle by candle, so a fresh checkout that only has the twin
    still sees the whole day while the segment running now still wins. Same
    precedence the movers/OI tapes use in their own `load`.
    """
    path = Path(path)
    records = {}
    for source in (Path(str(path) + ".gz"), path):
        if not source.exists():
            continue
        try:
            text = (gzip.open(source, "rt", encoding="utf-8").read()
                    if source.suffix == ".gz" else source.read_text(encoding="utf-8"))
        except (OSError, EOFError, UnicodeDecodeError):
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            candle = record.get("t")
            if candle:
                records[candle] = record
    return [records[candle] for candle in sorted(records)]


def pack(day, root="."):
    """Write the gzip twin the repository keeps; the plain JSONL stays ignored.

    Merges the twin already committed with whatever the current segment
    appended (plain wins per candle) before writing, so packing after a
    handoff never drops the earlier segments — the 2026-12-15 failure mode,
    where the EOD reports saw 10 of 72 candles.
    """
    plain, target = path_for(day, ".jsonl", root), packed_path(day, root)
    records = load(plain)
    if not records:
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = "".join(json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n"
                  for record in records)
    target.write_bytes(gzip.compress(raw.encode("utf-8"), mtime=0))
    return target


def restore(day, root="."):
    """Unpack the committed gzip twin when the plain file is gone (new runner)."""
    plain, twin = path_for(day, ".jsonl", root), packed_path(day, root)
    if plain.exists() or not twin.exists():
        return 0
    plain.parent.mkdir(parents=True, exist_ok=True)
    try:
        plain.write_bytes(gzip.decompress(twin.read_bytes()))
    except (OSError, EOFError):
        return 0
    return len(load(plain))


def stock_metrics(bars, prev_close, close_ts):
    """Raw components for one symbol at one candle, causally (bars up to close_ts)."""
    import numpy as np
    close_ts = _ts(close_ts)
    tz = getattr(bars["dt"].dt, "tz", None)
    if tz is not None and close_ts.tzinfo is None:
        close_ts = close_ts.tz_localize(tz)
    elif tz is None and close_ts.tzinfo is not None:
        close_ts = close_ts.tz_localize(None)
    import pandas as pd
    # Only bars whose own 5-minute window has finished: never the forming one.
    frame = bars[(bars["dt"] + pd.Timedelta(minutes=CANDLE_MIN)) <= close_ts]
    if frame.empty or not prev_close or not math.isfinite(prev_close) or prev_close <= 0:
        return None
    close = float(frame["close"].iloc[-1])
    if not math.isfinite(close) or close <= 0:
        return None
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    closes = frame["close"].to_numpy(dtype=float)
    volume = np.nan_to_num(frame["volume"].to_numpy(dtype=float), nan=0.0, posinf=0.0)
    volume = np.clip(volume, 0.0, None)
    back = min(3, max(1, len(closes) - 1))
    base = float(np.mean(volume[:-back])) if len(volume) > back else 0.0
    typical = (high + low + closes) / 3
    total = float(np.sum(volume))
    vwap = float(np.sum(typical * volume) / total) if total > 0 else float(np.mean(typical))
    span = float(np.max(high) - np.min(low))
    return dict(
        close=round(close, 4),
        chg_pct=_num((close / float(prev_close) - 1) * 100, 3),
        mom15_pct=_num((close / closes[max(0, len(closes) - 1 - back)] - 1) * 100, 3),
        vol_part=_num(float(np.mean(volume[-back:])) / base, 3) if base > 0 else None,
        range_pos=_num((close - float(np.min(low))) / span, 4) if span > 0 else None,
        vwap_dist_pct=_num((close / vwap - 1) * 100, 3) if vwap > 0 else None,
        bars=int(len(closes)))


def record(snapshot, movers=None):
    """One candle of telemetry, straight from a board snapshot.

    `snapshot['close']` is the 5-minute bucket M16 computed the board for; the
    data candle is the bar that closed there (`bar_label`). `movers` is the
    exchange's four published lists at that moment, if one was fresh.
    """
    out = dict(schema=SCHEMA, t=bar_label(snapshot["close"]),
               close=snapshot.get("close"), observed=snapshot.get("observed"),
               complete=bool(snapshot.get("complete", True)),
               missing_sectors=list(snapshot.get("missing_sectors") or []),
               meta=snapshot.get("meta"),
               sectors={}, stocks={}, movers=movers)
    for sec, metrics in (snapshot.get("sectors") or {}).items():
        row = {k: _num(v) for k, v in metrics.items() if isinstance(v, (int, float))}
        out["sectors"][sec] = row
    for sym, row in (snapshot.get("stocks") or {}).items():
        out["stocks"][sym] = row
    return out


def strip(snapshot):
    """Drop the per-stock and movers blocks before the snapshot enters state16.json.

    The stock block is 349 x ~10 numbers per candle and the movers block is four
    20-row lists; together they would make every 3-second state save megabytes
    wide. They live in the JSONL trail only.
    """
    return {k: v for k, v in snapshot.items() if k not in ("stocks", "movers")}


def build(day, records, groups=None):
    """Turn the candle trail into the two EOD reports."""
    groups = groups or {}
    candles = [r["t"] for r in records]
    sectors, stocks = {}, {}
    for record_ in records:
        t = record_["t"]
        board = record_.get("sectors") or {}
        for side in SIDES:
            key = KEY[side]
            scored = {sec: float(board[sec][key]) for sec in board
                      if isinstance(board[sec].get(key), (int, float))}
            if len(scored) < 2:
                continue      # an offline replay has no persistence scores to rank
            for position, sec in enumerate(sorted(scored, key=lambda s: -scored[s]), 1):
                sectors.setdefault(sec, {}).setdefault(t, {})[RANK[side]] = position
        breadth = {side: (sum(1 for s in board if (board[s].get(KEY[side]) or 0) > 70)
                          if any(board[s].get(KEY[side]) is not None for s in board) else None)
                   for side in SIDES}
        for sec, metrics in board.items():
            cell = sectors.setdefault(sec, {}).setdefault(t, {})
            cell.update({k: _num(v) for k, v in metrics.items()
                         if k in ("persist_bull", "persist_bear", "day_ret")})
            cell["breadth_bull"], cell["breadth_bear"] = breadth["BUY"], breadth["SELL"]
        for sym, row in (record_.get("stocks") or {}).items():
            entry = stocks.setdefault(sym, dict(sector=row.get("sector"),
                                                group=groups.get(sym) or row.get("group"),
                                                cells={}))
            entry["cells"][t] = {k: v for k, v in row.items()
                                 if k not in ("sector", "group")}
    # 15-minute slopes, once the series exist.
    for sec, series in sectors.items():
        ordered = sorted(series)
        for side in SIDES:
            key = KEY[side]
            for i, t in enumerate(ordered):
                prior = None
                for back in range(i - 1, -1, -1):
                    if _gap_minutes(ordered[back], t) >= SLOPE_BARS * CANDLE_MIN:
                        prior = ordered[back]
                        break
                if prior is None:
                    continue
                now_value, then_value = series[t].get(key), series[prior].get(key)
                if now_value is None or then_value is None:
                    continue
                series[t][SLOPE[side]] = round(now_value - then_value, 2)
    # Sector rank carried onto each stock, so one file explains an alert.
    for sym, entry in stocks.items():
        sec = entry.get("sector")
        for t, cell in entry["cells"].items():
            sector_cell = sectors.get(sec, {}).get(t, {})
            for field in ("rank_bull", "rank_bear", "persist_bull", "persist_bear"):
                value = sector_cell.get(field)
                if value is not None:
                    cell["sector_" + field if field.startswith("rank") else field] = value
    stocks_payload = _wrap(day, "stocks", candles, stocks, groups,
                           total_symbols=len(stocks))
    sectors_payload = _wrap(day, "sectors", candles, sectors, groups,
                            total_symbols=len(sectors))
    return stocks_payload, sectors_payload


def _gap_minutes(older, newer):
    h1, m1 = map(int, older.split(":"))
    h2, m2 = map(int, newer.split(":"))
    return (h2 * 60 + m2) - (h1 * 60 + m1)


def session_labels(first=FIRST_CANDLE, last=LAST_CANDLE):
    """Every five-minute bucket of a full session, inclusive."""
    def minutes(hhmm):
        hh, mm = (int(x) for x in hhmm.split(":"))
        return hh * 60 + mm
    out, minute = [], minutes(first)
    while minute <= minutes(last):
        out.append(f"{minute // 60:02d}:{minute % 60:02d}")
        minute += CANDLE_MIN
    return out


def session_truth(candles, expected=None):
    """What this trail actually covers, against a full session.

    `session.last_bar` is the scheme's closing bar, not a claim about the day,
    and `coverage.candles_expected` counted the cells against the candles that
    were recorded — so a shift that stopped at 14:27 read as 97% complete in
    every field while ten buckets were simply absent. On 2026-12-28 the movers
    PDF was the only document that said "63/73 … 10 missing".
    """
    expected = session_labels() if expected is None else expected
    recorded = [c for c in candles if c]
    missing = [b for b in expected if b not in set(recorded)]
    return dict(buckets_expected=len(expected), buckets_recorded=len(recorded),
                buckets_missing=len(missing),
                recorded_first_bar=recorded[0] if recorded else None,
                recorded_last_bar=recorded[-1] if recorded else None,
                complete=not missing, missing_labels=missing)


def _wrap(day, kind, candles, series, groups, total_symbols):
    recorded = sum(len(v["cells"]) if isinstance(v, dict) and "cells" in v else len(v)
                   for v in series.values())
    expected = total_symbols * len(candles) if candles else 0
    payload = {
        "schema": SCHEMA, "kind": kind, "date": day,
        "generated": datetime.now().astimezone().isoformat(timespec="seconds"),
        "session": {"first_bar": FIRST_CANDLE, "last_bar": LAST_CANDLE,
                    "interval_minutes": CANDLE_MIN, "candles": len(candles),
                    "candle_labels": candles,
                    "note": "first_bar/last_bar are the scheme's session; "
                            "recorded_* and buckets_missing say what this file has",
                    **session_truth(candles)},
        "fields": {"sector": "persist_bull/persist_bear, rank_bull/rank_bear, "
                              "slope_bull_15/slope_bear_15, breadth_bull/breadth_bear, day_ret",
                   "stock": "score_buy/score_sell, rank_buy/rank_sell, of_buy/of_sell, close, "
                            "chg_pct, mom15_pct, vol_part, range_pos, vwap_dist_pct, "
                            "sector_rank_bull/sector_rank_bear, persist_bull/persist_bear"},
        "units": {"persist": "M6 persistence score 0-100 for that side",
                  "rank": "1 = strongest of the sectors/stocks compared here",
                  "chg_pct": "percent vs previous close",
                  "mom15_pct": "percent over the last 15 minutes of bars",
                  "vol_part": "last <=3 bars volume / earlier-session mean",
                  "range_pos": "0 at the session low, 1 at the session high",
                  "vwap_dist_pct": "percent from the session VWAP"},
        "coverage": {"series": total_symbols, "candles_expected": expected,
                     "cells_recorded": recorded,
                     "pct": round(recorded / expected * 100, 2) if expected else None,
                     # `pct` is against the candles that made it into the file;
                     # `pct_of_session` is against the full session, so a day
                     # that ended early cannot read as complete.
                     "pct_of_session": round(recorded / (total_symbols * len(session_labels())) * 100, 2)
                     if total_symbols else None,
                     "buckets_expected": len(session_labels()),
                     "buckets_recorded": len(candles),
                     "buckets_missing": len(session_truth(candles, session_labels())["missing_labels"])},
        "series": series,
    }
    return payload


def write_gzip(path, payload=None):
    """Small, deterministic companion for the repository (the plain JSON is sent)."""
    import gzip
    path = Path(path)
    raw = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8") if payload else path.read_bytes()
    target = path.with_suffix(path.suffix + ".gz")
    target.write_bytes(gzip.compress(raw, mtime=0))
    return target


def write(payload, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False),
                    encoding="utf-8")
    return path


def replay(day, symbols, history_dir, groups=None, nifty_prev_close=None):
    """Rebuild a day of telemetry from stored 5-minute bars (no network).

    Used for the 01-Dec-onward archive and for backtests: the same fields, with
    each sector's day return taken as the mean of its members (the live board
    uses the official index) and no persistence score, which only the live M6
    board can produce.
    """
    import pandas as pd
    import m6_runner as S
    history_dir = Path(history_dir)
    prev, frames, sector_of = {}, {}, {}
    for sym in symbols:
        path = history_dir / f"{sym}.csv"
        if not path.exists():
            continue
        bars = pd.read_csv(path)
        bars.columns = [c.strip() for c in bars.columns]
        bars["dt"] = pd.to_datetime(bars["dt"])
        day_bars = bars[bars["dt"].dt.strftime("%Y-%m-%d") == day].reset_index(drop=True)
        if day_bars.empty:
            continue
        earlier = bars[bars["dt"].dt.strftime("%Y-%m-%d") < day]
        prev[sym] = float(earlier["close"].iloc[-1]) if not earlier.empty else None
        frames[sym] = day_bars[["dt", "open", "close", "high", "low", "volume"]]
        sector_of[sym] = S.SECTOR_OF.get(sym)
    class _Board:
        pass
    records = []
    tz = None
    for frame in frames.values():
        if getattr(frame["dt"].dt, "tz", None) is not None:
            tz = frame["dt"].dt.tz
            break
    for label in candles():
        label_ts = pd.Timestamp(f"{day} {label}")
        label_ts = label_ts.tz_localize(tz) if tz is not None else label_ts
        close_ts = label_ts + pd.Timedelta(minutes=CANDLE_MIN)
        closes = {}
        for sym, frame in frames.items():
            # Bars stamped at or before this candle's label: the close of that
            # bar is the price at close_ts. Never the bar that starts with it.
            sub = frame[frame["dt"] <= label_ts]
            if len(sub) and prev.get(sym):
                closes[sym] = float(sub["close"].iloc[-1]) / prev[sym] - 1
        board = _Board()
        board.sectors = {}
        # Only the baskets M6 actually publishes a board for (17 official + 13
        # synthetic); TEXTILE / SUGAR / SHIPPING are grouped but never scored.
        try:
            published = set(S.FM.OFFICIAL_TICKERS) | set(S.MEMBERS)
        except Exception:
            published = {s for s in sector_of.values() if s}
        for sec in sorted(published & {s for s in sector_of.values() if s}):
            members = [c for s, c in closes.items() if sector_of.get(s) == sec]
            board.sectors[sec] = {"day_ret": round(sum(members) / len(members) * 100, 4) if members else 0.0,
                                  "persist_bull": None, "persist_bear": None}
        sec_sides = {sec: list(SIDES) for sec in board.sectors}
        cache = {sym: dict(prev_close=prev.get(sym)) for sym in frames}
        try:
            ranked = S.rank_sector_stocks(board, sec_sides, frames, cache, close_ts)
        except Exception:
            ranked = {}
        stocks = {}
        for (sec, side), members in ranked.items():
            for sym, row in members.items():
                cell = stocks.setdefault(sym, dict(sector=sec,
                                                   group=(groups or {}).get(sym)))
                cell[f"score_{side.lower()}"] = row["score"]
                cell[f"rank_{side.lower()}"] = row["rank"]
                cell[f"of_{side.lower()}"] = len(members)
                cell.setdefault("components", row["components"])
        for sym, frame in frames.items():
            metrics = stock_metrics(frame.assign(dt=frame["dt"]), prev.get(sym), close_ts)
            if metrics is None:
                continue
            cell = stocks.setdefault(sym, dict(sector=sector_of.get(sym),
                                               group=(groups or {}).get(sym)))
            cell.update(metrics)
        sectors = {sec: {k: v for k, v in metrics.items() if v is not None}
                   for sec, metrics in board.sectors.items()}
        records.append(dict(schema=SCHEMA, t=label, close=None, observed=None,
                            complete=True, missing_sectors=[], meta="offline replay",
                            sectors=sectors, stocks=stocks))
    return records


def merge_stored_board(records, state_path):
    """Overlay M6's stored persistence scores onto replayed candles.

    The live trail already carries them. A replay has no board, so an archived
    `state16.json` (or any state dump with `sector_snapshots`) supplies the real
    scores for the candles it covers, and the replay's own fields fill the rest.
    """
    state_path = Path(state_path)
    if not state_path.exists():
        return 0
    with state_path.open(encoding="utf-8") as handle:
        snaps = (json.load(handle) or {}).get("sector_snapshots") or []
    by_label = {}
    for snap in snaps:
        try:
            label = bar_label(snap["close"])
        except Exception:
            continue
        metrics = {sec: {k: _num(v) for k, v in values.items() if isinstance(v, (int, float))}
                   for sec, values in (snap.get("sectors") or {}).items()}
        if metrics:
            by_label[label] = metrics
    merged = 0
    for record_ in records:
        board = by_label.get(record_["t"])
        if not board:
            continue
        for sec, values in board.items():
            record_.setdefault("sectors", {}).setdefault(sec, {}).update(values)
        merged += 1
    return merged


def universe_groups():
    """The locked 352 with their F&O / non-F&O split, straight from the verifier."""
    import importlib.util
    root = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location("m16_verify_universe",
                                                  str(root / "analysis" / "m16_verify_universe.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    extras = {sym for sym, _ in module.extra_rows()}
    symbols = sorted(set(module.fno_symbols()) | extras)
    return symbols, {sym: ("NON-F&O" if sym in extras else "F&O") for sym in symbols}


def main(argv):
    """Build the two EOD reports for one day.

        python m16_telemetry.py 2026-12-01                     # from the live trail
        python m16_telemetry.py 2026-11-30 --replay --state state16.json --out /tmp/t
        python m16_telemetry.py --pack                         # write the committed .gz twin
        python m16_telemetry.py --restore                      # unpack it into the plain file
    """
    if "--pack" in argv or "--restore" in argv:
        positional = [a for a in argv if not a.startswith("--")]
        day = positional[0] if positional else datetime.now(IST).strftime("%Y-%m-%d")
        if "--restore" in argv:
            print(f"telemetry trail {day}: restored {restore(day)} candle(s)")
        if "--pack" in argv:
            target = pack(day)
            print(f"telemetry trail {day}: packed -> {target.name}" if target
                  else f"telemetry trail {day}: nothing to pack")
        return 0
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        raise SystemExit(__doc__.strip().splitlines()[4].strip())
    day = args[0]
    out = Path(REPORTS_DIR) / MODEL_DIR
    for i, a in enumerate(argv):
        if a == "--out" and i + 1 < len(argv):
            out = Path(argv[i + 1])
        elif a.startswith("--out="):
            out = Path(a.split("=", 1)[1])
    state_path = None
    for i, a in enumerate(argv):
        if a == "--state" and i + 1 < len(argv):
            state_path = argv[i + 1]
        elif a.startswith("--state="):
            state_path = a.split("=", 1)[1]
    symbols, groups = universe_groups()
    if "--replay" in argv:
        records = replay(day, symbols, Path(__file__).resolve().parent / "data" / "history",
                         groups=groups)
        if state_path:
            merged = merge_stored_board(records, state_path)
            print(f"stored board merged into {merged} candles")
    else:
        records = load(existing_path(day, ".jsonl"))
    if not records:
        raise SystemExit(f"no telemetry for {day}")
    stocks, sectors = build(day, records, groups)
    movers = build_movers(day, records)
    stock_path = write(stocks, out / f"telemetry_M16_{day}_stocks.json")
    sector_path = write(sectors, out / f"telemetry_M16_{day}_sectors.json")
    movers_path = write(movers, out / f"telemetry_M16_{day}_movers.json")
    print(f"{len(records)} candles -> {stock_path} ({stocks['coverage']['pct']}% of "
          f"{len(symbols)}x{len(records)} stock cells), {sector_path}, "
          f"{movers_path} ({movers['coverage']['candles_with_list']}/{len(records)} candles "
          f"with an exchange list, {movers['coverage']['candles_derived']} from own bars, "
          f"{movers['coverage']['symbols']} symbols)")
    return 0


def build_movers(day, records):
    """Turn the movers block of the candle trail into the third EOD report.

    Two views, both keyed by candle label:
      lists  - what the exchange published at each candle (F&O / all securities,
               gainers / losers, in the exchange's own order);
      series - each symbol that ever appeared, with its rank and change at every
               candle it was on a list, plus how it moved while it was there.
    """
    import m16_movers

    cats, sides = m16_movers.CATS, m16_movers.LISTS
    candles = [r["t"] for r in records]
    lists = {cat: {side: {} for side in sides} for cat in cats}
    series, cells, statuses, sources = {}, 0, {}, {}
    for record_ in records:
        block = record_.get("movers") or {}
        status = block.get("status") or "missing"
        statuses[status] = statuses.get(status, 0) + 1
        if status != "OK":
            continue
        # NSE's own lists and the own-bars fallback are counted apart: an
        # own-bars candle is a reference, never "the exchange published this".
        source = block.get("source") or "NSE"
        sources[source] = sources.get(source, 0) + 1
        for cat in cats:
            for side in sides:
                published = [row for row in ((block.get(cat) or {}).get(side) or [])
                             if row.get("symbol")]
                if published:
                    lists[cat][side][record_["t"]] = published
                for row in published:
                    tag = f"{cat}.{side}"
                    entry = series.setdefault(row["symbol"], {"lists": {}, "cells": {}})
                    entry["lists"].setdefault(tag, None)
                    entry["cells"].setdefault(record_["t"], {})[tag] = {
                        key: row[key] for key in ("rank", "per_change", "ltp") if key in row}
                    cells += 1
    for symbol, entry in series.items():
        moves = {}
        for tag in sorted(entry["lists"]):
            seen = [(t, cell[tag]) for t, cell in sorted(entry["cells"].items()) if tag in cell]
            ranks = [value.get("rank") for _, value in seen if value.get("rank")]
            changes = [value.get("per_change") for _, value in seen
                       if value.get("per_change") is not None]
            spells, previous = 0, None
            for t, _ in seen:
                spells += 1 if previous is None or _gap_minutes(previous, t) > CANDLE_MIN else 0
                previous = t
            moves[tag] = dict(candles=len(seen), first=seen[0][0], last=seen[-1][0],
                              rank_first=ranks[0] if ranks else None,
                              rank_last=ranks[-1] if ranks else None,
                              rank_best=min(ranks) if ranks else None,
                              rank_worst=max(ranks) if ranks else None,
                              per_change_first=round(changes[0], 2) if changes else None,
                              per_change_last=round(changes[-1], 2) if changes else None,
                              spells=spells)
        entry["lists"] = moves
    with_list = statuses.get("OK", 0)
    return dict(schema=SCHEMA, kind="movers", date=day,
                generated=datetime.now().astimezone().isoformat(timespec="seconds"),
                session={"first_bar": FIRST_CANDLE, "last_bar": LAST_CANDLE,
                         "interval_minutes": CANDLE_MIN, "candles": len(candles),
                         "candle_labels": candles,
                         "note": "first_bar/last_bar are the scheme's session; "
                                 "recorded_* and buckets_missing say what this file has",
                         **session_truth(candles, session_labels(FIRST_CANDLE, "15:15"))},
                fields={"list": "rank, symbol, series, ltp, prev_close, per_change, "
                                "turnover, volume - as the exchange published it",
                        "series": "rank_first/rank_last/rank_best/rank_worst, "
                                  "per_change_first/per_change_last, candles, spells"},
                units={"rank": "position on the published list (1 = biggest move)",
                       "per_change": "percent change against the previous close",
                       "candles": "5-minute candles the symbol was on that list"},
                lists=lists, series=series,
                coverage=dict(candles_expected=len(candles),
                              buckets_expected=len(session_labels(FIRST_CANDLE, "15:15")),
                              buckets_recorded=len(candles),
                              buckets_missing=len(session_truth(
                                  candles, session_labels(FIRST_CANDLE, "15:15"))["missing_labels"]),
                              pct_of_session=round(len(candles) / len(session_labels(FIRST_CANDLE, "15:15")) * 100, 1),
                              candles_with_list=sources.get("NSE", 0),
                              candles_derived=sources.get("own-bars", 0),
                              pct=round(sources.get("NSE", 0) / len(candles) * 100, 1) if candles else 0.0,
                              pct_any=round(with_list / len(candles) * 100, 1) if candles else 0.0,
                              sources=sources,
                              cells=cells, symbols=len(series), list_status=statuses))


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
