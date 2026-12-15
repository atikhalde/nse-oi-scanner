# What a new alert looks like — the OI% line

Every example below is rendered by **`m16_runner.alert_text()`**, the production
message builder, using 2026-12-11's real figures. Nothing here is hand-written:
run the same events through the code and you get these bytes.

The only line that changed is the ⚡ edge line:

```
⚡ OI +6.3% · Vol 0 · Flow 68 · Struct 96 (rvol 0.46x)
   ^^^^^^^ the new part
```

`OI +6.3%` is the **signed change in open interest since the previous close** —
the number NSE publishes, so it can be checked against the exchange's own table.
It replaces a 0-100 sub-score that could not be interpreted.

---

## A. A SELL whose OI rose 7.2% — the case the old rule got backwards

GVT&D, 10:20, `DIRECT_BOS_CONFIRMED`. NSE's published close for that day is
**+6.34%**; the alert caught +6.3% at 10:20.

```
🔴 M16 SELL · GVT&D @ 4141.50 · Tier B
✅ ORIGINAL SIGNAL ON BOS — CLOSE CONFIRMED
🎯 BOS 4153.10 · pullback FIB_0.150_0.382 + EMA9 + EMA10 · SELL-EX11 · seed 09:55 · entry +0.28% beyond BOS · EXTENDED — a retest of BOS is the better entry
📊 CAPGOODS 56.40 (+10.7 ↑) · rank 7 · below the old gate — advisory only
📈 Not on the F&O losers top-20
⚡ OI +6.3% · Vol 0 · Flow 68 · Struct 96 (rvol 0.46x)
🏆 Conv #2/6 · 0.58 (confirmed breakout) · Combo #1/6 · 0.74 (3/3 gates)
🕐 Breakout candle 10:20 · observed 10:20:25 IST
📱 Chart · Feed-polled observation, not a guaranteed tick-time fill. Alerts only; no live order.
```

**Why this one matters.** Rising OI means positions were added. On a SELL into a
falling stock, that is shorts building — the reading the setup wants. The old
rule scored it *opposed* and cut it to 30%, so this alert used to read `OI 14 ↑`:
a 6.3% move shown as a number that looked like a small one.

## B. A BUY with OI gently up — shown as the small number it is

```
🟢 M16 BUY · M&M @ 3459.00 · Tier B
⏳ RUNNING BOS — unconfirmed
🎯 BOS 3446.20 · pullback EMA9 wick · BUY-EX12 · seed 09:20 · entry +0.37% beyond BOS · EXTENDED — a retest of BOS is the better entry · early window (wider noise)
📊 AUTO 75.70 (+14.7 ↑) · rank 2
📈 Not on the F&O gainers top-20
⚡ OI +0.5% · Vol 0 · Flow 91 · Struct 96 (rvol 0.72x)
🏆 Conv #3/14 · 0.45 (extended breakout) · Combo #5/14 · 0.52 (2/3 gates)
🕐 Breakout candle 09:55 · observed 09:56:14 IST
📱 Chart · Feed-polled observation, not a guaranteed tick-time fill. Alerts only; no live order.
```

`+0.5%` is honest about being a small addition of positions. Formerly `OI 3 ↑` —
bigger-looking, and meaningless to a reader.

## C. A genuinely opposed read — OI falling

```
🟢 M16 BUY · GODREJCP @ 903.65 · Tier B
✅ CANDLE CLOSE — BOS CONFIRMED
🎯 BOS 899.10 · pullback FIB_0.150_0.382 · BUY-EX11 · seed 09:30 · entry +0.51% beyond BOS · EXTENDED — a retest of BOS is the better entry · early window (wider noise)
📊 FMCG 59.80 (+4.8 ↑) · rank 4 · below the old gate — advisory only
📈 Not on the F&O gainers top-20
⚡ OI -3.3% · Vol 41 · Flow 60 · Struct 71 (rvol 1.10x)
🏆 Conv #4/8 · 0.41 (extended breakout) · Combo #6/8 · 0.39 (1/3 gates)
🕐 Breakout candle 09:50 · observed 09:50:59 IST
📱 Chart · Feed-polled observation, not a guaranteed tick-time fill. Alerts only; no live order.
```

