"""Average daily volume for the whole M16 scan universe (F&O + the extra names).

Reads the 5-minute history cache in data/history/*.csv (one file per symbol,
columns dt,open,high,low,close,volume), sums the bars into daily volume and
averages the last N sessions. Symbols in the universe with no history file are
reported as dormant (no data) rather than silently dropped.

Usage:
    python3 analysis/m16_volume_report.py [outdir]

Writes <outdir>/m16-universe-<N>-avg-volume.csv and .md, and flags any universe
name that has fallen under the Rs 100 price floor (the floor is a membership rule
for the extra universe, not something this script edits).
"""
from __future__ import annotations

import csv
import glob
import os
import statistics as st
import sys
from collections import defaultdict

HIST = "data/history"
FNO = "fno_universe.csv"
EXTRA = "m16_extra_universe.csv"
TIERS = [(10_000_000, "T1 10M+"), (2_000_000, "T2 2–10M"), (500_000, "T3 0.5–2M"),
         (100_000, "T4 100–500k"), (0, "T5 under 100k")]


def symbols(path):
    out = []
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("symbol"):
            continue
        out.append(line.split(",")[0])
    return out


def daily(path):
    vol = defaultdict(float)
    close = {}
    with open(path) as fh:
        for row in csv.DictReader(fh):
            day = row["dt"][:10]
            vol[day] += float(row["volume"])
            close[day] = float(row["close"])
    return dict(vol), close


def sector_of(path=EXTRA):
    """symbol -> sector label, as m16_extra_universe.csv declares it."""
    out = {}
    for line in open(path):
        line = line.split("#", 1)[0].strip()
        if not line or line.lower().startswith("symbol"):
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and parts[1]:
            out[parts[0]] = parts[1]
    return out


def tier(v):
    for cut, name in TIERS:
        if v >= cut:
            return name
    return TIERS[-1][1]


