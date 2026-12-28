# The pullback re-entry — a second entry alert on the EMA9/EMA15 pair

**Task:** *"can you create another entry alert in existing m16... when in any stock
after original entry any first candle close below ema9 or ema15 and next candle
close above ema9 on that candle i want pullback entry alert.. same mirror in sell
side.. so basically instead of fib check candle close above/below ema9 or ema 15
and instead of bos entry i want entry on next candle if it close above/below ema9
regardless of buy/sell... intact original bos and all other as it is.... i want
this separate entry alert"*

New kind: **`PULLBACK_EMA_RECLAIM`**. It runs beside the BOS engine and changes
nothing about it.

---

## 1. The rule, exactly as implemented

```
after an original entry on that symbol      (original entry = the indicator
                                             SEED, the entry BOS tracks from)

  BUY   dip   = a close BELOW EMA9 or EMA15
        entry = the IMMEDIATELY NEXT candle closing ABOVE EMA9

  SELL  dip   = a close ABOVE EMA9 or EMA15
        entry = the IMMEDIATELY NEXT candle closing BELOW EMA9

the dip must be ONE candle — a second close beyond the EMA after the
seed voids the pullback AND disqualifies the symbol for the day:
no alert at all, not even a later clean single dip (ruled 2026-12-14)

one re-entry per symbol per day · nothing before the original entry
```

No swing level. No fib band. No second pullback. No multi-candle dip. The
BOS engine's seeding, phases, `ema_holds` continuity, 11:00 seed cutoff and
12:30 confirmation cutoff are untouched and still govern the original entries.

## 1a. The anchor is the SEED — the same entry BOS uses

"The original entry" in this rule means the **indicator signal**, i.e. the seed
in `signal_bar` — the very entry the BOS engine tracks from. It does **not**
mean the moment the BOS confirmation was delivered.

```python
seed_t = stamp(s["signal_bar"])
if t <= seed_t:
    continue          # the dip has to be AFTER the original signal
```

So the symbol is under watch for a re-entry for the whole life of the setup,
from the seed onward. The gap between seed and reclaim is not dead time — it is
the tracking period, the window in which the pullback is allowed to happen.

The two clocks are **not** the same thing, and that is normal BOS behaviour, not
a bug in this rule:

```
MTARTECH  seeded SELL-EX1 09:35 -> BOS confirmation delivered 11:45
          dip 10:05 -> reclaim 10:10        <- a valid re-entry
```

The seed existed at 09:35 and the setup was being tracked from then, so the 10:10
pullback is a pullback after an original entry. (That MTARTECH's BOS entry only
reached the user at 11:45 — 2h10m after its own seed — is a **separate** question
about BOS delivery latency; it is not evidence about this anchor.)

Consequences:

- the anchor needs no delivered event at all — a seed in `st["setups"]` suffices;
- a dip **before** the seed is ignored;
- one re-entry per **symbol** per day, even when a symbol carries two seats;
- a re-entry is never an anchor for another re-entry (`ENTRY_KINDS` excludes it).

Replayed on 12-11 with the seed anchor this yields **80** re-entries across 80
symbols, with no symbol twice and every row satisfying `seed <= dip <= reclaim`.

### The dip is a CLOSE beyond the EMA (ruled 2026-12-14)

Checked against the user's own 5-minute exports of the 2026-12-14 session, both
readings replayed through the shipped function:

| | MFSL (seed 09:45) | ANGELONE (seed 09:30) | SWIGGY (seed 09:30, SELL) |
|---|---|---|---|
| user's chart | dip 10:40 → **10:45** | dip 10:25/30 → **10:30-10:35** | dip 10:15 → **10:20** |
| **close-breach (shipped)** | **10:45** ✅ | 11:35 ❌ | **10:20** ✅ |
| wick touch (tried, reverted) | 10:05 ⚠️ | 10:35 ✅ | 10:25 ⚠️ |

**A dip is a candle CLOSING below EMA9 or EMA15 (BUY) / above them (SELL).** The
user ruled for this and rejected the wick-touch variant. It reproduces MFSL and
SWIGGY exactly.

ANGELONE is the known, accepted exception: its 10:25 candle closed 402.75
against an EMA9 of 402.71 — four paise *above* — and its 10:30 candle closed up
at 404.85, so no close-breach exists before 11:30 and the alert is 11:35, not the
10:30-10:35 marked on the chart. Every close from 09:30 to 11:25 on that symbol
is above both EMAs, so this is the rule working, not a detector fault: the
chart mark there is a wick.

