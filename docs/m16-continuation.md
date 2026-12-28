# M16 — independent small-pullback / BOS continuation alerts

M16 is an **alerts-only** model. It does not place orders or reuse M2/M6 trade ledgers, bot credentials, sector boards, persistent scores, leader ranks, sizing or exits. It imports M6's read-only history, normalization and feed adapters, so the universe and Yahoo chart transport are shared. M16 itself is Yahoo-only; it never invokes Dhan. It never writes M6 state.

## Rules (IST; five-minute candles)

1. Evaluate the existing master indicator causally, with **all exception switches enabled**, including BUY EX10/EX11. Track all final chart-label normal/EX BUY/SELL codes. Scanner-table previews 90/290 are excluded. Do not apply M2's trade-quality, OI, early-EX or open-position selection gates.
2. The initial signal must be **confirmed strictly before 11:00**. Thus a 10:50 candle confirmed at 10:55 qualifies; a 10:55 candle confirmed at 11:00 does not. Only completed candles create seeds.
3. Each original label creates an independently tracked seed. The BUY anchor is the lowest low of the last five available session candles through the seed candle; the SELL anchor is the highest high. This is an explicit causal approximation, not a claim to reproduce a TradingView drawing's proprietary swing algorithm.
4. Track the favorable rally extreme following the seed, but **do not qualify sideways action as a rally**. At the pre-pullback extreme, the last up-to-six completed candles (which may begin before the final signal, using only already-completed current-session candles) must contain at least three candles and two directional close-to-close advances, at least 0.3% net progress in the trade direction, directional efficiency >=0.65 (net progress / sum of absolute close changes), and both EMA9 and EMA10 sloping in the trade direction across that window. Store this evidence at the extreme, before the pullback—not using the later breakout. Also require at least 0.1% progress from signal close to the favorable extreme. These are explicit starting parameters, not a profitability-tested definition.

   **EMA continuity:** from the original signal candle through the BOS confirmation candle, BUY closes must remain at or above **both EMA9 and EMA10**. SELL closes must remain at or below **both**. A close through either EMA permanently invalidates that seed; touching/crossing with a wick or closing exactly on an EMA is allowed. Missing EMA data or a missing completed candle fails closed, because continuity cannot be verified. A provisional running breakout whose candle violates this rule receives `CLOSE_FAILED`, not confirmation.

   **Noise tolerance (`M16_EMA_TOLERANCE_PCT`, default `0.30`):** the tracked pullback may close up to this percentage *through* the EMAs without invalidating the seed; the depth is recorded (`ema_undercut`) and printed on the alert. The original seed candle and the entry candle itself still have to hold both EMAs strictly. Reason: across 2026-11-23/25/26/27 the strict rule killed **358 seeds** — three times the number of alerts sent — and 95% of those kills were closes within 0.30% of the EMA, i.e. ordinary pullback noise. BDL on 27-Nov closed 0.19% under EMA9 at 11:15 and was dropped for the session. Setting `0` restores the strict rule.

   After a qualifying rally, on a **later, separate completed candle**, recognize either:
   - A wick intersecting the **15%–38.2%** retracement band of the anchor-to-extreme leg; **or**
   - A wick touching EMA9 **or** EMA10. EMA calculations include prior-session warm-up, like the shared scanner frame.
5. Freeze the extreme as BOS when the pullback is recognized. Do not extend that BOS using future candles. A candle making a new favorable extreme cannot also establish the pullback: OHLC cannot reveal that intrabar order.
6. Small-pullback safeguard: retracement greater than 50% of the leg invalidates the setup. An anchor break also invalidates it. These are starting defaults, not profitability-optimized parameters.

   **Why the band floor is 0.15 and not 0.236 (measured 2026-12-01):** KALYANKJIL seeded at 09:30 @ 681.45, peaked at 693.50 on the 09:45 candle, pulled back only to 688.70 — **0.153 of the 662.05–693.50 leg** — and then closed 695.00 on the 10:20 candle, the first BOS the chart draws. The 0.236 floor meant the band was 686.08–681.49, seven points under the pullback, and the EMA9/10 touch was seven points under the bar range too, so neither arm fired: the seed sat in `rally` and expired at 12:30 with no alert all day. Replayed over 11-27/11-30/12-01: a **0.15** floor adds 27 alerts at **+0.01%** to the close (+0.16% with a −0.75% stop, 41% up) and leaves the pool unchanged (+0.07% → +0.08% mean); **0.20** adds 12 at −0.52% and still misses this chart; **0.10** adds 40 at −0.09%. The floor buys coverage, not edge — it is a coverage choice, made knowingly.
7. BUY when observed running price crosses above frozen BOS; SELL mirrors below BOS. Use the current received candle close/last price, not the bar's historical wick. Stop after one outcome per seed. Multiple seeds converging on the identical symbol/side/BOS/pullback/break candle produce only one alert pair.
8. Both setup and breakout confirmation must occur **strictly before 12:30**. The latest eligible breakout candle is therefore 12:20–12:25; a 12:25–12:30 candle is excluded. Unfinished setups expire at 12:30.

## Sector board: advisory by default, gate on request

`M16_SECTOR_MODE=advisory` (default) treats the M6 persistence board as **context, never a send filter**: every fresh signal is delivered, and the alert prints the home sector, its score, the 15-minute score slope, the rank, how many sectors are above 70, and a plain warning when the score is falling (`⚠ Sector score is falling — the sector move is already behind it`) or the board is crowded. A stale board delays nothing: the alert goes out immediately labelled `sector unverified`.

Why this is the default: the board scores a sector from the sector index's own recent returns, and the alerting stock sits inside that average, so a hard gate mostly selects whichever candle has already run. On 2026-11-27 with `gate` the model sent 15 messages (10 distinct setups) with mean drift −0.16% and **blocked** the day's best: BAJAJ-AUTO +2.04%, ANGELONE +0.57%, ABCAPITAL +0.39%, GODFRYPHLP +1.12%, ETERNAL +1.00%, GAIL +1.02%, AXISBANK +0.73%, BAJAJFINSV +0.70%, LICI +0.80%, SBIN +0.54%. Rank IC of the score against the sector's own next-30-minute member return is +0.19 with a +0.06–0.08pp effect — a tenth of the noise it filters on.

`M16_SECTOR_MODE=gate` restores the previous behaviour exactly (score > 70, top-3 rank, wait up to `M16_BOARD_WAIT_SECONDS` for publication, reject on block). It stays available as a rollback and for shadow comparison.

## The gainers/losers tape (09:15–15:15, every five minutes, EOD PDF)

Separate from the alerts and never in their path: `movers_tape.py` writes one line
per five-minute bucket with the four published lists — F&O gainers, F&O losers, all
securities gainers, all securities losers — and `movers_report.py` turns the day into
`reports/M16/movers_report_<date>.pdf` at the EOD. The **alert** telemetry
(`telemetry_M16_<date>_movers.json`) additionally carries the third, like-for-like
`NON-F&O` board from `m16_movers.CATS`, because that is the one the non-F&O gate
reads; the tape and the PDF keep their historical two-board schema so older files
and readers stay valid.

* **What is recorded** is exactly what the exchange published, in its own order:
  rank, symbol, series, last, previous close, % change, turnover, volume, plus the
  exchange's own timestamp. The own-bars fallback is recorded as
  `source: own-bars` and labelled `own bars` in the PDF; a bucket with no usable list
  is recorded as `unavailable`/`stale` with its reason, so the report shows a gap
  instead of quietly skipping the minute.
* **The buckets are 09:15, 09:20 … 15:15 (73).** `M16_MOVERS_TAPE=0` stops the
  sampling. The live loop calls `movers_tape.sample()` on every poll; it returns
  immediately outside the window or when the bucket is already written, so the cost
  is a dictionary lookup.
* **It survives the handoff.** A shift spans several workflow runs with a fresh
  checkout each time, so each segment packs the tape to
  `reports/M16/movers_tape_<date>.jsonl.gz` and commits it (the plain `.jsonl` stays
  ignored);
  `main` unpacks it at the start of the next segment. Without that, the EOD report
  would only ever describe the last segment — which is exactly what the
  `telemetry_M16_*_movers.json` files did until now (the 2026-12-01 one covers ten
  candles, 14:25–15:10, not the day). `--import-telemetry` backfills from those files.
* **The PDF** is one document: coverage (how many of the 73 buckets, and from where),
  the close by list (top ten of each), a persistence table (every symbol that ever
  appeared, how long, first/last/best rank, change on entry and exit), a page listing
  every bucket as captured/missing, then one page per snapshot with all four lists and
  all twenty rows each. A full 73-bucket day is ~79 pages, ~300 KB, ~4 s.
  `--no-full` drops the per-snapshot pages. `python movers_report.py --date <day>
  [--send]` rebuilds or resends one; `movers_tape.py --summary` prints the coverage.
* **Delivery** has its own ledger (`eod_movers_pdf_deliveries`) and its own failure
  mode: a tape PDF that fails leaves `eod_done` false so the 15:35 retry picks it up,
  but it never removes, delays or replaces the TXT, the audit PDF or the telemetry.
  An empty tape is not a failure — there is nothing to send.
* **Readiness watches the wiring**: the pre-session check fails the workflow block if
  the pack step or the artifact line disappears, because either one silently costs
  the day's tape.

## Duplicate policy

`M16_SUPPRESS_DUPLICATES=1` (default) keeps **one alert per symbol/side/candle**. When a `RUNNING_BREAK` alert was actually delivered for a candle, the `CLOSE_CONFIRMED` event for that same candle is recorded as `duplicate_suppressed` (price included, listed in the EOD delivery ledger) instead of being sent again. A failed or unsent first alert never blocks its close confirmation, and a `CLOSE_FAILED` risk update is never suppressed. `0` restores two messages.

