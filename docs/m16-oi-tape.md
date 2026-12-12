# The change in open interest, tracked every five minutes like the movers tape

**Task:** *"Also i want you to track OI% exactly same as mover and send eod report.. Fix everything and push and merged"*

The OI reading used to exist only as a **point-in-time** number attached to an
alert: fetched once a minute for the symbols we scan, shown on the alert, and
gone. The gainers/losers lists had a proper five-minute tape and an EOD PDF. OI
now has the same thing, in the same document.

---

## 1. Same skeleton, deliberately

`oi_tape.py` is the twin of `movers_tape.py`, not a new pattern:

| | movers tape | OI tape |
|---|---|---|
| bucket grid | 09:15–15:15, 5 min (73) | identical |
| sampling | idempotent `sample()` per bucket | identical |
| storage | `reports/M16/*.jsonl` + committed `.jsonl.gz` | identical |
| handoff | packed every segment, restored at start | identical |
| failure | `status` + `reason` recorded, never dropped | identical |
| kill switch | `M16_MOVERS_TAPE=0` | `M16_OI_TAPE=0` |
| report | `movers_report.py` PDF | **the same PDF** |

Two tapes that behave the same way are one thing to learn. A reader who trusts
one coverage line can read the other, and both are on the same page of the same
document.

The tape records **every symbol NSE publishes**, not just the ones we scan: one
symbol's OI is one symbol's OI whatever this week's universe happens to be.

## 2. Every bucket carries its own honesty

Each line is one of exactly two things:

- `{"t": "15:15", "status": "OK", "source": "NSE", "via": "…(curl_cffi)",
   "rows": [{"symbol": "PIIND", "oi": 130675, "prev_oi": 80358,
             "change_oi": 50317, "pct_oi": 62.62, "direction": "rise"}, …]}`
- `{"t": "09:25", "status": "unavailable", "reason": "403 from nseindia.com"}`

There is no third kind. **No reading is ever invented**: a symbol absent from
NSE's page is absent, not `0%`, and a bucket with no feed is a gap *with its
reason*, because a silently missing OI minute looks exactly like a quiet one —
which is the confusion this tape exists to remove.

## 3. The EOD report

The OI section lives inside `movers_report.py`'s PDF, so one document answers
the question about the same minute twice:

- **Coverage** — one row now reports the OI tape beside the gainers/losers tape
  (`5/73 … 4 OK, 68 missing`), so a reader can tell "no list" from "no OI feed"
  at a glance.
- **Change in open interest** — how much of the day was captured; the closing
  snapshot with OI now / OI prev / change / **% change** / direction; every
  symbol that appeared, with first, last, widest reading, when it happened, and
  how many rise vs fall readings it carried; and **every five-minute bucket**,
  each with its reason when it has none.
- **Per-bucket pages** — one page per OI snapshot in the full tape, in the same
  order as the movers pages.

Verified against NSE's own published table for 2026-12-11: the closing snapshot
reproduces it exactly — PIIND **+62.62%**, KARURVYSYA **+28.85%**,
GVT&D **+6.34%**, COROMANDEL **+6.57%**, MAHABANK **+5.47%**,
ADANIGREEN **+4.05%**.

A date before the tape existed says so (`before the OI tape started`) instead of
blaming the feed for a day nothing was ever sampled. An empty covered day says
`no OI section below: nothing was captured`. **Neither reads as a quiet day.**

## 4. Live wiring

- **Sampled every poll**, beside `sample_movers_tape`, for the cost of a dict
  lookup once a bucket is written.
- **Sampled again at candle close**, right after `refresh_edge_scores` — same
  minute, same endpoint, so it is the bucket the alert path itself saw. That is
  what makes the tape's numbers checkable against the alert text.
- **Packed and restored across handoffs**, exactly as the movers tape is, and
  the readiness check now fails if the live workflow stops packing it.
- **Delivered with the movers PDF** through the existing per-destination ledger
  and retry. Either tape alone is enough to send: a missing OI feed is a fact
  worth receiving, not a reason to withhold the gainers/losers day.

The tape never gates an entry. The gate still reads `gate.nse_oi_data()` exactly
as before.

## 5. Fixed along the way

- `gate.oi_sample()` — the tape's fetch ladder, mirroring `m16_movers.fetch`:
  curl_cffi first (real TLS fingerprint; the only thing some edges accept),
  then plain requests, both hosts, every endpoint spelling, with a session
  re-prime on 401/403/429 and a `_OI_TRACE` that lets a failure name the host
  and status instead of saying "unavailable".
- `_oi_rows` now accepts "everything published" (`OI_ALL`) so the tape can keep
  the full page.
- **The tape follows the state file**, like every other M16 document. It
  initially used a module constant and wrote `reports/M16/oi_tape_*.jsonl`
  straight into the checkout when a test ran the poll loop — which broke
  `test_pdf_failure_preserves_txt_then_retries_pdf_only` by making an empty OI
  tape non-empty. Caught by the suite, fixed at the seam (`m16_runner.STATE`).
- The test module is `test_m16_oi_tape.py`, matching the repo's naming, so the
  readiness floor (`test_m16_*.py` count) covers it without special-casing.
- The PR gate glob gained `oi_tape.py`; the hygiene test that derives the import
  graph caught its absence rather than letting it merge silently.

## 6. Verified

**601 tests, exit 0** (`m16_regressions.sh --quiet`, skipped=3), including 26
new ones in `test_m16_oi_tape.py` registered in both the local suite and the PR
gate. Readiness reports `workflow: {ok: true, issues: []}`. The report was
rendered and read page by page, and the 12-10/12-11 committed PDFs were
regenerated in the new format.
