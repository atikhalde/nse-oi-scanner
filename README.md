# Workflow checkout/race fix

## 2026-12-30 — F&O list updated to the 30-Dec-2026 NSE list (224 names)

`fno_universe.csv` is now the NSE equity-derivatives list effective
**30 December 2026**: 224 names (was 217 at the 02-Dec lock). The scan universe
(`fno_sector_map.csv` = F&O + `m16_extra_universe.csv`) moves 352 -> **361 =
224 F&O + 137 extras**; `analysis/m16_verify_universe.py` locks the new numbers
and its `LOCK_DATE` is 2026-12-30. Synthetic-basket membership moves 67 -> 71.

The 30-Dec changes proper (NSE circular NSE/FAOP/77862, 9-Dec-2026; lots in the
29-Dec circular):

| Add effective 30-Dec-2026 | Lot | Already scanned as an extra? |
| --- | --- | --- |
| CUPID | 1,200 | no — new to the scan |
| GROWW | 2,200 | no — new to the scan |
| HBLENGINE | 700 | no — new to the scan |
| LENSKART | 725 | no — new to the scan |
| LLOYDSME | 350 | yes (MET) — extra -> F&O |
| TDPOWERSYS | 800 | no — new to the scan |
| WOCKPHARMA | 225 | yes (PHA) — extra -> F&O |

| Remove effective 30-Dec-2026 | Why |
| --- | --- |
| INOXWIND | Excluded (NSE/FAOP/77091, 23-Oct-2026) after the Dec expiry. Moved to the non-F&O list (`m16_extra_universe.csv`, GREEN) like the other removed names, so it stays scannable as a cash name — formal exemption to the extras' Rs 100 price criterion recorded in `FLOOR_EXEMPTIONS` (`analysis/m16_prune_intraday.py`); ~Rs 49.50 on 29-Dec, while its turnover/range floors pass on the last measurement (Rs 92.6cr/day, 4.27%). |

**POLYCAB is not removed.** Its exclusion was announced on 12-Oct-2026
(NSE/FAOP/76865) and then **withdrawn** on 30-Oct-2026 (NSE/FAOP/77218) after
the NCLAT set aside the NCLT's IBC admission order; Jan-2027 contracts were
restored from 02-Nov-2026. Early-October headlines saying "Polycab exits F&O on
30-Dec" are superseded.

Reconciled in the same update, because the 02-Dec lock had already fallen
behind the circulars (netting to the official 218-name list of 24-Dec, then
218 + 7 - 1 = 224 on 30-Dec):

- In 28-Oct-2026 (missed at the lock): **CUB**, **SYRMA** — the other four
  October names were already moved on 02-Dec.
- In 25-Nov-2026: **ACUTAAS**, **APARINDS**.
- Out 28-Oct-2026: **BAJAJHLDNG**. Out 25-Nov-2026: **IEX**, **IREDA**
  (NSE/FAOP/76497). These stay in the scan as extras (cash names, M16
  only), as does INOXWIND (out 30-Dec) — see the floor caveats in
  `m16_extra_universe.csv`.
- Renamed 23-Oct-2026: **ICICIPRULI -> ICICILIFE** (NSE/CML/76967), same scrip
  and securityId (18652). This is the name the Dec-10 postmortem chased as
  "merged/renamed, no bars": Yahoo serves it under ICICILIFE.NS now. The old
  ticker stays in `m16_dormant_symbols.txt` (the file's own rule: list the OLD
  symbol); ICICILIFE itself is a live, non-dormant F&O name.

Sectors for the names new to the map follow the precedents already in
`fno_sector_map.csv`: CUPID -> FMCG (personal products), GROWW -> CAPMKTS
(broker, like ANGELONE), HBLENGINE / TDPOWERSYS / APARINDS / SYRMA -> CAPGOODS
(electrical equipment / EMS, like ABB and KAYNES), LENSKART -> CONSUMPTION
(specialty eyewear retail), ACUTAAS -> CHEMICALS, CUB -> BANK.

Dhan ids: LLOYDSME (17313), WOCKPHARMA (7506) and ICICILIFE (18652) carried
over. The nine other additions have a blank securityId, following the
ANANDRATHI/ATHERENERG precedent — `live_runner.SID` already treats a blank as
"Yahoo primary, no Dhan fallback" and the bootstrap's Dhan-master refresh
(`dhan_ids.py`) fills `dhan_security_ids.csv` from the instrument master.
No lot sizes are stored in the repo (there is no lot column in any universe
file); the lots above are for reference only.

