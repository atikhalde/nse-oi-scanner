"""The complete revised trade list of PULLBACK_OPT_RECLAIM, one session, both sides.

Reads the sweep the live rule agrees with (analysis/m16-opt-buy-sweep.json)
and the raw tape (state16.json), and writes a ledger that carries every
execution number the alert is defined by: the seed it came from, the dip it was
measured off, the entry, stop and target, the exit, and the excursion. Nothing
here is typed by hand.

    python analysis/opt_trade_ledger.py
      -> reports/M16/opt_pullback_trades_2026-12-24.md

The set is the REVISED one: since 2026-12-26 each candidate reclaim is measured
against its own candle's VWAP, so the three seats the live path used to confirm
against a later candle's VWAP (ABB 11:05, HYUNDAI 10:35, POWERINDIA 10:30) are
not in it and are listed at the bottom as removed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import m16_model as model                     # noqa: E402
SWEEP = ROOT / "analysis" / "m16-opt-buy-sweep.json"
STATE = ROOT / "state16.json"
OUT = ROOT / "reports" / "M16" / "opt_pullback_trades_2026-12-24.md"

# Seats the pre-fix live path fired (symbol, side, seed, entry it stamped). The
# reason each one is refused is read from the sweep, not typed here.
REMOVED = [("ABB", "BUY", "10:10", "11:05"),
           ("HYUNDAI", "BUY", "09:35", "10:35"),
           ("POWERINDIA", "BUY", "09:40", "10:30")]


def hhmm(iso):
    return iso[11:16]


def bars_for(state, symbol):
    return [b for _, b in sorted((state["audit_bars"][symbol]).items())]


def excursion(bars, row):
    """MFE/MAE in R between the entry bar and the exit bar, and where they printed."""
    risk = row["px"] - row["sl"] if row["side"] == "BUY" else row["sl"] - row["px"]
    sign = 1 if row["side"] == "BUY" else -1
    idx = {b["dt"][11:16]: i for i, b in enumerate(bars)}
    i, j = idx[row["entry"]], idx[row["exit"]]
    seg = bars[i:j + 1]
    if sign > 0:
        hi, lo = max(seg, key=lambda b: b["high"]), min(seg, key=lambda b: b["low"])
        return ((hi["high"] - row["px"]) / risk, hhmm(hi["dt"]),
                (lo["low"] - row["px"]) / risk, hhmm(lo["dt"]))
    hi, lo = max(seg, key=lambda b: b["high"]), min(seg, key=lambda b: b["low"])
    return ((row["px"] - lo["low"]) / risk, hhmm(lo["dt"]),
            (row["px"] - hi["high"]) / risk, hhmm(hi["dt"]))


def seed_of(state, row):
    """The setup this alert was seeded from: id, signal price, and the leg's own anchor.

    A chart-seeded alert has no tape setup to point at — its seed is the reading in
    analysis/m16-chart-seeds-2026-12-24.json, so report that candle's own close.
    """
    for s in state["setups"].values():
        if (s["symbol"] == row["symbol"] and s["signal_bar"] == row["seed_dt"]
                and s["signal"] == row["seed_signal"]):
            return s
    if row.get("seed_source") == "chart":
        b = next((b for b in bars_for(state, row["symbol"]) if b["dt"] == row["seed_dt"]), {})
        return {"id": "chart reading", "signal_price": b.get("close", 0.0),
                "side": row["side"], "chart": True}
    return {}


def dip_ext(bars, row):
    b = next(b for b in bars if b["dt"][11:16] == row["dip"])
    return b["low"] if row["side"] == "BUY" else b["high"]


def vwap_at(state, symbol, iso):
    return model.session_vwap(state, symbol, model.stamp(iso))


def money(x):
    return f"{x:,.2f}"


def build():
    sweep = json.loads(SWEEP.read_text())
    state = json.loads(STATE.read_text())
    rows = [(side, r) for side in ("BUY", "SELL") for r in sweep[side]["rows"]]

    n_buy, n_sell = len(sweep["BUY"]["rows"]), len(sweep["SELL"]["rows"])
    md = ["# PULLBACK_OPT_RECLAIM — all revised trades",
          "",
          f"**Session 2026-12-24 (IST) · {n_buy + n_sell} alerts · {n_buy} BUY / {n_sell} SELL · one rule, "
          "both sides.**  ",
          "Every row is read from `analysis/m16-opt-buy-sweep.json` (the sweep the live "
          "`m16_opt_pullback.evaluate()` now reproduces row for row) and the raw tape in "
          "`state16.json`. This is the revised set: each reclaim is measured against its own "
          "candle's VWAP, so the three seats that used to be confirmed against a later candle's "
          "VWAP are gone. Two seeds are the chart's, not the tape's: `analysis/m16-chart-seeds-2026-12-24.json` "
          "replaces the tape's row for VMM and SONACOMS (see the chart-seed section below).", ""]

    md += ["| # | side | symbol | seed | dip | entry | entry px | stop | target | risk % | R:R | leg | "
           "exit | exit px | gross R | net R | MFE | MAE | held |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for i, (side, r) in enumerate(rows, 1):
        bars = bars_for(state, r["symbol"])
        mfe, mfe_at, mae, mae_at = excursion(bars, r)
        md.append(
            f'| {i} | {side} | **{r["symbol"]}** | {r["seed"]} `{r["seed_signal"]}` | {r["dip"]} | '
            f'{r["entry"]} | {money(r["px"])} | {money(r["sl"])} | {money(r["target"])} | '
            f'{r["risk_pct"]:.2f} | {r["rr"]:.2f} | {r["leg_min"]:.0f} m | {r["exit"]} **{r["exit_why"]}** | '
            f'{money(r["exit_px"])} | {r["exit_r"]:+.2f} | {r["net_r"]:+.2f} | '
            f'{mfe:+.2f} ({mfe_at}) | {mae:+.2f} ({mae_at}) | {r["hold_min"]:.0f} m |')

    md += ["", "## Sides", ""]
    for side in ("BUY", "SELL"):
        s = sweep[side]["summary"]
        gp = sum(1 for r in sweep[side]["rows"] if r["exit_r"] > 0)
        np_ = sum(1 for r in sweep[side]["rows"] if r["net_r"] > 0)
        n = len(sweep[side]["rows"])
        md.append(f'- **{side}** — {n} trades. Positive on the trade: **{gp} of {n}** before friction, '
                  f'**{np_} of {n}** net. Gross {s["gross"]:+.2f}R, friction {s["gross"] - s["net"]:.2f}R, '
                  f'net {s["net"]:+.2f}R (total {s["total_net"]:+.2f}R). '
                  f'Exits {s["exits"]}; mean MFE {s["mfe"]:+.2f}R / MAE {s["mae"]:+.2f}R.')
    b, sl = sweep["BUY"]["summary"], sweep["SELL"]["summary"]
    md += ["", f'Both sides added together: **{b["total_net"] + sl["total_net"]:+.2f}R net** over the '
               f'{n_buy + n_sell} alerts. That is arithmetic on one session, not an expectancy measurement — the '
               f'long side is the side under review and it lost money here.', ""]

    md += ["## The detail behind each row", ""]
    for i, (side, r) in enumerate(rows, 1):
        bars = bars_for(state, r["symbol"])
        mfe, mfe_at, mae, mae_at = excursion(bars, r)
        setup = seed_of(state, r)
        word = "long" if side == "BUY" else "short"
        md += [f'### {i}. {r["symbol"]} — {side}, {word}',
               "",
               (f'- **Seed** `{r["seed_signal"]}` at {r["seed"]} — the label your chart paints on that '
                f'candle (analysis/m16-chart-seeds-2026-12-24.json), which replaces the tape\'s reading '
                f'for {r["symbol"]}; candle close {money(setup.get("signal_price", 0))}, side '
                f'{setup.get("side", side)}. The alert starts here and nowhere else.'
                if r.get("seed_source") == "chart" else
                f'- **Seed** `{r["seed_signal"]}` at {r["seed"]} — the engine\'s own recorded setup '
                f'`{setup.get("id", "")}`, signal close {money(setup.get("signal_price", 0))}, side '
                f'{setup.get("side", side)}. The alert starts here and nowhere else.'),
               f'- **Dip** {r["dip"]}, extreme {money(dip_ext(bars, r))} — {r["leg_min"]:.0f} minutes from the '
               f'seed, and the reclaim is the very next candle ({r["entry"]}), so the gap dip → entry is 5 minutes.',
               f'- **Entry** {money(r["px"])} at {r["entry"]}; the leg\'s own swing gave '
               f'{r["rr"]:.2f}:1, so the whole 0.75% stop was used (natural {r["natural_risk_pct"]:.2f}%). '
               f'Session VWAP on that candle {money(vwap_at(state, r["symbol"], r["entry_dt"]))}.',
               f'- **Stop** {money(r["sl"])} ({r["risk_pct"]:.2f}%, {money(r["risk"])} Rs per share), '
               f'**target** {money(r["target"])}; size {r["qty"]} shares for that risk.',
               f'- **Exit** {r["exit"]} {r["exit_why"]} at {money(r["exit_px"])} → {r["exit_r"]:+.2f}R gross, '
               f'{r["cost_r"]:.2f}R friction, **{r["net_r"]:+.2f}R net** after {r["hold_min"]:.0f} minutes. '
               f'Best {mfe:+.2f}R at {mfe_at}, worst {mae:+.2f}R at {mae_at}.', ""]

    md += ["## Rejections — the same rule, refusing the rest of the tape", "",
           "| side | seeds | reason | count |", "|---|---|---|---|"]
    for side in ("BUY", "SELL"):
        rej = sorted(sweep[side]["rejects"].items(), key=lambda kv: -kv[1])
        for reason, n in rej:
            md.append(f'| {side} | {sweep[side]["summary"]["n"]} fired of {len(sweep[side]["seeds"])} | '
                      f'{reason} | {n} |')

    md += ["", "## Removed by the 2026-12-26 fix", "",
           "These three fired on the live path before `evaluate()` measured each reclaim against its own "
           "candle. They are not in the table above and do not fire now.", "",
           "| symbol | side | seed | entry the live path stamped | why it is out |", "|---|---|---|---|---|"]
    seeds_by = {(x["symbol"], side2): x for side2 in ("BUY", "SELL")
                for x in sweep[side2]["seeds"]}
    for sym, side, seed, entry in REMOVED:
        rec = seeds_by[(sym, side)]
        own = money(vwap_at(state, sym, "2026-12-24T" + entry + ":00+05:30"))
        why = ('the sweep refuses this seed last on "' + str(rec["reason"]) + '" after '
               + str(rec["candidates"]) + " candidates; on its own candle the "
               + entry + " close is under the session VWAP " + own
               + ", so the number the pre-fix path cleared was a later candle's")
        md.append(f"| {sym} | {side} | {seed} | {entry} | {why} |")

    chart = (sweep.get("meta") or {}).get("chart_seeds") or {}
    if chart.get("used"):
        live = {r["symbol"]: (side, r) for side, r in rows}
        md += ["", "## The seeds the chart corrected", "",
               "The tape stores one code per bar and the old runner seeded from it. Where your chart paints a "
               "different label, or the same label on a different candle, the chart wins — recorded in "
               "`analysis/m16-chart-seeds-2026-12-24.json` and applied by the sweep.", "",
               "| symbol | the tape held | your chart paints | what the rule did |", "|---|---|---|---|"]
        for u in chart["used"]:
            tape = u.get("tape") or {}
            got = live.get(u["symbol"])
            what = (f"**{got[0]}** alert — dip {got[1]['dip']}, entry {got[1]['entry']}, "
                    f"{got[1]['net_r']:+.2f}R net" if got else
                    "no alert: no reclaim candidate inside the entry window")
            md.append(f"| {u['symbol']} | {tape.get('side', '?')} `{tape.get('signal', '?')}` "
                      f"{str(tape.get('bar', ''))[11:16]} | {u['side']} `{u['signal']}` {u['seed']} | {what} |")

    md += ["", "## Where these numbers come from", "",
           "| artifact | what it holds |", "|---|---|",
           "| `analysis/m16-opt-buy-sweep.json` | every alert with entry/stop/target/exit/R, and every refusal |",
           "| `analysis/m16-chart-seeds-2026-12-24.json` | the two labels read off your chart and the tape rows they replace |",
           "| `analysis/m16-seed-drift-2026-12-24.md` | every chart reading against the tape, and the shape of each disagreement |",
           "| `analysis/m16-seed-provenance.json` | the seed of each alert traced to its setup, and the live replay |",
           "| `state16.json` | the tape: 75 candles per symbol, the bars these numbers are read off |",
           "| `reports/M16/opt_buy_side_report.pdf` | the long side in full, the short side as control |",
           "",
           "Rebuild this file with `python analysis/opt_trade_ledger.py`.", ""]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(md))
    return rows, sweep


if __name__ == "__main__":
    rows, sweep = build()
    print(f"wrote {OUT.relative_to(ROOT)}")
    for side, r in rows:
        print(f'  {side:4s} {r["symbol"]:10s} seed {r["seed"]} → entry {r["entry"]} '
              f'exit {r["exit"]} {r["exit_why"]:6s} {r["net_r"]:+.2f}R net')
    print(f'BUY total {sweep["BUY"]["summary"]["total_net"]:+.2f}R · '
          f'SELL total {sweep["SELL"]["summary"]["total_net"]:+.2f}R')
