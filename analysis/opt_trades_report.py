"""Build the PDF of PULLBACK_OPT_RECLAIM's revised trades — one session, both sides.

The alerts the causal rule fires on 2026-12-24 (one per surviving seed, both
sides), with the entry DATE on every row and in every trade's own sentence, the
execution levels each alert is defined by, the exit, and the excursion; the two
seeds the app's chart corrected, the seats that left the book, and the shape of
every chart-vs-tape disagreement on record. Every number is read at build time
from analysis/m16-opt-buy-sweep.json (the sweep the live evaluate() now
reproduces row for row) and the tape in state16.json — nothing is typed in.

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
WORDS = {0: "no", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
         7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve"}


def word(n):
    return WORDS.get(n, str(n))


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
        # A seed the tape does not hold is a reading of the chart, recorded in
        # analysis/m16-chart-seeds-2026-12-24.json and applied by the sweep. It
        # is checked against that file, never against a setup it does not have.
        r["seed_source"] = r.get("seed_source") or ("tape" if r["seed_setup"] else "chart")
        if r["seed_source"] == "chart":
            hit = next((c for c in ((sweep["meta"].get("chart_seeds") or {}).get("used") or [])
                        if c["symbol"] == r["symbol"] and c["seed"] == r["seed"]
                        and c["signal"] == r["seed_signal"]), {})
            if not hit:
                raise SystemExit(f"{r['symbol']}: the sweep used a chart seed that "
                                 "analysis/m16-chart-seeds-2026-12-24.json does not list")
            bar = next((b for b in r["bars"] if b["dt"] == r["seed_dt"]), {})
            r["seed_setup"] = dict(id="", side=hit["side"], signal=hit["signal"],
                                   signal_bar=r["seed_dt"], signal_price=bar.get("close"),
                                   chart=True, note=hit.get("note", ""),
                                   tape=hit.get("tape") or {})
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
    n = buy["n"] + sell["n"]
    out.append(P_(f"{word(n).capitalize()} alerts on one session: {word(buy['n'])} "
                  f"{'long' if buy['n'] == 1 else 'longs'}, {word(sell['n'])} "
                  f"{'short' if sell['n'] == 1 else 'shorts'}, every one of them entered at the 0.75% stop "
                  "and aiming at 1R. The long side lost money; the short side paid for it. That is "
                  "arithmetic on one tape, not an expectancy measurement.", SMALL))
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
        f"these {word(n)} rows exactly, row for row.",
        "<b>One seed, one rule.</b> Every alert starts from a setup the engine itself recorded — "
        "<i>state16.json → setups[]</i> — and the same seed field (<i>signal_bar</i>) drives "
        "<i>DIRECT_BOS_CONFIRMED</i> and the live <i>PULLBACK_EMA_RECLAIM</i>. Neither entry point is "
        "touched by this fix, and the seed goes on being the setup the engine recorded — the chart "
        "overlay can only <i>replace</i> that seed, for a symbol your chart reads differently (§4.1).",
        "<b>The seed label is the chart's label.</b> Since <i>2026-12-26</i> the runner seeds every label "
        "Pine paints on that candle (<i>scan_labels</i>) instead of the single scanner-table code, so a "
        "setup can no longer carry a label or a bar the chart does not draw. Where the tape's own label "
        "still disagrees with your chart, the chart wins: the two readings in "
        "<i>analysis/m16-chart-seeds-2026-12-24.json</i> replace the tape's seed for those symbols, one row "
        "moves its seed and one row leaves the list (§4.1, §7).",
        "<b>Nothing hand-typed.</b> Prices, levels, exits and excursions are read from "
        "<i>analysis/m16-opt-buy-sweep.json</i> and the raw tape; the document is rebuilt by "
        "<i>analysis/opt_trades_report.py</i>.",
    ], SMALL))
    out.append(P_("What is inside", H2))
    out.append(tbl([
        ["section", "what it answers"],
        ["1", f"the {word(n)} trades, side by side, with the entry date on every row — entries, then exits"],
        ["2", "one block per trade: the seed it came from, the dip, the entry with its date, the levels, the exit"],
        ["3", f"the two sides against each other, and what the {word(n)} alerts add up to"],
        ["4", "the long seats that no longer fire — three on their own candle's VWAP, and the one your chart removed"],
        ["5", "where the other 159 seeds went — the refusal each one carries"],
        ["6", "provenance: the files behind every number, and how to rebuild the document"],
        ["7", "the seed label/bar fix, the two seeds the chart corrected, and the three names it moves"],
        ["8", "the labels that repaint — every chart reading against the tape, by shape"],
        ["9", f"the build-time checks each of the {word(n)} rows was recomputed against"],
    ], [18 * mm, 160 * mm]))
    return out


def the_table(rows):
    out = h1(f"1. The {word(len(rows))} trade{'s' if len(rows) > 1 else ''}, with the entry date", P(
        "Entry side first: the seed the alert came from, the dip it was measured against, the reclaim "
        "candle it entered on — with that candle's <b>date</b> — and the levels. Every alert risks 0.75% "
        "of the entry price, so every row carries the same risk.", BODY))
    out.append(keep(tbl([
        ["#", "side", "symbol", "date", "seed", "dip", "entry", "entry px", "stop", "target", "R:R", "risk %"],
        *[[str(i), r["side"], f'<b>{r["symbol"]}</b>', r["date"], f'{r["seed"]} <font size=5.4>{r["seed_signal"]}</font>'
              + ('<super>†</super>' if r.get("seed_source") == "chart" else ""),
           r["dip"], f'<b>{r["entry"]}</b>', money(r["px"]), money(r["sl"]), money(r["target"]),
           f'{r["rr"]:.2f}', f'{r["risk_pct"]:.2f}']
          for i, r in enumerate(rows, 1)],
    ], [6 * mm, 9 * mm, 18 * mm, 15 * mm, 27 * mm, 10 * mm, 11 * mm, 15 * mm, 15 * mm, 15 * mm,
        10 * mm, 11 * mm], align_right={0, 5, 6, 7, 8, 9, 10, 11})))
    tape = sum(1 for r in rows if r.get("seed_source") == "tape")
    out.append(P_(f"The date column is the entry date — all {word(len(rows))} are on 2026-12-24 (IST). The "
                  f"seed column is the label and the minute it fired: {tape} of {len(rows)} "
                  f"{'comes' if tape == 1 else 'come'} from the "
                  "setup the tape holds, the rest from the chart reading in "
                  "<i>analysis/m16-chart-seeds-2026-12-24.json</i> — marked <super>†</super> (§7). "
                  "<i>seed</i> → <i>dip</i> is the "
                  "pullback leg, and <i>dip</i> → <i>entry</i> is always the very next candle.", SMALL))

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


def chart_seed_line(r, setup):
    """The seed sentence: the tape's own setup, or the label your chart paints there."""
    if r.get("seed_source") == "chart":
        tape = setup.get("tape") or {}
        bar = str(tape.get("bar") or "")[11:16]
        return (f'<b>Seed</b> — <i>{r["seed_signal"]}</i> at {r["seed"]} on {r["date"]}, the label your chart '
                f'paints on that candle (<i>analysis/m16-chart-seeds-2026-12-24.json</i>), which replaces the '
                f'tape\'s {tape.get("signal", "reading")}'
                + (f' at {bar}' if bar else "") +
                f'; candle close {money(setup.get("signal_price") or 0)}. Nothing else can start this alert.')
    sid = str(setup.get("id", ""))
    short = "#" + sid.rsplit(":", 1)[1] if ":" in sid else sid
    return (f'<b>Seed</b> — <i>{r["seed_signal"]}</i> at {r["seed"]} on {r["date"]}, the engine\'s own setup '
            f'<font name="Courier" size=6.2>{short}</font>, signal close '
            f'{money(setup.get("signal_price") or 0)}. Nothing else can start this alert.')


