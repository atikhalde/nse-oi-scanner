# The PULLBACK RE-ENTRY alert — worked examples and exact confirmation times

Rendered by the production `alert_text()` against the **2026-12-11 archive**, the
only full session of tick data in this repo.

---

## 0. Read this first: two limits on these examples

**MFSL, SWIGGY and ANGELONE cannot be shown from your charts' session.** Your
screenshots are from a session this repo has no data for (captured 2026-12-14
morning; the charts read 1,419.50 / 203.42 / 408.75). The archive here is
**2026-12-11**, where those three closed at very different levels and — critically
— **none of them produced an original M16 entry**:

| Symbol | Your chart | 12-11 archive | Original entry on 12-11 |
|---|---|---:|---|
MFSL | 1,419.50 | 1,379.60 → 1,368.60 | **none** |
SWIGGY | 203.42 | 194.21 → 216.81 (+11.6%, *rising*) | **none** |
ANGELONE | 408.75 | 380.45 → 387.85 | **none** |

Since the re-entry requires an original entry first, a re-entry **cannot exist**
for these three on this data. The real examples below are the 80 symbols that
did. ("Original entry" here is the **indicator seed**, the same entry the BOS
engine tracks from — see §4.) I could not download their session — this sandbox cannot reach Yahoo or NSE
(`SSLZeroReturnError`), so inventing those three would have meant fabricating a
confirmation time, which is the one thing you asked for precisely.

**"Confirmation time" is two numbers, and the alert shows both.** For a
five-minute candle there is the candle's close time and the moment the bot
actually saw it and sent. They differ by the poll lag (~30s in this replay):

```
Reclaim candle 10:30          <- the candle that confirmed (its 5-min close)
observed 10:35:30 IST         <- when the bot sent the alert
```

## 1. A real BUY — ABB, 12-11

Its original entry is the `BUY-EX11` seed on the **10:00** candle. The dip is the
10:25 close (7,361.00, below both EMA9 7,374.78 and EMA15 7,363.83) and the next
close, 7,379.50 at 10:30, is back above EMA9 7,375.73.

```
🟢 M16 BUY · ABB @ 7379.50 · Tier B
⚠️ PULLBACK RE-ENTRY — EMA9 RECLAIMED (not an entry)
🎯 Pullback after the 10:00 original entry · EMA9 7375.73 / EMA15 7365.79 · BUY-EX11 · Dip 10:25 closed 7361.00 below EMA9+EMA15 · reclaimed by the next close 7379.50 back above EMA9
🕐 Reclaim candle 10:30 · observed 10:35:30 IST
📱 Chart · Feed-polled observation, not a guaranteed tick-time fill. Alerts only; no live order.
```

Rendered by the production `alert_text()`. "(not an entry)" and the replay
timestamps appear because this is a reconstruction — on a live session the same
alert reads without them.

## 2. Exact confirmation times — the real 12-11 tape

All 80, ordered by confirmation. `Seed` is the original entry the rule anchors
on; `Confirms` is the reclaim candle's close and therefore the earliest moment
the alert can go out (plus the poll lag, ~30s here).

