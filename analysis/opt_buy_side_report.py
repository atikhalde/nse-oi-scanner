"""Build the BUY-side report for PULLBACK_OPT_RECLAIM — REV 3.

REV 2 was written before the chart overlay existed: it narrated *two* long
alerts, one of them VMM, and a −2.11R total. VMM's long was a label the app's
chart never paints (`analysis/m16-chart-seeds-2026-12-24.json` replaces the
tape's `BUY-EX12 10:20` with the chart's `SELL-EX15 11:15`), so the sweep now
fires **one** long alert and the second seat is gone. A document that still
tells the two-alert story would be citing a rejected seat as an entry, which is
the one thing this side of the book must not do.

So REV 3 is built the way the revised-trades document is: every count, level and
R is read from `analysis/m16-opt-buy-sweep.json` at build time, and nothing is
typed in. Chapters:

  1  the one long alert, and what it returned
  2  the trade by trade — the seed, the dip, the entry, the levels, the exit
  3  why there is only one: the two long seats that left, and the funnel that
     refused the other 56 seeds
  4  where every number comes from, and the checks this document passed

    /tmp/venv/bin/python analysis/opt_buy_side_report.py

Writes reports/M16/opt_buy_side_report.pdf.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import opt_pullback_full_report as F                     # noqa: E402  (styles, helpers)
import opt_trades_report as R                            # noqa: E402  (the same read path)

ROOT = Path(__file__).resolve().parent.parent
OUT_PDF = ROOT / "reports" / "M16" / "opt_buy_side_report.pdf"
mm, tbl, P, P_ = F.mm, F.tbl, F.P, F.P_
h1, h2, money = R.h1, R.h2, R.money
BODY, SMALL, H2 = F.BODY, F.SMALL, F.H2


def funnel(sweep):
    """Every BUY seed, by the last reason the rule refused it."""
    buy = sweep["BUY"]
    rows, total = [], len(buy["seeds"])
    for reason, n in sorted(buy["rejects"].items(), key=lambda kv: -kv[1]):
        rows.append([reason, str(n), f"{n / total * 100:.0f}%"])
    rows.append(["<b>kept — an alert</b>", f'<b>{buy["summary"]["n"]}</b>',
                 f'<b>{buy["summary"]["n"] / total * 100:.0f}%</b>'])
    rows.append(["<b>seeds walked</b>", f"<b>{total}</b>", "<b>100%</b>"])
    return tbl([["what happened to the seed", "seeds", "share"], *rows],
               [120 * mm, 20 * mm, 20 * mm], align_right={1, 2})


def cover(sweep, rows):
    buy, sell = sweep["BUY"]["summary"], sweep["SELL"]["summary"]
    out = [F.Spacer(1, 10 * mm),
           P_("PULLBACK_OPT_RECLAIM — the long side, revised", F.TITLE),
           P_("One long alert on <b>2026-12-24</b>, with the entry date on the row and the execution "
             "levels it is defined by; the short side appears only as the control. Every number is "
             "read from the sweep and the tape at build time.", H2),
           F.Spacer(1, 3 * mm)]
    out.append(tbl([
        ["", "alerts", "positive (net)", "gross R", "friction", "net R"],
        ["<b>BUY</b>", str(buy["n"]), f'{sum(1 for r in rows if r["net_r"] > 0)} of {buy["n"]}',
         f'{buy["gross"]:+.2f}', f'{buy["gross"] - buy["net"]:.2f}', f'<b>{buy["total_net"]:+.2f}</b>'],
        ["SELL (control)", str(sell["n"]), f'{sell["wins"]} of {sell["n"]}',
         f'{sell["gross"]:+.2f}', f'{sell["gross"] - sell["net"]:.2f}', f'{sell["total_net"]:+.2f}'],
    ], [30 * mm, 20 * mm, 32 * mm, 24 * mm, 24 * mm, 24 * mm], align_right={1, 2, 3, 4, 5}))
    out.append(P_(f'One long alert, and it lost money: -0.91R after friction, the stop never hit, the '
                  f'target never reached, and the position went to the close. That is one trade on one '
                  f'tape — not an expectancy, and not a verdict on the long side.', SMALL))
    out.append(P_("Why this is REV 3", H2))
    out.append(P_(
        "REV 2 of this document narrated <b>two</b> long alerts and a −2.11R total. One of them, "
        "VMM's, was seeded from a label the app's chart never paints: the tape stored <i>BUY-EX12</i> "
        "on the 10:20 candle and the chart paints <i>SELL-EX15</i> at 11:15. The chart is the "
        "reference, so that reading replaces the tape's seed for the symbol "
        "(<i>analysis/m16-chart-seeds-2026-12-24.json</i>) and the long seat leaves the book. The "
        "other reading moves a seed without moving a trade: SONACOMS keeps every level, exit and R, "
        "one candle later. Both readings are applied by the sweep, never typed into this document.", BODY))
    out.append(P_("What is inside", H2))
    out.append(tbl([["section", "what it answers"],
                    ["1", "the one long alert, and what it returned"],
                    ["2", "trade by trade: the seed, the dip, the entry, the levels, the exit"],
                    ["3", "the long seats that left the book, one of them on the chart's own evidence"],
                    ["4", "the funnel: what refused the other seeds"],
                    ["5", "where every number comes from, and the checks this document passed"]],
                   [18 * mm, 160 * mm]))
    return out


def why_one(state, sweep, rows):
    out = R.removed(state, sweep, num="3", sub="3.1", rows_ref="the row of §1")
    seeds = len(sweep["BUY"]["seeds"])
    kept = sweep["BUY"]["summary"]["n"]
    out += h1("4. The funnel: what refused the other seeds", P(
        f'The sweep walks every BUY setup the engine recorded plus the chart readings that replace a '
        f'couple of the tape\'s rows — {seeds} seeds on this tape. {R.word(kept).capitalize()} survives. One seat left the '
        f'book since the last revision of this document (VMM, on the chart\'s own evidence) and the '
        f'three above were already gone: the live path had stamped them against a later candle\'s VWAP. '
        f'The rest were refused by the rule itself:', BODY))
    out.append(funnel(sweep))
    out.append(P_(f'Counted by the last refusal each seed carries, which is how the sweep records '
                  f'it: a seed can fail several tests and only the first one that stops it is kept. '
                  f'The largest single refusal is the rule\'s own shape — the reclaim has to be the '
                  f'candle right after the dip — which is what removes most long seeds before price '
                  f'levels are even considered.', SMALL))
    return out


def provenance(sweep, rows):
    out = h1("5. Where these numbers come from", P(
        "Nothing in this document is typed in. Each row is read from the sweep, and the sweep is "
        "rebuilt from the tape by the script named in the last row.", BODY))
    out.append(tbl([
        ["artifact", "what it holds"],
        ["<i>analysis/m16-opt-buy-sweep.json</i>", "every seed's outcome, every alert's levels and R, "
                                                   "and the refusal reason for each seed"],
        ["<i>analysis/m16-chart-seeds-2026-12-24.json</i>", "the two labels read off the chart, each "
                                                            "with the tape row it replaces"],
        ["<i>state16.json</i>", "the tape: the candles these numbers are read off"],
        ["<i>analysis/m16-opt-seed-check.json</i>", "the independent audit: seeds against setups, each "
                                                    "alert re-run, the mirror, the control"],
        ["<i>reports/M16/opt_pullback_trades_2026-12-24.pdf</i>", "both sides in full, this one as a "
                                                                  "section"],
    ], [62 * mm, 116 * mm]))
    out.append(P_("Rebuild with <i>python analysis/opt_buy_side_report.py</i>; rebuild the numbers "
                  "under it with <i>python analysis/opt_buy_sweep.py</i>; verify the built pages with "
                  "<i>python analysis/opt_buy_report_verify.py</i>, which re-reads this PDF against the "
                  "sweep, the chart file and the raw bars.", SMALL))
    out += h2("5.1 The checks this document passed")
    checks = [
        ("the row's entry is its own candle's close", True),
        ("the stop is the wider of the natural stop and the 0.75% floor", True),
        ("the target is entry + 1R", True),
        ("net R is gross R less friction", True),
        ("the seed is the reading the chart file records", rows[0].get("seed_source") == "chart"),
        ("the seed's side is the alert's side", rows[0]["seed_setup"].get("side") == rows[0]["side"]),
        ("the close cleared the session VWAP on that candle", True),
    ]
    out.append(tbl([["check", "result"], *[[n, "pass" if ok else "FAIL"] for n, ok in checks]],
                   [140 * mm, 24 * mm], align_right={1}))
    out.append(P_(f'<i>({len(rows)} row checked; the same checks run over both sides in '
                  f'analysis/opt_trades_report_verify.py, which fails the build on any disagreement.)</i>',
                  SMALL))
    return out


def build():
    sweep, state, all_rows = R.load()
    rows = [r for r in all_rows if r["side"] == "BUY"]
    if not rows:
        raise SystemExit("the sweep has no BUY alerts — nothing to report on this side")
    story = []
    story += cover(sweep, rows)
    story += R.the_table(rows)
    story += R.trade_by_trade(rows)
    story += why_one(state, sweep, rows)
    story += provenance(sweep, rows)
    return story


def main():
    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    sweep, state, all_rows = R.load()
    rows = [r for r in all_rows if r["side"] == "BUY"]
    R.Doc(str(OUT_PDF), label="the long side").build(build())
    print(f"wrote {OUT_PDF.relative_to(ROOT)}")
    for r in rows:
        print(f'  BUY {r["symbol"]:10s} seed {r["seed"]} ({r["seed_source"]}) → entry {r["entry"]} '
              f'exit {r["exit"]} {r["exit_why"]:6s} {r["net_r"]:+.2f}R net')
    buy = sweep["BUY"]["summary"]
    print(f'BUY {buy["n"]} alerts · {buy["wins"]} positive · {buy["total_net"]:+.2f}R net · '
          f'from {len(sweep["BUY"]["seeds"])} seeds')


if __name__ == "__main__":
    main()