Reason: 49% of setups produce both events on one candle, and the close variant is always the worse price for the direction (HAL 5033.10 → 5053.40, COCHINSHIP 1130 → 1133, where the second alert lost 1.15% while the first gained 1.24%).

## Universe

Discovery covers `fno_universe.csv` (210 F&O names) plus `m16_extra_universe.csv`: **139 intraday-ready NSE names that have no F&O contract**
(the list had 196 until 30-Nov; 57 were dropped, see the floors below),
the ones the F&O universe makes invisible (defence: GRSE, PARAS, DATAPATTNS,
ASTRAMICRO, BEML, MTARTECH, ZENTEC, AZAD, DCXINDIA, IDEAFORGE; capital goods:
THERMAX, KSB, AIAENG, TIMKEN, CARBORUNIV, TRITURBINE; travel: THOMASCOOK;
chem: NAVINFLUOR, DEEPAKNTR; cement: JKCEMENT, RAMCOCEM; pharma: ABBOTINDIA,
AJANTPHARM; media: SUNTV, PVRINOX; textiles: KPRMILL; and so on across 31 sector
labels). `M16_EXTRA_UNIVERSE=1` is the default; `0` restores the
F&O-only universe, and removing a line narrows it further.

**Intraday floors.** An extra name has to be day-tradable, so it must clear four
tests on the 5-minute cache (last 20 sessions); one that fails is dropped with its
`fno_sector_map.csv` row.

| floor | test | dropped on 30-Nov |
|---|---|---|
| price | last close above **Rs 100** | 11 — EASEMYTRIP 6.04, GENSOL 9.34, IRB 17.13, TRIDENT 23.71, OLAELEC 31.80, EQUITASBNK 52.27, SJVN 54.37, UJJIVANSFB 56.29, ZEEL 67.19, GEOJITFSL 77.37, BAJAJHFL 80.06 |
| liquidity | **Rs 10cr** of turnover a day | 30 — HEIDELBERG 2.01cr, METROBRAND 2.13cr, SYMPHONY 2.44cr, ATULAUTO 2.82cr, BIRLACORPN 3.33cr, HGINFRA 3.53cr, STARCEMENT 3.91cr, BAJAJELEC 3.97cr, RELAXO 4.29cr, TCIEXP 4.40cr, KOLTEPATIL 4.60cr, BLUEDART 4.64cr, SKFINDIA 5.01cr, GREENPLY 5.30cr, MAHLIFE 5.95cr, RATNAMANI 6.12cr, PRUDENT 6.56cr, KNRCON 7.48cr, HCG 7.61cr, GRINDWELL 7.61cr, CAMPUS 7.68cr, ROUTE 8.04cr, SUNTECK 8.05cr, BATAINDIA 8.11cr, CENTURYPLY 8.16cr, NOCIL 8.36cr, VINATIORGA 8.45cr, SOMANYCERA 8.84cr, MASTEK 9.63cr, JKLAKSHMI 9.97cr |
| range | day range (high-low/close) **≥ 2.5%** | 12 — ANANDRATHI 1.30%, GILLETTE 2.07%, IRCTC 2.08%, ATUL 2.08%, ATGL 2.21%, SCHAEFFLER 2.31%, HONAUT 2.32%, GICRE 2.34%, ANURAS 2.38%, NATCOPHARM 2.39%, RITES 2.45%, NH 2.47% |
| history | committed history to seed from | 4 — ATHERENERGY, GSPL, GUJGASLTD, JBCHEPHARM |

196 → 139 names, scan universe 406 → **349** (210 F&O + 139). The F&O 210 stay
contract-driven and are never pruned: 9 of them trade under Rs 100 by design and 81
would fail the 2.5% range test (ONGC 1.54%, DRREDDY 1.54%, CIPLA 1.76%, LT 1.77%,
COALINDIA 1.79%). Below Rs 10cr a retail clip is a visible part of the tape, so the fill
is not the price the alert quotes, and a 1% target needs a name that travels 2.5% in
a session before the entry noise. Re-check with `analysis/m16_prune_intraday.py` (dry
run, then `--apply`) and `analysis/m16_volume_report.py` for the table behind each cut.

**The floors are rolling means, so they drift under a frozen list.** Two of them
(rs 10cr turnover, 2.5% day range) are means over the last 20 sessions, and the
window rolls once a day. On 2026-12-01 — one session after the freeze — six extras
measured 2.42-2.49% because the window had rolled onto a narrow session, not because
the names had changed: JBMA, DEEPAKNTR, CHAMBLFERT, HAPPSTMNDS, ABBOTINDIA,
AJANTPHARM. The membership decision is therefore taken **as of the freeze date**
(`LOCK_DATE` in `analysis/m16_verify_universe.py`, `--as-of` on both tools): it
answers "was this list chosen correctly, and are the files still that list". The
live measurement is separate and is a **prune signal, not a session gate** — the
daily bootstrap prints it with a warning, workflow 1 fails loudly on it, and a name
is dropped only when repeated mornings put it clearly under a floor. Nothing in the
live path may hinge on it: until 2026-12-01 the unit test behind it ran inside
workflow 16's regression step, and a failing regression step skips the EOD handoff,
so a 0.01pp wobble in a 20-session mean could have cost the day's audit and
telemetry documents.

**Alert latency.** A tracked setup is re-read once per candle, 2 s after the close
(`candle_sweep`, one request per setup per candle). Before this, a symbol only got
fresh bars when its 1-in-3 discovery slice came round, so a CLOSE_CONFIRMED or
DIRECT_BOS alert could land two candles after the break it described: on 30-Nov
DMART +11.5 m, ARVIND +11.3 m, TORNTPHARM +6.9 m; on 26-Nov 7 of 23 alerts were a
candle or more late and the worst was +43 m. Three request sources fed the 429
storms that caused the rest (1742 of 2001 diagnostics on 26-Nov, 128 of 210 symbols
with feed failures, 13 automatic restarts): a 1 s fast lane, a board refreshed
every 2.5 s (≈8 requests/s of index series in advisory mode, where it cannot block
anything) and an audit path that re-fetched every stale setup every 5 s. Now: fast
lane 3 s (`M16_FAST_POLL_SECONDS`), board 30 s (`M16_SECTOR_REFRESH_SECONDS`),
terminal setups 300 s, live setups once per candle (`M16_SWEEP_MIN_AGE_SECONDS` 2,
`M16_SWEEP_MAX_AGE_SECONDS` 120). A read only counts as swept when the response
actually carries the closed candle, so a failed fetch stays due for a retry.
`python analysis/m16_latency.py state16.json` prints the per-alert delay and its
attribution (intrabar / on-close / late-1 / late-2+ / stalled) plus the session's
429 count, as the before/after measure.

**Locked at 349.** `210 F&O + 139 extras = 349 scanned symbols`, frozen on 30-Nov
2026 together with the four floors (Rs 100, Rs 10cr/day, 2.5% day range, history).
`python3 analysis/m16_verify_universe.py` is the single gate: it prints the counts,
the quietest (HAPPSTMNDS 2.53%) and thinnest (CERA Rs 10.4cr/day) survivors, and exits
non-zero if any of the four files drift apart or an extra slips under a floor.
`test_m16_runner` pins the same numbers, so a change to the universe cannot land
without touching the lock. `python3 analysis/m16_trade_table.py <date>` renders the
day's trade list (symbol, grp, side, type, BOS level, entry, vs BOS, breakout, first
alert with delay, best, worst, close) already cut to the 349, with anything the lock
dropped shown separately as excluded. `--sort best` (or `close`, `worst`, `vs_bos`)
re-ranks each group on its own - never interleaved. It is a manual gate, not a step in `16_live_m16.yml` -
a drift must never stop an alert.
Losing the 57 removed no basket (13 remain, the smallest with 2 members) and left
31 sector labels; BANK (KARURVYSYA) and SHIPPING (SCI) are single-name labels.

Three rules make this safe:

1. **Grouped, never weighted.** All 139 names are also listed with their sector
   in `fno_sector_map.csv`, the grouping every model reads (`SECTOR_OF`,
   `SEC_STOCKS`, reports, learning log), so each name is reported under the right
   sector instead of being unmapped. They are **not** weighted into any basket:
   `MEMBERS` keeps only F&O constituents (`FNO_CONSTITUENTS`), so the 13 synthetic
   baskets and their scores are byte-identical to before (64 members), a grouped
   name cannot move a sector score, and one lagging Yahoo feed cannot blank a
   basket for a candle.

   Seventeen sectors are official NSE indices (`AUTO`, `FIN`, `IT`, `MET`, `DEF`,
   `ENE`, `FMCG`, `OIL`, `PHA`, `PSE`, `PSUBK`, `BANK`, `REALTY`, `CDUR`, `MEDIA`,
   `INFRA`, `CONSUMPTION`) and their score is the published index, so the five new
   MEDIA names (SUNTV, PVRINOX, ZEEL, NAZARA, SAREGAMA) get a real board. Thirteen
   are synthetic baskets (`CAPGOODS`, `CAPMKTS`, `CEMENT`, `CHEMICALS`, `GREEN`,
   `HOSPITALS`, `INSURANCE`, `LOGISTICS`, `NEWAGE`, `RAILWAYS`, `TELECOM`,
   `TRAVEL`, `BUILDMAT`) and print their (unchanged) basket line. `TEXTILE`,
   `SUGAR` and `SHIPPING` have neither, so those alerts print
   `Sector context unavailable (TEXTILE is grouped but has no board) — sector
   unverified` rather than inventing a score.

   M6 ignores grouped names as entry candidates — `entry_candidates()` keeps only
   names with a loaded prior-day cache — so a non-F&O name never spends a provider
   request in a cycle it cannot trade, and never inflates `stats["candidates"]`.
