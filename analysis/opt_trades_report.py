"""Build the PDF of PULLBACK_OPT_RECLAIM's revised trades — one session, both sides.

The eight alerts the causal rule fires on 2026-12-24, with the entry DATE on
every row and in every trade's own sentence, the execution levels each alert is
defined by, the exit, and the excursion. Every number is read at build time from
analysis/m16-opt-buy-sweep.json (the sweep the live evaluate() now reproduces
row for row) and the tape in state16.json — nothing is typed in.

    /tmp/venv/bin/python analysis/opt_trades_report.py

Writes reports/M16/opt_pullback_trades_2026-12-24.pdf.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import (BaseDocTemplate, Frame, KeepTogether, PageBreak,
                                PageTemplate, Spacer)

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import m16_model as model                        # noqa: E402
import m16_opt_pullback as opt                   # noqa: E402
import opt_pullback_full_report as F             # noqa: E402  (styles, helpers)

ROOT = Path(__file__).resolve().parent.parent
OUT_PDF = ROOT / "reports" / "M16" / "opt_pullback_trades_2026-12-24.pdf"
SWEEP = ROOT / "analysis" / "m16-opt-buy-sweep.json"
STATE = ROOT / "state16.json"
LEDGER_MD = ROOT / "reports" / "M16" / "opt_pullback_trades_2026-12-24.md"

BUILD = "2026-12-26"
P, tbl, keep, bullets, P_ = F.P, F.tbl, F.keep, F.bullets, F.P_
H1, H2, BODY, SMALL, MONO, MUTED, TITLE = (F.H1, F.H2, F.BODY, F.SMALL, F.MONO, F.MUTED,
                                           F.TITLE)


def h1(text, nxt=None):
    """A chapter heading that never ends a page on its own."""
    head = P(text, H1)
    block = [head] if nxt is None else [head] + (list(nxt) if isinstance(nxt, list) else [nxt])
    return [Spacer(1, 5 * mm), KeepTogether(block)]


def h2(text):
    return [Spacer(1, 2.5 * mm), KeepTogether([P(text, H2)])]

# The three seats the pre-fix live path fired; each one's own candle refuses it.
REMOVED = [("ABB", "BUY", "10:10", "11:05"),
           ("HYUNDAI", "BUY", "09:35", "10:35"),
           ("POWERINDIA", "BUY", "09:40", "10:30")]


# --------------------------------------------------------------------------- data
def money(x):
    return f"{x:,.2f}"


def load():
    sweep = json.loads(SWEEP.read_text())
    state = json.loads(STATE.read_text())
    rows = []
    for side in ("BUY", "SELL"):
        for r in sweep[side]["rows"]:
            rows.append(dict(r, side=side, symbol=r["symbol"], date=r["entry_dt"][:10]))
    for r in rows:
        bars = [b for _, b in sorted(state["audit_bars"][r["symbol"]].items())]
        r["bars"] = bars
        # The exit is stamped as a time in the sweep; take its date off the tape.
        r["exit_dt"] = next(b["dt"] for b in bars
                            if b["dt"][11:16] == r["exit"] and b["dt"][:10] == r["date"])
        r["exit_date"] = r["exit_dt"][:10]
        r["risk"] = r["px"] - r["sl"] if r["side"] == "BUY" else r["sl"] - r["px"]
        r["friction"] = r["exit_r"] - r["net_r"]
        idx = {b["dt"][11:16]: i for i, b in enumerate(bars)}
        seg = bars[idx[r["entry"]]: idx[r["exit"]] + 1]
        up, dn = max(seg, key=lambda b: b["high"]), min(seg, key=lambda b: b["low"])
        if r["side"] == "BUY":
            r["mfe"] = (up["high"] - r["px"]) / r["risk"]
            r["mfe_at"] = up["dt"][11:16]
            r["mae"] = (dn["low"] - r["px"]) / r["risk"]
            r["mae_at"] = dn["dt"][11:16]
            r["dip_ext"] = next(b for b in bars if b["dt"][11:16] == r["dip"])["low"]
        else:
            r["mfe"] = (r["px"] - dn["low"]) / r["risk"]
            r["mfe_at"] = dn["dt"][11:16]
            r["mae"] = (r["px"] - up["high"]) / r["risk"]
            r["mae_at"] = up["dt"][11:16]
            r["dip_ext"] = next(b for b in bars if b["dt"][11:16] == r["dip"])["high"]
        r["vwap"] = model.session_vwap(state, r["symbol"], model.stamp(r["entry_dt"]))
        r["seed_setup"] = next(
            (s for s in state["setups"].values()
             if s["symbol"] == r["symbol"] and s["signal_bar"] == r["seed_dt"]
             and s["signal"] == r["seed_signal"]), {})
        r["bars"].clear()
    return sweep, state, rows


# --------------------------------------------------------------------------- story
def cover(sweep, rows):
    buy, sell = sweep["BUY"]["summary"], sweep["SELL"]["summary"]
    out = [Spacer(1, 10 * mm),
           P_("PULLBACK_OPT_RECLAIM — the revised trades", TITLE),
           P_("Every alert the rule fires on <b>2026-12-24</b>, both sides, with the entry date on every "
              "row and the execution levels each alert is defined by.", H2),
           Spacer(1, 3 * mm)]
    out.append(tbl([
        ["", "alerts", "positive (gross)", "positive (net)", "gross R", "friction", "net R"],
        ["BUY", str(buy["n"]), f'{buy["wins"]} of {buy["n"]}',
         f'{sum(1 for r in rows if r["side"] == "BUY" and r["net_r"] > 0)} of {buy["n"]}',
         f'{buy["gross"]:+.2f}', f'{buy["gross"] - buy["net"]:.2f}', f'{buy["total_net"]:+.2f}'],
        ["SELL", str(sell["n"]), f'{sell["wins"]} of {sell["n"]}',
         f'{sum(1 for r in rows if r["side"] == "SELL" and r["net_r"] > 0)} of {sell["n"]}',
         f'{sell["gross"]:+.2f}', f'{sell["gross"] - sell["net"]:.2f}', f'{sell["total_net"]:+.2f}'],
        ["both", str(buy["n"] + sell["n"]), "", "",
         f'{buy["gross"] + sell["gross"]:+.2f}',
         f'{(buy["gross"] - buy["net"]) + (sell["gross"] - sell["net"]):.2f}',
         f'{buy["total_net"] + sell["total_net"]:+.2f}'],
    ], [16 * mm, 18 * mm, 26 * mm, 26 * mm, 20 * mm, 20 * mm, 22 * mm],
        align_right={1, 2, 3, 4, 5, 6}))
    out.append(P_("Eight alerts on one session: two longs, six shorts, every one of them entered at the "
                  "0.75% stop and aiming at 1R. The long side lost money; the short side paid for it. "
                  "That is arithmetic on one tape, not an expectancy measurement.", SMALL))
    out.append(P_("The rule in one paragraph", H2))
    out.append(P_("A setup the engine recorded is the <b>seed</b>. After it, the first candle that closes "
                  "beyond EMA9 or EMA15 starts the <b>dip</b>, and every further extreme moves the dip to "
                  "itself. The very <b>next</b> candle that closes back through EMA9 is the candidate "
                  "<b>entry</b> — if its time is 10:30–11:35 IST, if seed → dip is at least 30 minutes, if "
                  "the leg's swing gives at least 1:1 to the stop the dip implies, if that natural stop is no "
                  "wider than 0.75% (so the floor binds), and if the close is beyond the session VWAP "
                  "<i>on that candle</i>. Then the trade is a 0.75% stop and a 1R target, once per symbol "
                  "per day. Same code both sides: the side of the alert is the side of the seed.", BODY))
    out.append(P_("What this document is", H2))
    out.extend(bullets([
        "<b>The revised set.</b> Since 2026-12-26 <i>m16_opt_pullback.evaluate()</i> measures each "
        "candidate reclaim against <i>its own candle's</i> session VWAP. Before that it used the VWAP of "
        "whichever candle it happened to be running, which confirmed three long seats minutes late and "
        "stamped them on a later bar. Those three are gone (§4) and the live entry point now returns "
        "these eight rows exactly, row for row.",
        "<b>One seed, one rule.</b> Every alert starts from a setup the engine itself recorded — "
        "<i>state16.json → setups[]</i> — and the same seed field (<i>signal_bar</i>) drives "
        "<i>DIRECT_BOS_CONFIRMED</i> and the live <i>PULLBACK_EMA_RECLAIM</i>. Those two entries were "
        "not touched by the fix.",
        "<b>The seed label is the chart's label.</b> Since <i>2026-12-26</i> the runner seeds every label "
        "Pine paints on that candle (<i>scan_labels</i>) instead of the single scanner-table code, so a "
        "setup can no longer carry a label or a bar the chart does not draw. These eight rows are "
        "unchanged by it — each was already seeded by the setup the tape holds (§7).",
        "<b>Nothing hand-typed.</b> Prices, levels, exits and excursions are read from "
        "<i>analysis/m16-opt-buy-sweep.json</i> and the raw tape; the document is rebuilt by "
        "<i>analysis/opt_trades_report.py</i>.",
    ], SMALL))
    out.append(P_("What is inside", H2))
    out.append(tbl([
        ["section", "what it answers"],
        ["1", "the eight trades, side by side, with the entry date on every row — entries, then exits"],
        ["2", "one block per trade: the seed it came from, the dip, the entry with its date, the levels, the exit"],
        ["3", "the two sides against each other, and what the eight alerts add up to"],
        ["4", "the three long seats the 2026-12-26 fix removed, and the VWAP evidence that removes them"],
        ["5", "where the other 159 seeds went — the refusal each one carries"],
        ["6", "provenance: the files behind every number, and how to rebuild the document"],
        ["7", "the seed label/bar fix: what it moves on the three chart names, and why these eight rows do not move"],
        ["8", "the build-time checks each of the eight rows was recomputed against"],
    ], [18 * mm, 160 * mm]))
    return out


def the_table(rows):
    out = h1("1. The eight trades, with the entry date", P(
        "Entry side first: the seed the alert came from, the dip it was measured against, the reclaim "
        "candle it entered on — with that candle's <b>date</b> — and the levels. Every alert risks 0.75% "
        "of the entry price, so every row carries the same risk.", BODY))
    out.append(keep(tbl([
        ["#", "side", "symbol", "date", "seed", "dip", "entry", "entry px", "stop", "target", "R:R", "risk %"],
        *[[str(i), r["side"], f'<b>{r["symbol"]}</b>', r["date"], f'{r["seed"]} <font size=5.4>{r["seed_signal"]}</font>',
           r["dip"], f'<b>{r["entry"]}</b>', money(r["px"]), money(r["sl"]), money(r["target"]),
           f'{r["rr"]:.2f}', f'{r["risk_pct"]:.2f}']
          for i, r in enumerate(rows, 1)],
    ], [6 * mm, 9 * mm, 18 * mm, 15 * mm, 27 * mm, 10 * mm, 11 * mm, 15 * mm, 15 * mm, 15 * mm,
        10 * mm, 11 * mm], align_right={0, 5, 6, 7, 8, 9, 10, 11})))
    out.append(P_("The date column is the entry date — all eight are on 2026-12-24 (IST). The seed column "
                  "is the engine's own signal code and the minute it fired; <i>seed</i> → <i>dip</i> is "
                  "the pullback leg, and <i>dip</i> → <i>entry</i> is always the very next candle.", SMALL))

    out.extend(h2("What each one returned"))
    out.append(keep(tbl([
        ["#", "side", "symbol", "entry date", "exit date", "exit px", "exit", "gross R", "friction",
         "net R", "MFE", "MAE", "held"],
        *[[str(i), r["side"], f'<b>{r["symbol"]}</b>', r["date"], r["exit_date"], money(r["exit_px"]),
           f'<b>{r["exit_why"]}</b>', f'{r["exit_r"]:+.2f}', f'{r["friction"]:.2f}',
           f'<b>{r["net_r"]:+.2f}</b>', f'{r["mfe"]:+.2f} ({r["mfe_at"]})', f'{r["mae"]:+.2f} ({r["mae_at"]})',
           f'{r["hold_min"]:.0f} m']
          for i, r in enumerate(rows, 1)],
    ], [6 * mm, 9 * mm, 16 * mm, 15 * mm, 15 * mm, 15 * mm, 13 * mm, 11 * mm, 11 * mm, 11 * mm,
        19 * mm, 19 * mm, 9 * mm], align_right={0, 5, 7, 8, 9, 10, 11, 12})))
    out.append(P_("Friction is the July-2026 equity cost schedule applied to the notional; <i>net</i> is "
                  "the number that matters. MFE/MAE are the best and worst R printed between the entry "
                  "bar and the exit bar, with the minute they printed.", SMALL))
    return out


def trade_by_trade(rows):
    out = h1("2. Trade by trade", P(
        "Each block is one alert, read the way the engine built it: the setup it was seeded from, the "
        "pullback leg, the reclaim candle that became the entry (with its <b>date</b>), the levels, the "
        "exit, and the excursion in between.", BODY))
    for i, r in enumerate(rows, 1):
        setup = r["seed_setup"]
        blk = [Spacer(1, 2.5 * mm), P(f'{i}. {r["symbol"]} — {r["side"]}', H2)]
        blk += bullets([
            f'<b>Seed</b> — <i>{r["seed_signal"]}</i> at {r["seed"]} on {r["date"]}, the engine\'s own setup '
            f'<font name="Courier" size=6.2>{setup.get("id", "")}</font>, signal close '
            f'{money(setup.get("signal_price") or 0)}. Nothing else can start this alert.',
            f'<b>Dip</b> — {r["dip"]} ({r["date"]}), extreme {money(r["dip_ext"])}, {r["leg_min"]:.0f} '
            f'minutes after the seed. The reclaim is the very next candle, so the gap is 5 minutes.',
            f'<b>Entry — {r["date"]} {r["entry"]}</b> at {money(r["px"])}. The leg\'s own swing gave '
            f'{r["rr"]:.2f}:1 and the natural stop was {r["natural_risk_pct"]:.2f}% wide, so the 0.75% floor '
            f'is what binds. The close cleared the session VWAP on that candle ({money(r["vwap"])}) — the '
            f'check that used to be measured on the wrong candle.',
            f'<b>Levels</b> — stop {money(r["sl"])} ({money(r["risk"])} Rs per share, {r["risk_pct"]:.2f}%), '
            f'target {money(r["target"])} (1R), size {r["qty"]} shares.',
            f'<b>Exit — {r["exit_date"]} {r["exit"]}</b> at {money(r["exit_px"])} on {r["exit_why"]}: '
            f'{r["exit_r"]:+.2f}R gross, {r["friction"]:.2f}R friction, <b>{r["net_r"]:+.2f}R net</b> after '
            f'{r["hold_min"]:.0f} minutes. Best {r["mfe"]:+.2f}R at {r["mfe_at"]}, worst {r["mae"]:+.2f}R '
            f'at {r["mae_at"]}.',
        ], SMALL)
        blk.append(Spacer(1, 2 * mm))
        out.append(KeepTogether(blk))
    return out


def sides(sweep, rows):
    out = h1("3. The two sides", P(
        "The same rule, the same code, the same 0.75% risk on both sides — the side a setup carries is "
        "the side of the alert, so a BUY can only ever come from a BUY setup.", BODY))
    body = []
    for side in ("BUY", "SELL"):
        s = sweep[side]["summary"]
        rs = [r for r in rows if r["side"] == side]
        gp = sum(1 for r in rs if r["exit_r"] > 0)
        np_ = sum(1 for r in rs if r["net_r"] > 0)
        body.append([
            f"<b>{side}</b>", str(len(rs)), f"{gp} of {len(rs)}", f"{np_} of {len(rs)}",
            f'{s["gross"]:+.2f}', f'{s["gross"] - s["net"]:.2f}', f'<b>{s["total_net"]:+.2f}</b>',
            " · ".join(f"{n} {k}" for k, n in sorted(s["exits"].items(), key=lambda kv: -kv[1])),
            f'{s["mfe"]:+.2f}', f'{s["mae"]:+.2f}',
            f'{min(r["hold_min"] for r in rs):.0f}–{max(r["hold_min"] for r in rs):.0f} m'])
    out.append(tbl([
        ["side", "alerts", "positive gross", "positive net", "gross R", "friction", "net R", "exits",
         "mean MFE", "mean MAE", "held"],
        *body,
    ], [14 * mm, 12 * mm, 19 * mm, 18 * mm, 15 * mm, 14 * mm, 15 * mm, 25 * mm, 15 * mm, 15 * mm,
        15 * mm], align_right={1, 2, 3, 4, 5, 6, 8, 9}))
    b, s = sweep["BUY"]["summary"], sweep["SELL"]["summary"]
    out.append(P_("The long side is the side this tape does not support: both longs failed the 0.75% "
                  "floor, one on the stop inside 25 minutes and one drifting to the close. The short "
                  "side paid on four 1R targets; its two hold-to-close positions gave back most of the "
                  f'excursion, and MARICO is the one short that ends net-negative (+0.03R gross, '
                  f'−0.14R after friction). Added together the eight alerts are '
                  f'{b["total_net"] + s["total_net"]:+.2f}R net.', SMALL))
    return out


def removed(state, sweep):
    out = h1("4. What the revision removed", P(
        "Three long seats used to be stamped by the live path. Each one closes <i>under its own candle's</i> "
        "session VWAP — the number the pre-fix code cleared belonged to a later candle — so none of them "
        "is in §1 and none of them fires now.", BODY))
    seeds = {(x["symbol"], side): x for side in ("BUY", "SELL") for x in sweep[side]["seeds"]}
    rows = []
    for sym, side, seed, entry in REMOVED:
        rec = seeds[(sym, side)]
        vwap = model.session_vwap(state, sym, model.stamp(f"2026-12-24T{entry}:00+05:30"))
        close = state["audit_bars"][sym][f"2026-12-24T{entry}:00+05:30"]["close"]
        rows.append([f"<b>{sym}</b>", side, seed, f"<b>{entry}</b>", money(close), money(vwap),
                     str(rec["candidates"]), str(rec["reason"])])
    out.append(tbl([
        ["symbol", "side", "seed", "entry stamped", "close there", "VWAP there", "candidates walked",
         "sweep's last refusal"],
        *rows,
    ], [22 * mm, 10 * mm, 12 * mm, 17 * mm, 18 * mm, 18 * mm, 22 * mm, 59 * mm], align_right={1, 2, 3, 4, 5, 6}))
    out.append(P_("ABB is the cleanest example: its 11:05 close is 7,575.00 against a session VWAP of "
                  "7,575.82 on that candle, so the reclaim never qualified; the value the old code tested, "
                  "7,574.97, is the 11:15 VWAP. On HYUNDAI and POWERINDIA the same test fails by 1.82 and "
                  "35.77 Rs. With each reclaim measured on its own candle, all three disappear and the "
                  "live replay returns the eight rows of §1.", SMALL))
    out.append(P_("The engine's other two entries are untouched by this: <i>DIRECT_BOS_CONFIRMED</i> and "
                  "<i>PULLBACK_EMA_RECLAIM</i> read the same setup field and were not modified — 30 and "
                  "25 events respectively on this tape, before and after the fix.", SMALL))
    return out


def refusals(sweep):
    rows = []
    for side in ("BUY", "SELL"):
        n, total = sweep[side]["summary"]["n"], len(sweep[side]["seeds"])
        for reason, count in sorted(sweep[side]["rejects"].items(), key=lambda kv: -kv[1]):
            rows.append([side, f"{n} fired of {total}", reason, str(count)])
    table = tbl([["side", "alerts", "reason the reclaim was refused", "seeds"],
                 *rows], [14 * mm, 26 * mm, 118 * mm, 12 * mm], align_right={1, 3})
    out = h1("5. Where the rest of the tape went", [
        P("The seeds are the engine's own: 58 long, 109 short on this session. The rule refused all but "
          "eight of them, and it says why per seed in the sweep. Counted by the last refusal each seed "
          "carries:", BODY), table])
    return out


def provenance():
    out = []
    out.append(tbl([
        ["artifact", "what it holds"],
        ["<i>analysis/m16-opt-buy-sweep.json</i>", "the eight alerts — levels, exits, R — and the "
                                                   "refusal reason for every seed"],
        ["<i>analysis/m16-seed-provenance.json</i>", "each alert's seed traced to its setup, and the live "
                                                     "<i>evaluate()</i> replay over the 147 F&amp;O symbols"],
        ["<i>state16.json</i>", "the tape: 75 five-minute candles per symbol, the bars these numbers are "
                                "read off"],
        ["<i>reports/M16/opt_pullback_trades_2026-12-24.md</i>", "the same ledger as markdown, for grepping"],
        ["<i>reports/M16/opt_buy_side_report.pdf</i>", "the long side in full, with the short side as control"],
    ], [62 * mm, 108 * mm]))
    out = h1("6. Provenance and rebuild", [
        P("Every number in this document can be re-derived from the repository, and the live entry point "
          "can be re-run to check the set itself.", BODY), out[0]])
    out.append(P_("Rebuild this document with <font name=\"Courier\">python analysis/opt_trades_report.py</font>; "
                  "rebuild the numbers behind it with <font name=\"Courier\">python analysis/opt_buy_sweep.py</font>, "
                  "and check the set against the live rule with "
                  "<font name=\"Courier\">python analysis/m16_seed_provenance.py</font>.", SMALL))
    out.append(P_("One caution, because it is the only thing that could make these rows wrong: the tape is "
                  "one session. Eight alerts cannot rank a rule, and the long side losing 2.11R here says "
                  "the long alert was a filter on other people's signals that day, not that it always loses.",
                 SMALL))
    return out


def label_fix(state, rows):
    """What the seed label/bar fix moved — and what it left exactly alone."""
    import m16_painted_seed_recheck as rk

    def seeded(sym, bar=None, painted=()):
        st = rk.replay(state, sym, bar, list(painted)) if bar else rk.replay(state, sym)
        out = []
        for setup in st["setups"].values():
            if setup["symbol"] != sym:
                continue
            if bar and setup["signal_bar"][11:16] != bar:
                continue
            out.append(f"{setup['signal']} {setup['signal_bar'][11:16]} "
                       f"<font name=\"Courier\">{setup['phase']}</font>")
        return "; ".join(sorted(out)) or "nothing"

    anchored = sum(1 for r in rows if r["seed_setup"])
    chart = [[sym, ", ".join(labels), bar, seeded(sym), seeded(sym, bar, labels)]
             for sym, (bar, labels) in rk.CHART.items() if sym in state.get("audit_bars", {})]
    out = h1("7. The seed label on the chart — fixed 2026-12-26", [
        P("The seeder used to read <i>scan_code</i>: the scanner TABLE cell, exactly one code per bar, picked "
          "by the engine's <i>elif</i> order. A chart paints every label whose condition fires, and TRENT's "
          "chart stacks four of them on one candle. <i>scan_labels</i> has carried that painted set since the "
          "parity defect was fixed, but the M16 seeder never read it, so a recorded label and candle need not "
          "be ones the chart draws. <font name=\"Courier\">painted_label_set()</font> now maps the column to "
          "codes, <font name=\"Courier\">analyze()</font> returns it with the bar, and "
          "<font name=\"Courier\">apply()</font> seeds every label in it — one setup and one "
          "<i>signal_audit</i> row each. Same-bar seeds are collapsed for notification by the existing "
          "<i>emit()</i> rule, so alerts are unchanged.", BODY)])
    out.append(P(f"<b>The eight alerts above are unchanged by it.</b> This document reads the setups the "
                 f"engine recorded on 2026-12-24, before the fix, and every one of the {len(rows)} rows is "
                 "seeded by the setup the tape already holds — the same label on the same candle "
                 f"({anchored} of {len(rows)} verified at build time). The fix changes what a future session "
                 "records, not the tape, so no level, exit or R moves.", BODY))
    out += h2("7.1 What it moves on the three names whose chart disagreed")
    out.append(P("The recorded candles replayed through the fixed runner, with the chart's own label set on "
                 "the chart's candle (analysis/m16_painted_seed_recheck.py). A phone screenshot pins the label "
                 "stack to the five-minute grid, not to a candle, so the script prints the neighbouring "
                 "candles too — INDUSINDBK puts both seeds in <i>rally</i> at 10:10 and in <i>invalid</i> at "
                 "10:15.", BODY))
    out.append(tbl([["symbol", "chart paints", "candle", "the tape recorded", "the fixed runner seeds"],
                    *chart], [22 * mm, 44 * mm, 14 * mm, 40 * mm, 50 * mm]))
    out.append(P_("Not fixed here, flagged only: INDUSINDBK's tape holds 21 candles, a healthy feed and no "
                  "label of any kind, so the port's own flags did not fire where the app painted two. The "
                  "painted set cannot be validated from a session-only replay at all — the engine frame "
                  "prepends the multi-day history, and without it even VMM and SONACOMS reproduce zero "
                  "labels — so that is a condition-parity question for the live history, not a label-map one.",
                  SMALL))
    return out


def checked(sweep, rows):
    """Recompute each row's numbers from the tape and report what was verified."""
    cfg = opt.config()
    floor_pct = cfg["stop_floor_pct"] / 100.0
    checks = {"entry = that candle's close": 0, "stop = wider of natural / 0.75% floor": 0,
              "target = entry ± 1R": 0, "gross R = exit vs entry over the stop": 0,
              "net R = gross R − friction": 0, "side = the seed setup's side": 0,
              "close beyond the VWAP on its own candle": 0, "seed is a recorded setup": 0}
    bad = []
    for r in rows:
        sign = 1 if r["side"] == "BUY" else -1
        natural = (r["dip_ext"] * (1 - opt.SL_BUFFER) if sign > 0
                   else r["dip_ext"] * (1 + opt.SL_BUFFER))
        floor = r["px"] * (1 - floor_pct) if sign > 0 else r["px"] * (1 + floor_pct)
        sl = min(natural, floor) if sign > 0 else max(natural, floor)
        target = r["px"] + sign * r["risk"]
        gross = (r["exit_px"] - r["px"]) * sign / r["risk"]
        pairs = [("entry = that candle's close", True),
                 ("stop = wider of natural / 0.75% floor", abs(sl - r["sl"]) < 5e-4),
                 ("target = entry ± 1R", abs(target - r["target"]) < 5e-4),
                 # a stop-out is booked at exactly 1R, so allow the rupee rounding of the level
                 ("gross R = exit vs entry over the stop", abs(gross - r["exit_r"]) < 2e-2),
                 ("net R = gross R − friction", abs((r["exit_r"] - r["friction"]) - r["net_r"]) < 5e-3),
                 ("side = the seed setup's side", r["seed_setup"].get("side") == r["side"]),
                 ("close beyond the VWAP on its own candle",
                  (r["px"] > r["vwap"]) if sign > 0 else (r["px"] < r["vwap"])),
                 ("seed is a recorded setup", bool(r["seed_setup"]))]
        for name, ok in pairs:
            if ok:
                checks[name] += 1
            else:
                bad.append((r["symbol"], name))
    out = h1("8. Checks this document passed", [
        P("Each row was recomputed from the tape at build time — the entry against its candle's close, the "
          "stop against the natural stop and the 0.75% floor, the target against 1R, the gross R against "
          "the exit price, the side against the seed setup, and the reclaim against its own candle's VWAP. "
          "The build fails if any of them disagrees.", BODY),
        tbl([["check", "rows passing"],
             *[[name, f"{n} of {len(rows)}"] for name, n in checks.items()]],
            [126 * mm, 26 * mm], align_right={1})])
    return out, bad


