# M16 revised trades list — 2026-12-17 (post-#164/#165/#166 rules)

Offline A/B replay of the full session (`analysis/m16_replay_1217.py`):
run A = recorded rules (same-day session-extreme BOS levels), run B =
current merged code (PR #166 multi-day confirmed-pivot levels + reversal
movers exemption, PR #165 pullback reclaim). Labels are re-run through the
real scanner on the recorded bars; movers gates re-decided from the
recorded 5-minute telemetry lists; observed = candle close + 3 s.

## Summary

- Recorded delivered (old list): **35**
- Revised list: **23 kept + 12 added = 35** (removed: 12; entry time moved: 0)
- Run-B live events not carried into the list (replay divergence or a non-movers block): **13**

### Run-A fidelity vs the 293 recorded events

| kind | matched | replay A | recorded |
|---|---|---|---|
| CLOSE_CONFIRMED | 19 | 29 | 19 |
| CLOSE_FAILED | 0 | 0 | 9 |
| CLOSE_ONLY | 0 | 0 | 6 |
| DIRECT_BOS_CONFIRMED | 125 | 125 | 125 |
| PULLBACK_EMA_RECLAIM | 27 | 36 | 106 |
| RUNNING_BREAK | 19 | 29 | 28 |

## Revised trades (chronological)

| alert time | symbol | side | kind | entry | exit | W/L | vs old list |
|---|---|---|---|---|---|---|---|
| 09:50:26 | KEI | BUY | DBOS | 3805.30 | 09:55 | LOSS | unchanged |
| 09:50:34 | MAXHEALTH | BUY | DBOS | 1117.90 | 11:00 | WIN | unchanged |
| 09:50:42 | MCX | BUY | DBOS | 4011.80 | 09:55 | LOSS | unchanged |
| 09:51:05 | SHRIRAMFIN | SELL | DBOS | 870.85 | 10:15 | LOSS | unchanged |
| 10:03:13 | ABB | BUY | RB | 7779.50 | 10:15 | LOSS | unchanged |
| 10:05:47 | KEI | BUY | PB | 3775.10 | 10:05 | LOSS | unchanged |
| 10:05:49 | ABB | BUY | CC | 7797.00 | 10:15 | LOSS | unchanged |
| 10:12:09 | VOLTAS | SELL | RB | 1204.90 | 10:30 | LOSS | unchanged |
| 10:16:05 | BANKINDIA | BUY | DBOS | 167.26 | 11:05 | LOSS | kept · kind DBOS→RB |
| 10:16:44 | TRENT | BUY | DBOS | 3190.00 | 12:15 | WIN | unchanged |
| 10:17:09 | SUPREMEIND | SELL | RB | 2927.80 | 10:40 | LOSS | unchanged |
| 10:20:03 | BIOCON | BUY | DBOS | 424.35 | 10:55 | LOSS | NEW · reversal exemption |
| 10:20:03 | RADICO | BUY | DBOS | 4398.70 | 11:00 | WIN | NEW · reversal exemption |
| 10:20:03 | TVSMOTOR | BUY | DBOS | 4342.90 | 11:40 | WIN | NEW · reversal exemption |
| 10:20:03 | ZYDUSLIFE | BUY | DBOS | 1271.10 | 13:50 | WIN | NEW · reversal exemption |
| 10:20:21 | SUPREMEIND | SELL | CC | 2919.90 | 10:40 | LOSS | unchanged |
| 10:25:02 | GODREJPROP | SELL | PB | 1867.10 | 10:25 | LOSS | unchanged |
| 10:26:55 | UJJIVANSFB | SELL | CO | 50.10 | 10:45 | LOSS | kept · kind CO→CC |
| 10:35:03 | POWERGRID | BUY | DBOS | 265.45 | 11:05 | LOSS | NEW · reversal exemption |
| 10:36:17 | COROMANDEL | BUY | RB | 2087.60 | 11:00 | LOSS | unchanged |
| 10:40:09 | COROMANDEL | BUY | CC | 2083.50 | 11:00 | LOSS | unchanged |
| 10:45:03 | NAVINFLUOR | BUY | DBOS | 11792.00 | 11:35 | WIN | NEW · reversal exemption |
| 10:45:03 | POLYCAB | BUY | DBOS | 7503.50 | 10:55 | LOSS | NEW · reversal exemption |
| 10:47:06 | KPITTECH | BUY | RB | 549.40 | 12:05 | WIN | unchanged |
| 10:50:03 | 360ONE | BUY | DBOS | 1253.40 | 12:40 | WIN | NEW · reversal exemption |
| 10:51:20 | KPITTECH | BUY | CC | 550.55 | 12:05 | WIN | unchanged |
| 10:55:03 | CROMPTON | BUY | DBOS | 206.00 | 11:30 | WIN | NEW · reversal exemption |
| 10:55:03 | INOXWIND | BUY | DBOS | 49.72 | 11:40 | LOSS | NEW · reversal exemption |
| 10:58:04 | APLAPOLLO | BUY | RB | 1647.50 | 11:20 | LOSS | unchanged |
| 11:00:03 | DRREDDY | BUY | PB | 1377.50 | 11:00 | LOSS | NEW · reversal exemption |
| 11:01:49 | APLAPOLLO | BUY | CF | 1645.50 | 11:20 | LOSS | unchanged |
| 11:12:00 | PREMIERENE | BUY | RB | 790.35 | 11:30 | LOSS | NEW · reversal exemption |
| 11:12:07 | TATAELXSI | BUY | RB | 3824.30 | 11:55 | WIN | unchanged |
| 11:15:07 | TATAELXSI | BUY | CC | 3834.90 | 11:55 | LOSS | unchanged |
| 11:21:28 | ATHERENERG | BUY | PB | 2101.40 | 11:40 | LOSS | unchanged |

## Removed from the old list

| old alert | symbol | side | kind | entry | old exit | old W/L | cause |
|---|---|---|---|---|---|---|---|
| 09:40:11 | BHEL | BUY | DBOS | 457.05 | 10:05 | LOSS | #166 structure (confirmed pivot) |
| 09:40:28 | POWERINDIA | BUY | DBOS | 32435.00 | 10:05 | LOSS | #166 structure (confirmed pivot) |
| 09:40:53 | BANKINDIA | BUY | DBOS | 166.40 | 09:50 | LOSS | #166 structure (confirmed pivot) |
| 09:50:50 | GODREJCP | SELL | DBOS | 882.85 | 10:15 | LOSS | #166 structure (confirmed pivot) |
| 10:05:26 | GVT&D | BUY | PB | 4260.80 | 10:05 | LOSS | #165 pullback-reclaim rule |
| 10:20:27 | CGPOWER | BUY | PB | 821.45 | 10:20 | LOSS | #165 pullback-reclaim rule |
| 10:25:13 | HDFCLIFE | SELL | PB | 600.65 | 10:25 | LOSS | #165 pullback-reclaim rule |
| 10:26:17 | SHRIRAMFIN | SELL | PB | 869.90 | 10:25 | LOSS | #165 pullback-reclaim rule |
| 10:26:33 | VMM | SELL | PB | 76.28 | 10:30 | LOSS | #165 pullback-reclaim rule |
| 10:40:04 | ITC | SELL | PB | 293.20 | 11:30 | LOSS | #165 pullback-reclaim rule |
| 10:41:12 | PGEL | SELL | PB | 550.80 | 10:40 | LOSS | #165 pullback-reclaim rule |
| 11:10:21 | MAXHEALTH | BUY | PB | 1127.90 | 11:10 | LOSS | #165 pullback-reclaim rule |

## Added under the new rules

| alert time | symbol | side | kind | entry | exit | W/L | cause |
|---|---|---|---|---|---|---|---|
| 10:20:03 | BIOCON | BUY | DBOS | 424.35 | 10:55 | LOSS | reversal exemption (movers gate skipped) |
| 10:20:03 | RADICO | BUY | DBOS | 4398.70 | 11:00 | WIN | reversal exemption (movers gate skipped) |
| 10:20:03 | TVSMOTOR | BUY | DBOS | 4342.90 | 11:40 | WIN | reversal exemption (movers gate skipped) |
| 10:20:03 | ZYDUSLIFE | BUY | DBOS | 1271.10 | 13:50 | WIN | reversal exemption (movers gate skipped) |
| 10:35:03 | POWERGRID | BUY | DBOS | 265.45 | 11:05 | LOSS | reversal exemption (movers gate skipped) |
| 10:45:03 | NAVINFLUOR | BUY | DBOS | 11792.00 | 11:35 | WIN | reversal exemption (movers gate skipped) |
| 10:45:03 | POLYCAB | BUY | DBOS | 7503.50 | 10:55 | LOSS | reversal exemption (movers gate skipped) |
| 10:50:03 | 360ONE | BUY | DBOS | 1253.40 | 12:40 | WIN | reversal exemption (movers gate skipped) |
| 10:55:03 | CROMPTON | BUY | DBOS | 206.00 | 11:30 | WIN | reversal exemption (movers gate skipped) |
| 10:55:03 | INOXWIND | BUY | DBOS | 49.72 | 11:40 | LOSS | reversal exemption (movers gate skipped) |
| 11:00:03 | DRREDDY | BUY | PB | 1377.50 | 11:00 | LOSS | reversal exemption (movers gate skipped) |
| 11:12:00 | PREMIERENE | BUY | RB | 790.35 | 11:30 | LOSS | reversal exemption (movers gate skipped) |

## Notes

- Alert time = observation time (candle close + replay latency); the old
  list's times were the live send times (35–115 s later), so minute-level
  comparisons are exact only for the candle, not the second.
- Outcomes for unchanged entries come from the recorded EOD compare; new
  entries use the same rule (first close through EMA9 after the entry).
- Run-A fidelity gaps (if any) are listed above per kind; RB/CC depend on
  intrabar tick timing approximated by the candle's final price.
- PULLBACK fidelity is measured against a pre-#165 recording: the run
  applies the merged #165 dip-extreme/VWAP rule, so most recorded PBs
  are expected to vanish. The 11 delivered PBs split exactly as #165
  adjudicated — KEI, GODREJPROP, ATHERENERG fire; the other 8 are
  blocked. CF/CO sit on the intrabar path and are not re-timed offline.
- Not re-timed by the replay (intrabar approximation), kept per the recorded entry: APLAPOLLO, VOLTAS.