2. **History-gated.** A name produces no seeds until `data/history/<SYMBOL>.csv`
   exists (`analyze()` needs a valid prior-day cache), and it is **not polled**
   while it is missing — so a bad ticker costs nothing. Workflow 2. Bootstrap
   (`live_runner.py --bootstrap refresh-60d`, 08:45 IST weekdays) fetches the
   extras too and commits the files. `--readiness-check` lists them under
   `universe.extra_missing_history` and keeps them out of `missing_history` /
   `stale_prior_day`, so a universe change can never fail the pre-session gate.
3. **Budget-aware.** The universe is now 406 symbols; with `M16_DISCOVERY_SLICES=3`
   each 5-minute bucket polls ~136 names instead of ~70, i.e. roughly 230 provider
   requests (~46s at `M16_YAHOO_REQUEST_INTERVAL=0.20`) instead of ~165 (~33s).
   The 15-minute revisit still fits inside `M16_LATE_WINDOW_MIN=15`. If Yahoo
   starts returning 429s again, raise the interval to `0.25` or trim the CSV —
   do **not** raise the slice count past 3, because a slower revisit would push
   discoveries outside the late-alert window.

## Two-stage alert contract

- **RUNNING BOS — unconfirmed:** first eligible observed price beyond BOS during a forming candle. Can fail before candle close. It is not a guaranteed fill at the BOS price.
- **CANDLE CLOSE — BOS CONFIRMED:** the same candle closes beyond BOS with structure intact.
- If that candle does not hold BOS/structure: **CANDLE CLOSE — BOS FAILED (not an entry)** instead of a false confirmed-entry alert.
- If no running crossing was observed but a fresh close qualifies, send a clearly labeled **CLOSE_ONLY** notification. Never fabricate an intrabar alert after the candle has finished.
- If the trigger candle is missing, record `CLOSE_UNAVAILABLE`; do not confirm using a different candle.
- Historical reconstruction records events but suppresses stale alerts. Default close/send freshness budget is 30 seconds. Failed sends retry within that budget with a short backoff. An outbox left `sending` after a crash is uncertain and is not blindly duplicated.

### Stock name opens the chart — inside Dhan

In every M16 Telegram alert the bold stock name is also the chart link, and it
opens **Dhan's own charts at `charts.dhan.co`** (the TradingCharts engine served
by DEXT, signed in with the Dhan account). It deliberately does **not** point at
the standalone `tradingcharts.co`, at Tv.dhan.co, or at TradingView:

```
<b><a href="https://charts.dhan.co/?symbol=NSEE5900:AXISBANK">AXISBANK</a></b> · BUY @ 111.20
<b><a href="https://charts.dhan.co/?symbol=NSE:ATHERENERGY">ATHERENERGY</a></b> · BUY @ 96.40
```

- Instrument key: `NSEE<security-id>:<SYMBOL>` — the form Dhan itself generates
  (`tradingcharts.co/terminal?symbol=NSEE11536:TCS` for TCS, whose id in
  `fno_universe.csv` is 11536). The id comes from `fno_universe.csv` via
  `live_runner.SID`, i.e. the 210 F&O names.
- A name with no security id (the 196 scan-only extras) uses the platform's
  published instrument string `NSE:<SYMBOL>` instead of dropping the link.
- Built by `telegram_bot.chart_link()` / `chart_instrument()`; the instrument is
  URL-quoted (`M&M` → `NSEE2031:M%26M`) and the entire `href` is HTML-escaped,
  so no symbol can break Telegram's parser.
- Template is one constant (`telegram_bot.CHART_URL_TEMPLATE`) and can be
  changed without a code edit through `M16_CHART_URL_TEMPLATE`; `{instrument}`
  (or the older `{symbol}`) is replaced and the rest is used verbatim. Tests
  assert the default stays on `charts.dhan.co` and never leaks to
  `tradingcharts.co`, `tv.dhan.co` or TradingView.
- **Probe result (27-Nov-2026): the Dhan app has no chart route.** Twelve
  candidate routes were tested through Dhan's own entry link
  (`--probe-app-links`, mode `app-link-probe`): `Chart`/`chart` with `symbol`
  (`AXISBANK`, `NSE:AXISBANK`, `NSEE5900:AXISBANK`), `securityId` (+
  `exchangeSegment`), path forms `Chart/`, `stocks/`, `scrip/`, `terminal`,
  `Watchlist`, `Search` — every one opened the app at its home; only
  `dhan://Login` is honoured. No Dhan host serves an App Links file
  (`charts.dhan.co` 403s it, `web.dhan.co` answers with its SPA), so an https
  chart link always opens the browser on Android. Re-probe with mode
  `app-link-probe` if Dhan ships this; set `M16_APP_DEEPLINK` (placeholders
  `{symbol}`, `{instrument}`, `{security_id}`) the moment one works.
- **Second link for the phone:** every alert ends with
  `📱 <a href="…dhan.go.link…">open in Dhan app</a>`. Android opens a
  `charts.dhan.co` link in the browser (the Dhan app registers no App Link for
  that host), so this reuses Dhan's own Adjust entry point — the one behind the
  "Use App" button on dhan.co — which hands `dhan://Login` to the installed app
  and falls back to the same stock's web chart when it is not installed. Dhan
  publishes no per-symbol in-app deep link, so the app opens at its home and the
  symbol still has the exact chart link. `M16_APP_LINK=0` removes the line,
  `M16_APP_URL_TEMPLATE` replaces the link (placeholders `{fallback}`/`{chart}`).
- Plain text (TXT/PDF, `markup=False`) carries the same app URL as a bare line,
  so the review documents show it too; nothing else in the alert changed.
- `_heal_html()` (the one-shot retry after a 400 parse reject) preserves
  `<a href="…">`/`</a>` next to `<b>`/`</b>`, folding the double-escaped
  `&amp;amp;` inside an href back to a single `&amp;` so the retried link still
  opens the right chart.

## Original indicator label on the BOS candle

If the **first/original final label itself appears on an already qualifying BOS candle**, M16 sends `DIRECT_BOS_CONFIRMED` immediately on its fresh completed-candle observation. It does **not** require a previous indicator label or wait for another pullback.

For this path, search the last up-to-24 completed session candles for the same directional rally, Fib/EMA pullback, EMA-close continuity and frozen-BOS conditions. Pattern anchors are a local price-pattern search, **not fabricated earlier indicator signals**. The setup retains the real original-label timestamp, plus its pattern-start timestamp and prior pattern evidence. The original label must still be confirmed strictly before 11:00. A naked breakout without the qualifying rally/pullback does not qualify.

A final original label cannot be known before its candle closes: this path is a clearly labelled close-confirmed alert, not a retroactive running alert. Late/replay observations are audit-only. If an older tracked signal already produces the same symbol/side/BOS close alert, annotate that alert with the coincident original label rather than send another duplicate. Confirmed direct entries appear in both EOD reports.

### First swing break (`direct_kind = SWING_BOS`)

The reconstructed rally/pullback search above answers "did a *completed* pattern exist before this label?". When it finds nothing, the label is still often the **first break of its own swing**, and that is the bar M16 must alert — otherwise the seed waits for a retracement that a fast breakout never makes, arms on the next pullback and finally alerts on the *next* higher peak.

`momentum_bos` (the fallback at the end of `direct_original_bos`) asks that question directly, on closed candles only:

* Level = the extreme of the preceding 20 completed candles on the signal's day — **highest high for a BUY, lowest low for a SELL** — which is the line the chart draws.
* The signal candle must **close beyond** that extreme, and the **previous** candle must not already be beyond it. A close that continues an earlier break is a continuation, not a first BOS.
* EMA continuity is the same strict rule as every other entry (the entry close must hold EMA9/EMA10), the seed must still be inside the pre-11:00 window, and the candle must be observed inside the freshness budget (`M16_MAX_LAG`), so the alert can never be historical backfill.
* `bos` is frozen to that extreme, `pullback` stays empty, and the alert reads `BOS <level> · first swing break, no pullback`. The EOD setup section says *"Pullback not required — the original label is the first break of the N-candle swing"*.

Measured on 2026-11-30 (`analysis/m16_day_dump.py`, identical bars, old vs new model): 10 → 100 direct-BOS alerts and 42 → 23 close-only alerts; the five charts annotated "1st direct BOS missed" now alert on the level they draw — BDL 09:50 @ 1,101.05 (was 10:50 @ 1,113.95), HAL 10:20 @ 5,167.30 (was 11:20 @ 5,232.20), MAZDOCK 10:20 @ 1,906.80 (was 10:55 @ 1,924.00), MOTHERSON 10:40 @ 163.31 (was 11:00 @ 164.44), PARAS 09:45 @ 1,345.00 (was 10:15 @ 1,378.00).

### The missed level stays under watch (`direct_kind = SWING_BOS_WATCH`)

`momentum_bos` runs **once**, on the label candle. When that close falls a few points
short of the swing extreme — POWERINDIA, 01-Dec: 32,345 against 32,350, i.e. **0.015 %**,
while the bar's high (32,370) did trade through — the level is not cleared, so nothing
fires. The seed then waits for a new peak and a pullback, arms at 10:35 (peak 32,660) and
alerts at 11:55 @ 32,665 — two hours after the label and 1.02 % worse than the label close.

The level is not relaxed, only re-asked. `arm_swing_watch` freezes the same 20-candle
extreme at the label candle and `watch_swing_bos` asks the same question on every later
close (runner: after each closed candle, for every rally-phase seed of the symbol):

* same **close beyond the level** test, same "the previous candle must not already be
  beyond it" test, same EMA continuity, same pre-11:00 boundary, same freshness budget;
