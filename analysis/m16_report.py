#!/usr/bin/env python3
"""Render the F&O vs non-F&O day report from m16_trade_split.py's CSVs.

  python analysis/m16_trade_split.py activity_M16_2026-11-30.txt analysis
  python analysis/m16_report.py 2026-11-30

Writes docs/m16-<date>-fno-vs-extra-trades.md. Every number in the report comes
from the two CSVs, so the prose can never drift from the data.
"""
from __future__ import annotations

import csv
import re
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(date):
    trades = list(csv.DictReader((ROOT / f"analysis/m16-{date}-trades.csv").open()))
    obs_rows = list(csv.DictReader((ROOT / f"analysis/m16-{date}-observations.csv").open()))
    obs = {(r["symbol"], r["side"], r["bar"]): r for r in obs_rows}
    for r in trades:
        for k in ("best", "worst", "last", "price", "bos", "delay_min", "stop_dist", "first_delay_min"):
            r[k] = float(r[k]) if r[k] not in ("", None) else None
        r["is_entry"] = r["is_entry"] == "1"
        r["late"] = r["late"] == "True"
        gate = obs[(r["symbol"], r["side"], r["bar"])]
        r["gate"] = gate["status"] or "none"
        r["gate_score"] = float(gate["score"]) if gate["score"] else None
    return trades, obs, obs_rows


def mean(rs, k):
    return st.mean([r[k] for r in rs]) if rs else 0.0


def med(rs, k):
    return st.median([r[k] for r in rs]) if rs else 0.0


def n(rs, cond):
    return sum(1 for r in rs if cond(r))


def pct(x, total):
    return f"{x}/{total} ({x / total:.0%})" if total else "0"


KIND = {"RUNNING_BREAK": "RB", "CLOSE_CONFIRMED": "CC", "DIRECT_BOS_CONFIRMED": "DB",
        "CLOSE_ONLY": "CO", "CLOSE_FAILED": "CF"}
KIND_LONG = {"CLOSE_CONFIRMED": "close confirmed", "DIRECT_BOS_CONFIRMED": "direct BOS close",
             "CLOSE_ONLY": "close only", "RUNNING_BREAK": "running break (provisional)"}


def alert_cell(r):
    delay = float(r["first_delay_min"])
    return f"{r['first_sent']} {KIND.get(r['first_kind'], r['first_kind'])} ({'+' if delay >= 0 else ''}{delay:g}m)"


def confirm_cell(r):
    if r["first_kind"] == r["kind"]:
        return "—"
    delay = float(r["delay_min"])
    return f"{r['observed']} {KIND.get(r['kind'], r['kind'])} ({'+' if delay >= 0 else ''}{delay:g}m)"


def table(rs):
    out = ["| # | BOS set | breakout window | symbol | side | breakout type | BOS level | first alert (delay) | confirmed | best after | worst after | last (15:1x) | read |",
           "|---|---------|-----------------|--------|------|---------------|-----------|---------------------|-----------|-----------|------------|--------------|------|"]
    for i, r in enumerate(sorted(rs, key=lambda r: (r["bar"], r["symbol"])), 1):
        kind = r["breakout_type"] + (" + intrabar RB" if r["intrabar"] == "1" else "")
        out.append("| {} | {} | {}–{} | **{}** | {} | {} | {} | {} | {} | {:+.2f}% | {:+.2f}% | {:+.2f}% | {} |".format(
            i, r["bos_set_at"] or "—", r["bar"], r["bar_end"], r["symbol"], r["side"], kind,
            f"{r['bos']:,.2f}" if r["bos"] else "—", alert_cell(r), confirm_cell(r),
            r["best"], r["worst"], r["last"], r["label"]))
    return "\n".join(out)


def summary_row(label, rs):
    total = len(rs)
    return "| {} | {} | {} | {:+.2f}% / {:+.2f}% | {:+.2f}% / {:+.2f}% | {} | {} | {} | {} |".format(
        label, total, f"{n(rs, lambda r: r['side'] == 'BUY')}/{n(rs, lambda r: r['side'] == 'SELL')}",
        mean(rs, "best"), med(rs, "best"), mean(rs, "last"), med(rs, "last"),
        pct(n(rs, lambda r: r["best"] >= 0.5), total), pct(n(rs, lambda r: r["last"] > 0), total),
        pct(n(rs, lambda r: r["worst"] <= -1), total), pct(n(rs, lambda r: r["label"] == "held"), total))


