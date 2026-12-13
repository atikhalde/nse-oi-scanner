# OI% end-to-end: the audit of every surface

**Task:** *"Now double check everything oi% should work perfectly everywhere, in alerts, reports and everywhere and send oi% eod report everyday sane sa movers..."*

A full pass over every place a person can read an OI number, with the real
2026-12-11 figures. Six surfaces, one reading.

---

## What was checked, and what it says

| Surface | 12-11 PIIND | State |
|---|---|---|
| Alert text | `Edge · OI +2.1% · Vol 0 · Flow 77` | ✓ |
| Audit ledger, per alert | `10:40:08 PIIND SELL … \| OI +2.06%` | ✓ |
| Audit section **10** (new) | `Change in open interest … Five-minute OI tape` | ✓ |
| EOD compare column | `OI%` beside `OIscore` | ✓ |
| EOD compare summary (new) | `OI: 9 of 9 alerts carried a reading · 9 rising / 0 falling` | ✓ |
| Edge tape PDF / JSON | `OI% last` / `OI% avg`, `oi_pct` / `oi_pct_avg` | ✓ |
| Movers EOD PDF | OI section + per-bucket pages, sent daily | ✓ |
| Five-minute OI tape | `4/73 …; widest PIIND +62.62%` | ✓ |

The verify pass traced the **live route**, not just the formatter:
`gate.oi_sample` → `augment_stocks` → `edge_detail['oi_pct']` → `alert_edge_line`.
That path is what makes the alert's number the same number the tape records **at
the same timestamp**.

**Every surface above is not the same number, and should not be.** The alert and
the ledger are **point-in-time** — PIIND read +2.06% at its 10:40 alert. The tape
and the movers EOD are **end-of-day** records — the same symbol closed at
+62.62%, because 96.7% of that day's OI build happened after the alert. Both are
correct; comparing them is the one thing a reader must not do.


## Gaps found and closed

**1. The audit had no OI section.** It had a movers section and nothing for OI,
while the ledger line carried a percentage. Now section **10. Change in open
interest at each alert, and the five-minute tape** states the reading per event,
counts how many events carried one (raw vs rebuilt), and reports the tape's own
coverage — a different record that can fail independently.

**2. Section numbers were duplicated knowledge.** Adding section 10 shifted the
delivery ledger to 11 and two tests keyed on the old number, plus one test pinned
`len(sections) == 13`. Numbers are display order; a test that breaks because a
real section was added teaches nothing. `m16_audit.section(st, title)` looks a
section up by title, and one test now asserts the numbers stay a single
ascending sequence.

**3. Two fallback branches still printed the 0-100 score.** Reachable on real
data:

| input | before | now |
|---|---|---|
| `direction: flat`, score 0 | `OI 0 →` | `OI flat` |
| no direction | `OI 30` | `OI n/a` |
| unknown direction | `OI 30 →` | `OI n/a` |
| direction known, size not | `OI 30 ↑` | `OI rising` |

A bare number told nobody whether open interest rose or fell, or by how much —
which is the whole point of replacing it. **No branch prints a score now.**

**4. `flat` was treated as unreadable.** `oi_pct_from_score(0.0, "flat", …)`
returned `None`, so a day where the feed plainly said "nothing moved" rendered
as `OI n/a`. A flat reading is a reading: it rebuilds to exactly `0.00%`.

**5. The compare sheet documented every column except OI.** It now explains
`OI%` vs `OIscore`, including why they are not comparable (point-in-time vs
close) and that a rebuilt `±15.00` means "15% or more".

**6. The two tapes resolved to different folders.** `movers_tape` used a module
constant while `oi_tape` followed the runner's `STATE`. A reader comparing the
two coverage lines could have been reading two different days. Both follow
`m16_runner.reports_dir()` now; `oi_tape.py` also gained `--out` for a hand run.

**7. The suite's environment was not hermetic about the tapes.**
`M16_MOVERS_TAPE` and `M16_OI_TAPE` were not stripped, unlike every other M16
switch, so an exported `0` could have silently disabled a tape and changed
results. Both are stripped now.

## "Every day, same as movers"

The OI report is **not a separate document** — it is a section of the movers
PDF, so it inherits that document's entire delivery life:

- built by `deliver_movers_report` and sent to every configured destination
  through the existing per-destination ledger;
- `eod_done` clears only when it sends, so a failure is retried by the
  **15:35 IST cron** alongside the movers report;
- committed to the repo and uploaded as an artifact with the other M16 documents;
- packed and restored across workflow handoffs;
- **either tape alone is enough to send** — an OI-only day still produces and
  sends a report, and so does a movers-only day.

An empty day sends nothing and is not a failure, same as movers. A date before
the tape existed says `before the OI tape started` rather than implying a feed
failure.

## Verified

**623 tests, exit 0** (skipped=3), including 54 in `test_m16_oi_tape.py` — and
run in a venv built from `requirements.txt` alone, the CI condition, because the
PR gate installs exactly that file.

An end-to-end walkthrough on the real 11-Dec data reproduces NSE's published
closing table:

```
PIIND +62.62%, KARURVYSYA +28.85%, COROMANDEL +6.57%,
GVT&D +6.34%, MAHABANK +5.47%, ADANIGREEN +4.05%
```

and the end-of-day surfaces (tape, movers PDF, compare sheet) all report
`PIIND +62.62%` from that same record — while the 10:40 alert, correctly, reads
`+2.06%`.

## One thing this cannot fix

The tape starts now. The committed 12-10 and 12-11 reports correctly state that
those days predate it — for them, OI% survives only as the point-in-time reading
attached to each alert, not as a five-minute trail. Nothing was backfilled:
inventing intraday OI history from the alert snapshots would be exactly the kind
of fabrication the rest of this work exists to prevent.