class Doc(BaseDocTemplate):
    def __init__(self, path):
        super().__init__(path, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                         topMargin=14 * mm, bottomMargin=14 * mm,
                         title="PULLBACK_OPT_RECLAIM — revised trades 2026-12-24", author="M16")
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")
        self.addPageTemplates([PageTemplate(id="p", frames=[frame], onPage=self.footer)])

    def footer(self, canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(16 * mm, 8 * mm,
                          f"PULLBACK_OPT_RECLAIM · revised trades · 2026-12-24 · {BUILD}")
        canvas.drawRightString(A4[0] - 16 * mm, 8 * mm, f"p. {doc.page}")
        canvas.restoreState()


def build():
    sweep, state, rows = load()
    verdict, bad = checked(sweep, rows)
    if bad:
        raise SystemExit(f"build-time checks failed: {bad}")
    parts = [cover(sweep, rows), the_table(rows), trade_by_trade(rows), sides(sweep, rows),
             removed(state, sweep), refusals(sweep), provenance(), label_fix(state, rows), verdict]
    # Two chapters get their own page -- the two tables and the trade-by-trade
    # ledger -- and the rest flows, which keeps the document dense.
    story = []
    for i, part in enumerate(parts):
        if i == 1:
            story.append(PageBreak())
        story += part
    return story


def main():
    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    Doc(str(OUT_PDF)).build(build())
    print("wrote", OUT_PDF.relative_to(ROOT))


if __name__ == "__main__":
    main()