**Not applied — announced but effective later, do not pre-empt them:**
seven additions from 27-Jan-2027 (announced 28-Dec-2026: Great Eastern
Shipping, Himadri, Meesho, Ola Electric, Thermax, Tata Motors Commercial
Vehicle, Welspun Corp), GODFRYPHLP leaving 27-Jan-2027, and NBCC leaving
24-Feb-2027 (NSE/FAOP/78126). Apply those on their effective dates.

Operational note: run workflow 2 Bootstrap before the next session so the
history cache covers the new names (and ICICILIFE under its new symbol).
Until then a new name simply produces no seeds, which is the existing
behaviour for any name without history.

## 2026-12-10 (later) — every model now recovers a cold cache itself

The transport fixed above was wired but **untimed and unrecoverable**. Real
evidence from the morning of 2026-12-10:

* bootstrap 08:45 IST measures **10–11 minutes** (runs 182–185), but M16 starts
  08:55 — the runner restored ten minutes before the cache was written.
* `history_health` 0/217 made **M6 fail four consecutive ticks** (runs
  2634–2637) on the strict guard; it only recovered when a bootstrap published
  the key (run 2638: guard `failure → success`).

Three changes, all on `main` now:

1. **Bootstrap publishes the cache immediately after the download**, no longer
   behind `label_learn`, the data commit, the universe check and the readiness
   probe. It also **fails the run** when it publishes no key at all (last step,
   so the commit and verification still get their turn), and it starts at
   **08:15 IST** instead of 08:45 — ~30 minutes of slack before the first shift.
2. **`./m16_history_cache.sh seed-if-cold`** is the recovery half of the guard:
   when a live workflow finds no history it fetches the 217 F&O names directly
   (~9 min) instead of starting blind. **M16, M6, M15, M3, M2 and M5 all use it**,
   so the six workflows cannot drift — the behaviour lives in one script.
3. Each live workflow now **warns, seeds, then fails**: the soft `status` check
   and the bounded seed run first, and only the strict `verify` immediately
   before the session can end the day.

Bootstrap run 186 (11:04 IST) published `m16-history-2026-12-10-48479061156`
(24 MB), M16 run 621 seeded 217 names and passed the strict guard, and M6 run
2638 cleared its guard — the transport proven in production, not just in tests.

## 2026-12-10 — nothing could seed: `data/history` had no transport

Symptom: every M16 run started, found all 217 active symbols unhealthy within
minutes, and exited with *"sustained widespread outage; requesting supervised
restart"*. Five session starts burned, zero alerts, zero setups, zero cursors.

Cause: commit `4027bef` (2026-12-09) purged `data/history/*.csv` from git and
added it to `.gitignore` to shrink the workspace snapshot. The only thing that
had ever delivered that history to a runner was `git add data/` inside
`2_bootstrap.yml`, and `git add` **silently skips ignored files** — so bootstrap
reported success while saving nothing (`3c54479` touched only `data/oi_prev.csv`).
Every live checkout therefore began empty:

```
0/217 histories -> 0 seeds -> no sector basket input
                -> "sector board does not match validated current inputs"
                -> entry gate blocks everything -> 217 unhealthy -> outage exit
```

Fix — history now travels out of band, and nothing can silently lose it again:

1. **`m16_history_cache.sh`** is the single definition of the cache keys
   (`save` in bootstrap, `restore` + `verify` in every live workflow, `status`
   for a human). Keys can no longer drift between the two halves.
2. **`2_bootstrap.yml`** saves `data/history` with `actions/cache/save` under
   `m16-history-<date>-<run id>`, and its readiness report now fails the step
   when the CSV count is zero instead of passing quietly.
3. **Every live workflow** (`16`, `6`, `15`, `3`, `4`, `5`) and `1_test.yml`
   restores that cache before anything imports a runner, then runs
   `verify`: **fatal inside the IST session window, a warning off-hours**, so an
   idle tick stays green while a live run refuses to start blind.
4. **`readiness_check`** grew four structural assertions (live workflow guards
   history, live workflow restores the cache, bootstrap saves it, the key carries
   a run id) — the 08:45 bootstrap run now catches a removed transport before the
   market instead of at 09:20.
