# NSE movers were "unchecked" all session — cause and fix

**Session:** 2026-12-01 (live). **Symptom:** every M16 alert carried

```
NSE movers: unchecked (NSE list unavailable)
```

**Verdict:** the code was asking NSE and NSE refused. Not a parsing bug, not a
timeout, not a missing secret — the connection dies during the TLS handshake,
before there is any status code to look at. Reproduced from this workspace's
egress (also a datacenter range):

```
curl_cffi  SSLError  BoringSSL SSL_connect: Connection closed abruptly
requests   SSLError  SSLZeroReturnError(6, 'TLS/SSL connection has been closed')
```

Both transports, both hosts. Nothing was logged at the time because the old
`fetch()` only spoke when it succeeded — which is the second defect this fixes.

## What changed

**1. The fetch ladder is now the production one, and it talks.** curl_cffi with
`impersonate="chrome"` and the page primed for cookies, then plain `requests`
with a `Referer`; both hosts (`www.nseindia.com`, `www.nseindia.in`) and both
endpoint spellings (`live-analysis-variations?index=…`, `live-analysis-gainers` /
`-loosers`). A transport-level failure retires that host for the rest of the call
instead of re-priming it four times. Every attempt is recorded (transport, host,
url, status or exception) and surfaces in:

* `python m16_movers.py` — prints the routes it tried;
* the session log — `m16 movers: NSE refused the lists — <trace>`;
* the EOD JSON — `audit.movers.trace`.

If a category is renamed upstream, the payload is parsed by row shape, and an F&O
view is rebuilt from the all-securities rows that are F&O names in our universe.

**2. The M2 fallback: rank our own bars.** M2 never waited for NSE — it ranked its
universe by % change against the previous close and took the top 20 each side.
M16 now does the same when the exchange cannot be reached. The board refresh
already holds every last price (`m16_sector.stock_block`), so the fallback costs
one sort over 349 numbers every 30 seconds and zero extra requests.

Every line says which source it is:

```
NSE movers: #2 of 3 F&O gainers at 10:45, day +7.08%      <- exchange
Movers (own bars): #7 of 20 F&O gainers at 10:45, day +2.10%
Movers: unchecked (no NSE list and no own-bars reference yet)
```

* a fresh exchange list always wins; a fresh own-bars ranking beats a *stale*
  exchange list (freshness over provenance, and the label says which);
* sign rule as on the exchange: a gainer is up on the day, a loser is down;
* F&O vs all-securities views are both ranked (F&O members only, all 349);
* `M16_MOVERS_DERIVED=0` removes the fallback and restores exchange-only.

Downstream, provenance follows the data:

| where | field |
|---|---|
| alert line / ledger | `Movers (own bars): …` vs `NSE movers: …` |
| audit §9 | `from the exchange: n (k on the list) \| from our own bars: m (j on the list)` and, when NSE never answered, the trace |
| telemetry candle block | `source: NSE \| own-bars` |
| telemetry coverage | `candles_with_list` (exchange) and `candles_derived` apart, `pct` = exchange, `pct_any` = either |
| stock cells | `movers_gain_rank`, `movers_gain_of`, `movers_lose_rank`, `movers_lose_of`, `movers_source` (renamed from `nse_*`, which would have been a lie) |

The fallback is advisory like the rest of the layer: it stamps, it never blocks.

## Tests

`test_m16_movers` 44 cases (was 26): the fallback ranks both sides, keeps the F&O
view to F&O names, reports a real answer instead of `unchecked`, loses to a fresh
exchange list and beats a stale one, goes stale itself, honours both switches,
records its source per candle and per cell, and is fed by the board refresh. The
ladder is tested with refused transports, a 200-with-HTML body and an F&O category
that has to be rebuilt. `test_m16_telemetry` +1 (source-split coverage). Whole
suite green; readiness `ready: true`, workflow issues `[]`.

## What tomorrow should look like

* Best case — NSE answers the runner again: alerts read `NSE movers: #… of 20 …`
  and §9 says `from the exchange: n`.
