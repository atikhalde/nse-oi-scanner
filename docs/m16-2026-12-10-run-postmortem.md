# M16 — 2026-12-10 postmortem: five dead sessions, one missing directory

**Status:** fixed on branch `arena/27406a47-nse-oi-scanner`, verified offline.
**Severity:** total loss of the trading day (0 alerts, 0 setups, 0 cursors).
**Blast radius:** M16 only. The M1/M2/M5/M6/M15 runners that feed off
`data/history` were exposed to the same failure but did not hit their outage
threshold first.

---

## 1. What the shop saw

The M16 log for 2026-12-10 says, five times:

```
M16 history unavailable for 217 symbols
sector board does not match validated current inputs
M16 sustained widespread outage; requesting supervised restart
SystemExit
```

No alert, no setup, no cursor — the engine never reached the decision stage.
It was not "the market had nothing to offer". It was an outage.

## 2. Why

`data/history/*.csv` is the only thing the runner reads to seed a symbol
(`m6_runner.symbol_history`), build the sector board (`m16_sector`), and decide
whether a symbol is alive (`inactive_symbols`). Every live checkout began with
an **empty** `data/history`.

Three facts stacked up:

1. **`4027bef` (2026-12-09)** deleted 406 history CSVs from git *and* added
   `data/history/*.csv` to `.gitignore`. That was deliberate — 160 MB of
   regenerable CSVs is what had been blowing the workspace snapshot cap.
2. **The only delivery mechanism was `git add data/`** inside `2_bootstrap.yml`.
   `git add` **silently skips ignored files**. Bootstrap therefore reported
   "success" every morning while committing nothing. The one bootstrap commit
   since the purge (`3c54479`) contains only `data/oi_prev.csv`.
3. **Nothing failed loudly.** `history_health` 0/217 was recorded *inside*
   `state16.json`, which is committed at the end of the run — after the run has
   already exited. The first signal a human sees is a red run, and the red run
   only says "sustained widespread outage".

So the purge (correct) and the bootstrap (unchanged) formed a silent contract
breach: the file that made the workspace small also made every runner blind.

### Why it took five restarts to notice

`M16_UNHEALTHY_EXIT_SECONDS` (300 s) triggers a supervised restart when a
majority of symbols are unhealthy. Each restart re-read the same empty
directory, so the model did exactly what it was told: try, detect a widespread
outage, refuse to trade blind, exit. That behaviour is correct. The bug was
that the pre-flight check believed an empty checkout was fine.

### Independent second defect: the mirror bot is 404

`M16_BOT_TOKEN_2` / `M16_CHAT_ID_2` are configured, so every document is sent
twice. On 2026-12-10 the primary succeeded (`eb62aad9…` → `sent`) and the mirror
`404`'d every time (`639d4a2f…` → `failed`). `deliver_targets` records that in
`eod_deliveries`, `finish()` therefore left `eod_done` false, and the retry cron
kept retrying a destination that cannot exist. The only trace was a `TG_FAIL`
line inside the run log.

A wrong `chat_id` answers `404 chat not found`; a bot that was never added to
the chat answers `403`. Either way the fix is on the secrets side — re-check the
bot's membership in the mirror chat, or unset both mirror secrets so the system
stops advertising a delivery path it does not have.

---

## 3. The fix

History now travels **out of band, with a named owner and a guard on both ends**.

| Layer | Before | After |
|---|---|---|
| Transport | `git add data/` (silently skipped) | `actions/cache/save@v4` in bootstrap, `actions/cache/restore@v4` in every live workflow |
| Key definition | n/a | one script, `m16_history_cache.sh` — bootstrap and live jobs can no longer drift |
| Pre-flight | none | `./m16_history_cache.sh verify` before any runner import, **fatal 08:50–15:45 IST**, soft outside |
| Save guard | none | bootstrap `save` hard-errors on zero files; `status` re-checks coverage against `fno_universe.csv` |
| Structural | none | `readiness_check()` reports workflow issues if the transport or the guard is deleted |
| Regression | none | `test_m16_runner.HistoryTransportTests` (7 tests) |
| Rehearsal | none | `m16_tomorrow_readiness.sh` — three-phase offline replay |
| Delivery | silent `failed` ledger | `::warning title=M16 mirror Telegram unreachable::`, once per state |

Details worth remembering:

* **The cache key carries `github.run_id`.** `actions/cache/save` refuses to
  overwrite an existing key, so a static key can be written exactly once and
  would then freeze at the first day's history. `m16-history-<date>-<run_id>`
  with `restore-keys: m16-history-` always saves fresh and always restores the
  newest.
* **`verify` is time-aware on purpose.** An idle off-hours dispatch must not go
  red (it never trades), but a live shift must not start blind. That single
  branch is the difference between a useful guard and an alarm nobody reads.