| Symbol | Side | Seed | Dip | Dip close | **Confirms** | Entry |
|---|---|---|---:|---:|---:|---:|
| GMRAIRPORT | BUY | 09:45 | 10:00 | 98.14 | **10:05** | 98.55 |
| MTARTECH | SELL | 09:35 | 10:05 | 7,077.50 | **10:10** | 7,060.00 |
| EDELWEISS | BUY | 09:45 | 10:15 | 115.69 | **10:20** | 115.85 |
| ABB | BUY | 10:00 | 10:25 | 7,361.00 | **10:30** | 7,379.50 |
| IDEAFORGE | BUY | 09:35 | 10:25 | 911.95 | **10:30** | 915.25 |
| MPHASIS | SELL | 10:10 | 10:25 | 2,423.60 | **10:30** | 2,420.00 |
| SRF | BUY | 10:10 | 10:25 | 2,675.00 | **10:30** | 2,677.10 |
| TMPV | BUY | 09:45 | 10:25 | 261.25 | **10:30** | 262.20 |
| INDIANB | SELL | 10:00 | 10:30 | 914.10 | **10:35** | 913.80 |
| TORNTPOWER | BUY | 09:50 | 10:30 | 1,185.90 | **10:35** | 1,186.80 |
| BEML | SELL | 10:20 | 10:35 | 2,369.90 | **10:40** | 2,367.50 |
| JSL | BUY | 09:45 | 10:35 | 697.80 | **10:40** | 698.05 |
| ATHERENERG | SELL | 10:20 | 10:40 | 2,019.00 | **10:45** | 2,015.10 |
| FLUOROCHEM | BUY | 10:05 | 10:40 | 5,574.30 | **10:45** | 5,579.10 |
| GAIL | SELL | 10:20 | 10:40 | 200.45 | **10:45** | 200.29 |
| GRANULES | SELL | 10:20 | 10:40 | 832.80 | **10:45** | 832.20 |
| HFCL | SELL | 10:00 | 10:40 | 179.00 | **10:45** | 177.78 |
| ADANIENSOL | BUY | 09:50 | 10:45 | 1,317.00 | **10:50** | 1,317.20 |
| AXISBANK | BUY | 10:15 | 10:45 | 1,429.00 | **10:50** | 1,431.20 |
| HINDPETRO | SELL | 09:45 | 10:45 | 390.35 | **10:50** | 388.95 |
| JINDALSTEL | SELL | 10:15 | 10:45 | 1,099.30 | **10:50** | 1,098.10 |
| MAHABANK | SELL | 09:40 | 10:45 | 102.84 | **10:50** | 102.72 |
| APTUS | SELL | 10:35 | 10:50 | 169.11 | **10:55** | 169.00 |
| EICHERMOT | BUY | 09:45 | 10:50 | 8,322.00 | **10:55** | 8,332.50 |
| JUBLFOOD | BUY | 10:10 | 10:50 | 406.05 | **10:55** | 407.25 |
| M&M | BUY | 09:30 | 10:50 | 3,421.10 | **10:55** | 3,430.10 |
| MGL | BUY | 10:05 | 10:50 | 1,065.30 | **10:55** | 1,066.00 |
| FEDERALBNK | SELL | 10:15 | 10:55 | 343.60 | **11:00** | 342.35 |
| PREMIERENE | SELL | 10:05 | 10:55 | 821.35 | **11:00** | 815.25 |
| TTKPRESTIG | BUY | 10:15 | 10:55 | 512.15 | **11:00** | 513.40 |
| BANDHANBNK | SELL | 10:00 | 11:00 | 154.44 | **11:05** | 154.20 |
| DEEPAKNTR | BUY | 10:10 | 11:00 | 1,606.90 | **11:05** | 1,607.80 |
| FIVESTAR | SELL | 10:25 | 11:00 | 358.10 | **11:05** | 357.75 |
| LICI | SELL | 10:45 | 11:00 | 402.80 | **11:05** | 402.70 |
| MRPL | SELL | 09:35 | 11:00 | 156.75 | **11:05** | 156.58 |
| NAVINFLUOR | SELL | 10:00 | 11:00 | 11,389.00 | **11:05** | 11,383.00 |
| PNB | SELL | 09:30 | 11:00 | 149.13 | **11:05** | 149.01 |
| SCI | SELL | 10:05 | 11:00 | 245.35 | **11:05** | 244.94 |
| SYNGENE | SELL | 09:45 | 11:00 | 449.35 | **11:05** | 449.20 |
| TORNTPHARM | SELL | 10:25 | 11:00 | 4,990.50 | **11:05** | 4,984.50 |
| TRENT | SELL | 10:20 | 11:00 | 3,219.20 | **11:05** | 3,215.90 |
| ADANIPORTS | SELL | 10:15 | 11:05 | 1,869.90 | **11:10** | 1,867.90 |
| BANKINDIA | SELL | 10:00 | 11:05 | 177.28 | **11:10** | 177.22 |
| GODFRYPHLP | SELL | 10:25 | 11:05 | 1,709.40 | **11:10** | 1,707.50 |
| SHRIRAMFIN | SELL | 09:35 | 11:05 | 892.70 | **11:10** | 891.35 |
| COFORGE | BUY | 09:55 | 11:10 | 2,243.30 | **11:15** | 2,247.90 |
| JSWSTEEL | SELL | 10:20 | 11:10 | 1,304.60 | **11:15** | 1,303.30 |
| AUBANK | SELL | 10:30 | 11:15 | 951.90 | **11:20** | 951.00 |
| BANKBARODA | SELL | 10:00 | 11:15 | 291.35 | **11:20** | 290.60 |
| CHOLAFIN | SELL | 10:25 | 11:15 | 1,742.50 | **11:20** | 1,740.00 |
| DELHIVERY | SELL | 10:10 | 11:15 | 459.30 | **11:20** | 458.25 |
| PIIND | SELL | 10:35 | 11:15 | 1,551.00 | **11:20** | 1,542.60 |
| BEL | BUY | 10:10 | 11:25 | 419.00 | **11:30** | 420.60 |
| CAPLIPOINT | BUY | 09:55 | 11:25 | 2,057.10 | **11:30** | 2,060.30 |
| COROMANDEL | SELL | 10:35 | 11:25 | 1,990.20 | **11:30** | 1,987.20 |
| HYUNDAI | SELL | 10:00 | 11:25 | 1,944.50 | **11:30** | 1,944.20 |
| JSWINFRA | SELL | 10:45 | 11:30 | 322.85 | **11:35** | 321.45 |
| OFSS | SELL | 10:45 | 11:30 | 9,465.00 | **11:35** | 9,462.00 |
| GODREJCP | BUY | 09:45 | 11:35 | 896.95 | **11:40** | 897.10 |
| CANBK | SELL | 09:50 | 11:40 | 133.42 | **11:45** | 133.24 |
| JKCEMENT | SELL | 10:25 | 11:40 | 5,028.50 | **11:45** | 5,026.00 |
| PIDILITIND | SELL | 10:20 | 11:40 | 1,593.20 | **11:45** | 1,591.90 |
| COLPAL | SELL | 10:40 | 11:45 | 1,710.10 | **11:50** | 1,709.30 |
| PARAS | BUY | 10:10 | 11:45 | 1,513.40 | **11:50** | 1,519.70 |
| BOSCHLTD | SELL | 10:30 | 11:50 | 56,200.00 | **11:55** | 56,135.00 |
| CAMS | SELL | 10:00 | 11:50 | 723.10 | **11:55** | 721.00 |
| GVT&D | SELL | 10:15 | 11:50 | 4,117.50 | **11:55** | 4,100.80 |
| INDUSTOWER | SELL | 10:30 | 11:50 | 371.75 | **11:55** | 371.20 |
| LLOYDSME | SELL | 10:15 | 11:50 | 1,600.70 | **11:55** | 1,597.20 |
| PVRINOX | SELL | 10:05 | 11:50 | 1,649.20 | **11:55** | 1,647.90 |
| SONATSOFTW | SELL | 10:40 | 11:50 | 226.07 | **11:55** | 225.81 |
| TIINDIA | SELL | 10:50 | 11:50 | 2,158.80 | **11:55** | 2,156.00 |
| 360ONE | SELL | 10:20 | 11:55 | 1,262.40 | **12:00** | 1,259.40 |
| KAJARIACER | SELL | 10:15 | 11:55 | 1,134.00 | **12:00** | 1,129.80 |
| KPITTECH | SELL | 10:45 | 11:55 | 563.55 | **12:00** | 562.50 |
| SAIL | SELL | 10:15 | 11:55 | 157.06 | **12:00** | 157.00 |
| KARURVYSYA | SELL | 09:35 | 12:00 | 315.50 | **12:05** | 314.75 |
| CDSL | SELL | 09:45 | 12:05 | 1,376.40 | **12:10** | 1,375.00 |
| HINDUNILVR | SELL | 10:40 | 12:05 | 2,198.00 | **12:10** | 2,194.70 |
| BIKAJI | BUY | 10:35 | 12:15 | 493.30 | **12:20** | 493.90 |

