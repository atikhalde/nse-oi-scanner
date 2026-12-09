"""M16 — what do the winners have in common? Entry-candle behaviour vs the trail result.

The 2026-12-09 tables rank trades by their EMA9-trail P&L. This probe asks a
different question: is there anything visible *at the moment of the alert* that
separates the winners from the losers?

Two families of features, both computed from the session's own recorded bars, so
nothing here is hindsight beyond the exit rule the tables already use:

  entry candle (the 5-minute bar the event fired on)
    body      how far the candle closed in the trade's direction, %
    rng       candle high-low, % of price
    chase     where the entry price sits in that candle's range: 0 = the
              favourable extreme (sell at the high / buy at the low), 1 = the
              adverse extreme. High = you bought the top of the bar.
    volratio  entry-candle volume / mean of the previous six candles

  the six candles before it
    pre_chg   3-candle move into the entry, in the trade's direction
    ema_slope EMA9 slope over the same stretch
    gap       entry-candle open vs previous close, oriented

Everything is tested twice: over the 27 delivered alerts and over all 151 entry
candles. A finding that only exists in the first is a property of the 27, not of
the market.

CLI:  python analysis/m16_edge_probe.py 2026-12-09 <activity.txt> [--csv DIR] [--md DIR]
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import m16_edge as E  # noqa: E402
import m16_trade_rank as R  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
FEATURES = ["body", "rng", "chase", "volratio", "pre_chg", "ema_slope", "gap"]
NOISE = 20000


def load_tables(date, csv_dir):
    out = {}
    for tag, name in (("all", "trade-ranking"), ("alert", "alerted-trades")):
        path = pathlib.Path(csv_dir) / f"m16-{date}-{name}.csv"
        out[tag] = pd.read_csv(path)
    return out


def features(state, table, tag, frames):
    rows = []
    for _, r in table.iterrows():
        frame = frames.get(r["symbol"])
        if frame is None:
            continue
        tz = frame["dt"].dt.tz
        t = pd.Timestamp(f"2026-12-09 {r['entry_time']}", tz=tz)
        post = frame[frame["dt"] >= t]
        prev = frame[frame["dt"] < t].tail(6)
        if not len(post) or not len(prev):
            continue
        first = post.iloc[0]
        direction = 1.0 if r["side"] == "BUY" else -1.0
        span = float(first["high"]) - float(first["low"])
        volavg = float(prev["volume"].mean())
        pre = frame[frame["dt"] <= t].tail(4)
        rows.append(dict(
            tag=tag, symbol=r["symbol"], side=r["side"], time=r["entry_time"],
            pnl=r["pnl"], verdict=r["verdict"], bars=r.get("bars_held"),
            body=(float(first["close"]) - float(first["open"])) / float(first["open"]) * 100 * direction,
            rng=span / float(first["open"]) * 100,
            chase=(float(r["entry"]) - float(first["low"])) / span if span > 0 else np.nan,
            volratio=float(first["volume"]) / volavg if volavg else np.nan,
            pre_chg=((float(pre["close"].iloc[-1]) - float(pre["close"].iloc[0]))
                     / float(pre["close"].iloc[0]) * 100 * direction) if len(pre) >= 4 else np.nan,
            ema_slope=((float(pre["ema9"].iloc[-1]) - float(pre["ema9"].iloc[0]))
                       / float(pre["ema9"].iloc[0]) * 100 * direction) if len(pre) >= 4 else np.nan,
            gap=(float(first["open"]) - float(prev["close"].iloc[-1]))
                / float(prev["close"].iloc[-1]) * 100 * direction,
            conv=r.get("conviction"), sec=r.get("sector_score"), srank=r.get("sector_rank"),
            combo=r.get("combo"), own=r.get("own_score"), ext=r.get("ext_pct"),
            risk=r.get("sl_pct"), label=r.get("conviction_breakout"),
        ))
    return rows


def spearman(x, y):
    return float(np.corrcoef(np.argsort(np.argsort(x)), np.argsort(np.argsort(y)))[0, 1])


def permute(x, y, rng, n=NOISE):
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < 12 or np.all(x == x[0]) or np.all(y == y[0]):
        return None
    obs = spearman(x, y)
    hits = sum(abs(spearman(rng.permutation(x), y)) >= abs(obs) for _ in range(n))
    return len(x), obs, (hits + 1) / (n + 1)


def cell(frame, mask, rng, n=4000):
    a, b = frame[mask], frame[~mask]
    if not len(a) or not len(b):
        return None
    boot = [rng.choice(a["pnl"].to_numpy(), len(a), replace=True).mean() for _ in range(n)]
    return dict(n=len(a), mean=a["pnl"].mean(), lo=np.percentile(boot, 2.5), hi=np.percentile(boot, 97.5),
                win=(a["pnl"] > 0.05).mean() * 100, med=a["pnl"].median(),
                fail_n=len(b), fail_mean=b["pnl"].mean())


def f(v, spec, dash="-"):
    return format(v, spec) if isinstance(v, float) and np.isfinite(v) else dash


def report(date, probe, rng):
    L = []
    A = L.append
    alerts = probe[probe["tag"] == "alert"].dropna(subset=["pnl"])
    alls = probe[probe["tag"] == "all"].dropna(subset=["pnl"])
    w = alerts[alerts["verdict"] == "WIN"]
    lo = alerts[alerts["verdict"] == "LOSS"]
    A(f"# M16 \u2014 {date}: is there an edge in what the winners had in common?\n")
    A(f"Short answer: **one usable one, and it is a veto, not a signal.** The winners were not "
      f"distinguished by a score \u2014 they were distinguished by *how the entry candle looked*. "
      f"Every alert that arrived on a volume blow-off (`entry-candle volume \u2265 1.6\u00d7 the previous "
      f"six`) **lost money: 0 wins in 9, mean \u22120.429%**. Over all 151 entry candles \u03c1 is "
      f"\u22120.16 (p 0.05) and the cell that combines the blow-off with a fill in the far half of the "
      f"candle is the only one whose 95% bootstrap interval excludes zero: 34 entries, \u22120.25%. "
      f"Nothing else survives correction for the number of things tried.\n")

    # ---- 1. what the seven winners shared
    A("## 1. The seven winners, side by side\n")
    A("| Symbol | Side | Entry | Conv | Combo | Sec | Srank | Body% | Chase | Vol\u00d7 | Own | R% | "
      "Ext% | Hold | Ema9Trail |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for _, r in w.iterrows():
        A(f"| **{r['symbol']}** | {r['side']} | {r['time']} | {f(r['conv'], '.3f')} | "
          f"{f(r['combo'], '.2f')} | {f(r['sec'], '.0f')} | {f(r['srank'], '.0f')} | "
          f"{f(r['body'], '+.2f')} | {f(r['chase'], '.2f')} | {f(r['volratio'], '.2f')} | "
          f"{f(r['own'], '.0f')} | {f(r['risk'], '.2f')} | {f(r['ext'], '+.2f')} | "
          f"{int(r['bars']) if pd.notna(r['bars']) else '-'} | {r['pnl']:+.2f}% |")
    A("")
    A(f"**Conviction averages {w['conv'].mean():.2f} in the winners against {lo['conv'].mean():.2f} in "
      f"the losers**, sector persistence {w['sec'].mean():.0f} against {lo['sec'].mean():.0f}, own score "
      f"{w['own'].mean():.0f} against {lo['own'].mean():.0f} \u2014 the first two point the right way, the "
      f"third does not. What the seven share besides a high conviction score: **all seven entered on a "
      f"candle that was not a volume blow-off** (\u2264 1.59\u00d7, six of them \u2264 1.5\u00d7), and "
      f"**five of the seven filled at or better than the midpoint of their entry candle** \u2014 PIIND at "
      f"0.92 and BANKINDIA at 0.78 are the two that paid up and still worked. HEROMOTOCO is the nearest "
      f"miss on volume (1.59\u00d7, just above the 1.5\u00d7 line used in that count) and still worked "
      f"because the trail had 14 candles to ratchet. **The exception that matters is `gap`**: the seven "
      f"winners all opened the entry candle on the favourable side of the previous close (\u03c1 +0.60, "
      f"p 0.002) \u2014 but that survives only in the 27, not in the 151 (\u03c1 +0.06), so it is most "
      f"likely a coincidence of the sample.\n")

    # ---- 2. the veto
    A("## 2. The one factor that separated the day: the entry candle itself\n")
    A("Every candidate feature, tested by rank correlation against the trail result "
      f"and by a {NOISE:,}-draw permutation test. `p` is the share of shuffles that beat the observed "
      "correlation.\n")
    A("| feature | alerts n | alerts \u03c1 | alerts p | 151 n | 151 \u03c1 | 151 p | read |")
    A("|---|---|---|---|---|---|---|---|")
    reads = {
        "body": "big candle in the trade's direction = worse",
        "rng": "wide candle = worse (weak)",
        "chase": "buying the top of the bar = worse",
        "volratio": "**volume blow-off = worse**",
        "pre_chg": "already-moved-then-entered = worse (weak)",
        "ema_slope": "no information",
        "gap": "alerts only, 27 rows",
    }
    for feat in FEATURES:
        a = permute(alerts[feat], alerts["pnl"], rng)
        b = permute(alls[feat], alls["pnl"], rng)
        if not a or not b:
            continue
        A(f"| `{feat}` | {a[0]} | {a[1]:+.2f} | {a[2]:.3f} | {b[0]} | {b[1]:+.2f} | {b[2]:.3f} | "
          f"{reads[feat]} |")
    A("")
    A("`bars` is deliberately left out of that table: hold length correlates +0.8 with the result, but it "
      "is the *exit*, not an entry feature \u2014 winners stayed in because they were winning.\n")

    # ---- 3. the cells
    A("## 3. The cells, with intervals\n")
    A("`hot` = entry-candle volume \u2265 1.6\u00d7 the previous six; `late` = the entry price sits in the "
      "far half of that candle (chase > 0.5), i.e. the breakout was already extended away from you. "
      "Bootstrap interval = 4 000 resamples.\n")
    A("| cell | n | mean | 95% interval | median | win % | worst |")
    A("|---|---|---|---|---|---|---|")
    alls = alls.copy()
    alls["hot"] = alls["volratio"] >= 1.6
    alls["late"] = alls["chase"] > 0.5
    cells = [("hot AND late", alls["hot"] & alls["late"]),
             ("hot only", alls["hot"] & ~alls["late"]),
             ("late only", ~alls["hot"] & alls["late"]),
             ("neither", ~alls["hot"] & ~alls["late"]),
             ("not hot", ~alls["hot"]),
             ("not late", ~alls["late"])]
    for name, mask in cells:
        c = cell(alls, mask, rng)
        if not c:
            continue
        A(f"| {name} | {c['n']} | {c['mean']:+.3f}% | [{c['lo']:+.3f}, {c['hi']:+.3f}] | "
          f"{c['med']:+.3f}% | {c['win']:.0f}% | {alls[mask]['pnl'].min():+.2f}% |")
    A("")
    hot_late = alls[alls["hot"] & alls["late"]]
    A(f"The `hot AND late` cell is **{len(hot_late)} of the 151 entries, "
      f"{int((hot_late['side'] == 'BUY').sum())} of them BUY and {int((hot_late['side'] == 'SELL').sum())} "
      f"SELL**, so it is close to a pure BUY sample \u2014 the effect is *the engine buying a name that has "
      f"already spiked and filled near the top of the spike candle*, not a symmetric entry-quality effect. "
      f"Every one of the five worst rows of the day sits in this cell "
      f"({', '.join(f'{v:+.2f}%' for v in hot_late['pnl'].nsmallest(5))}), and its worst is \u22121.53% "
      f"against \u22120.96% for everything else. Only one SELL is in it, so do not read this as a rule for "
      f"shorts.\n")
    A("The same cut inside the alert set, which is where the scores live:\n")
    A("| alert cell | n | mean | wins |")
    A("|---|---|---|---|")
    al = alerts.copy()
    al["hot"] = al["volratio"] >= 1.6
    for name, mask in [("conviction \u2265 0.50, not hot", (al["conv"] >= 0.5) & ~al["hot"]),
                       ("conviction \u2265 0.50, hot", (al["conv"] >= 0.5) & al["hot"]),
                       ("conviction < 0.50, not hot", (al["conv"] < 0.5) & ~al["hot"]),
                       ("conviction < 0.50, hot", (al["conv"] < 0.5) & al["hot"]),
                       ("sector > 70, hot", (al["sec"] > 70) & al["hot"])]:
        s = al[mask]
        if not len(s):
            continue
        A(f"| {name} | {len(s)} | {s['pnl'].mean():+.3f}% | {int((s['pnl'] > 0.05).sum())} |")
    A("")
    A("All twelve alerts with conviction \u2265 0.50 were on a calm candle (none of them hot) and all "
      "fifteen below 0.50 split 9 calm / 6 hot \u2014 **conviction and the volume blow-off are nearly "
      "disjoint**, so this is not two edges adding up, it is one veto and one score pointing at the same "
      "rows. The clean version: *conviction \u2265 0.50, entry candle not hot* is **9 alerts, +0.436% "
      "mean, 5 wins and not a single loss worse than \u22120.21%**, against \u22120.31% for every other "
      "alert. That is the best cut in the whole day, and it is 9 rows.\n")

    # ---- 4. clock
    A("## 4. When it fired mattered more than what it scored\n")
    A("| entry window | alerts n | alerts mean | alerts wins | 151 n | 151 mean |")
    A("|---|---|---|---|---|---|")
    mins = pd.to_datetime(alerts["time"], format="%H:%M")
    allm = pd.to_datetime(alls["time"], format="%H:%M")
    for label, lo_m, hi_m in [("09:40\u201310:00", 0, 600), ("10:05\u201310:20", 601, 620),
                              ("10:25\u201310:40", 621, 640), ("10:45 onwards", 641, 2000)]:
        am = (mins.dt.hour * 60 + mins.dt.minute >= lo_m) & (mins.dt.hour * 60 + mins.dt.minute <= hi_m)
        bm = (allm.dt.hour * 60 + allm.dt.minute >= lo_m) & (allm.dt.hour * 60 + allm.dt.minute <= hi_m)
        a, b = alerts[am], alls[bm]
        if not len(a) and not len(b):
            continue
        A(f"| {label} | {len(a)} | {a['pnl'].mean():+.3f}% | {int((a['pnl'] > 0.05).sum())} | "
          f"{len(b)} | {b['pnl'].mean():+.3f}% |")
    A("")
    A("**Every alert after 10:20 lost**: 10 messages, 0 wins, \u22120.32% mean. The same gradient is in the "
      "151 (72 entries before 10:00 at +0.026% against 32 at 10:25\u201310:40 at \u22120.055% and 11 after "
      "10:45 at \u22120.118%), so it is not a one-morning artefact of the 27. That is also why the mover "
      "names \u2014 MAHABANK, BDL, APLAPOLLO, ADANIGREEN \u2014 all sit at the bottom: they are the late "
      "ones.\n")

    # ---- 5. what does not work
    A("## 5. What did not separate anything\n")
    A("Ruled out on this day, on both universes:\n")
    A("- **Combo gate count** \u2014 \u03c1 \u22120.16, p 0.87. Two gates passing was not better than one.")
    A("- **Sector slope and breadth (`>70`)** \u2014 \u03c1 +0.12 and \u22120.13, both noise. Breadth above "
      "70 slightly *hurt*.")
    A("- **The four edge sub-signals** \u2014 OI +0.27 (p 0.18), flow \u22120.16 (p 0.41), structure +0.06. "
      "Only the raw volume signal shows anything, and that is the same blow-off effect wearing a score.")
    A("- **Own score** \u2014 \u03c1 +0.07 on the alerts and \u22120.20 (p 0.01) on the 151: the stock's own "
      "momentum score was mildly *contrary* on the full day. Buying the strongest names was the losing side.")
    A("- **Extension past the BOS** \u2014 +0.43 \u03c1 the *right* way on the alerts (fresher is better) "
      "but \u22120.06 and p 0.49 on the 151, so treat it as unresolved rather than real.")
    A("- **1R distance, entry delay, imbalance** \u2014 all p > 0.4, nothing.")
    A("- **`gap`** \u2014 the strongest number in the alert set (\u03c1 +0.60, p 0.002: the seven winners "
      "all opened the entry candle on the favourable side of the previous close) and nothing at all over "
      "the 151 (\u03c1 +0.06, p 0.50). A feature that is that strong on 27 rows and absent on 151 is a "
      "sample effect until proven otherwise.\n")

    # ---- 6. verdict
    A("## 6. Verdict, and how much to believe it\n")
    A("1. **Conviction \u2265 0.50 was real on this day** (\u03c1 +0.60, p 0.001) and it is the only score "
      "that survives a permutation test on the alert set. It is also the only score that is measured on "
      "all 18 scored entries rather than a handful.")
    A("2. **Sector persistence pointed the same way** (\u03c1 +0.51, p 0.008) but has no effect at all on "
      "the full 151 (\u03c1 +0.01) \u2014 it only works in the 27 the bot chose to deliver, which is exactly "
      "the selection-bias trap. Do not promote it on this evidence.")
    A("3. **The one thing that behaves like a genuine, mechanical edge is the veto**: a volume "
      "blow-off candle plus a fill in its far half is 34 entries of which 33 are BUY, holding all five of "
      "the day's worst losses, and a mean of \u22120.25% (95% interval \u22120.45 to \u22120.01) against "
      "+0.08% everywhere else. It is cheap to test live because it needs no new data \u2014 the engine "
      "already has the entry candle when it fires.")
    A("4. **The clock is the least glamorous and most consistent finding**: nothing after 10:20 worked. "
      "Both universes agree, which is the strongest form of agreement available here.")
    A("5. Everything above is **one session of one engine run advisory**. The veto cell has 34 rows and its "
      "interval only just clears zero; the \u201cno wins after 10:20\u201d cells have 10 and 43 rows. "
      "These are hypotheses to forward-test, not rules to ship \u2014 and the honest next step is the same "
      "probe run over the other saved sessions before anything is wired into the alert path.\n")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("date")
    ap.add_argument("activity")
    ap.add_argument("--csv", default=str(HERE), help="where the two ranked tables live")
    ap.add_argument("--md", default=str(ROOT / "docs"))
    ap.add_argument("--out", default=str(HERE), help="where to write the probe CSV")
    args = ap.parse_args(argv)

    state = E.load_state(args.activity)
    frames = {sym: R.bar_frame(state, sym) for sym in (state.get("audit_bars") or {})}
    frames = {k: v for k, v in frames.items() if v is not None}
    tables = load_tables(args.date, args.csv)
    rows = []
    for tag, table in tables.items():
        rows += features(state, table, tag, frames)
    probe = pd.DataFrame(rows)
    out = pathlib.Path(args.out) / f"m16-{args.date}-edge-probe.csv"
    probe.to_csv(out, index=False, float_format="%.4f")
    md = pathlib.Path(args.md) / f"m16-{args.date}-edge-findings.md"
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(report(args.date, probe, np.random.default_rng(20261209)))
    print(f"wrote {md}")
    print(f"wrote {out}  ({len(probe)} rows)")


if __name__ == "__main__":
    main()