* the watch runs for **one hour (12 candles)** after the label, and the label candle
  itself is never re-judged (that close is `momentum_bos`' territory);
* `bos` is the frozen level, `direct_kind = SWING_BOS_WATCH`, and the alert reads
  `BOS <level> · level cleared N min after the HH:MM label`.

POWERINDIA now alerts at **10:05 @ 32,395** (`observed 10:10:01`), 20 minutes after its
label instead of 110: +3.06 % to the close against the +2.20 % the 11:55 alert gave, at
+0.14 % beyond BOS.

Measured over the three saved 2026 sessions (11-27, 11-30, 12-01; 190 final labels, replay
of `audit_bars` through the live state machine): 39 labels closed short of their level, 16
of them clear it inside the same window and now alert — **+0.44 % to the close, +0.39 %
with the −0.75 % stop, 62 % up**, against +0.27 % / +0.37 % / 58 % for the labels that
clear on their own candle. The replay adds 3/6/6 alerts over the three sessions (no
duplicates; the seed is consumed, so the later fallback peak alert never happens).

Firing on the **label candle** instead — the literal "alert at 09:45" — was measured and
rejected: the 39 short closes average **−0.03 %** (−0.17 % with the stop, 42 % up), and
even the subset that closed in the top third of its own range is flat (+0.00 %, stop
−0.01 %). POWERINDIA would have been caught, but the cohort as a rule is not the trade.

A stricter variant was tested and rejected: requiring a ≥0.15 % retracement behind the extreme, with a closed candle between it and the signal, cut fires from 100 to 75, dropped MOTHERSON (+5.70 % to the close) and THOMASCOOK, and made the median outcome worse (+0.35 % → +0.26 %). Tight consolidations break out of the previous candle's high, so no pullback may be demanded of a first break.

## Whole-session telemetry (stocks and sectors, every 5 minutes)

From the next session M16 records the whole tape, not just the setups: **every one of the
locked 349 symbols and every one of the 30 sector boards, on every closed 5-minute candle
from 09:15 to 15:15**, and delivers both as JSON with the EOD audit.

`M16_TELEMETRY` (default `1`) turns it on. While it is on, the sector board keeps being
refreshed through **15:20** (so the 15:10 candle that closes at the bell is
included) instead of stopping at the 12:35 post-cutoff, because the board
is the telemetry source as well as the alert context. The extra work is one board refresh
per 5-minute candle after 12:30 (~85 provider requests, inside the same budget guard), and
a failed late refresh is telemetry-only: entries have stopped by 12:30, so it can never
block or delay an alert.

**What is recorded per candle.** `m16_telemetry.record()` takes the board snapshot M16
already computed and writes one JSON line to `telemetry_M16_<date>.jsonl`, so a crashed
shift loses nothing and nothing has to be re-fetched. A candle is written once: the board
is refreshed several times inside the same five minutes, so the recorder keeps the first
line and only replaces it when a later board has *more* sectors - a retry that lost half
the board can never overwrite the complete candle the file will be read from. Per stock: close, `chg_pct` vs the
previous close, `mom15_pct`, `vol_part` (last ≤3 bars over the earlier-session mean),
`range_pos` (0 at the session low, 1 at the high), `vwap_dist_pct`, the M6 composite
`score_buy`/`score_sell` and `rank_buy`/`rank_sell` inside its sector with `of_buy`/
`of_sell`, and its sector's `persist_bull`/`persist_bear` plus that sector's board rank.
Scores are M6's own `rank_sector_stocks` composite (40 % sector-relative strength, 20 %
momentum, 20 % volume, 20 % structure, within-sector percentiles), computed on the same
board as the alerts - never a re-implementation.

