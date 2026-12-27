# Pullback reclaims the movers gate blocked on 2026-12-24

**8 trades were refused by the movers gate and by nothing else.** A further 5 were refused by movers *and* were already past the 120s send window, and 5 more were non-F&O names the block would have taken anyway — so 13 F&O pullback reclaims hit the movers wall on 2026-12-24, out of 25 `PULLBACK_EMA_RECLAIM` events written that session. No pullback alert reached a human.

The eight: **KOTAKBANK** BUY 09:50, **PRESTIGE** BUY 10:05, **ANANDRATHI** SELL 10:15, **SOLARINDS** SELL 10:15, **NYKAA** BUY 10:20, **TCS** SELL 10:40, **BAJFINANCE** SELL 10:45, **ASIANPAINT** SELL 11:25.

## 1. The trades: movers gate the only blocker

| signal | symbol | side | seed | code | entry | stop | target | R:R | list | cut (20th) | own move | gap to cut | would have | net R |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 09:50 | **KOTAKBANK** | BUY | 09:30 | BUY-EX11 | 514.00 | 512.45 | 515.70 | 1.09 | gainers | 0.81% | 0.42%° | — | SL (-1.00R) | -1.50R |
| 10:05 | **PRESTIGE** | BUY | 09:30 | BUY-EX | 1683.00 | 1668.17 | 1691.10 | 0.55 | gainers | 0.86% | -0.08% | -0.94% | SL (-1.00R) | -1.17R |
| 10:15 | **ANANDRATHI** | SELL | 09:30 | SELL-EX8 | 2486.00 | 2491.60 | 2482.80 | 0.57 | losers | -1.47% | -0.14%° | — | SL (-1.00R) | -1.68R |
| 10:15 | **SOLARINDS** | SELL | 10:00 | SELL-EX5 | 19525.00 | 19583.92 | 19505.00 | 0.34 | losers | -1.47% | 0.18%° | — | TARGET (0.34R) | -0.07R |
| 10:20 | **NYKAA** | BUY | 09:35 | BUY-EX11 | 380.20 | 377.42 | 381.25 | 0.38 | gainers | 0.64% | 0.36% | -0.28% | SL (-1.00R) | -1.21R |
| 10:40 | **TCS** | SELL | 09:45 | SELL-EX1 | 2481.10 | 2494.90 | 2480.00 | 0.08 | losers | -1.64% | -0.50%° | — | TARGET (0.08R) | -0.14R |
| 10:45 | **BAJFINANCE** | SELL | 10:15 | SELL-EX1 | 1074.80 | 1078.72 | 1074.10 | 0.18 | losers | -1.68% | -0.46%° | — | SL (-1.00R) | -1.42R |
| 11:25 | **ASIANPAINT** | SELL | 09:30 | SELL-EX1 | 2487.00 | 2516.70 | 2484.10 | 0.10 | losers | -1.61% | -1.79%° | — | TARGET (0.10R) | -0.01R |

`signal` is the reclaim candle the engine refused; `entry`, `stop` and `target` are the audit's confirmation model (entry = the reclaim close that also clears the dip extreme, stop = the pullback leg's extreme, target = where the dip started). `cut (20th)` is the last name the exchange published on that side at that minute — the hard cut. `own move` is the name's own percent change on the last candle that had closed when the board was read, and `gap to cut` is that move minus the cut, so a positive gap means it was not moving enough to be published. `°` flags rows where the exchange never published that symbol's previous close, so the engine's frozen divisor is used and no gap is claimed (see §6).

## 2. What they would have done