The full table is reproducible with the script in §5.

**The first confirmation of the day is 10:05** (GMRAIRPORT), and the first of the
class you drew is 10:30 on ABB/IDEAFORGE/MPHASIS/SRF/TMPV. That is structural,
not a quirk: a re-entry needs a dip *after* the seed, the earliest seeds land at
09:25–10:05, and a dip→reclaim pair takes at least two candles after that.

## 3. A real SELL, for the mirror

```
🔴 M16 SELL · MPHASIS @ 2420.00 · Tier A
⚠️ PULLBACK RE-ENTRY — EMA9 RECLAIMED (not an entry)
🎯 Pullback after the 10:10 original entry · EMA9 2422.28 / EMA15 2422.62 · SELL-EX1 · Dip 10:25 closed 2423.60 above EMA9+EMA15 · reclaimed by the next close 2420.00 back below EMA9
🕐 Reclaim candle 10:30 · observed 10:35:30 IST
📱 Chart · Feed-polled observation, not a guaranteed tick-time fill. Alerts only; no live order.
```

## 4. What this exercise actually settled — the anchor is the SEED

An earlier revision of this document claimed a bug here. It was wrong, and the
correction matters, so it is recorded plainly.

`MTARTECH` on 12-11:

```
seeded SELL-EX1 at 09:35      <- the indicator's own entry, the one BOS tracks
BOS confirmation delivered 11:45
dip 10:05 -> reclaim 10:10     <- the re-entry
```