The minus sign is the whole point. OI **fell 3.3%** into a BUY: positions being
closed, not added. This is the reading that should genuinely lower conviction,
and it is now visible at a glance instead of hidden behind a rank.

## D. No OI feed — the line degrades, it does not lie

```
🟢 M16 BUY · NTPC @ 321.25 · Tier B
✅ ORIGINAL SIGNAL ON BOS — CLOSE CONFIRMED
🎯 BOS 321.15 · pullback FIB_0.150_0.382 + EMA10 · BUY-EX11 · seed 09:40 · entry +0.03% beyond BOS · early window (wider noise)
📊 ENE 32.50 (+6.3 ↑) · rank 11 · below the old gate — advisory only
📈 Not on the F&O gainers top-20
⚡ Vol 0 · Flow 43 · Struct 97 (rvol 0.88x)
🏆 Conv #1/6 · 0.57 (fresh breakout) · Combo #3/6 · 0.61 (2/3 gates)
🕐 Breakout candle 10:07 · observed 10:07:06 IST
📱 Chart · Feed-polled observation, not a guaranteed tick-time fill. Alerts only; no live order.
```

`OI` is simply absent. A missing feed never prints `0%` and never prints a
number it does not have.

---

## The three cases a reader will rarely see

| Event | Line reads |
|---|---|
| OI exactly unchanged | `⚡ OI flat · Vol 40` |
| Direction known, size unreadable | `⚡ OI rising · …` |
| Score present but nothing rebuildable | `⚡ OI n/a · …` |

None of these prints a 0-100 score. A bare number told nobody whether open
interest rose or fell, or by how much.

---

## Before and after, from the real 12-11 archive

Every alert the bot actually sent that day, re-rendered from the archived event:

| Symbol | Side | Archived (old code) | Now |
|---|---|---|---|
| KARURVYSYA | SELL | `OI 14 ↑` | `OI +6.8%` |
| M&M | BUY | `OI 3 ↑` | `OI +0.5%` |
| MAHABANK | SELL | `OI 1 ↑` | `OI +0.4%` |
| NTPC | BUY | `OI 5 ↑` | `OI +0.7%` |
| ADANIGREEN | SELL | `OI 6 ↑` | `OI +2.9%` |
| GVT&D | SELL | `OI 14 ↑` | `OI +7.2%` |
| PIIND | SELL | `OI 4 ↑` | `OI +2.1%` |
| COROMANDEL | SELL | `OI 15 ↑` | `OI +7.5%` |

**Six of those nine are SELLs whose OI rose** — every one of them scored as
*opposed* under the old rule, and every one was a short build.

The rebuilt figures are point-in-time (at the alert's own candle) and are
reconstructed from the old score, so they are slightly coarser than a live
reading — GVT&D's archived score rebuilds to +7.2% where the live path would
have recorded +6.4%. A live alert shows the figure exactly as the feed reported
it.

### Why PIIND says +2.1% and not +62.62%

Two different numbers answering the same question at two different times.
Neither is wrong:

| When | Open interest | vs prev close 80,358 |
|---|---:|---:|
| 12-11, 10:40 — the alert | 82,013 | **+2.06%** |
| 12-11, 15:30 — the close | 130,675 | **+62.62%** |

The alert is a **point-in-time** reading taken at the candle that triggered it.
PIIND added 1,655 contracts by 10:40; the other **50,317 arrived after the
alert** — 96.7% of the day's build happened later. OI% is cumulative from the
previous close, so a morning reading is always the smaller number: it cannot
contain what has not happened yet.

`+62.62%` is the **closing** figure NSE publishes, which is why the five-minute
OI tape and the movers EOD report — both end-of-day records — show it. Anything
stamped with a clock time (the alert, the audit ledger line, the `OI%` column in
the EOD compare sheet) shows the reading at that stamp. An intraday alert is not
a forecast of the close and must not be validated against it.