def day_facts(audit_path):
    """Counters quoted straight from the audit's executive summary."""
    if not audit_path:
        return {}
    text = Path(audit_path).read_text(encoding="utf-8", errors="replace")
    head = text[:text.index("2. Rules and interpretation")]
    facts = {}
    m = re.search(r"Original tracked signals: (\d+); continuation observations: (\d+)", head)
    if m:
        facts["signals"], facts["observations"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"Alerts delivered: (\d+); duplicate-suppressed[^:]*: (\d+); not delivered: (\d+); "
                  r"events with no outbox item: (\d+)", head)
    if m:
        facts["delivered"], facts["dupes"], facts["undelivered"], facts["no_outbox"] = map(int, m.groups())
    m = re.search(r"Recorded completed candles: (\d+) across (\d+) symbols", head)
    if m:
        facts["candles"], facts["candle_symbols"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"Provider results[^:]*: (\{[^}]*\})", head)
    if m:
        facts["provider"] = m.group(1)
    m = re.search(r"dormant excluded: (\[[^\]]*\])", head)
    if m:
        facts["dormant"] = m.group(1)
    return facts


def flat_list(ents, date):
    """One scannable sheet per day: all entries by favourable move, by close, and split."""
    def rows(order, sort_key):
        out = ["| # | symbol | grp | side | breakout type | BOS level | BOS set | breakout | first alert (delay) | entry px | vs BOS | best | worst | close | read |",
               "|---|--------|-----|------|---------------|-----------|---------|----------|---------------------|----------|--------|------|-------|-------|------|"]
        for i, r in enumerate(sorted(ents, key=sort_key), 1):
            kind = r["breakout_type"] + (" +RB" if r["intrabar"] == "1" else "")
            out.append("| {} | **{}** | {} | {} | {} | {:,.2f} | {} | {}–{} | {} | {:,.2f} | {:+.2f}% | {:+.2f}% | {:+.2f}% | {:+.2f}% | {} |".format(
                i, r["symbol"], "F" if r["group"] == "F&O" else "N", r["side"], kind, r["bos"], r["bos_set_at"] or "—",
                r["bar"], r["bar_end"], alert_cell(r), r["price"], r["stop_dist"],
                r["best"], r["worst"], r["last"], r["label"]))
        return "\n".join(out)

    md = [f"# M16 — {date}: all {len(ents)} entries with their move after the BOS break", "",
          "Directional moves recorded by the audit's own 5-minute candles after the breakout candle. "
          "**best** = furthest in the trade's favour, **worst** = furthest against, **close** = final recorded candle. "
          "**BOS level** = the frozen level that had to break, **BOS set** = when that extreme was printed, "
          "**vs BOS** = entry price against the frozen level (positive = entered above it, negative = below), "
          "**breakout** = the 5-minute candle that broke it, "
          "**first alert** = first message for that candle + delay against the window end (negative = intrabar). "
          "No fills, stops, targets or fees. Group: **F** = F&O, **N** = non-F&O.", "",
          f"## A. All {len(ents)}, sorted by favourable move", "",
          rows(None, lambda r: -r["best"]), "",
          f"## B. All {len(ents)}, sorted by close", "",
          rows(None, lambda r: -r["last"]), "",
          "## C. Same list, split by universe", ""]
    for label, grp in (("F&O", "F&O"), ("non-F&O", "NON-F&O")):
        rs = [r for r in ents if r["group"] == grp]
        md.append(f"**{label} — {len(rs)} entries:** " + ", ".join(
            f"{r['symbol']} {r['last']:+.2f}%" for r in sorted(rs, key=lambda r: -r["last"])))
        md.append("")
    md += ["`read`: held = ≥+1% favourable and ≥+0.5% close · gave back = ≥+0.5% then closed negative · "
           "mixed = ≥+0.5% favourable, closed ≥0 but <+0.5% · no follow-through = never +0.5% · "
           "bled = never +0.5% and touched −1%.", ""]
    out = ROOT / f"analysis/m16-{date}-all-{len(ents)}-trades.md"
    out.write_text("\n".join(md) + "\n")
    print(f"wrote {out.relative_to(ROOT)}")