The first revision anchored the dip on the **delivered** BOS confirmation, which
made MTARTECH's 10:10 alert disappear (80 → 79 re-entries). That is backwards:
**"the original entry" is the indicator signal — the seed — the same entry the
BOS engine uses.** The stock is tracked from that seed onward, and the window
between the seed and the reclaim is exactly the tracking period during which a
pullback is allowed to form.

So the rule is:

```python
seed_t = stamp(s["signal_bar"])
if t <= seed_t:
    continue          # the dip has to be AFTER the original signal
```

and the 12-11 replay gives **80 re-entries across 80 symbols**, no symbol twice,
every row `seed <= dip <= reclaim`. MTARTECH's 10:10 re-entry is one of them.

MTARTECH's BOS confirmation arriving 2h10m after its own seed is a **separate
question** about BOS delivery latency. It is not evidence about this anchor and
this rule does not wait for it.

The replay did turn up one genuine defect, now fixed: the once-per-day limit was
stored on the *setup*, so a symbol carrying two seats — `GMRAIRPORT` and `SRF`
both do on 12-11 — alerted twice. It is now once per **symbol** per day.

## 5. Reproducing

```python
import json, pandas as pd, m16_model as M
st0 = json.load(open("state16.json")); ab = st0["audit_bars"]
st = M.fresh_state("2026-12-11"); st["mode"] = "offline_replay"; st["date"] = "2026-12-11"
for key, s in st0["setups"].items():
    if s.get("signal_bar") and s.get("phase") == "confirmed":
        d = dict(s); d.update(pb_done=False, pb_emitted=None, pb_late=False, pb_dip=None)
        st["setups"][key] = d
for sym in sorted(ab):
    e15 = pd.Series([b["close"] for _, b in sorted(ab[sym].items())]
                    ).ewm(span=15, adjust=False).mean()
    for (dt, b), v in zip(sorted(ab[sym].items()), e15):
        bar = dict(b, ema15=float(v))
        t = M.stamp(dt)
        M.pullback_reclaim(st, sym, bar, t + pd.Timedelta(minutes=5, seconds=30), True)
print(sum(e["kind"] == M.PULLBACK_RECLAIM_KIND for e in st["events"]))   # 80
```

## 6. Still needed to answer your question fully

To show **MFSL, SWIGGY and ANGELONE** from your own session I need its 5-minute
candles. Either:

1. run the live workflow on a market day and the re-entry will appear in the
   audit and the archive automatically, or
2. send the three CSVs / a TradingView export for that date and I will replay
   them through the same code.

Until then, the numbers above are what the production code actually produces on
real data — and the three charts are the design they were built from.