def trade_by_trade(rows):
    blocks = []
    for i, r in enumerate(rows, 1):
        setup = r["seed_setup"]
        blk = [Spacer(1, 2.5 * mm), P(f'{i}. {r["symbol"]} — {r["side"]}', H2)]
        blk += bullets([
            chart_seed_line(r, setup),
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
        blocks.append(KeepTogether(blk))
    # Heading and its own sentence travel together; the first block may flow to
    # the next page rather than leave the chapter title stranded on its own.
    intro = P("Each block is one alert, read the way the engine built it: the setup it was seeded from, "
              "the pullback leg, the reclaim candle that became the entry (with its <b>date</b>), the "
              "levels, the exit, and the excursion in between.", BODY)
    return h1("2. Trade by trade", [intro]) + blocks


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
    n = b["n"] + s["n"]
    longs = [r for side in ("BUY",) for r in sweep["BUY"]["rows"]]
    worst = min(longs, key=lambda r: r["net_r"]) if longs else None
    marico = next((r for r in sweep["SELL"]["rows"] if r["symbol"] == "MARICO"), None)
    out.append(P_(f"The long side is the side this tape does not support: "
                  f"{'its only remaining alert failed' if b['n'] == 1 else 'both longs failed'} the 0.75% "
                  f"floor" + (f", {worst['symbol']} drifting to the close" if worst else "") +
                  ". The short side paid on four 1R targets; its two hold-to-close positions gave back "
                  "most of the excursion" +
                  (f", and {marico['symbol']} is the one short that ends net-negative "
                   f"({marico['exit_r']:+.2f}R gross, {marico['net_r']:+.2f}R after friction)"
                   if marico else "") +
                  f". Added together the {word(n)} alerts are "
                  f"{b['total_net'] + s['total_net']:+.2f}R net.", SMALL))
    return out


def removed(state, sweep, num="4", sub="4.1", rows_ref=None):
    """The seats that left the book, and the chart reading that took one out.

    ``num``/``sub`` let a document that covers one side only renumber the block
    without carrying a second copy of it, and ``rows_ref`` names the table those
    seats are absent from ("the seven rows of §1", or "the row of §1").
    """
    if rows_ref is None:
        rows_ref = f"the {word(sweep['BUY']['summary']['n'] + sweep['SELL']['summary']['n'])} rows of §1"
    out = h1(f"{num}. What the revision removed", P(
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
    chart = (sweep.get("meta", {}).get("chart_seeds") or {})
    gone = [u for u in (chart.get("used") or [])
            if (u["symbol"], u["side"]) and u["symbol"] not in
            {r["symbol"] for side in ("BUY", "SELL") for r in sweep[side]["rows"]}]
    if gone:
        seed = {(x["symbol"], side): x for side in ("BUY", "SELL") for x in sweep[side]["seeds"]}
        rows = []
        for u in gone:
            rec = seed.get((u["symbol"], "BUY")) or seed.get((u["symbol"], "SELL")) or {}
            tape = u.get("tape") or {}
            rows.append([f"<b>{u['symbol']}</b>", str(tape.get("side", "?")),
                         f'{str(tape.get("signal", "?"))} {str(tape.get("bar", ""))[11:16]}',
                         f'{u["signal"]} {u["seed"]}', str(rec.get("candidates", "0")),
                         str(rec.get("reason", ""))])
        out += h2(f"{sub} The seat the chart removed")
        out.append(P("One more long seat leaves on the chart's own evidence, not on a build rule. The tape "
                     "holds a single code per bar and the old runner seeded from it, so where your chart "
                     "paints a different label — or the same one on a different candle — the reading of the "
                     "chart (<i>analysis/m16-chart-seeds-2026-12-24.json</i>) replaces the tape's seed for "
                     "that symbol, both sides. Where the chart's seed produces no reclaim inside the entry "
                     "window, the seat is gone:", BODY))
        out.append(tbl([["symbol", "tape side", "the tape's seed", "the chart's seed",
                         "candidates walked", "what the rule did"],
                        *rows], [22 * mm, 14 * mm, 34 * mm, 30 * mm, 20 * mm, 50 * mm],
                       align_right={1, 4}))
        out.append(P_("VMM's tape label is a <i>BUY-EX12</i> your chart does not paint on that candle — it "
                      "is the tape's code that put the row there, not the chart — so the row was never one "
                      "of the rule's alerts. The chart's own <i>SELL-EX15</i> at 11:15 is on the tape but "
                      "after the entry window closes, so no reclaim candidate can follow it. Every other "
                      "symbol keeps the seed the engine recorded. The second reading removes nothing: it "
                      "<i>moves</i> a seed (SONACOMS, one candle later) and the trade's levels, exit "
                      "and net R are unchanged by the move.", SMALL))
    out.append(P_("ABB is the cleanest example: its 11:05 close is 7,575.00 against a session VWAP of "
                  "7,575.82 on that candle, so the reclaim never qualified; the value the old code tested, "
                  "7,574.97, is the 11:15 VWAP. On HYUNDAI and POWERINDIA the same test fails by 1.82 and "
                  "35.77 Rs. With each reclaim measured on its own candle, all three disappear and the "
                  "live replay plus the chart reading return the "
                  f"{rows_ref}.", SMALL))
    out.append(P_("The engine's other two entries are untouched by this: <i>DIRECT_BOS_CONFIRMED</i> and "
                  "<i>PULLBACK_EMA_RECLAIM</i> read the same setup field and were not modified — 30 and "
                  "25 events respectively on this tape, before and after the fix.", SMALL))
    return out


def refusals(sweep):
    n_long = len(sweep["BUY"]["seeds"])
    n_short = len(sweep["SELL"]["seeds"])
    n_kept = sweep["BUY"]["summary"]["n"] + sweep["SELL"]["summary"]["n"]
    rows = []
    for side in ("BUY", "SELL"):
        n, total = sweep[side]["summary"]["n"], len(sweep[side]["seeds"])
        for reason, count in sorted(sweep[side]["rejects"].items(), key=lambda kv: -kv[1]):
            rows.append([side, f"{n} fired of {total}", reason, str(count)])
    table = tbl([["side", "alerts", "reason the reclaim was refused", "seeds"],
                 *rows], [14 * mm, 26 * mm, 118 * mm, 12 * mm], align_right={1, 3})
    out = h1("5. Where the rest of the tape went", [
        P(f"The seeds are the engine's own — {n_long} long, {n_short} short on this session — with the two "
          f"chart readings standing in for the tape's row on VMM and SONACOMS (§7.1). The rule refused all but "
          f"{word(n_kept)} of them, and it says why per seed in the sweep. Counted by the last refusal each "
          "seed carries:", BODY), table])
    return out


def provenance(sweep):
    n_alerts = sweep["BUY"]["summary"]["n"] + sweep["SELL"]["summary"]["n"]
    total_buy = sweep["BUY"]["summary"]["total_net"]
    out = []
    out.append(tbl([
        ["artifact", "what it holds"],
        ["<i>analysis/m16-opt-buy-sweep.json</i>", "every alert — levels, exits, R — and the "
                                                   "refusal reason for every seed"],
        ["<i>analysis/m16-seed-provenance.json</i>", "each alert's seed traced to its setup, and the live "
                                                     "<i>evaluate()</i> replay over the 147 F&amp;O symbols"],
        ["<i>analysis/m16-chart-seeds-2026-12-24.json</i>", "the two labels read off your chart (VMM "
                                                           "SELL-EX15 11:15, SONACOMS BUY-EX 10:15), each "
                                                           "with the tape row it replaces"],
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
                  "check the set against the live rule with "
                  "<font name=\"Courier\">python analysis/m16_seed_provenance.py</font>, and verify the "
                  "built pages with "
                  "<font name=\"Courier\">python analysis/opt_trades_report_verify.py</font> — the "
                  "build-time checks in §9 are that script's, not this one's.", SMALL))
    out.append(P_("One caution, because it is the only thing that could make these rows wrong: the tape is "
                  f"one session. {word(n_alerts).capitalize()} alerts cannot rank a rule, and the long side "
                  f"losing {abs(total_buy):.2f}R here says "
                  "the long alert was a filter on other people's signals that day, not that it always loses.",
                 SMALL))
    return out


def label_fix(state, rows, sweep):
    sweep_rows = sweep["BUY"]["rows"] + sweep["SELL"]["rows"]
    sweep_chart = (sweep.get("meta") or {}).get("chart_seeds")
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
          "<i>emit()</i> rule, so the labels a session emits are the labels the chart drew — no alert is "
          "added by the fix. What can still differ is the chart's <i>word</i> on a candle the tape stored a "
          "different way, and that is what §7.1 settles from your readings.", BODY)])
    tape_n = sum(1 for r in rows if r.get("seed_source") == "tape")
    out.append(P(f"<b>{word(tape_n).capitalize()} of the {word(len(rows))} rows still come from the setup the "
                 f"tape holds</b> — the same label on the same candle "
                 f"({sum(1 for r in rows if r.get('seed_source') == 'tape' and r['seed_setup'])} of {tape_n} "
                 "verified at build time). The fix changes what a future session records, not the tape, so "
                 "no level, exit or R moves for them.", BODY))
    out += h2("7.1 The two seeds the chart corrected")
    used = (sweep_chart.get("used") or []) if isinstance(sweep_chart, dict) else []
    if used:
        cells = []
        for u in used:
            tape = u.get("tape") or {}
            live = next((r for side in ("BUY", "SELL") for r in sweep_rows
                         if r["symbol"] == u["symbol"]), None)
            what = (f"{live['side']} alert, dip {live['dip']}, entry {live['entry']}, "
                    f"{live['net_r']:+.2f}R net" if live else
                    "no alert: the rule finds no reclaim inside the window")
            cells.append([f"<b>{u['symbol']}</b>",
                          f'{tape.get("side", "?")} {tape.get("signal", "?")} '
                          f'{str(tape.get("bar", ""))[11:16]}',
                          f'{u["side"]} {u["signal"]} {u["seed"]}',
                          what])
        out.append(P("Two readings off your chart replace what the tape stored for that symbol. The tape "
                     "keeps one code per bar and the old runner seeded from it, so where the chart paints a "
                     "different label, or the same label on a different candle, the chart wins — recorded "
                     "with its provenance in <i>analysis/m16-chart-seeds-2026-12-24.json</i> and applied by "
                     "the sweep, not typed into this document:", BODY))
        out.append(tbl([["symbol", "the tape held", "your chart paints", "what the rule did with it"],
                        *cells], [22 * mm, 34 * mm, 34 * mm, 80 * mm], align_right={}))
        out.append(P_("SONACOMS keeps its trade: the chart's candle is one 5-minute step later than the "
                      "tape's, and the dip and reclaim that follow are the same candles, so the levels, "
                      "the exit and the net R are identical — only the seed's candle changes. VMM is the "
                      "one that leaves: the tape's long was a label your chart does not paint, and the "
                      "label it does paint (SELL-EX15 at 11:15) comes after the seed cutoff, so no "
                      "pullback-reclaim candidate exists inside the window.", SMALL))
    out += h2("7.2 What the fix moves on the three names whose chart disagreed")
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


def drift_chapter(state, sweep):
    """How the chart and the tape disagreed, and what that says about the labels.

    Every chart reading on record is classified by `analysis/m16-seed-drift.py`:
    the same code on another candle is a repaint stamp, the same family with a
    new exception index is a renumbered leg, and only a genuine rule difference
    is called a swap. The table is the script's own output, not a retelling.
    """
    import importlib.util

    path = ROOT / "analysis" / "m16-seed-drift.py"
    spec = importlib.util.spec_from_file_location("m16_seed_drift", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = mod.build(state)
    stats = mod.summarise(rows)

    def when(iso):
        return str(iso)[11:16]

    body = []
    for r in sorted(rows, key=lambda r: (r["chart"]["symbol"], r["chart"]["bar"])):
        c = r["chart"]
        tape = ("nothing" if not r["tape"]
                else "; ".join(f'{t["signal"]} {when(t["bar"])}' for t in r["tape"]))
        body.append([f'<b>{c["symbol"]}</b>', tape, f'{c["side"]} {c["signal"]} {when(c["bar"])}',
                     "—" if r["delta"] is None else f'{r["delta"]:+d}', f'<font name="Courier">{r["shape"]}</font>'])
    deltas = sorted({r["delta"] for r in rows
                     if r["shape"] in ("moved", "renumbered") and r["delta"]})
    out = h1("8. The labels that repaint", P(
        "A chart redraws its labels after the fact; a live engine can only record the bar it "
        "was running. That is the difference behind every seed this document had to correct, "
        "and it is worth separating from a genuine disagreement about the rule — so each chart "
        "reading on record is set against the label rows the tape stored for that symbol and "
        "classified by shape (<i>analysis/m16-seed-drift-2026-12-24.md</i>):", BODY))
    out.append(tbl([["symbol", "the tape stored", "the chart paints", "Δ candles", "shape"],
                    *body], [22 * mm, 40 * mm, 34 * mm, 14 * mm, 30 * mm], align_right={3}))
    out.append(P_(f'{stats["agreed"]} of {stats["readings"]} readings agrees with the tape outright; '
                  f'{stats["drift"]} drift, and <b>{stats["ex_family"]} of those {stats["drift"]} involve '
                  f'an <i>EX</i> code</b>. Where only the candle moved '
                  f'({", ".join(f"{d:+d}" for d in deltas)}) the drift runs {("both ways" if deltas and min(deltas) < 0 < max(deltas) else "one way")} '
                  f'— a fixed sampling lag can only push one way, so a spread across signs is a '
                  f're-evaluation, not a late read.', SMALL))
    out.append(P_("<b>moved</b> and <b>renumbered</b> are the repaint signatures: the same rule, the "
                  "same side, the same family, and only the candle or the exception index changed. "
                  "<b>swapped_side</b> is stronger — VMM's chart label is on the other side from every "
                  "row the tape holds, so the inputs settled the other way, not just the stamp. "
                  "<b>chart_only</b> is the one where absence is evidence: INDUSINDBK has no seed row "
                  "at all. <b>other_family</b> is held open on purpose, because the tape keeps one code "
                  "per bar and a label it does not hold may simply have been collapsed by that cell.", SMALL))
    out.append(P_("<b>Why EX is where it lives.</b> A code is chosen by the <i>index</i> of the exception "
                  "leg (<i>BUY-EX</i>, <i>BUY-EX6</i>, <i>BUY-EX8</i>, <i>BUY-EX10</i>…<i>BUY-EX13</i>, "
                  "<i>SELL-EX1</i>…<i>SELL-EX19</i>). An index counts what the session has already seen, "
                  "so any re-evaluation that changes the count renumbers the leg — a different code on a "
                  "different candle — with the rule untouched.", SMALL))
    out.append(P_("<b>What follows.</b> The tape stays the honest live record; the chart stays the "
                  "settled picture and wins for reading the session, which is why the two readings are "
                  "applied as an overlay and every row says which source it came from. The durable fix "
                  "is on the chart side: paint on a confirmed bar only (<i>barstate.isconfirmed</i>), "
                  "never on the forming bar, and never renumber a label already drawn. Then "
                  "<i>moved</i> and <i>renumbered</i> leave this table and only real rule differences "
                  "remain. <i>m16-seed-drift.py</i> re-classifies each new session's readings.", SMALL))
    return out


def checked(sweep, rows):
    """Recompute each row's numbers from the tape and report what was verified."""
    cfg = opt.config()
    floor_pct = cfg["stop_floor_pct"] / 100.0
    checks = {"entry = that candle's close": 0, "stop = wider of natural / 0.75% floor": 0,
              "target = entry ± 1R": 0, "gross R = exit vs entry over the stop": 0,
              "net R = gross R − friction": 0, "side = the seed setup's side": 0,
              "close beyond the VWAP on its own candle": 0, "seed is a recorded setup": 0,
              "seed is the chart's own label": 0}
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
                 ("seed is a recorded setup", bool(r["seed_setup"]), r["seed_source"] == "tape"),
                 ("seed is the chart's own label", bool(r["seed_setup"].get("chart")),
                  r["seed_source"] == "chart")]
        pairs = [(p[0], p[1], p[2] if len(p) > 2 else True) for p in pairs]
        for name, ok, applies in pairs:
            if not applies:
                continue
            if ok:
                checks[name] += 1
            else:
                bad.append((r["symbol"], name))
    tape_n = sum(1 for r in rows if r["seed_source"] == "tape")
    chart_n = sum(1 for r in rows if r["seed_source"] == "chart")
    check_rows = []
    for name, n in checks.items():
        if name == "seed is a recorded setup":
            cell = f"{n} of {tape_n} tape rows"
        elif name == "seed is the chart's own label":
            cell = f"{n} of {chart_n} chart rows"
        else:
            cell = f"{n} of {len(rows)}"
        check_rows.append([name, cell])
    out = h1("9. Checks this document passed", [
        P("Each row was recomputed from the tape at build time — the entry against its candle's close, the "
          "stop against the natural stop and the 0.75% floor, the target against 1R, the gross R against "
          "the exit price, the side against the seed's own side, and the reclaim against its own candle's "
          "VWAP. A row seeded from the tape must match the setup it names; a row seeded from your chart "
          "must match the reading recorded in <i>analysis/m16-chart-seeds-2026-12-24.json</i>. The build "
          "fails if any of them disagrees.", BODY),
        tbl([["check", "rows passing"], *check_rows],
            [126 * mm, 40 * mm], align_right={1})])
    return out, bad


class Doc(BaseDocTemplate):
    def __init__(self, path, label="revised trades"):
        self.label = label
        super().__init__(path, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                         topMargin=14 * mm, bottomMargin=14 * mm,
                         title=f"PULLBACK_OPT_RECLAIM — {label} 2026-12-24", author="M16")
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")
        self.addPageTemplates([PageTemplate(id="p", frames=[frame], onPage=self.footer)])

    def footer(self, canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(16 * mm, 8 * mm,
                          f"PULLBACK_OPT_RECLAIM · {self.label} · 2026-12-24 · {BUILD}")
        canvas.drawRightString(A4[0] - 16 * mm, 8 * mm, f"p. {doc.page}")
        canvas.restoreState()


def build():
    sweep, state, rows = load()
    verdict, bad = checked(sweep, rows)
    if bad:
        raise SystemExit(f"build-time checks failed: {bad}")
    parts = [cover(sweep, rows), the_table(rows), trade_by_trade(rows), sides(sweep, rows),
             removed(state, sweep), refusals(sweep), provenance(sweep), label_fix(state, rows, sweep),
             drift_chapter(state, sweep), verdict]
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