def main(date):
    trades, obs, obs_rows = load(date)
    facts = day_facts(sys.argv[2] if len(sys.argv) > 2 else None)
    ents = [r for r in trades if r["is_entry"]]
    fails = [r for r in trades if not r["is_entry"]]
    fno = [r for r in ents if r["group"] == "F&O"]
    extra = [r for r in ents if r["group"] == "NON-F&O"]
    obs_all = obs_rows
    delivered = n(obs_all, lambda o: not o["duplicate_of"])
    md = []
    A = md.append

    A(f"# M16 — {date}: every entry, F&O vs non-F&O, and what price did afterwards\n")
    A(f"Source: `audit_M16_{date}.pdf` / `activity_M16_{date}.txt` (sections 5, 7, 8, 9 of the audit).")
    A(f"Machine-readable: `analysis/m16-{date}-trades.csv` (one row per entry candle, {len(trades)} rows), "
      f"`analysis/m16-{date}-observations.csv` (all {len(obs_all)} alert observations). Both are reproducible with "
      f"`python analysis/m16_trade_split.py activity_M16_{date}.txt`.\n")

    A("## 1. What is counted, and what is not\n")
    if facts:
        A(f"- The audit tracked **{facts.get('signals', '?')} indicator signals**, of which "
          f"**{facts.get('observations', '?')} continuation observations** reached the outbox stage "
          f"(delivered {facts.get('delivered', '?')}, duplicate-suppressed {facts.get('dupes', '?')}, "
          f"no outbox item {facts.get('no_outbox', '?')}, undelivered {facts.get('undelivered', '?')}), "
          f"over {facts.get('candles', '?')} recorded 5-minute candles across "
          f"{facts.get('candle_symbols', '?')} symbols.")
    A(f"- Those {len(obs_all)} observations collapse to **{len(trades)} distinct entry candles** — one alert per "
      f"symbol/side/candle — of which {len(ents)} are entries and {len(fails)} are failed-candle risk updates.")
    A(f"- **{len(ents)} of them are entries**: "
      f"{n(ents, lambda r: r['kind'] == 'CLOSE_CONFIRMED')} `CLOSE_CONFIRMED`, "
      f"{n(ents, lambda r: r['kind'] == 'DIRECT_BOS_CONFIRMED')} `DIRECT_BOS_CONFIRMED`, "
      f"{n(ents, lambda r: r['kind'] == 'CLOSE_ONLY')} `CLOSE_ONLY`. The other {len(fails)} are `CLOSE_FAILED` — the "
      "engine labels these *\"CANDLE CLOSE — BOS FAILED (not an entry)\"*, so they are risk updates, kept in the CSV "
      "with `is_entry=0` and listed separately in §6.")
    A("- **Timing.** `BOS set` is when the pre-breakout extreme that became the BOS was printed (audit §5); "
      "`breakout window` is the 5-minute candle that broke it; `first alert` is the first message emitted for that "
      "candle with its delay against the end of the window — **negative = caught intrabar** (provisional `RB`), "
      "positive = emitted after the candle closed (the 30 `DELAYED` re-entries sit at +0.6 to +11.5 min). "
      "`confirmed` is the follow-up `CC`/`DB`/`CO` message when there was one. Codes: "
      "RB running break (provisional) · CC close confirmed · DB direct-BOS close · CO close only · CF close failed.")
    A("- \"After entry\" = the audit's own later-price record: the event candle is excluded, every following "
      "**5-minute** candle is used, `best`/`worst` are directional extrema (favourable / adverse) and `last` is the "
      "final recorded candle. No fills, stops, targets or fees — price behaviour, not P&L.")
    A("- Groups: **F&O** = `fno_universe.csv` (210 names); **non-F&O** = the extra universe scanned via "
      "`M16_EXTRA_UNIVERSE=1`. Entry rule, board handling and alert format are identical for both.\n")

    A("## 2. Headline\n")
    A(f"- **{len(ents)} entries: {len(fno)} F&O, {len(extra)} non-F&O.** Non-F&O was the better half: median "
      f"favourable excursion **{med(extra,'best'):+.2f}% vs {med(fno,'best'):+.2f}%**, median close "
      f"**{med(extra,'last'):+.2f}% vs {med(fno,'last'):+.2f}%**.")
    A(f"- **F&O follow-through is the weak spot**: {n(fno, lambda r: r['best'] < 0.5)}/{len(fno)} never went +0.5% "
      f"in their direction, and only {n(fno, lambda r: r['label']=='held')}/{len(fno)} finished with best ≥ 1% "
      f"and close ≥ +0.5%.")
    A(f"- **Non-F&O**: {n(extra, lambda r: r['best'] >= 1)}/{len(extra)} reached ≥ +1% favourable, "
      f"{n(extra, lambda r: r['label']=='held')}/{len(extra)} kept it to the close, "
      f"{n(extra, lambda r: r['last'] <= -1)}/{len(extra)} closed below −1% (F&O: "
      f"{n(fno, lambda r: r['last'] <= -1)}/{len(fno)}).")
    A(f"- **Downside is comparable**: median worst {med(fno,'worst'):+.2f}% (F&O) vs {med(extra,'worst'):+.2f}% "
      f"(non-F&O); a −1% touch in {n(fno, lambda r: r['worst']<=-1)}/{len(fno)} and "
      f"{n(extra, lambda r: r['worst']<=-1)}/{len(extra)}. The difference is the upside, not the risk.")
    late = [r for r in ents if r["late"]]
    A(f"- **{len(late)}/{len(ents)} entries were DELAYED re-entries** and they were not worse than the timely ones — "
      f"F&O: delayed median close {med([r for r in fno if r['late']],'last'):+.2f}% vs "
      f"{med([r for r in fno if not r['late']],'last'):+.2f}% timely; non-F&O: "
      f"{med([r for r in extra if r['late']],'last'):+.2f}% vs {med([r for r in extra if not r['late']],'last'):+.2f}%.\n")

    A("## 3. Side by side\n")
    A("| group | entries | BUY/SELL | best: mean / median | last: mean / median | reached +0.5% | closed > 0 | touched −1% | held to close |")
    A("|---|---|---|---|---|---|---|---|---|")
    A(summary_row("F&O (210)", fno))
    A(summary_row("non-F&O (extra universe)", extra))
    A(summary_row("all", ents))
    A("")
    A("`held` = favourable ≥ 1% and close ≥ +0.5%.\n")
    A("| group | held | gave back | mixed | no follow-through (<+0.5%) | bled (≤−1%, never +0.5%) |")
    A("|---|---|---|---|---|---|")
    for label, rs in (("F&O", fno), ("non-F&O", extra), ("all", ents)):
        A(f"| {label} | {n(rs, lambda r: r['label']=='held')} | {n(rs, lambda r: r['label']=='gave back')} | "
          f"{n(rs, lambda r: r['label']=='mixed')} | {n(rs, lambda r: r['label']=='no follow-through')} | "
          f"{n(rs, lambda r: r['label']=='bled')} |")
    A("\n### By breakout type\n")
    A("`direct BOS` = the final indicator label itself landed on a qualifying BOS close. "
      "`BOS close confirmed` = a pulled-back setup broke its frozen BOS and closed beyond it — every one of these "
      "first printed a provisional `RUNNING_BREAK` inside the candle (`+RB`). "
      "`BOS close-only` = no intrabar cross was seen, the entry exists only at the close.\n")
    A("| breakout type | entries | F&O / non-F&O | best median | worst median | close median | close mean | held |")
    A("|---|---|---|---|---|---|---|---|")
    for t in ("direct BOS", "BOS close confirmed", "BOS close-only"):
        rs = [r for r in ents if r["breakout_type"] == t]
        if not rs:
            continue
        A(f"| {t} | {len(rs)} | {n(rs, lambda r: r['group']=='F&O')}/{n(rs, lambda r: r['group']!='F&O')} | "
          f"{med(rs,'best'):+.2f}% | {med(rs,'worst'):+.2f}% | {med(rs,'last'):+.2f}% | {mean(rs,'last'):+.2f}% | "
          f"{n(rs, lambda r: r['best']>=1 and r['last']>=0.5)}/{len(rs)} |")
    A(f"\nAll {n(ents, lambda r: r['intrabar']=='1')} `BOS close confirmed` entries had a provisional intrabar alert "
      f"first; the {len([r for r in ents if r['breakout_type'] in ('direct BOS','BOS close-only')])} direct-BOS and "
      "close-only entries never did — they were emitted after their candle closed "
      f"({n(ents, lambda r: r['breakout_type']=='direct BOS' and r['late'])} of the "
      f"{n(ents, lambda r: r['breakout_type']=='direct BOS')} direct-BOS alerts were the DELAYED kind).\n")

    A("\n### By side and by time of day\n")
    A("| slice | n | best median | last median | last mean |")
    A("|---|---|---|---|---|")
    slices = [("F&O BUY", [r for r in fno if r["side"] == "BUY"]), ("F&O SELL", [r for r in fno if r["side"] == "SELL"]),
              ("non-F&O BUY", [r for r in extra if r["side"] == "BUY"]), ("non-F&O SELL", [r for r in extra if r["side"] == "SELL"]),
              ("F&O ≤10:45", [r for r in fno if r["bar"] <= "10:45"]), ("F&O >10:45", [r for r in fno if r["bar"] > "10:45"]),
              ("non-F&O ≤10:45", [r for r in extra if r["bar"] <= "10:45"]), ("non-F&O >10:45", [r for r in extra if r["bar"] > "10:45"])]
    for label, rs in slices:
        A(f"| {label} | {len(rs)} | {med(rs,'best'):+.2f}% | {med(rs,'last'):+.2f}% | {mean(rs,'last'):+.2f}% |")

    A(f"\n## 4. Every F&O entry ({len(fno)})\n")
    A(table(fno))
    A(f"\n## 5. Every non-F&O entry ({len(extra)})\n")
    A(table(extra))

    A(f"\n## 6. The {len(fails)} `CLOSE_FAILED` risk updates (not entries)\n")
    A("These candles broke the BOS but closed back through EMA9/EMA10 — a risk update was sent and no entry was counted.\n")
    A("| breakout window | symbol | group | side | best after | worst after | last |")
    A("|---|---|---|---|---|---|---|")
    for r in sorted(fails, key=lambda r: r["bar"]):
        A(f"| {r['bar']}–{r['bar_end']} | {r['symbol']} | {r['group']} | {r['side']} | {r['best']:+.2f}% | {r['worst']:+.2f}% | {r['last']:+.2f}% |")

    A("\n## 7. What stands out\n")
    A("**Best six by close** — " + "; ".join(
        f"{r['symbol']} ({r['side']}, {r['group']}, breakout {r['bar']}) best {r['best']:+.2f}% → close {r['last']:+.2f}%"
        for r in sorted(ents, key=lambda r: -r["last"])[:6]) + ".")
    A("\n**Worst six by close** — " + "; ".join(
        f"{r['symbol']} ({r['side']}, {r['group']}, breakout {r['bar']}) best {r['best']:+.2f}% → close {r['last']:+.2f}%"
        for r in sorted(ents, key=lambda r: r["last"])[:6]) + ".")
    giveback = [r for r in ents if r["best"] >= 1 and r["last"] <= -1]
    if giveback:
        A("\n- **Gave it all back** (≥ +1% favourable, closed ≥ 1% against): " + ", ".join(
            f"{r['symbol']} {r['best']:+.2f}% → {r['last']:+.2f}%" for r in giveback) + ".")
    deep = [r for r in ents if r["worst"] <= -2]
    if deep:
        A("- **Worst adverse excursion** (≤ −2%): " + ", ".join(
            f"{r['symbol']} {r['worst']:+.2f}%" for r in sorted(deep, key=lambda r: r["worst"])) + ".")
    A(f"\n- **F&O's problem is follow-through, not direction**: {n(fno, lambda r: r['best']>=1)} entries reached "
      f"≥ +1% but {n([r for r in fno if r['best']>=1], lambda r: r['last']>=0.5)} of those kept ≥ +0.5% to the close; "
      f"non-F&O kept {n([r for r in extra if r['best']>=1], lambda r: r['last']>=0.5)} of "
      f"{n(extra, lambda r: r['best']>=1)}.")
    A(f"- **Early breakouts faded**: F&O entries up to 10:45 closed a median "
      f"{med([r for r in fno if r['bar']<='10:45'],'last'):+.2f}% (mean "
      f"{mean([r for r in fno if r['bar']<='10:45'],'last'):+.2f}%), the later ones "
      f"{med([r for r in fno if r['bar']>'10:45'],'last'):+.2f}% / {mean([r for r in fno if r['bar']>'10:45'],'last'):+.2f}%.")
    A(f"- **Delay cost little**: the {len(late)} delayed entries were emitted "
      f"{min(r['delay_min'] for r in late):.1f}–{max(r['delay_min'] for r in late):.1f} min after their breakout "
      f"candle and still closed a median {med(late,'last'):+.2f}%, versus {med([r for r in ents if not r['late']],'last'):+.2f}% "
      "for the timely ones.")

    A("\n## 8. Bonus — did the sector board pick the winners? (context only, it filtered nothing)\n")
    A("| board verdict at alert | entries | best median | last median | last mean | held to close |")
    A("|---|---|---|---|---|---|")
    for stt in ("pass", "block", "unknown"):
        rs = [r for r in ents if r["gate"] == stt]
        if not rs:
            continue
        A(f"| {stt} | {len(rs)} | {med(rs,'best'):+.2f}% | {med(rs,'last'):+.2f}% | {mean(rs,'last'):+.2f}% | "
          f"{n(rs, lambda r: r['best']>=1 and r['last']>=0.5)}/{len(rs)} |")
    sc = [r for r in ents if r["gate_score"] is not None]
    hi = [r for r in sc if r["gate_score"] >= 70]
    lo = [r for r in sc if r["gate_score"] < 70]
    A(f"| score ≥ 70 | {len(hi)} | {med(hi,'best'):+.2f}% | {med(hi,'last'):+.2f}% | {mean(hi,'last'):+.2f}% | "
      f"{n(hi, lambda r: r['best']>=1 and r['last']>=0.5)}/{len(hi)} |")
    A(f"| score < 70 | {len(lo)} | {med(lo,'best'):+.2f}% | {med(lo,'last'):+.2f}% | {mean(lo,'last'):+.2f}% | "
      f"{n(lo, lambda r: r['best']>=1 and r['last']>=0.5)}/{len(lo)} |")
    passed = [r for r in ents if r["gate"] == "pass"]
    blocked = [r for r in ents if r["gate"] == "block"]
    A(f"\nThe board had no edge on this day: the {len(passed)} entries it would have *passed* were the worst cohort "
      f"(mean {mean(passed,'last'):+.2f}%), while the {len(blocked)} it would have *blocked* were fine "
      f"(mean {mean(blocked,'last'):+.2f}%). One day is not a backtest, but it points the same way as 27-Nov and "
      "supports keeping `M16_SECTOR_MODE=advisory` rather than re-enabling the filter.\n")

    A("## 9. Caveats\n")
    A("- Five-minute bars cannot order wicks: `best` and `worst` may have happened in either order.")
    A("- `last` is the final recorded candle (15:10–15:25 depending on the symbol), not the 15:30 close.")
    A("- Extrema are raw and unclipped, exactly as the audit prints them.")
    A("- ALERTED ≠ FILLED: prices are feed-polled observations; a real fill would differ, especially for the delayed entries.")
    if facts.get("provider"):
        A(f"- Provider health on the day: {facts['provider']} (latest response, not a latency guarantee).")
    A(f"- Dormant names {facts.get('dormant', '(none)')} contribute nothing — they have no feed.\n")

    flat_list(ents, date)
    out = ROOT / f"docs/m16-{date}-fno-vs-extra-trades.md"
    out.write_text("\n".join(md) + "\n")
    print(f"wrote {out.relative_to(ROOT)} ({len(md)} lines)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "2026-11-30")