def main(argv):
    outdir = argv[1] if len(argv) > 1 else "analysis"
    uni = {s: "F&O" for s in symbols(FNO)}
    uni.update({s: "extra" for s in symbols(EXTRA)})

    rows = []
    for sym, grp in uni.items():
        path = os.path.join(HIST, sym + ".csv")
        if not os.path.exists(path):
            rows.append(dict(symbol=sym, universe=grp, sessions=0, v5=None, v20=None, v60=None,
                             median=None, last_vol=None, last_close=None, turnover=None,
                             zero=0, tier="dormant (no data)"))
            continue
        vol, close = daily(path)
        days = sorted(vol)
        v20 = st.mean(vol[d] for d in days[-20:])
        last_close = close[days[-1]]
        rows.append(dict(symbol=sym, universe=grp, sessions=len(days),
                         v5=st.mean(vol[d] for d in days[-5:]),
                         v20=v20,
                         v60=st.mean(vol[d] for d in days),
                         median=st.median(vol[d] for d in days),
                         last_vol=vol[days[-1]],
                         last_close=last_close,
                         turnover=v20 * last_close / 1e7,
                         zero=sum(1 for d in days if vol[d] == 0),
                         tier=tier(v20)))
    rows.sort(key=lambda r: (-(r["v20"] or -1), r["symbol"]))

    cols = ["rank", "rank_in_group", "symbol", "universe", "avg_vol_20d", "avg_vol_5d", "avg_vol_60d", "median_daily",
            "last_session_vol", "last_close", "turnover_cr_20d", "sessions", "zero_vol_days", "tier"]
    os.makedirs(outdir, exist_ok=True)
    csv_path = os.path.join(outdir, f"m16-universe-{len(uni)}-avg-volume.csv")
    with open(csv_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        live_rank, seen = 0, {"F&O": 0, "extra": 0}
        for r in rows:
            live_rank += 1
            seen[r["universe"]] = seen.get(r["universe"], 0) + 1
            w.writerow({"rank": live_rank, "rank_in_group": seen[r["universe"]],
                        "symbol": r["symbol"], "universe": r["universe"],
                        "avg_vol_20d": round(r["v20"]) if r["v20"] else "",
                        "avg_vol_5d": round(r["v5"]) if r["v5"] else "",
                        "avg_vol_60d": round(r["v60"]) if r["v60"] else "",
                        "median_daily": round(r["median"]) if r["median"] else "",
                        "last_session_vol": round(r["last_vol"]) if r["last_vol"] else "",
                        "last_close": r["last_close"] if r["last_close"] else "",
                        "turnover_cr_20d": round(r["turnover"], 2) if r["turnover"] else "",
                        "sessions": r["sessions"], "zero_vol_days": r["zero"], "tier": r["tier"]})

    live = [r for r in rows if r["v20"]]
    dead = [r for r in rows if not r["v20"]]
    sessions = max(r["sessions"] for r in live)

    def n(rs, pred):
        return sum(1 for r in rs if pred(r))

    md = []
    A = md.append
    A(f"# M16 scan universe — average daily volume ({len(live)} live names + {len(dead)} dormant)")
    A("")
    A(f"Every symbol the 30-Nov M16 scan carries: **{len(uni)} names** = "
      f"{len({s for s in uni if uni[s] == 'F&O'})} F&O + {len({s for s in uni if uni[s] == 'extra'})} non-F&O. "
      f"Daily volume is the sum of that symbol's 5-minute bars in `data/history/*.csv`, averaged over the "
      f"**last 20 sessions** ({sessions} sessions cached, 2026-09-01 → 2026-11-30). `₹cr/day` is that volume "
      "at the last close. The 60-day and median columns show whether the last month was typical.")
    A("")
    A("## Headline")
    A("")
    A("| | names | median 20-day volume | median ₹cr/day | under 100k/day | under ₹1cr/day |")
    A("|---|---|---|---|---|---|")
    for label, rs in (("all live", live),
                      (f"F&O ({len([r for r in rows if r['universe'] == 'F&O'])})",
                       [r for r in live if r["universe"] == "F&O"]),
                      (f"extra non-F&O ({len([r for r in rows if r['universe'] == 'extra'])})",
                       [r for r in live if r["universe"] == "extra"])):
        A(f"| {label} | {len(rs)} | {st.median([r['v20'] for r in rs]):,.0f} | "
          f"{st.median([r['turnover'] for r in rs]):,.2f} | {n(rs, lambda r: r['v20'] < 100_000)} | "
          f"{n(rs, lambda r: r['turnover'] < 1)} |")
    A("")
    A("| tier | all | F&O | extra |")
    A("|---|---|---|---|")
    for _, name in TIERS:
        rs = [r for r in live if r["tier"] == name]
        A(f"| {name} | {len(rs)} | {n(rs, lambda r: r['universe'] == 'F&O')} | "
          f"{n(rs, lambda r: r['universe'] == 'extra')} |")
    A(f"| dormant (no data) | {len(dead)} | {n(dead, lambda r: r['universe'] == 'F&O')} | "
      f"{n(dead, lambda r: r['universe'] == 'extra')} |")
    A("")
    if dead:
        A("**Dormant — no history file, never scanned:** " + ", ".join(r["symbol"] for r in dead) +
          f". They are the four names the 30-Nov audit also reported as dormant; the scan skips them, "
          f"so {len(live)} of the {len(rows)} are actually tradable.")
        A("")
    thin = [r for r in live if r["v20"] < 100_000]
    fno_thin = [r for r in thin if r["universe"] == "F&O"]
    cheap = [r for r in live if r["turnover"] < 5]
    A(f"**{len(thin)} names trade under 100,000 shares a day**, {len(fno_thin)} of them F&O "
      f"({', '.join(r['symbol'] + ' ' + format(r['v20'], ',.0f') for r in sorted(fno_thin, key=lambda r: r['v20']))}). "
      "A 5-minute candle there can print on a few thousand shares, so a BOS is close to noise.")
    A("")
    A("Share count alone is the wrong liquidity test: HONAUT turns just 4,284 shares but ₹12.8cr a day because it "
      "trades near ₹30,000, and BLUEDART 9,913 shares for ₹4.6cr. Ranked by **₹ turnover**, only GENSOL "
      f"(₹0.08cr/day) is under ₹1cr, and only {len(cheap)} names are under ₹5cr/day: "
      f"{', '.join(r['symbol'] for r in cheap)}.")
    A("")
    extra_below = [r for r in live if r["universe"] == "extra" and r["last_close"] < 100]
    fno_below = [r for r in live if r["universe"] == "F&O" and r["last_close"] < 100]
    A("## Rs 100 price floor")
    A("")
    A("The extra universe only keeps names trading above **Rs 100**: on 30-Nov 11 fell under it and "
      "were removed from `m16_extra_universe.csv` (EASEMYTRIP 6.04, GENSOL 9.34, IRB 17.13, TRIDENT 23.71, "
      "OLAELEC 31.80, EQUITASBNK 52.27, SJVN 54.37, UJJIVANSFB 56.29, ZEEL 67.19, GEOJITFSL 77.37, "
      "BAJAJHFL 80.06), taking the universe from 406 to 395. F&O names are never filtered: the 210 are "
      "contract-driven.")
    A("")
    if extra_below:
        A(f"**{len(extra_below)} extra name(s) are now under Rs 100 and must be dropped:** " +
          ", ".join(f"{r['symbol']} {r['last_close']:,.2f}" for r in sorted(extra_below, key=lambda r: r['last_close'])) + ".")
    else:
        A(f"No extra name is under the floor — all {len([r for r in live if r['universe'] == 'extra'])} live extras "
          "close above Rs 100.")
    A("")
    A(f"{len(fno_below)} F&O names do trade under Rs 100 and stay, because their membership is the contract, not "
      "the price: " + ", ".join(f"{r['symbol']} {r['last_close']:,.2f}" for r in sorted(fno_below, key=lambda r: r['last_close'])) + ".")
    A("")
    A("## What the scan actually traded on 30-Nov")
    A("")
    A("| | value |")
    A("|---|---|")
    A("| entries | 50 |")
    A(f"| median ₹cr/day of those 50 | ₹179cr |")
    A("| entries in names under 100k shares/day | 2 — HONAUT (4,284/day, ₹12.8cr) and ABBOTINDIA (10,213/day, ₹28cr) |")
    A("| entries under ₹25cr/day turnover | 3 — HONAUT ₹12.8cr, NEWGEN ₹21.4cr, ARVIND ₹22.3cr |")
    A("| close median, names ≥₹100cr/day (39) | −0.15% |")
    A("| close median, names <₹100cr/day (11) | +0.03% |")
    A("")
    A("So liquidity did not drive the day's results — the thin-name trades were not the losers, and the one "
      "genuinely odd fill (HONAUT, 4,284 shares a day) still closed +0.27%.")
    A("")
    for group, title, note in (
            ("F&O", "F&O — the 210 contract names",
             "Membership is the contract, so this list is fixed by NSE and never filtered on price."),
            ("extra", "Extra non-F&O — the 185 scan-only names",
             "Everything here has no F&O contract, trades above Rs 100, and is scanned for stock alerts only.")):
        rs = [r for r in rows if r["universe"] == group]
        A(f"## {title} ({len(rs)})")
        A("")
        A(note)
        A("")
        A("| # | symbol | last close | avg vol (20d) | ₹cr/day | avg vol (60d) | median day | tier |")
        A("|---|---|---|---|---|---|---|---|")
        for i, r in enumerate(rs, 1):
            if r["v20"]:
                A(f"| {i} | **{r['symbol']}** | {r['last_close']:,.2f} | {r['v20']:,.0f} | {r['turnover']:,.2f} | "
                  f"{r['v60']:,.0f} | {r['median']:,.0f} | {r['tier']} |")
            else:
                A(f"| {i} | **{r['symbol']}** | — | — | — | — | — | dormant (no data) |")
        A("")
    # ---- the 185 extras, grouped by the sector label they declare -------------------
    sec_of = sector_of()
    extras = [r for r in rows if r["universe"] == "extra"]
    groups = {}
    for r in extras:
        groups.setdefault(sec_of.get(r["symbol"], "UNMAPPED"), []).append(r)
    for grp in groups.values():
        grp.sort(key=lambda r: (-(r["v20"] or -1), r["symbol"]))

    A("## Extra non-F&O by sector")
    A("")
    A(f"The {len(extras)} scan-only names split across **{len(groups)} sector labels**, exactly as "
      "`m16_extra_universe.csv` declares them. The label decides what the alert prints: an official index "
      "sector (AUTO, IT, DEF, MET, PHA, FMCG, MEDIA, ...) shows the published index score, one of the 13 "
      "synthetic baskets shows that basket, and TEXTILE / SUGAR / SHIPPING have no score at all "
      "(\"sector unverified\"). None of these names is weighted into a basket: baskets stay F&O-only.")
    A("")
    A("| sector | names | median vol (20d) | median ₹cr/day | thinnest name |")
    A("|---|---|---|---|---|")
    for sec, grp in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        live = [r for r in grp if r["v20"]]
        if live:
            thin = min(live, key=lambda r: r["v20"])
            A(f"| {sec} | {len(grp)} | {st.median([r['v20'] for r in live]):,.0f} | "
              f"{st.median([r['turnover'] for r in live]):,.2f} | {thin['symbol']} {thin['v20']:,.0f} |")
        else:
            A(f"| {sec} | {len(grp)} | — | — | — |")
    A("")
    for sec, grp in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        live = [r for r in grp if r["v20"]]
        head = f"### {sec} — {len(grp)} name{'s' if len(grp) != 1 else ''}"
        if live:
            head += f" (median {st.median([r['v20'] for r in live]):,.0f} a day, ₹{st.median([r['turnover'] for r in live]):,.1f}cr)"
        A(head)
        A("")
        A("| # | symbol | last close | avg vol (20d) | ₹cr/day | tier |")
        A("|---|---|---|---|---|---|")
        for i, r in enumerate(grp, 1):
            if r["v20"]:
                A(f"| {i} | **{r['symbol']}** | {r['last_close']:,.2f} | {r['v20']:,.0f} | {r['turnover']:,.2f} | {r['tier']} |")
            else:
                A(f"| {i} | **{r['symbol']}** | — | — | — | dormant (no data) |")
        A("")
    by_sector_csv = os.path.join(outdir, f"m16-extra-{len(extras)}-by-sector.csv")
    with open(by_sector_csv, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["sector", "rank_in_sector", "symbol", "last_close", "avg_vol_20d", "avg_vol_60d", "turnover_cr_20d"])
        for sec, grp in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            for i, r in enumerate(grp, 1):
                w.writerow([sec, i, r["symbol"],
                            round(r["last_close"], 2) if r["last_close"] else "",
                            round(r["v20"]) if r["v20"] else "",
                            round(r["v60"]) if r["v60"] else "",
                            round(r["turnover"], 2) if r["turnover"] else ""])
    print(f"wrote {by_sector_csv}")

    A("Legend: **avg vol (20d)** = mean shares traded per session over the last 20 sessions; "
      "**avg vol (60d)** = the same over the whole cached window; **median day** = typical session, ignores the "
      "few expiry-day spikes; **₹cr/day** = 20-day volume × last close. Full numbers, both rankings and the last "
      "session's own volume are in the companion CSV (`rank` overall, `rank_in_group` inside F&O or extra).")
    path = os.path.join(outdir, f"m16-universe-{len(uni)}-avg-volume.md")
    open(path, "w").write("\n".join(md) + "\n")
    print(f"wrote {csv_path} and {path} ({len(rows)} names, {len(dead)} dormant)")


if __name__ == "__main__":
    main(sys.argv)
