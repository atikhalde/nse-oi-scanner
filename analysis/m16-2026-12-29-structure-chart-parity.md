# M16 structure annotation vs the chart — 2026-12-29 (BEL)

Source of truth: `state16.json` for 2026-12-29 (350 symbols, 18,476 recorded
bars, one delivered event), `eod_compare_M16_2026-12-29.md`, and the user's
5-minute BEL chart screenshot (`Screenshot_2026-12-29-13-33-52-55_…jpg`,
1080×2279). The chart was read pixel by pixel, not by eye.

## What the chart shows

Calibrated off the price axis (y=358.5 → 417.50, y=1124.5 → 402.50 ⇒
0.0196 ₹/px) and the time axis (10:00 at x≈307, 11:00 at x≈668 ⇒ 30.1 px per
5-minute bar):

| chart element | measured y | price | x extent → time |
|---|---|---|---|
| red dashed BOS #1 | 915.5 | **406.59** | 90→417 ⇒ **09:24 → 10:18** |
| red dashed BOS #2 | ≈1181 | ≈401.4 | 383→776 ⇒ 10:25 → ≈11:55 |
| PDH dashed | 536 | 414.02 | full width |
| last price / 400 level | ≈1253 | 400.00 | full width |
| `SELL-EX2` label box | 784–848 | — | x 229–359 ⇒ **≈09:47–10:09** |

BEL's own 09:25 candle low is **406.55** — the chart's BOS level to the paisa —
and the 10:00 candle closed **406.50**, five paise through it, on the same candle
the chart seeds `SELL-EX2`. So the user's reading is correct: **the chart draws
a bearish BOS at 406.55 on the 10:00 candle.**

## What M16 did

| time | O / H / L / C | M16 |
|---|---|---|
| 10:00 | 407.65 / 407.80 / 406.30 / **406.50** | seeded (201 `SELL-EX1`), **`smc_bos = None`** → direct BOS refused |
| 10:15 | 402.85 / 402.95 / **401.65** / 402.40 | leg extreme becomes the BOS |
| 11:15 | 402.15 / 402.25 / **401.30** / **401.40** | first close below 401.65 → `CLOSE_ONLY` |
| 11:20 | — | alert delivered at 401.40 |

Same day, identical EMA9-trail exit (11:50 @402.10): the chart's 10:00 entry
would have made **+1.08%**; the delivered 11:20 entry made **−0.17%**.

## Root cause: the annotation is frame-dependent, and its tag was the gate

`m6_choch` is a faithful port of the LuxAlgo SMC script, and that script is
*positional*: a pivot registers only when the leg flips, and the leg / bias /
`crossed` state is carried in from every bar before it. Consequences:

1. **The tag is not a stable fact.** `BOS` vs `CHoCH` depends only on the bias
   carried into that bar. On BEL 10:00 the same break is a BOS in one frame and
   a CHoCH in another (reproduced here with synthetic histories of 5, 15 and 23
   sessions: `internal BOS` at 406.55 in each, `internal CHoCH` at 406.55 in
   one). The reference app's bias depends on how many bars it has loaded, so
   the tag cannot be the thing an alert is gated on.
2. **The frame was "whatever the cache held".** The live index ran over the
   full cached history; a recompute over the day's own bars disagreed on
   **352 of 18,476 bars across 350 symbols**, **151 of them BOS (not CHoCH)**
   and **100 inside the 09:20–11:30 entry window**. `m6_choch`'s own header
   documents the mechanism: one mid-day hole corrupts every pivot registered
   after it.
3. **The gate demanded the literal string `BOS`** (`smc_bos_index` kept only
   `tag == "BOS"`), so a chart-visible break could be deleted by either effect.

## The fix

* `m16_runner.structure_window()` — the annotation frame is a **fixed window**:
  the last 10 *complete* (contiguous 09:15–15:25) sessions plus the session
  being annotated. Incomplete older sessions are dropped whole instead of
  silently shortening a leg window.
* `m16_runner.structure_annotation()` — the window view and the **day's own
  bars** are evaluated separately and **unioned**. Every bar records
  `smc_break = {"dirs", "bos", "choch", "levels", "src"}`; `src` is `dw` (both
  views), `w` (window only) or `d` (day only), so a disagreement is recorded
  instead of disappearing.
* `m16_model.structure_dirs()` — the gate reads `smc_break` and accepts a
  same-direction break **whichever tag** the engine printed. `smc_bos` is still
  written as the BOS-only compatibility view, and legacy bars/tests behave
  exactly as before.
* `m16_audit.structure_text()` — the report now states the annotation mix, the
  two-view drift (with in-window examples) and the tag/layer **flavour of every
  recorded entry**. The 21/12 ruling that banned CHoCH was measured against
  alerts with *no same-bar break at all*; it conflated CHoCH-only with "nothing
  there", which is why it is superseded here and the flavour is now recorded.

Rollback switches (both default to the new behaviour):
`M16_STRUCTURE_TAGS=bos` restores the pre-2026-12-29 BOS-only policy;
`M16_STRUCTURE_UNION=0` annotates from the fixed window only.

## Measured impact (29/12, day-only view as the union's lower bound)

| | before | after |
|---|---|---|
| bars the gate opens (all day) | 475 | **704** |
| entry-window bars newly opened | — | **61** (51 BOS + 10 CHoCH) |
| those, ±0.5% first touch | — | 30 target / 19 stop / 12 open |
| those, close-to-end | — | 36 win / 25 loss |
| on symbols with no alert that day | — | 57 of 61 |

BEL 10:00 is one of the 61, tagged **BOS** at 406.55.

The 61 is an upper bound on the volume effect: in production the window view
also sees nine prior complete sessions, so some of these bars stay closed.
Pin the real number from the next session's audit line before drawing any edge
conclusion from it.

## Verification

* `test_m16_structure.StructureBreakParityTests` pins BEL 10:00 → internal break
  at **406.55**, `src=dw`, and the gate accepting it; the window trimmer; the
  union; both rollback switches; and `smc_bos_index` unchanged.
* `test_m16_audit` pins the drift/flavour line.
* `m16_regressions.sh` (914 tests) green, with `M16_STRUCTURE_TAGS`/
  `M16_STRUCTURE_UNION` unset so the suite always exercises the defaults.