5. **`test_m16_runner.HistoryTransportTests`** (7 tests) fails if any of that
   wiring is removed, including one that reproduces today's blind checkout.
6. **`m16_tomorrow_readiness.sh`** replays the whole thing offline: phase 1
   proves an empty checkout is refused, phase 2 stages history the way the cache
   delivers it, phase 3 asserts readiness is no longer history-blocked
   (`ready: true`, 352/352 histories, 0 missing baskets).


## Reports and activity files live in `reports/<MODEL>/`

Every end-of-day document is written into its own model's folder, so a model's
history is one directory you can open, zip or archive on its own:

```
reports/
  M1/   paper_test_2026-12-09.xlsx                     (master scanner)
  M2/   paper_test_M2_2026-12-09.xlsx
  M5/   paper_test_M5_2026-12-09.xlsx
  M6/   paper_test_M6_2026-12-09.xlsx                  (sector-flow gate)
        activity_M6_2026-12-09.txt                     summary + full saved audit
  M7/ … M14/  paper_test_M<n>_<date>.xlsx               (archived models)
  M16/  activity_M16_2026-12-09.txt                    full-day review (TXT)
        audit_M16_2026-12-09.pdf                       paginated audit + appendix
        telemetry_M16_2026-12-09_stocks.json.gz        per-candle telemetry
        telemetry_M16_2026-12-09_movers.json.gz
        telemetry_M16_2026-12-09_sectors.json
        movers_tape_2026-12-09.jsonl.gz                five-minute gainers/losers tape
        movers_report_2026-12-09.pdf                   the tape's EOD PDF
        edge_report_2026-12-09.pdf / .json             OI / edge-score tape
```

The rules that keep this honest:

- **One definition.** `report.output_path()` sends a workbook to
  `reports/<MODEL>/`, reading the model from the filename the runners already
  use (`paper_test_M6_…` → `M6`, the unsuffixed `paper_test_…` → `M1`).
  `m6_runner.reports_dir()` and `m16_runner.reports_dir()` return
  `<state dir>/reports/M6|M16`, so a redirected state file (a replay or a test)
  redirects its documents too; the movers/edge modules derive
  `reports/M16/` from their own `ROOT`.
- **Written where it is read.** Every writer creates its folder before writing,
  and each report folder ships a tracked `.gitkeep`, so a fresh CI checkout
  builds the 15:25 workbook without a `mkdir` step. `--replay` /
  `--import-telemetry` readers look in `reports/M16/` first and fall back to
  the older `reports/` and checkout-root copies, so pre-move archives work.
- **Working files stay out of git.** The plain telemetry trail
  (`reports/M16/telemetry_M16_<date>.jsonl`), the plain movers tape and the
  plain `stocks`/`movers` JSON are `.gitignore`d; the committed twins are the
  gzip files and `_sectors.json`, exactly as before.
- **The workflows follow it.** `.github/workflows/6_live_m6.yml` and
  `16_live_m16.yml` stage `reports/M6/…` and `reports/M16/…` with
  `shopt -s nullglob`, so a pattern that matches nothing cannot abort the commit
  step, and the M16 diagnostic artifact uploads `reports/M16/…` too.

`analysis/data/` is unchanged and still holds the raw offline review archives.

## 2026-08-31 (evening) — the real M12/M13/M14 root cause: 15:20 close floor vs Yahoo's 15:10/15:15 data

The morning fix below was necessary but not sufficient: every prev-close path
still required a **final bar ≥ 15:20**, while Yahoo's finalised NSE 5-minute
data ends at **15:10/15:15 for ~99% of symbols** (measured: 08-28 → 73×15:10,
134×15:15, 3×15:25). Exactly those ~3 symbols passed on *every* path — EOD
seed, top-up, self-heal, reseed — so all three models sat in strict no-entry
again while M11 (no floor) kept trading. See `M12_M13_M14_CLOSE_FLOOR_FIX.md`.

Fixes now on main:

1. `CLOSE_BAR_FLOOR = "15:05"` in `seed_prev_context.py` (and the runners'
   EOD seeds use it): a closed session's last bar ≥ 15:05 is the official
   close; a truncated 14:55 snapshot is still rejected.
2. **Local-history-first baselines**: `local_prev_context()` +
   `use_local=True` rebuild any cache from `data/history/*.csv` with zero
   network (verified 210/210 OK in ~10 s). Morning self-heal, in-runner
   post-close reseed and the CLI are all local-first now — no more 210-fetch
   retry storms feeding Yahoo's 429s.