| cohort | n | priced | win | loss | EOD | win % | gross R | E (R) | net R | net ₹ | best | worst |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **movers only (this list)** | 8 | 8 | 3 | 5 | 0 | 37.5 | -4.48 | -0.560 | -7.20 | -3362 | SOLARINDS 0.34R | KOTAKBANK -1.00R |
| movers + past the send window | 5 | 4 | 3 | 1 | 0 | 75.0 | 0.14 | 0.035 | -1.31 | -305 | — | — |
| all movers-blocked F&O | 13 | 12 | 6 | 6 | 0 | 50.0 | -4.34 | -0.362 | -8.51 | -3668 | — | — |
| delivered | 0 | 0 | 0 | 0 | 0 | — | — | — | — | — | — | — |

These are thin trades: median R:R 0.36 and median risk 0.46% of price, so the ₹ round trip is worth roughly 0.32R per trade — which is why the net column is so much worse than the gross one, and why a book like this cannot be judged on gross R alone.

The 8 trades the movers gate alone killed would have made **-4.48R gross** and **-7.20R net** (-3,362 at a ₹1,00,000 risk notional), 3 winners against 5 stop-outs. R size is the audit's: stop at the pullback leg's extreme, target where the dip started, first level touched on a later candle decides the exit, net charges the round trip under `costs.py`'s equity schedule. On this session the gate was protecting capital, not costing it — which is the same direction as the 8-session audit (movers-blocked −0.147R gross / −0.506R net on 230 trades, against −0.002R net for the 5 it passed).

## 3. Also movers-blocked, but the send window had closed

| signal | symbol | side | seed | code | entry | would have | net R | seen after close |
|---|---|---|---|---|---|---|---|---|
| 10:30 | SBICARD | BUY | 09:35 | BUY-EX | 541.30 | TARGET (0.50R) | 0.11R | 125s |
| 10:45 | MAZDOCK | SELL | 09:55 | SELL-EX1 | 1886.00 | TARGET (0.48R) | 0.17R | 161s |
| 11:10 | SUNPHARMA | SELL | 09:45 | NORMAL SELL | 2141.20 | target_behind_entry | — | 1258s |
| 11:15 | AXISBANK | SELL | 10:15 | SELL-EX1 | 1392.20 | SL (-1.00R) | -1.59R | 945s |
| 11:25 | JSWENERGY | SELL | 09:55 | SELL-EX1 | 478.80 | TARGET (0.16R) | 0.00R | 358s |

These carry `movers_blocked_at_emit = true` exactly like the eight above, but the poll that found them landed more than 120s after their candle closed, so had the movers gate passed they would have been stamped `live = false`. That is terminal, not deferred: `late_entry_candidate()` returns `None` for every kind since the delayed-alert path was switched off, so a miss of the window is a permanent loss. The movers gate was not the only thing between them and a human, so they stay out of §1 — though `SBICARD` is the marginal one, 125s against a 120s window, five seconds short of belonging in the list above.

## 4. Movers-blocked, but not movers-only either

| signal | symbol | side | list | own move | gap to cut | reversal-exempt | why not counted |
|---|---|---|---|---|---|---|---|
| 10:05 | HINDCOPPER | BUY | gainers | 0.47% | -0.36% | no | movers + non-F&O block |
| 10:05 | HOMEFIRST | BUY | gainers | -0.17% | -0.85% | no | movers + non-F&O block |
| 10:15 | CARBORUNIV | SELL | losers | -0.51% | — | no | movers + non-F&O block |
| 10:25 | CANFINHOME | BUY | gainers | 0.75% | -0.21% | no | movers + non-F&O block |
| 10:50 | GRANULES | SELL | losers | -0.22% | 1.45% | no | movers + non-F&O block |

Not in `fno_universe.csv`, so `M16_BLOCK_NON_FNO` refuses them at emit whether or not the movers gate speaks. (`TEXRAIL` is the odd one out: `movers_exempt_reversal = true` let it past the movers gate, and the non-F&O block took it anyway.)

## 5. Nothing else refused them

Every row in §1 has `movers_blocked_at_emit = true` with `movers_gate.action = block`, which short-circuits `m16_model.emit()` before an outbox entry exists — so the send-stage gates were never consulted at all. Tested counterfactually:

