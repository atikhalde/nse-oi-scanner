# The gainers/losers tape — 09:15–15:15 every five minutes, one PDF at the EOD

Built 2026-12-01 evening, for the first full day on 2026-12-02.

## What it is

Two modules, no new workflow, no new secret, nothing in the alert path:

| file | what it does |
|---|---|
| `movers_tape.py` | one line per five-minute bucket: F&O gainers/losers and all-securities gainers/losers exactly as the exchange published them (rank, symbol, series, last, prev close, %chg, turnover, volume, exchange stamp) |
| `movers_report.py` | the day's PDF: coverage, the close by list, a persistence table, a bucket-by-bucket capture page, then one page per snapshot with all four lists and all twenty rows each |

Storage: `movers_tape_<date>.jsonl` while the session runs (gitignored), packed to
`movers_tape_<date>.jsonl.gz` and **committed in every segment** so a shift that spans
several workflow runs still ends the day with one file; unpacked at the start of the
next segment. The PDF is `movers_report_<date>.pdf`, sent to every configured bot with
its own per-destination ledger (`eod_movers_pdf_deliveries`).

## Why the file, not the existing telemetry block

The movers block has been recorded per candle since the gate shipped, but the JSONL
trail lives in the runner's working tree — and every handoff is a **new checkout**. So
the existing EOD movers telemetry only ever describes the last segment. Proof, from the
file committed for the last session:

```
telemetry_M16_2026-12-01_movers.json.gz
  coverage: candles_expected 10, candles_with_list 10 ... 14:25 to 15:10
```

Ten candles, not seventy-three. The tape is the same data with a life of its own: it is
packed and committed every segment, and `--import-telemetry` backfills days that only
have the telemetry file.

## Honesty rules (same as the entry gate)

* exchange list → `source: NSE` and the exchange's own timestamp;
* own-bars ranking → `source: own-bars`, labelled `own bars` in the PDF, never dressed
  up as the published list;
* no usable list → `status: unavailable`/`stale` **with its reason**, written as a line
  in the tape and printed as a gap on the coverage page. A missing minute is visible,
  never silently skipped.

## The 2026-12-01 backfill (10 snapshots, all exchange)

The report exists for that day through `--import-telemetry`, which is also the proof
that the layout and the arithmetic work on real payloads:

```
10/73 five-minute snapshots (14:25 to 15:10); 10 from the exchange, 0 from our own bars, 63 missing
F&O gainers  SWIGGY +8.52%  KALYANKJIL +6.91%  JSWENERGY +6.42%
F&O losers   TVSMOTOR -5.03%  PRESTIGE -4.65%  ADANIGREEN -4.64%
ALL gainers  MTARTECH +20.00%  ENNATURE +20.00%  HEGAM +20.00%
ALL losers   SMLMAH-RE -19.50%  SUVIDHAA -18.60%  SSWL -11.24%
persistence  SWIGGY, KALYANKJIL, GLENMARK, POWERINDIA, JSWENERGY, DATAPATTNS - all 10 of 10 snapshots
```

That PDF is committed as `movers_report_2026-12-01.pdf` (14 pages) with its tape twin
`movers_tape_2026-12-01.jsonl.gz` — the honest 10/73 record, not a full day. A full
73-bucket day measures **79 pages, ~300 KB, 3.7 s** to build (synthetic 73-bucket test,
same code path).

## Cost

One exchange read per five minutes that the session was already doing for the gate —
the tape records the snapshot the gate uses, it does not fetch anything itself. The only
new I/O is a file append once per bucket and one gzip per segment.

## How to check it tomorrow

1. During the session: `python movers_tape.py --summary` (or watch
   `st["telemetry_health"]["movers_tape"]` in `state16.json`, which carries
   `captured`, `last`, `source`).
2. At the EOD: the log line
   `M16 movers tape PDF 2026-12-02: N/73 five-minute snapshots (...) -> movers_report_2026-12-02.pdf (sent)`.
3. The PDF in the run artifact, plus `movers_tape_2026-12-02.jsonl.gz` in the commit history
   (one file per segment that ran).
4. `python movers_report.py --date 2026-12-02 --send` re-sends it if Telegram swallowed it.

## Flags

| flag | default | meaning |
|---|---|---|
| `M16_MOVERS_TAPE` | `1` | `0` stops sampling (nothing else reads the tape live) |
| `python movers_tape.py --session` | - | run the sampler standalone (09:15–15:16 IST) |
| `python movers_tape.py --once` | - | record this bucket now, for a manual check |
| `python movers_report.py --date D [--no-full] [--send]` | - | rebuild / resend a day's PDF |
| `python movers_tape.py --import-telemetry` | - | backfill from `telemetry_M16_<date>_movers.json` |

## Tests

`test_m16_movers_tape.py` — 26 cases, 0.7 s, fully offline (the snapshot is injected):
the 73-bucket window, one line per bucket however often the loop calls, gaps recorded
rather than skipped, the own-bars label, pack/restore across a fresh checkout, a
truncated line not killing the tape, the telemetry import, coverage arithmetic, rank
order in the glance, persistence accumulation, the PDF on a full / empty / gap-only
tape, and the delivery ledger (sent, empty, failing). The module is now in both CI
lists: workflow 1's module loop and workflow 16's pre-session regressions.

The readiness check also fails the workflow block if either `movers_tape.py --pack` or
`movers_report_*.pdf` disappears from `16_live_m16.yml` — either one silently costs the
day's tape.