3. **M12/M13 reseed parity**: `12_live_m12.yml` / `13_live_m13.yml` gained
   the same 16:10 IST post-close reseed cron (`40 10 * * 1-5`) and dispatch
   `mode=reseed` that M14 already had.
4. **INSUFFICIENT ≠ failure**: the reseed CLI prints a warning and exits 0
   when it correctly refuses to write a partial cache (this is what red-Xed
   M14's 17:41 UTC run); exit 2 is reserved for a missing model result.
5. **Bootstrap order fixed for real**: `2_bootstrap.yml` commits the
   refreshed `data/history` immediately after the download; `label_learn.py`
   runs after, time-boxed to 30 min and non-fatal. The frozen-history
   lockout cannot recur.
6. **Baselines committed**: `data/m1{2,3,4}_prev_*.json` (2026-08-31, 210
   symbols, OK, local seed) are in the repo so the next session starts clean;
   verified `load_prev("2026-09-01")` → OK/210 for all three models.

Still open (manual): the Dhan token returns **HTTP 401** — every cycle runs on
the Yahoo fallback. Rotate the `DHAN_TOKEN` secret to restore the real-time
primary feed.

## 2026-08-31 — M12/M13/M14 silent-lockout fix

Symptom: M12/M13 workflows ran green every 5 minutes but fired zero entry
alerts; M14 never ran at all. Three stacked causes, three fixes:

1. **M14 had no workflow.** `14_live_m14.yml` now exists (same five-minute
   ticker, tests, state commit, safe push as M12/M13; alert targets fall back
   M14→M13→M11 env chains automatically).
2. **`2. Bootstrap` was cancelled at its 55-min job timeout 8+ days running**
   while `label_learn.py` grinded, so the commit publishing the refreshed
   history never executed and `data/history` stayed frozen at 2026-08-18. The
   workflow now commits the refreshed history **immediately** after the
   download; the slow learners run afterwards, time-boxed and non-fatal.
3. **The EOD prev-close seed could not reach 180/210 symbols** when Yahoo
   lagged the 15:25 IST cycle (Friday 08-28 produced a 3-symbol cache →
   Monday's runners enforced strict no-entry). Each runner's EOD seed now tops
   up from the daily 5-minute history via `seed_prev_context.py`
   (`SEED_PREV_DAILY_TOPUP=0` disables), and every live workflow runs a
   **16:10 IST post-close reseed** (`cron 40 10 * * 1-5`, or dispatch
   `mode=reseed`) that rebuilds the cache from finalised daily data.

Still open (manual): the Dhan token returns **HTTP 401** — every cycle runs on
the Yahoo fallback. Rotate the `DHAN_TOKEN` secret to restore the real-time
primary feed.

## Confirmed behavior

M12 and M13 are now technically working:

- current history is fresh;
- previous context is OK;
- both feed 210 stocks after Dhan 429 -> Yahoo fallback;
- both scanners populate 210 symbol cursors;
- both record candidate decisions.

Today M12 rejected 7/7 candidates on its anti-chase gate. M13 rejected 5/7 on opening breadth and 2/7 on missing S1. Zero trades is therefore a strategy result, not a scanner/feed failure.

## Why scheduled workflow runs still fail

A queued GitHub Actions event checks out the commit SHA captured when the event was created. While it waits, an earlier run of the same model commits its state. The queued run later modifies an old copy of the same state file; `git pull --rebase` conflicts and the commit step fails.

Manual runs often succeed because they start from a newer SHA. Paper-cycle steps pass; scheduled failures occur in the commit step.

## Fix

Every state-writing workflow now checks out the latest `main` when the job actually starts:

```yaml
- uses: actions/checkout@v5
  with:
    ref: main
    fetch-depth: 0
```

They also use one cycle per dispatch and the shared safe rebase/retry push helper.

## Upload

- Upload `workflow_safe_push.sh` to repository root.
- Upload all included `.yml` files to `.github/workflows/`.

## Operational cleanup

1. Cancel pending/queued runs created before the upload.
2. Disable external cron temporarily. Internal repository schedules are already active.
3. Let one clean schedule cycle complete for each model.
4. Re-enable only a market-hours-only backup scheduler if needed.

Do not run internal five-minute schedules and an external full-frequency scheduler simultaneously.