* **Send window** — observed 9–111s after their candle closed, all inside the 120s freshness window, and inside the 30s observation budget (`MAX_LAG`), which a flush a second later easily meets. Every one would have been stamped `live = true` and queued. The closest to the edge is BAJFINANCE at 111s.
* **Non-F&O block** — all 8 are in `fno_universe.csv`.
* **Sector gate** — `sector_mode = advisory` all session: 4 of 8 carried a `block` stamp, 4 an `unknown` (the board had not scored the sector yet), 0 a `pass`, and none of it was enforced. In gate mode the 4 blocked stamps would have mattered, and the `unknown` ones would have waited for the board; in advisory they ride in the message as context only.
* **Duplicates** — 0 same-candle duplicates, and no outbox record exists for any of these events.
* **Board freshness** — every snapshot used was `status = OK`, aged 193–304s against a 900s window, so the off-list reading is the exchange's own live list, not a stale one.
* **The other direction** — 6 candidates *did* pass the movers gate that day; 2 of those were then lost to the send window and 0 reached a human. That is why the pullback book delivered nothing at all on 2026-12-24.

## 6. How far off the list they were

* 2 of 8 can be measured on the exchange's own divisor, and every one sits **below** the cut — by 0.28% to 0.94%, median 0.61%.
* Closest to the list: **NYKAA**, -0.28% against PATANJALI +0.64% in 20th place.
* 6 cannot be closed: the exchange never published their previous close that day, and the engine's frozen `session_prev_close` disagrees with the exchange's by more than 0.1% for 93 of the 215 names the exchange priced (median 0.36%, worst 6.17%; in 70 of those the exchange's number is the higher one, which flatters a long and understates a short), so their gap is left blank rather than guessed: KOTAKBANK (0.42%°), ANANDRATHI (-0.14%°), SOLARINDS (0.18%°), TCS (-0.50%°), BAJFINANCE (-0.46%°), ASIANPAINT (-1.79%°).
* **Open item — ASIANPAINT.** On the engine's divisor it was the wrong side of the cut already, and if its divisor behaves like most of the mismatches above the exchange's own reading would be *more* negative still, which would put it inside the published band. Two explanations survive: the exchange's official previous close for the name is materially different from the frozen one, or the published F&O list is not a pure top-20 of the universe. Neither can be settled from this session's tape, because the exchange never published the name at all that day. It cost nothing here (that trade made 0.10R before costs), but it is a movers-gate blind spot worth one look on a day the symbol does reach a list.
* 1 of 8 appeared on a published list at some other point in the session: NYKAA (best rank 14), so the board was moving, not frozen.

## 7. Caveats

* `analysis/m16-pullback-gated-trades.csv` carries 12 movers-blocked F&O rows for this date, not 13. The difference is SUNPHARMA (11:10): the audit drops a candidate whose entry candle has already closed through the target (`dropped_target_ahead`), so it has no R. It is still a movers-blocked pullback.
* `live = false` on these events is the movers/emit suppression stamp, not a late discovery — §5 computes the send window from `observed - (bar + 5m)`, which is the same test `m16_model` uses for `live`.
* The freshness window has two allowances and neither is in play here: `board_wait` is credited only to `CLOSE_CONFIRMED`/`CLOSE_ONLY`/`DIRECT_BOS_CONFIRMED`, and the 60s `grace` applies only to an item `awaiting_sector` while the sector gate is in gate mode. `sector_mode = advisory` all session, so `allowance = 0` and 120s is the hard edge — which is why the 8/5 split in §1 and §3 is exact, `SBICARD` included.
* One session. It is a sample from a cohort whose 8-session audit already says the blocked trades lose money; §2 is what this day contributed, not proof about the gate.

## Reproduce

```
python3 analysis/movers_blocked_pullbacks.py --date 2026-12-24
```