* **Bootstrap keeps `git add data/ learn/`** for everything else it produces
  (`oi_prev.csv`, learnt models) and the step now carries a comment saying
  history is intentionally *not* in that commit.
* **A file count is not coverage.** `status` compares the CSV names against
  `fno_universe.csv` (217 symbols); a checkout with 216 files is still blind for
  the missing name and is refused.
* **The mirror warning does not touch the ledgers.** It reads them, prints once
  per state (`delivery_alerts`), and never resends, so a dead chat cannot turn
  into a message storm.

---

## 4. Verification performed

```
./m16_tomorrow_readiness.sh
  phase 1  fresh checkout      -> ready=false, missing_history=217, guard exit 1
  phase 2  352 CSVs staged     -> coverage 217/217, guard passes
  phase 3  readiness           -> ready=true, history_ok 352/352,
                                  sector baskets missing 0, empty baskets 0,
                                  state rollover 2026-12-09 -> 2026-12-10
  result   PASS
```

* `./m16_regressions.sh --quiet` — **491 tests OK (skipped=3)**.
* Standalone `test_master_scanner`, `test_trader`, `test_telegram_bot`,
  `test_fast_feed`, `test_m15_runner`, `test_m15_data_feed`, `test_m6_runner`
  — all exit 0.
* Every workflow YAML parses; every live workflow loads the cache **before**
  `setup-python`, i.e. before any module that reads `HIST` is imported.

## 4b. Follow-up: the transport was wired but untimed (same day)

Testing the fix against the live system, not just the mocks, exposed three
defects that would have repeated the loss on the next morning:

| Defect | Evidence | Fix |
|---|---|---|
| Save sat at the end of bootstrap | 08:45 start + 11 min = 08:56; M16 restores at 08:55 | publish immediately after the download |
| Bootstrap fired too late | 4 runs measured 10–11 min | cron 08:45 → **08:15 IST** (~30 min slack) |
| A cold cache was fatal | M6 failed runs 2634–2637 on the guard | `m16_history_cache.sh seed-if-cold` in all six live workflows |

The guard now reads **warn → seed → fail**: a cold cache costs ~9 minutes, and
a genuinely unavailable history still ends the day loudly. The seed is one
subcommand used by six workflows, not six copies.

Proof in production on 2026-12-10: bootstrap 186 published
`m16-history-2026-12-10-48479061156` (24 MB); M16 run 621 self-healed 217 names
and passed the strict guard; M6 run 2638 flipped its guard from `failure` to
`success` on the same cache.

## 4c. Follow-up: the guard itself was the next outage

`m16_history_cache.sh status` counted all 217 rows of `fno_universe.csv` and
failed on any absent one. But `ICICIPRULI` can never be written — its Yahoo
series ended years ago — so every morning reported **"216 present, 1 missing"**
and every live workflow refused to start. The second guard bug in two days, and
the same shape as the first: a check that fails the system it protects.

The exemption needed care, and the first attempt was wrong:

| Attempt | Result |
|---|---|
| absent ⇒ dormant | excused a deleted **RELIANCE** — would have run blind on a live bank |
| reuse `m16_sector.dormant_members()` | always empty here: that rule compares series that *have* bars, and every file shares one last session |
| **curated list + cache evidence** | correct in both directions |

`ICICIPRULI` is now listed in `m16_dormant_symbols.txt` with a date and a reason.
A name is excused only when (a) that list names it, or (b) its CSV exists but
trails the freshest series by more than a week — the same premise
`inactive_symbols()` uses to stop polling it. If *every* series is stale, nothing
is excused. `m16_tomorrow_readiness.sh` gained **phase 2b**, which reproduces the
real morning (retired name absent) and asserts a deleted live name still stops
the run.

## 5. What remains manual

1. **Rotate or unset the mirror secrets** (`M16_BOT_TOKEN_2`, `M16_CHAT_ID_2`).
   The code now shouts about it; only a human can fix it.
2. **First bootstrap after this merge must be run with `data/history` restored
   locally** so it seeds the cache with a full set. The 08:45 run does this on
   its own (it downloads before it saves); the `verify` guard will tell you
   immediately if it did not.
3. **`data/history` stays git-ignored.** Do not "solve" this again with
   `git add -f`; that restores the 160 MB snapshot that broke the workspace.

## 6. Standing rules that came out of this

* A workflow's green tick means the *steps* ran. It does not mean data moved.
  Any step whose purpose is to move data must assert that it moved.
* Anything that is `git`-ignored cannot be delivered by `git`. If a runner
  needs it, its transport must be explicit, keyed, and guarded at both ends.
* A configured-but-broken channel is worse than an absent one. Surface it or
  remove it — never let it sit at `failed` in a ledger.