Do not re-introduce wick-touch. It was implemented, measured (12-11: 80 → 74
re-entries) and reverted by the user in the same session.

### The dip must be a SINGLE candle (ruled 2026-12-14)

The original implementation let a pullback span several candles: each close
beyond the EMA stepped the dip marker forward, and the reclaim after the *last*
one alerted ("a long shallow pullback still produces exactly one honest
re-entry"). The user rejected that reading — **only `single dip candle →
immediately-next reclaim` may fire.** Tightened the same day: the void now
kills the *symbol*, not just the pullback.

- a **second** candle closing beyond the EMA after the seed **voids the
  pullback AND disqualifies the symbol for the rest of the day** (`pb_done`):
  no alert ever — not from that sequence, and not from any later, clean
  single-dip → next-candle reclaim either;
- a redelivery of the same dip candle is not a second dip;
- a feed gap does **not** launder the second dip — two observed dip closes with
  a gap between them are still two dips (a gap only ever kills a pullback that
  never had a second dip, leaving the symbol eligible as before);
- dips before the seed never count (unchanged): only a multi-candle dip *after*
  the original entry disqualifies the symbol.

## 1b. Every other rule IS the BOS rule

Clarified after the first version shipped too loosely. Four rules were not
actually matching BOS and now do:

| Rule | BOS behaviour | Was | Now |
|---|---|---|---|
**Confirmation cutoff** | candle must **close** before 12:30 | re-entry had **no** cutoff — it would fire at 15:00 | `end > now or not before(end, "12:30:00")` refused, the BOS test verbatim |
**Closed candle** | a bar that has not closed is never evidence | accepted any bar handed in | refused unless `t + 5min <= now` |
**Late discovery** | timely → delivered; late → audit only | `fresh` was stored but never read | a non-fresh reclaim emits with `live=False` and the header says **"(not an entry)"**, like `CLOSE_FAILED` |
**`M16_LATE_ALERTS=0`** | turns late discovery into an audit record | ignored | enforced via `live_ok()` |

Still inherited by going through the same `emit()`: the sector gate, the movers
gate, duplicate suppression, the non-F&O block, and the offline-replay guard.

One BOS rule is deliberately **not** shared: `expire()`. It retires an
unfinished *setup* at 12:30, which is the BOS tracking deadline — but a
re-entry is a fresh 5-minute event that may legitimately land after the original
setup stopped being tracked. Before this was handled, expiry made the setup
terminal and silently discarded its pending dip; now the dip survives to its
next close and the expiry records why anything was dropped.

### The effect on the real tape

| Reading | Re-entries/day |
|---|---:|
First version (no cutoff) | 94 |
**With the BOS cutoff** | **80** — 14 post-12:30 reclaims correctly refused |
Emitted after 12:30 | **0** (was 0 by luck, now by rule) |

## 2. EMA15 did not exist — it does now

The engine computed only **EMA9** and **EMA10** (`m16_runner.analyze`). Every one
of the three supplied charts draws **EMA9 + EMA15**, so `span=15` is now computed
alongside them and carried on the bar and the pattern context.

`ema15` is used **only** by this new rule. `ema_holds`, `rally_metrics` and the
whole BOS path still read EMA9/EMA10 — pinned by
`test_the_bos_engine_still_uses_ema9_and_ema10`.

## 3. Why the dip is "either EMA" but the reclaim is EMA9

This is not an arbitrary reading; it comes from the charts.

On **ANGELONE 2026-12-11** the 10:00 candle closed **381.20** — below EMA15
(381.24) but still *above* EMA9 (381.44). If the dip required EMA9 as well, that
chart would not exist. So the dip triggers on **either** EMA.

In all three examples the reclaim is a close back through **EMA9** specifically,
so that is the trigger. A stock that dips below EMA15 only still has to clear
EMA9 to count as reclaimed.

## 4. What the alert looks like

A re-entry alert carries **the same detail a BOS alert carries**. The context
lines (sector / movers / edge / conviction+combo) and the risk notes always
rode on the same event; what was added is the **🔁 Original entry** lines and
a **🔁 This entry** comparison, so the message stands on its own and can be
paired with the first alert without scrolling back through chat.

```
🟢 M16 BUY · GODREJCP @ 904.50 · Tier B
🔁 PULLBACK RE-ENTRY — EMA9 RECLAIMED
🎯 Pullback after the 09:45 original entry · EMA9 902.00 / EMA15 903.20 · BUY-EX · Dip 10:05 closed 895.00 below EMA9+EMA15 · reclaimed by the next close 904.50 back above EMA9
📊 FMCG 59.78 (+4.8 ↑) · rank 4 · 1 sector above 70 · below the old gate — advisory only
📈 #16 of 20 F&O gainers at 09:47 · day +1.09%
⚡ OI -3.3% · Vol 100 · Flow 27 · Struct 100 (rvol 6.26x)
🏆 Conv #1/1 · 0.46 (fresh breakout)
🔁 Original entry · 09:45 direct BOS · BOS 902.90 · entry 903.65
🔁 Sent 09:50:59 IST at 903.65 · seed 09:45 · BUY-EX · tier B
🔁 This entry · Worse than the original entry by 0.09% (903.65 → 904.50)
🔁 Dip closed 0.67% below EMA9+EMA15 it broke
🛡️ Sector score rising on a narrow board — the early-rotation shape.
🕐 Reclaim candle 10:10 · observed 10:15:30 IST
📱 Chart · Feed-polled observation, not a guaranteed tick-time fill. Alerts only; no live order.
```

Every field, and why it is there:

| Line | Source | Rule |
|---|---|---|
| `Pullback after the 09:45 original entry` | `signal_bar` | the **seed**, not the delivery time (§1a) |
| `EMA9 / EMA15` | the reclaim candle | the pair the dip broke |
| `🔁 Original entry · BOS / pullback / entry` | the delivered original, else the setup | **omits `BOS` when it is `0.0`** — that is the "no level" sentinel, not a level at zero |
| `Sent … IST` | the original's `observed` | **never invented** — an undelivered seed prints `Not delivered` instead |
| `Better / Worse than the original entry` | original price vs this price | direction-aware: for a SELL, lower is better |
| `Dip closed N% below …` | dip close vs the EMA it broke | the depth of the pullback, not a raw price |
| context / 🛡️ risk lines | unchanged | inherited from `emit()`, exactly as a BOS alert |

There is still **no `beyond BOS` line and no BOS level for the re-entry itself** —
a re-entry has no BOS of its own and claiming one would be false. The BOS figure
shown is the *original's*, labelled as such.

**Adding these lines does not touch the BOS alerts.** `test_the_bos_alert_text_is_untouched`
pins that: a BOS event renders with no `Original entry` and no `This entry`
lines.

## 5. Volume on the real tape

Replaying every 12-11 symbol that had an original entry, through the real
`apply()` path:

| Reading | Alerts/day |
|---|---:|
**Every recross** (not implemented) | 718 |
**One-shot, as specified and shipped** | **94** — exactly one per originally-alerted symbol |

The literal every-recross reading would have been ~8 alerts per symbol. Your
"only first" instruction collapses that to one, which the code enforces with
`pb_done`.

**Note (2026-12-14, single-dip ruling):** the figures above predate the void
rule. Multi-candle dip sequences no longer alert at all, and any symbol with a
multi-candle dip anywhere after its seed loses its re-entry for the whole day,
so a re-replay of the same tape yields fewer re-entries than these numbers.

## 6. Guards

| Case | Behaviour | Test |
|---|---|---|
Dip before the original entry | ignored | `test_a_dip_before_the_original_entry_is_ignored` |
No dip, just a rally | no alert | `test_no_dip_means_no_reentry` |
Dip, then a 15-min gap | **not** a reclaim | `test_a_feed_gap_is_not_a_reclaim` |
Several closes below, then a reclaim | **no alert** — a multi-candle dip voids the pullback AND disqualifies the symbol for the day (ruled 2026-12-14) | `test_a_multi_candle_dip_voids_the_pullback` |
Voided multi-dip, then a later clean single dip | **no alert** — the symbol is disqualified for the whole day | `test_a_multi_candle_dip_disqualifies_the_symbol_for_the_day` |
Second dip after a feed gap | still disqualifies — a gap does not launder a second dip | `test_a_feed_gap_does_not_launder_a_second_dip` |
Same dip candle delivered twice | still ONE dip — a redelivery is not a second dip | `test_a_redelivered_dip_candle_is_not_a_second_dip` |
Reclaims after the first alert | never fires again | `test_only_the_first_reclaim_fires_then_the_symbol_is_done` |
Missing EMA data | no alert, no exception | `test_missing_ema_data_does_not_raise_or_emit` |
Bar from another session | ignored | `test_a_bar_from_another_session_is_ignored` |

The adjacency guard matters: `closed_bar` already invalidates a setup when a
completed candle is more than 5 minutes after the last one, and the re-entry
applies the same discipline — two closes 15 minutes apart are never read as
"the next candle".

## 7. Wiring

The new kind had to be taught to every place that enumerates entry kinds, or it
would have been recorded but never treated as a trade:

| Place | Change |
|---|---|
`m16_model.ALL_ENTRY_KINDS` | new set = the four originals + `PULLBACK_EMA_RECLAIM` |
`m16_model.duplicate_twin` | reads `ALL_ENTRY_KINDS` |
`m16_runner.ENTRY_KINDS` | now `model.ALL_ENTRY_KINDS` |
`m16_eod_compare.ENTRY_KINDS` | includes the new kind (compare sheet row) |
`m16_audit` | movers-entry filter includes it; rules text documents it |
`m16_runner.alert_text` | own header, Signal line, Entry line, Timing label |

## 8. Verified

```
./m16_regressions.sh   ->  Ran 655 tests, OK (skipped=3), exit 0
test_m16_pullback.py   ->  32 tests, OK
```

623 existing tests still pass unchanged — the BOS engine is provably unaffected.
`test_m16_pullback` was added to `m16_regressions.sh`, so CI runs it and the
readiness check's module-count assertion stays satisfied.

## 9. Open question, not yet decided

**Does the re-entry require the original entry to have been *delivered*, or is
any original *signal* enough?** Today the rule follows any original setup on the
symbol — including one the movers gate blocked. That matches "same as you are
using for bos", but if you want re-entries only for stocks you actually got an
alert on, it is a one-line check against `st["outbox"]`.

## 10. Additional pullback-only Telegram bot

An optional third destination can be configured with the GitHub Actions secrets
`M16_PULLBACK_BOT_TOKEN` and `M16_PULLBACK_CHAT_ID`. It is added only while
delivering an event whose kind is exactly `PULLBACK_EMA_RECLAIM`.

The existing primary and mirror destinations are unchanged. BOS entries, risk
updates, reports, health notices, app-link probes and the normal self-test do
not use the additional bot. If only one of its two credentials is present, it is
ignored and the existing destinations continue as before. No credentials are
stored in the repository; configure the two secrets in GitHub Actions before a
live session.

## 11. Additional BOS-only Telegram bot

The mirror image of §10, for the whole BOS family of alerts. An optional fourth
destination can be configured with the GitHub Actions secrets
`M16_BOS_BOT_TOKEN` and `M16_BOS_CHAT_ID`. It is added only while delivering an
event whose kind is in `m16_model.BOS_ALERT_KINDS` — everything the BOS engine
raises: `RUNNING_BREAK`, `CLOSE_CONFIRMED`, `CLOSE_ONLY`, `CLOSE_FAILED`,
`CLOSE_UNAVAILABLE` and `DIRECT_BOS_CONFIRMED` (`BOS_ENTRY_KIND`). Scoping it to
the confirmation alone would have shown the outcome without the running alert
that preceded it.

The existing primary and mirror destinations are unchanged: both still receive
every BOS alert. Pullback re-entries, reports, health notices, app-link probes
and the normal self-test do not use the additional bot. If only
one of its two credentials is present, it is ignored with an
`M16 BOS bot incomplete` warning and the existing destinations continue as
before; a pair identical to an existing destination is deduplicated. With both
secrets absent — the default — the destination list is byte-for-byte what it was
before this bot existed. `readiness-check` exposes the state as
`environment.bos_telegram_configured`.

To prove either scoped bot can actually deliver — readiness only says the
variables are present, and `test-alert` pings the primary and mirror only — run
the manual workflow mode **`probe-bots`** (`python m16_runner.py --probe-bots`).
It sends one labelled message per configured destination, names the scope being
verified, and fails loudly on a chat that refuses.