* Expected case — NSE keeps refusing: alerts read `Movers (own bars): #… of 20 …`,
  §9 says `from the exchange: 0 | from our own bars: n` plus the TLS trace, and
  the EOD movers JSON shows `candles_with_list: 0, candles_derived: 72`.

Either way there is no `unchecked` line while the board has bars. **Today's
session (already running) is unaffected** — it started before this fix; the
15:35 retry cron only delivers the EOD documents.

## Addendum after the double-check pass

* **Half a snapshot.** NSE serves gainers and losers from two separate calls, so one
  can fail alone. A verdict now prefers the exchange for the side it has and takes
  the other side from our own bars (`Movers (own bars)` on that line only), while the
  telemetry candle block stays single-source — a half-fetched exchange snapshot
  loses to a complete fallback instead of stamping `unavailable` on half the alerts.
* **The audit heading** is now "9. Movers at each alert (exchange list, else our own
  bars)", and the counterfactual says outright when no entry was checked against the
  exchange at all.
* **The probe is a diagnostic, not a gate**: `movers-probe` prints the full route
  trace and turns red only into a `::warning::`, so a refused runner is information
  rather than a failed workflow.
* **The EOD caption** no longer calls the third report "NSE" when it may be own bars.

## Does the feed work *in the alert*? (checked against a real capture)

`analysis/fixtures/nse_movers_2026-12-01.json` is a trimmed capture of the exchange's
payload (FOSec + allSec, both sides: gainers at 11:28:05, losers at 11:38:51). Fed
through `parse()` → `verdict()` → `alert_text()`, the alert path reproduces the page
exactly:

```
SWIGGY      BUY  F&O  ->  NSE movers: #1 of 20 F&O gainers at 11:40, day +6.05%
POWERINDIA  BUY  F&O  ->  NSE movers: #20 of 20 F&O gainers at 11:40, day +1.75%
BDL         BUY  F&O  ->  NSE movers: not on the F&O gainers top-20 at 11:40
MOTHERSON   SELL F&O  ->  NSE movers: #6 of 20 F&O losers at 11:40, day -3.37%
TECHM       SELL F&O  ->  NSE movers: #4 of 20 F&O losers at 11:40, day -3.63%
MTARTECH    BUY  ALL  ->  NSE movers: #1 of 20 all-securities gainers at 11:40, day +20.00%
SMLMAH-RE   SELL ALL  ->  NSE movers: #1 of 20 on the all-securities losers is a
                          trade-for-trade row (BE/BZ), not a member
```

and one rendered chat message:

```
M16 · ORIGINAL SIGNAL ON BOS — CLOSE CONFIRMED
SWIGGY · BUY @ 189.34
BOS 188.39 · pullback None · BUY ema9>ema10 (seed 10:05) · tier B
Entry +0.50% beyond BOS · EXTENDED — a retest of BOS is the better entry
Sector NEWAGE 68.40 · rank 6
NSE movers: #1 of 20 F&O gainers at 11:40, day +6.05%
```

The parser details the capture settled:

* the all-securities losers board is 20 rows but only **14 members** — six BE rows
  (SMLMAH-RE, GTECJAINX, NIRAJISPAT, VERANDA, VIJIFIN, BALAXI) stay on the board with
  their published position and are reported as trade-for-trade, never as "not on the
  list" and never as a member;
* NSE orders by **rupee** change, not percent (NAVINFLUOR +1.97 is #15, BSE +1.96 #16),
  so rank is the published position, as the stamp says;
* staleness runs on the exchange's own clock: the 11:28 list read at 12:00 is
  `unchecked (list 32 min old)` even though we parsed it a second earlier.

So the parser, the verdict, the line, the telemetry cell (`movers_gain_rank: 1,
movers_gain_of: 20, movers_source: NSE`) and the audit all work on the real feed. What
does not work — and what this whole change is about — is the runner's **network access**
to nseindia.com.