Per sector: `persist_bull`, `persist_bear`, `rank_bull`/`rank_bear` over the whole board,
`slope_bull_15`/`slope_bear_15` (the score's change over the previous three boards),
`breadth_bull`/`breadth_bear` (sectors above 70), `day_ret` and member/coverage counts.

**EOD delivery.** `finish()` builds two files from the trail and sends them next to the TXT
review and the PDF audit, each with its own retry ledger, so a failed JSON does not resend
the documents that were already delivered:

| file | contents |
|---|---|
| `telemetry_M16_<date>_stocks.json` | 349 symbols × 72 candles, one cell per candle |
| `telemetry_M16_<date>_sectors.json` | 30 sectors × 72 candles, one cell per candle |
| `telemetry_M16_<date>_movers.json` | the exchange's own four lists × 72 candles, and each symbol's stay on them |

Both carry `schema`, `session` (candle labels), `fields`/`units` so a file read months later
explains itself, `coverage` (cells recorded / expected), and an `audit` block with the day's
alerts by kind, entry count, tracked setups and their phases, board snapshots and feed
health. A missing trail does not block the EOD review; it is reported instead.

The plain per-stock JSON (~10 MB for a full day) is delivered and kept as a workflow
artifact; the repository keeps `telemetry_M16_<date>_stocks.json.gz`,
`telemetry_M16_<date>_movers.json.gz` and the small `_sectors.json`. `python -c "import m16_telemetry"`-level replay of a past day is available
via `m16_telemetry.replay(day, symbols, "data/history")`, which rebuilds the same schema
from stored bars (sector `day_ret` is a member mean there, and no persistence score exists
offline - those fields are omitted rather than invented).

## NSE movers: the entry gate (on by default from 2026-12-02)

**The rule the user asked for:** an entry alert is delivered only when the stock is
on the list for its side — **BUY needs the gainers list, SELL the losers list**.
F&O names are checked against the exchange's F&O (FOSec) list. Non-F&O names are
checked against a **like-for-like reference ranked from our own bars over the
scanned non-F&O universe**, never the exchange's market-wide `allSec` board.

**Why `allSec` was removed from the non-F&O gate (2026-12-01).** The first strict
build did check extras against `allSec`, "the same category rule the stamping
always used". On 1-Dec that blocked **75 extra-universe setups in 56 events, all
with `on_list: false`**: not one of the 139 curated extras appeared on any of the
45 all-securities boards sampled that day (94 distinct symbols appeared overall),
while the same names were moving 2–9% and leading their own universe. At
11:30–12:20 the approximate rank-20 threshold was 5.92–6.60% on allSec gainers and
4.93–4.98% on allSec losers. The board is a market-wide top-20 percentage list;
a curated, liquid extra is almost never on it. The exchange board is still
stamped as **context** (`movers.all_sec`, and a "context only" note on the line),
but it can never turn a like-for-like miss into a pass. If the reference is
missing, the non-F&O entry blocks — a fresh `allSec` board is not a substitute.

The reference is only meaningful if it is complete: `m16_sector.stock_block()`
emits quotes for the M6 sector members, and M16's extra universe is appended
separately by `m16_runner.universe_extras()` /
`install_own_movers(snapshot, extra_quotes)`. Before that fix the EOD stocks
file had 63 F&O series and zero extras despite advertising 349 stocks, and the
same 63-symbol set fed the own-bars ranking.

`m16_movers.decision()` is the single place the answer is made; `m16_model.emit`
applies it to every entry kind (`RUNNING_BREAK`, `CLOSE_CONFIRMED`, `CLOSE_ONLY`,
`DIRECT_BOS_CONFIRMED`). `CLOSE_FAILED` / `CLOSE_UNAVAILABLE` are risk updates about
an alert that was already delivered and are never suppressed.

| `action` | meaning |
|---|---|
| `pass` | on the list for this side — delivered |
| `block` | a fresh list answered, and this stock is not on it — recorded, never sent |
| `block_unchecked` | no usable list (default policy) — recorded, never sent, reason in the audit |
| `pass_unchecked` | no usable list, and `M16_MOVERS_GATE_UNAVAILABLE=pass` — delivered, and the alert says so |
| `advisory` | `M16_MOVERS_GATE=advisory`: annotated, never suppressed |
| `off` | `M16_MOVERS_GATE=off` or `M16_MOVERS=0`: stamping only, as before |

**The gate is re-evaluated at send time, not just at detection.** A delayed alert
can be queued minutes after the setup was first seen, and the list moves. `flush()`
re-asks `decision()` immediately before Telegram and again between destinations
(a slow primary bot must not hand the mirror an alert whose list has gone), and
the delayed re-entry path (`late_entry_candidate`) never replays a blocked
verdict — on 1-Dec IRFC, DLF, CROMPTON, NBCC and JSWENERGY were explicit gate
blocks that the delayed path re-queued and **sent**. A suppression is terminal
(`movers_rejected`, never re-flushed, and a suppressed duplicate twin is marked
the same way rather than promoted forever).

**Settings.**

- `M16_MOVERS_GATE` — `gate` (default), `advisory`, `off`. An unknown value falls
  back to `gate`.
- `M16_MOVERS_GATE_UNAVAILABLE` — `block` (default) or `pass`, for a stale or
  missing list. Default changed to `block` on 2026-12-02: the old `pass` default
  meant a blocked exchange silently disabled the gate, and on 1-Dec every alert
  said "unchecked" while 75 extra setups were judged against a board they could
  not reach. `pass` is still available and prints `Movers gate: passed unchecked
  — ... policy pass`; `block` prints `Movers gate: would be blocked — ...`.
- `M16_MOVERS_GATE_SOURCE` — `any` (default: the own-bars ranking answers when the
  exchange is unreachable) or `exchange` (own bars never satisfy the gate, so the
  unavailable policy decides).
- `M16_MOVERS_FETCH=0` — no fetch at all: `fetch()` returns nothing, `start()`
  starts no thread, and the gate answers `unavailable` / `block_unchecked` exactly
  as it does behind a blocked network. `probe()` ignores it. The regression suite
  needs this: it runs while the market is open, and on a runner that can reach NSE
  (GitHub's) the movers thread otherwise fills the snapshot mid-test and the gate
  starts blocking the synthetic fixtures — on 2026-12-02 that alone took the whole
  session down before it began. `test_m16_calendar` and `test_m16_runner` pin it,
  and `.github/workflows/16_live_m16.yml` pins the live gate settings for the
  regression step so a default change cannot pass CI silently.

**What a blocked entry leaves behind.** The event is still recorded (`live: false`,
`movers_gate.action: block`, rank/source/reason) so the EOD shows exactly what the
gate removed; nothing enters the outbox and nothing is sent. The setup is consumed
by that confirmation, exactly as a delivered alert would consume it — there is no
"wait until it becomes a mover" retry, and the measurement says one is not worth
building: of 207 blocked entries on 30-Nov/1-Dec only **14 (7 %)** reached the board
within 30 minutes, and entering at that later price returned **+0.00 %** to the close.

**Measured before it was switched on** (details and caveats in
`analysis/m16-2026-12-02-movers-gate.md`):

- Replaying 1-Dec with the exchange's own 11:28 capture pinned: **17 of 112** alerts
  delivered, and all four names that mattered that day passed — POWERINDIA #20,
  KALYANKJIL #2, GLENMARK #5, PAGEIND #7.
- Reconstructing the own-bars board causally at each alert (30-Nov + 1-Dec, 253
  alerts): **46 (18 %)** pass, and the passing cohort did *worse* than the blocked
  one (**−0.19 % vs +0.18 %** to the close, 37 % vs 52 % up). The gate is a
  discipline filter chosen by the user, not a measured edge — recorded here as such.

---

## NSE movers: stamped on every alert

The exchange publishes the list the "Top Gainers / Losers" page reads:

    live-analysis-variations?index=gainers   ->  FOSec (F&O securities), allSec (all securities)
    live-analysis-variations?index=loosers

Twenty published rows each, ordered by the exchange. `m16_movers` keeps both
lists warm in a daemon thread (`M16_MOVERS_SECONDS`, default 300 s) with the
same ladder the M9 gate used - a Chrome-fingerprinted `curl_cffi` session with a
cookie prime, then plain requests - and never touches the alert path: the poll
loop only reads the snapshot, and a fetch that fails leaves the last one in
place.

**What is stamped.** Every event carries `movers`: the stock's category (F&O for
a name with an F&O contract, the non-F&O own-bars reference otherwise), the list
its side answers to (BUY → gainers, SELL → losers), its rank and position count,
the exchange's `perChange`, and the snapshot time. The alert prints one line
under the sector context (the source lead-in belongs to the audit, not the
alert):

    📈 #2 of 3 F&O gainers at 10:45 · day +7.08%
    📈 Not on the F&O gainers top-3 at 10:45
    📈 Unchecked (list 25 min old)
    📈 #7 of 20 F&O gainers at 10:45 · day +2.10%
    📈 Not on the non-F&O reference gainers top-20 at 10:45
        (no. #14 on the all-securities gainers, context only)
    📈 Unchecked (no NSE list and no own-bars reference yet)

**Two sources, and every line says which.** The exchange's lists are preferred:
`live-analysis-variations?index=gainers|loosers` over a Chrome-fingerprinted
curl_cffi session with the page primed for cookies, both hosts
(`www.nseindia.com`, `www.nseindia.in`), both endpoint spellings, then plain
`requests` with a `Referer`. NSE still refuses a lot of cloud ranges outright —
the GitHub runners got a TLS reset before any status code on 1-Dec, which is why
every alert read `unchecked` — so when nothing answers, M16 ranks **its own**
universe by % change against the previous close and takes the sign-correct top 20
each side: the M2 rule. The board refresh already holds every last price, so the
fallback costs no extra request.

Provenance is never blurred:

- the audit line says `Movers (own bars)` and the audit tag says `own bars`, so
  an own-bars rank is never read as "the exchange published this" (the alert
  itself carries the position only);
- the telemetry block carries `source` per candle, and `coverage` counts
  `candles_with_list` (exchange) and `candles_derived` (own bars) apart;
- a fresh exchange list always wins; a fresh own-bars ranking beats a stale
  exchange one (freshness wins over provenance, and the label says which);
- `M16_MOVERS_DERIVED=0` removes the fallback and returns to exchange-only.

**The fallback is ranked in the parent process, not the worker.** The board refresh
runs in a `ProcessPoolExecutor` worker; until 2026-12-02 it called
`m16_movers.note_quotes()` there, so the ranking lived in the worker's memory and the
parent — which stamps the alerts and decides the gate — never had one. Every alert on
1-Dec read "no own-bars reference yet" while the board was warm from 09:20. The refresh
now returns its `(last, prev_close)` pairs as `own_quotes` and
`m16_runner.install_own_movers()` installs them in the parent before the candle is
recorded (popped first, so state and telemetry stay small). If the gate is armed and
still has no usable list at 09:50, one line per session says so and is written to
`diagnostics`; `m16_movers.health()["gate"]` reports `enforceable` and
`own_bars_installed` for the readiness check and the audit.

`python m16_movers.py` prints every route it tried (`transport`, `host`, `url`,
status or exception) when it cannot reach NSE, and the same trace is in the EOD
telemetry's `audit.movers.trace` — so "unchecked" now says *why*.

**The morning answer.** `--readiness-check` (08:45 bootstrap, and again at session
start) makes one bounded attempt at the exchange — two hosts, no retries, ≤ 12 s —
and prints one line plus an `nse_movers` block in its JSON:

    NSE movers reachable: https://www.nseindia.com (curl_cffi) (FOSec 20 rows, allSec 20 rows, exchange stamp 01-Dec-2026 11:28:05; own-bars fallback stays armed)
    NSE movers unreachable: ... SSLError ... - alerts will say 'Movers (own bars)' and the alert path still works

That is the "is it working today?" check, and it never gates readiness
(`M16_READINESS_PROBE_MOVERS=0` skips it; the offline CI run sets it).

**Freshness is the exchange's clock, not ours.** The age of a list is measured
from its own `timestamp` field, so a fetch at 09:20 that returns the previous
session's close snapshot is "unchecked", not "not on the list". Older than
`M16_MOVERS_MAX_AGE` (default 900 s) is `stale`, no list at all is `unavailable`;
both report `on_list: None`, never `false`.

**Rows that lie.** Non-EQ rows (BE, BZ, trade-for-trade) are counted but never
match a member, and a row whose `perChange` points against the list is dropped:
on 30-Nov a 1:1 bonus put TECHM in the F&O *gainers* list at -47.6 %.

**The lists are recorded every candle too.** The same snapshot goes into the candle
trail, so the EOD `telemetry_M16_<date>_movers.json` holds the day as the exchange
published it:

- `lists.F&O.gainers["10:45"]` — the 20 rows in the exchange's own order, each with
  `rank`, `ltp`, `prev_close`, `per_change`, `turnover`, `volume`;
- `series.<SYMBOL>.lists["F&O.gainers"]` — that symbol's stay: `candles`, `first`,
  `last`, `rank_first`/`rank_last`/`rank_best`/`rank_worst`,
  `per_change_first`/`per_change_last`, and `spells` (how many separate times it
  was on the list);
- `coverage` — candles with a fresh list out of 72, cells and symbol count plus the
  status tally, so an afternoon of NSE outages is visible rather than silent.

Candles where no fresh list existed are counted in `coverage`, never invented.

**Where it lands.** The alert line, section 9 of the TXT/PDF audit ("NSE movers
at each alert", which also prints the counterfactual: *a strict top-20 gate would
have passed k of n checked entries*), the per-alert ledger line, every stock cell
of the EOD telemetry JSON (`movers_gain_rank`, `movers_gain_of`,
`movers_lose_rank`, `movers_lose_of`, `movers_source`), and the JSON
`audit.movers` block (feed health, the fetch trace, verdict counts split by
source, how many alerts were on the list).

**Why it stamps instead of blocking.** Measured on the 123 entries of 30-Nov,
with membership checked at each alert candle and my ranks reproducing the
exchange's own F&O list 16/20 at the close:

| rule | entries sent | median close, kept | median close, dropped |
|---|---|---|---|
| top-20 of category | 33 / 123 | -0.11 % (15 green) | +0.28 % (50 green) |
| top-20 or \|move\| >= 2 % | 46 / 123 | -0.16 % | +0.29 % |
| top-20, F&O only | 76 / 123 | +0.34 % | -0.03 % |

A top-20 list keeps stocks that have already travelled and drops the ones that
are just starting: it would have removed MOTHERSON +5.70 %, URBANCO +5.09 %,
KARURVYSYA +5.01 %, SOBHA +3.96 %, HDFCAMC +3.78 %, SUNPHARMA +3.24 %,
ALKEM +2.94 % and OIL +2.69 %, while keeping TORNTPHARM -4.66 % and
COFORGE -4.75 % (both at the bottom of the losers list when they fired). The
stamp plus the audit counterfactual gives the user the gate's verdict on every
alert for a few sessions before any of it becomes binding.

Probe the feed from anywhere with `python m16_movers.py MOTHERSON`.

## Pre-session readiness

The session is checked before it trades, in three places:

- `2_bootstrap.yml` runs `m16_runner.py --readiness-check` at 08:45 IST, right after
  the history refresh, and raises a warning annotation when `ready` is false. That is
  the earliest notice of a stale history day, a missing basket member or a state that
  cannot roll over.
- `16_live_m16.yml` runs the same check on every start (read-only, never blocks the
  shift) and uploads `m16_readiness.log` with the artifacts, so each run's log says
  whether the session began clean.
- `1_test.yml` adds it as a diagnostic step beside the unit tests.

The check itself reports, as JSON: the calendar verdict for the target session, the
prior session it expects history from, per-symbol history freshness (dormant names
listed separately, extras reported but never blocking), sector baskets, the state
rollover (today's date, `eod_done`, automatic starts used vs cap), the live workflow's
own structure (checkout ref, concurrency, cron, gate window, shift budget, handoff
guard) and whether the Telegram env is present. `ready` requires every one of those.
`python m16_movers.py` answers the other pre-open question - can this runner reach
NSE's lists at all.

## Timing / feed limitations

Default watched-symbol poll cadence is one second (`M16_POLL_SECONDS`, minimum 1). Universe discovery is keyed to the five-minute candle that has actually closed, before 11:00, and it rotates: `M16_DISCOVERY_SLICES` (default 3) splits the sorted universe into fixed slices so each bucket fetches one slice and every symbol is revisited every 15 minutes — inside the delayed-alert window, so a late-found BOS still alerts while price is at the frozen level. Symbols never fetched wait for their slice instead of being pulled into the per-bucket retry budget; symbols that were attempted but are stale keep retrying every bucket. A bucket's discovery wave also stays queued while the sector board refresh is in flight (`M16_SECTOR_RUNWAY_SECONDS`, default 25 s cap), so the board gets the provider budget first instead of failing behind the wave; after the cap discovery proceeds regardless. Health reports one rotation window of slack for symbols outside the current slice and keeps the strict close-freshness rule for the slice that is due, so the rotation itself is never reported as a feed outage. Setting slices to 1 restores whole-universe buckets. Asynchronous fetches and separate active/discovery analysis workers prevent a whole-universe batch from holding up active setups. Late discovery bars are re-fetched within the initial freshness budget. Candle finality is evaluated against the request-start watermark, not the later processing clock: locally cached forming bars are never promoted to completed bars merely by waiting, and a request straddling the close needs a fresh post-close request before it can confirm that candle. This does not prove freshness of provider-side cached quotes.

**This does not guarantee one-second market-to-Telegram latency.** The shared Yahoo/Dhan five-minute bar APIs are not a real-time tick stream, can publish/cache forming bars late, and do not provide a trustworthy tick timestamp through this adapter. Request duration, rate limiting, computation, Telegram and GitHub Actions scheduling can all add delay. Alerts show observed times. A dedicated low-latency quote stream and continuously running host would be required for a stronger intrabar SLA. Multiple active requests and existing models share provider rate limits; monitor before increasing load.

## Separate Telegram bot activation

Create the new Telegram bot using BotFather, open/start it from the destination account/group, and configure **repository Actions secrets** via GitHub Settings → Secrets and variables → Actions:

- `M16_BOT_TOKEN`
- `M16_CHAT_ID`

Optional **second, independent M16 bot** (receives all running/close alerts, self-tests and the TXT/PDF reviews):

- `M16_BOT_TOKEN_2`
- `M16_CHAT_ID_2`

Set both mirror secrets, or leave both absent for single-bot mode. A half-configured mirror is ignored with a warning; an identical token/chat pair is deduplicated. The primary pair remains required. Delivery acknowledgements are recorded separately per destination using hashed identifiers (not credentials); a failed mirror retry does not resend to a primary that already accepted the alert, and vice versa. A crashed `sending` destination remains uncertain, while the other bot can still receive its copy. The self-test succeeds only when every configured primary/mirror destination confirms delivery.

Optional **third bot, pullback re-entry alerts only**:

- `M16_PULLBACK_BOT_TOKEN`
- `M16_PULLBACK_CHAT_ID`

This destination is considered only for `PULLBACK_EMA_RECLAIM` entry alerts. It does not receive BOS/risk alerts, reports, health notices, app-link probes or the normal self-test. The primary and mirror behaviour above is unchanged; a half-configured pullback bot is ignored with a warning.

Optional **fourth bot, BOS alerts only**:

- `M16_BOS_BOT_TOKEN`
- `M16_BOS_CHAT_ID`

This destination receives **every alert the BOS engine raises**, not just the final confirmation: the running break (`RUNNING_BREAK`), the close outcomes (`CLOSE_CONFIRMED`, `CLOSE_ONLY`) and the failure notices that end a BOS setup (`CLOSE_FAILED`, `CLOSE_UNAVAILABLE`), plus the direct BOS confirmation (`DIRECT_BOS_CONFIRMED`) — i.e. `m16_model.BOS_ALERT_KINDS`. It does not receive pullback re-entries, reports, health notices, app-link probes or the normal self-test. The primary and mirror still receive every BOS alert exactly as before; this bot is an *additional* copy, not a replacement, so leaving both secrets unset changes nothing. A half-configured BOS bot is ignored with a warning (`M16 BOS bot incomplete`), and a pair that repeats an existing destination is deduplicated so one alert never produces two identical sends. `readiness-check` reports `bos_telegram_configured` and `pullback_telegram_configured` in its `environment` block; no credential is ever written to state or reports. Readiness tells you the variables are *present*, not that the chat accepts messages, and the self-test deliberately pings only the primary and mirror — so verifying a scoped bot is what the manual **`probe-bots`** mode is for: it sends one clearly-labelled connectivity message to every configured destination (naming the scope each chat is being verified for), prints `OK`/`FAILED (reason)` per destination, and exits non-zero if any configured destination refuses. It writes no state and never runs inside a session.

Do **not** paste credentials in chat or commit them. These names never fall back to M6/default credentials. `DHAN_TOKEN` remains the optional shared market-data fallback token, not a bot token.

After the code is merged and the secrets are set, manually run workflow **16. LIVE M16 — pullback BOS continuation (alerts-only)** with mode `test-alert`. Verify the dedicated bot receives it, then run mode `session` from 09:15 IST. Entries stop at 12:30, but seeded-stock observation continues to market close. Reports are generated at approximately 15:31 IST. The workflow includes a schedule backup and the existing M15 workflow-completion trigger, but GitHub scheduling is best effort. No bot creation or successful live send is implied by offline tests.

The session refuses stale, outside-window and weekend starts. A continuous session is required for intrabar monitoring; `--once` is a diagnostic snapshot, not an adequate intrabar scheduler.

## Files and commands

- `m16_model.py`: causal setup state machine, cutoffs and event creation.
- `m16_runner.py`: feed/indicator integration, independent session and outbox.
- `m16_sector.py`: the persistence board, its dedicated worker, and the per-stock
  block that feeds telemetry (never able to block an alert).
- `m16_telemetry.py`: candle grid, the JSONL trail, and the three EOD reports
  (stocks, sectors, NSE movers) plus an offline `replay`.
- `m16_movers.py`: NSE top-gainers/losers lists - one stamped line per alert, the
  per-candle capture in the trail, and a `python m16_movers.py` probe.
- `state16.json`: daily seeds, cursors, phases, observations, outbox and diagnostics. Atomic writes; corrupt state fails closed. Date rollover starts a new ledger.
- `reports/M16/activity_M16_YYYY-MM-DD.txt`: attachment-only full-day review. Existing TXT delivery is retained.
- `reports/M16/audit_M16_YYYY-MM-DD.pdf`: detailed, paginated PDF audit with all saved data in an appendix, sent to both configured bots. TXT and PDF have independent per-bot delivery acknowledgements, so a failed PDF retry does not duplicate a successful TXT. Report-generation or delivery failure leaves EOD incomplete for retry; uncertain crash-sends remain available for manual review.
- `.github/workflows/16_live_m16.yml`: isolated workflow/concurrency; saves only M16 state/reports. Modes: `session`, `once`, `dry-run`, `test-alert` (ping + labelled sample with both links), `probe-bots` (one labelled connectivity message to every configured destination, scoped bots included; no entry, no state), `app-link-probe` (Dhan app deep-link candidates), `feed-probe`, `sector-probe`, `movers-probe`, `readiness-check`.
- `dhan_ids.py` + `dhan_security_ids.csv`: Dhan instrument-master refresh for the extra/mapped names (self-validating; `live_runner.py --refresh-dhan-ids`), so every name has a pinned chart key and a Dhan candle fallback.

```sh
python -m unittest -v test_m16_runner test_m16_audit
python m16_runner.py --test-alert --dry-run
python m16_runner.py --test-alert
python m16_runner.py --probe-app-links --dry-run
python live_runner.py --refresh-dhan-ids
python m16_runner.py --readiness-check
python m16_movers.py                     # probe NSE's lists from this machine
python m16_telemetry.py 2026-11-30 --replay --state state16.json --out /tmp/t
python m16_runner.py --session
python m16_runner.py --replay-date 2026-11-20 --symbols AXISBANK
```

Replay reads local history only, prints the audit, sends nothing and writes no state. It **cannot establish historical intrabar crossing times** from completed five-minute bars.

## Full-day PDF audit

The runner keeps a completed-candle journal with OHLCV and EMA9/10, initial indicator decisions (including invalid/excluded seeds), historical/live observation markers and a phase-change timeline. Every known seeded symbol, including invalid/failed/confirmed/expired seeds, remains under slower 30-second feed polling through the close. Only active pre-cutoff setups use the fast polling cadence. **Post-12:30 observations never generate new entries.**

The PDF contains:

1. Coverage, phase/event counts and explicit data-retention limits.
2. Rules and interpretation, including timing and feed limitations.
3. Every recorded indicator decision, with discovery time and reason.
4. Blocked/invalid/waiting/expired reason counts.
5. Each setup's signal, anchor, rally evidence, pullback, frozen BOS and final state.
6. Phase-change timeline with observation and source-candle timestamps.
7. All running and closing alert observations.
8. Later directional price extrema and last return relative to each alert's observed price. The event candle is excluded because its wicks could precede the intrabar crossing. These are **price observations, not executed returns or P&L**.
9. Per-bot alert and document delivery statuses, including stale/failed/uncertain sends. A report cannot contain acknowledgements received after its own creation.
10. Feed/engine diagnostics. Only the latest 2,000 diagnostic records are retained; the omitted-record count is explicitly reported rather than silently hidden.
11. Per-symbol candle coverage and absent expected bars. Non-seeded symbols are discovery-only, not falsely presented as watched all afternoon.
12. A complete saved-state appendix, without field truncation.

A missing/older journal is labelled unavailable. Future deployment cannot reconstruct earlier unrecorded intrabar observations. No sector/persistent analysis is invented because M16 has no sector gates. It is not a broker trade ledger, order-execution report or simulated SL/target strategy.

The GitHub session runs in 225-minute supervised shifts (persisted state followed by a handoff when needed) to stay below hosted-runner runtime limits. Backup schedules cover the afternoon; a 15:35 IST backup can retry EOD delivery. The runner accepts weekday starts until 15:40 IST for EOD retries. Successful collection still depends on the workflow actually running and the feed publishing data. The workflow preserves PDF, TXT and M16 state artifacts only.

## AXISBANK reference check

Using the repository's 20-Nov-2026 AXISBANK bars and the actual causal indicator:

- Original BUY-EX candle: **09:30–09:35**.
- Frozen BOS: **₹1,394.00**. The reference also passes the directional-rally and unbroken EMA-close filters.
- Recognized pullback candle: **10:20–10:25**.
- Confirmed BOS-break candle: **10:35–10:40**, close approximately **₹1,394.90**.

This matches the requested close-based chart example. The offline regression records it as `CLOSE_ONLY`, not an invented running-candle alert. Historical indicators/feeds can differ from TradingView; this single example is not a profitability validation.

### Live-feed incident hardening

M16 uses Yahoo only through `feeds.fetch_bars_yahoo`, the same Yahoo chart
fetcher used by M6. No Dhan API, token, or security mapping is required; even a
configured Dhan token is not used by M16. The shared M6 provider ladder is
unchanged. M16 separately checks session and completed-candle freshness: a
nonempty stale response is not success. The shared Yahoo fetcher handles its
query1/query2 retries and cookie/crumb refresh.

Active setups have a one-second minimum polling interval (one in-flight request
per symbol), not a one-second end-to-end alert guarantee. Discovery and terminal
research symbols retain slower polling to avoid hammering the whole universe.
Network time, Yahoo publication and throttling, worker queues, and Telegram
can all add latency. M6 also cannot guarantee one-second exchange-to-alert delay.

The live runner preserves per-symbol provider, latest candle, availability,
first failure and repetition counts. Repeated identical failures are aggregated.
A close alert that is waiting for its own sector board is not "late": the board's publication delay (`M16_BOARD_WAIT_SECONDS`, default 60 s cap) is credited back to the 30-second freshness window, so a confirmation that arrives 20-40 s after the candle close because the board was late still carries the close-confirmed label instead of a DELAYED one. Once that credit pushes an alert past 30 s, the price must still be within the delayed-alert extension limit of the frozen BOS or it expires unsent, and an expired close may still take the delayed path (priced at discovery, labelled DELAYED). Time spent waiting for M16's own gate is never reported as discovery lateness.

Dedicated-bot health notices send at most one degradation and one healthy notice
per session. Persisted per-status delivery ledgers prevent repeats across workflow
restarts and health-status flapping. When a delivered degradation clears while entry
alerts had been blocked, M16 additionally sends a bounded recovery notice so silence
is never mistaken for "still blocked": at most `M16_MAX_RECOVERIES` (default 2) per
session, only after `M16_RECOVERY_QUIET_SECONDS` (default 120 s), and never for a
capped flapping cycle. Sector-block notices name the state (`unavailable`/`stale`),
the last accepted board time and the current refresh failure, and the runner keeps a
bounded `sector_refresh_failures` trail in state for post-session diagnosis.
Monitoring and audit updates continue without Telegram reminders. Failed notice
deliveries retry on the next health check, including an unconfirmed recovery.
These are operational warnings, not trade alerts. Reports distinguish historical
and live-eligible events. Missing morning discovery is retried after 11:00 for
research/recovery; historical signals remain audit-only, never backdated alerts.

The workflow has a 09:00 IST prewarm dispatch, with the live loop waiting until
09:15. GitHub scheduled starts are best effort, not an exchange-grade scheduler.
The existing shift handoff remains in place. Check a morning run actually starts,
and that both dedicated bot destinations work. A healthy poll is not proof of tick freshness: OHLC polling
cannot guarantee every transient intrabar crossing. Provider quotas and Telegram
latency still apply. Zero missed/delayed alerts requires a monitored always-on
streaming service and verified provider entitlements; this patch does not claim
that guarantee. Do not widen the 30-second entry budget to hide outages.

Offline regression command:
`python -m unittest -v test_m16_feed test_m16_runner test_m16_audit`

#### Follow-up timing review

Discovery retry readiness is judged using the snapshot's request-start watermark,
not the later loop clock. Thus a cached forming candle cannot suppress the
required post-close refetch. Telegram outbox freshness advances across the
entire batch (including time spent delivering earlier events), not just within
each event. Health notices compare candle coverage against the expected close
instead of treating normal five-minute universe polling as a 90-second outage.
When history availability is known, missing history or a lagging analysis cursor
also prevents a false healthy notice, even if Yahoo fetches succeed.

Regression verification: 62 M16 feed/model/audit tests, full M6 runner suite,
Python compilation, workflow YAML/configuration and embedded shell syntax checks.
These are offline checks, not a live Yahoo publication or Telegram latency SLA.

Health-notice upgrade also recognizes an already delivered legacy notice, so an
ongoing outage does not generate another warning just because the code restarted.
Failed destinations may retry; destinations that acknowledged delivery are skipped.
Trade/BOS notifications and their freshness rules are unchanged.

### Regular-session holiday guard

`m16_calendar.py` contains the NSE **equities trading** holiday table for 2026,
including 24 November (Prakash Gurpurb Sri Guru Nanak Dev) and the 15 January
Maharashtra election closure. Source:
https://www.nseindia.com/resources/exchange-communication-holidays
The separate, longer **clearing** holiday table must not be used to suppress
trading on otherwise-open weekdays.

The workflow checks the calendar using only Python's standard library before
installing dependencies or starting a session. Known holidays/weekends skip
scanner startup and self-handoff. The runner independently guards startup,
live-session entry and health notifications, so a manual invocation cannot
mistake a known holiday for a Yahoo outage. No holiday trade alerts, degraded
notices, history loads or state overwrites are produced. An explicit dedicated
bot self-test remains available on closed days.

Dates are evaluated in Asia/Kolkata. Missing Yahoo candles NEVER determine
holiday status. Unknown calendar years remain eligible on weekdays, with an
explicit console warning; update the maintained holiday table annually and for
new exchange circulars. Unexpected closures will still appear as monitoring
problems, not guessed holidays. Special/Muhurat sessions outside the regular
09:15-15:30 schedule are not supported by this regular-session strategy.

Startup health checks also wait until 09:20:30 IST: the first five-minute candle
closes at 09:20, with the normal 30-second publication allowance. Lack of a
completed candle at 09:16 is not a legitimate initial analysis failure.

### 25 November outage recovery

See `docs/m16-2026-11-25-review.md` for measured incident timings and limits.
M16 still uses the shared Yahoo fetcher, now with optional sanitized diagnostics
and M16-only shorter request timeouts. Other callers retain their existing
transport defaults. On empty/stale one-day results M16 tries five days, filters
to today's aligned five-minute candles, and applies the same freshness budget.
Unaligned trailing quote timestamps do not certify candle coverage.

Persistent empty responses can invalidate M16's cached Yahoo session at most
once per two minutes; HTTP 429 instead triggers a shared 30-second cooldown.
Per-symbol failure retries back off up to 30 seconds. Missing discovery continues
retrying after a candle's first 30 seconds, but delayed entries are still never
backdated. Receipt recency (five seconds) and request duration (at most 30 seconds)
are separate from the request-start completed-candle watermark.

Outage start/recovery episodes, sampled ongoing failures, current health reasons
and minute progress counters are retained. Once-per-session bot notice dedupe
remains intact. Missing discovery cannot become healthy just because 11:00 passed
without any tracked seeds. End-of-job artifacts preserve diagnostic state even
if pushing the Git state fails. Artifact upload is not a live intraday snapshot
service; the running job's console supplies intraday progress.

### Concurrent-main merge reconciliation

The workflow uses supervised 225-minute shifts (240-minute job timeout), a 12-start daily cap,
a read-only `--feed-probe`, isolated probe/dry-run concurrency groups, and
a five-minute sustained widespread-outage watchdog requesting a new supervised
runner. A reported HTTP Retry-After extends the M16 rate-limit cooldown. The shared
transport retains its typed `YahooFetchError` API as well as the M16 diagnostic
callback and timeout override.

Optional Dhan fallback and per-episode repeated bot notices from the concurrent
main changes are intentionally not enabled: the user requested Yahoo-only data
and no repeated operational warnings. Once-per-session dedupe remains in force.
Validation after reconciliation: 87 M16 tests and the full M6 runner regression.

### Pre-signal rally context (no gainers/losers filter)

A final signal starts tracking. Rally evidence may use up to six contiguous
completed current-session candles before/through that signal. Normal pullback
and BOS must follow tracking; the authorized direct-original-BOS exception stays.
Future context and preview labels remain excluded.

The NSE top gainers/losers *gate* stays removed at the user's request: neither
All Securities nor F&O rankings restrict a normal M16 alert, and every alert is
still delivered on its own signal. Since 26-Nov the lists are read again, but
only to *stamp* alerts and telemetry (next section) - no alert is suppressed,
and turning `M16_MOVERS=0` off removes even that fetch. Yahoo prices, freshness
checks, timing windows and separate M16 Telegram destinations are unchanged.
Older EOD comparison reports in results/ are historical experiments only, not
current filters.

Replay saved labels/EMA values (no Telegram, no P&L reconstruction):
`python m16_backtest.py --audit reports/M16/activity_M16_2026-11-25.txt --output results/m16_backtest_normal_2026-11-25.json`

### Approved persistence-only sector gate

Production M16 requires its home sector to rank in the directional persistent
**top 3** with score **strictly >70**. BUY uses persist_bull; SELL persist_bear.
This uses M6's board engine and sector map, not its full entry_ok gate, stock
composite top-5, leadership tolerance, flow qualification, or follow-through rules.
NSE gainers/losers filtering remains removed. M6 itself is unchanged.

A dedicated process refreshes the current completed-candle board using Yahoo
index/basket prices and cached prior history. It never calls M6 trading/state or
Telegram functions. Complete current inputs and all 30 sectors are required.
Missing/stale boards fail closed and enter the existing session-deduplicated
monitoring-health notification path. Failures retry every five seconds; active
stock polling remains best-effort one second and does not wait on sector work.
Snapshots and per-event gate evidence persist in the M16 full saved audit.

At a running breakout only an already-received board for the most recent closed
candle may be used. A new close invalidates the previous board immediately: no
future candle board is backdated to an earlier running breakout. Entries and
confirmations require eligibility; failure/unavailable-close updates remain risk
notices, not gated new entries. Send-time guards recheck freshness and eligibility
between destinations. Pending pre-gate alerts cannot bypass this requirement.

The supplied M6 audit comparison is a candle-close sensitivity only: 30 technical
candidates -> 10 persistence-qualified (versus 7 with full M6 sector rules).
This does not imply 10 real-time running alerts or improved realized profits.

#### Close/sector publication race hardening

Fresh close-confirmation candidates may wait in the durable outbox for their
current sector board, but only within the original 30-second freshness budget.
This is not retroactive running-breakout eligibility: unknown-gate running
crosses are never replayed. Both detection-time and later verification timestamps
are audited. Sector histories prewarm in the dedicated process, and concurrent
index/member fetching uses an explicit Yahoo-only member path, never Dhan.
See `docs/m16-preflight-sector-reliability.md` for tested scenarios and external
connectivity checks that remain unverified.


### Morning entry-window coverage

A normal 09:00 IST start now uses a 225-minute scanner runtime and a 240-minute
job timeout. This avoids the previous planned handoff around 10:50 during active
entries and keeps that first normal shift through the 12:30 BOS cutoff. Startup
latency, workflow delays, early failures and feed outages can still create gaps;
this change is not a no-missed-alert guarantee. Later recovery/handoff and the
15:35 EOD retry remain enabled. No trading or sector thresholds change.

### Rate-limit coordination after the uploaded 26-Nov incident

M16 now enables a process-shared local chart-request budget and escalating 429
cooldown for stocks, sector members, indices and warm-up chart requests. Only
armed/intrabar setups retain best-effort 1s monitoring; rally/terminal audit
collection refreshes missing completed candles. M6's shared feed code is not
changed. Rate-limit backoff deliberately trades request frequency for recovery;
it is not a no-missed-alert or tick-feed guarantee.

Use Actions mode `sector-probe` for a read-only full-board test (also after
hours). Unlike a three-stock feed probe it checks board inputs and warm-up and
prints specific missing/stale input names. It never saves live state or sends
Telegram and fails the workflow if the board cannot be built. Detailed evidence,
limits and validation: `docs/m16-2026-11-26-rate-limit-incident.md`.

### Missing-member fault isolation

A missing synthetic-basket member no longer suppresses every otherwise healthy
sector. Its entire home sector is treated as unknown; no partial-basket score is
used. A healthy sector may qualify only if `known_rank + missing_sector_count <=
3` and its directional persistent score is >70. Thus one unknown sector allows
known ranks 1/2, not rank 3. Global/index inputs remain mandatory. Complete-board
behavior and M6 are unchanged. See `docs/m16-missing-insurance-sector.md` for the
uploaded ICICIPRULI probe evidence, proofs/tests, and degraded-probe interpretation.

### Process/lock stall hardening

M16's sector and both analysis process pools use explicit `spawn`, avoiding
inherited file/network/Python locks from a threaded parent. Yahoo budget updates
explicitly unlock in `finally` and have bounded two-second lock acquisition;
heartbeat status reports a lock error rather than hanging on the budget read.
See `docs/m16-worker-lock-stall.md` for the uploaded stalled-run evidence,
subprocess regressions and deployment-verification limits.

### History bootstrap (workflow 2, 08:45 IST weekdays)

`live_runner.py --bootstrap refresh-60d` writes `data/history/<SYMBOL>.csv` for
**the F&O universe ∪ the extra universe ∪ every symbol in `fno_sector_map.csv`**
(`bootstrap_symbols()`), 406 names today. Including the sector map means mapping a
symbol is enough for its history to be fetched — no second file to remember.

- Per symbol: Yahoo 60d, **one retry** after 1.5 s (transient 429 / empty body),
  then the Dhan fallback when `DHAN_TOKEN` is set. The last line of the log is
  machine-readable: `BOOTSTRAP RESULT ok=N total=N missing_fno=[…] missing_extra=[…]`,
  and the workflow turns any gap into an `::warning::` annotation instead of
  failing the run.
- The job budget is **90 minutes** (406 symbols × ~2.5 s throttled).
- After the commit a verification step re-reads every file: an **F&O** name whose
  history is missing or older than the previous session fails the job, except a
  name whose Yahoo series stopped more than a week earlier (dormant, e.g.
  ICICIPRULI, already excluded from polling). Extra/mapped gaps only warn.
- Until a name has a fresh history file it produces **no seeds** (`analyze()`
  needs a valid prior-day cache) and is not polled, so a universe change can never
  crash a session. The readiness check keeps them under
  `universe.extra_missing_history`, outside `missing_history`/`stale_prior_day`.

**Dhan security ids (`dhan_security_ids.csv`).** `fno_universe.csv` only carries
an id for the 210 F&O names, so an extra/mapped name had no Dhan candle fallback
and its chart link could only use the `NSE:<SYMBOL>` form. A best-effort step
before the download (`live_runner.py --refresh-dhan-ids`) reads Dhan's public
instrument master and writes `dhan_security_ids.csv` for the 406-name universe.
It **self-validates**: the parsed map is only accepted when it agrees with the
ids already trusted in `fno_universe.csv` (≥ 90 % of the checked names, ≥ 100 of
them), so a changed column layout writes nothing instead of poisoning the
universe; the step is `continue-on-error` and `live_runner.SID` keeps
`fno_universe.csv` authoritative on every overlap.

On 27-Nov the first full run left 7 of 196 uncovered; three were wrong tickers and
are corrected: **ALEMBICPHARMA → APLLTD**, **BIRLASOFT → BSOFT**,
**GEOJIT → GEOJITFSL**. The other four (ATHERENERGY, GSPL, GUJGASLTD,
JBCHEPHARM) are valid NSE symbols that Yahoo did not serve that morning; the
retry and the daily refresh pick them up, and they stay dormant meanwhile.

**Segment policy (fixed after reading the 2026-11-27 run log).** The parser used
to keep only `SEM_SEGMENT` `E/EQ` NSE rows, so a name that trades in the
trade-to-trade series that day (`BE`, e.g. **HEG**) was dropped even though the
master lists it with a perfectly good security id — and nothing distinguished
that from a ticker the master does not carry at all. `parse_master()` now accepts
`E/EQ/EQUITY/NSE_EQ`, `BE` and `BZ` (ranked in that order, so the ordinary series
wins when a name appears in several), and `parse_master(text, watch=[...])`
returns `(map, seen)` where `seen[symbol] = "EXCH/SEG/INST"` for every watched
symbol **anywhere** in the file. `DHAN IDS unresolved=` is therefore followed by
`unresolved_detail={'HEG': 'NSE/BE/EQUITY', 'GSPL': 'BSE/BE/EQUITY', ...}` or
`'NOT LISTED'`: the first says the id is reachable (relax the filter / map the
series), the second means the ticker has to leave the universe. The next refresh
run decides which case HEG, GSPL, GUJGASLTD, JBCHEPHARM, ATHERENERGY and
ICICIPRULI are in — no egress from CI to Dhan is available to check locally. `fetch_text()` exposes the download so the
master is fetched once and parsed twice (map, then diagnostics).

**Strict rows, named disagreements, second master (2026-11-27 18:47Z review).**
The export from the 18:47Z run resolved the same 400/406 but reported
`agreed=208/209` (was 209/209): a MOTHERSON row with a blank
`SEM_INSTRUMENT_NAME` (id 25510) appeared ahead of the real equity row (4204) and
the relaxed blank-field rule let it win. Blank/unexpected instrument and segment
values are rejected for the **map** again (they are still recorded for
`unresolved_detail`), which restores exact parity with `fno_universe.csv`. Three
more guards came out of that:
* `DHAN IDS disagreements={'MOTHERSON': '4204->25510'}` is printed whenever the
  master contradicts a trusted id — an opaque `208/209` must never be the only
  evidence again.
* the saved map is repaired against `fno_universe.csv` before writing (an F&O id
  can never be overwritten by a master quirk; `SID` already preferred it).
* names the detailed master lacks are retried against Dhan's **compact** master
  (`dhan_ids.resolve_from_masters`) before being reported unresolved, and the
  workflow's summary `grep` now reads the `DHAN IDS ok=` line so the detail line
  is not echoed twice.

**`DHAN_TOKEN` guard.** On 27-Nov every step's env block read `DHAN_TOKEN:`
(empty): the repo secret is not set, so the Dhan candle fallback and the Dhan
feed were dead and the run was silently Yahoo-only. `2_bootstrap.yml` now starts
with a `check the Dhan token secret` step that emits
`::warning title=DHAN_TOKEN is empty::` (with the fix location) when the variable
is blank and prints the length when it is set. Nothing else depends on the token:
M16 alerts are Yahoo-only, and id resolution needs no credentials.
