# M16 × chart-verdict deep analysis — 17 Dec 2026 session

Scope: every symbol you charted, root-caused against §14 records (signal_audit labels,
setups, events, audit_bars) + movers telemetry. No code changed — fix options in §7 need
your approval first.

## 0. Chart inventory (corrections)

15 chart images → 13 symbols. Two image↔symbol mappings from the triage notes were wrong;
re-verified by opening every image:

| image | symbol | your verdict |
|---|---|---|
| 161858 | BHEL | false — "no BOS on original signal at 09:40, just seed signal" |
| 162305 | POWERINDIA | false — "no BOS, no BUY-EX17 on chart 09:35" |
| 163040 | BANKINDIA | false — "no BOS, no BUY-EX11 on the chart" |
| (image not in uploads) | GODREJCP | false — "no SELL-EX3 on the chart" |
| 182419 | MAXHEALTH | timing — "Should have fire 10:00 on BOS breakout" |
| 182543 | SUPREMEIND | timing — "Should have fire signal at 09:50 / late alert" |
| 191829 + 191619 | COROMANDEL (×2) | miss — "Why missed at 10:00" |
| **192800** | **ZYDUSLIFE** | **miss — "Why missed at 10:15" (not triaged in first pass)** |
| **184905** | **APLAPOLLO** | **timing — "Should have at 10:35 on BOS breakout" (not triaged in first pass)** |
| 182953 + 184712 | MCX (×2) | Perfect |
| 182811 | SHRIRAMFIN | Perfect |
| 184022 + 184414 | TRENT (×2) | Perfect |
| 183749 | ABB | Hold |

## 1. The two engines (why your chart and M16 disagree at all)

**Labels.** M16 does not read your chart — it re-computes it. `master_scanner.py` is an
explicit *"line-by-line faithful conversion"* of the same TradingView Pine
**"MASTER SECTOR BATCH SCANNER (Intraday Strength Meter v6.3)"** that draws the labels on
your charts (the "1 MASTER SECTOR BATCH SCANNER" study). M16 runs it with **every EX
toggle enabled** (`scanner.Params()` defaults: `enable_buy_ex17=True`, …) on **Yahoo 5m
bars** (`m16_feed` provider=`yahoo`, 1500-bar warm-up). The port's own docstring states a
**100% match with the chart requires identical input bars**. Your chart runs the Pine
original on **broker bars**. Different OHLC at threshold candles → the condition flips →
a label appears on one side only, or on a different candle.

Label divergence today: **7 of 13 symbols** — POWERINDIA (M16 BUY-EX17@09:35, chart:
none), BANKINDIA (BUY-EX11@09:35, chart: none), GODREJCP (SELL-EX3@09:45, chart: none),
SUPREMEIND (M16 SELL-EX2@09:30 vs chart SELL-EX1@09:50), MAXHEALTH (M16 BUY-EX12@09:45 vs
chart BUY-EX10/REV3@09:25–30), ABB (M16 BUY-EX17@09:30 vs chart BUY-EX6/EX11), ZYDUSLIFE
(M16 BUY-REVERSAL3@10:10 vs chart REV3@~09:50). Matches: BHEL, MCX, SHRIRAMFIN, TRENT.

**BUY-EX17 never appears on any of the 15 chart images**, yet M16 emitted it 3×
(POWERINDIA 09:35, COROMANDEL 10:00, plus blocked BANKBARODA/WIPRO/TATACONSUM rows).
Either your indicator's EX17 toggle is off, or its extra gates (c22-fail + close above
day-high + VWAP-bullish + PDH/entry) never held on broker data. Check that toggle.

**BOS.** M16's BOS is not your SMC structure. It is *"first close beyond the prior swing
extreme"* where the swing = the extreme of the **last ≤20 same-day candles**
(`SWING_LOOKBACK=20`, session-to-date only — no PDH/multi-day structure, no SMC
confirmation), via three paths: `SWING_BOS` (close breaks the session extreme freshly),
`direct_original_bos` (the label candle itself closed beyond its own prior extreme, with a
retrospective rally→pullback reconstruction), and `arm_swing_watch`/`watch_swing_bos`
(level stays under watch until the first fresh close beyond — TRENT's path). Your chart's
BOS/CHoCH comes from the Smart Money Concepts study — different levels, different times.

When M16's session extreme ≈ your structure level, you get **Perfect** (MCX 4005 = 09:15
high, chart's first BOS same level ~09:50; SHRIRAMFIN 871 = 09:15 low; TRENT 3185.80 =
09:25 high, watch fired 10:10 close 3190, chart ORB/BOS ~10:10–10:15). When they differ,
you get the false/timing verdicts.

## 2. The four "false" alerts — individually

**BHEL (label ✓, BOS ✗).** Chart shows BUY-EX (~09:35) — you're right that it's "just the
seed". M16: bos = 454.35 (09:25 session high), label-candle close 457.05 = first close
beyond → DBOS observed 09:40:11 (movers #8/20 pass, sector CAPGOODS 86.61 stale/unknown =
advisory only). Your SMC never printed a bullish BOS there (its break tags come ~09:55+,
bearish CHoCH 10:45). → valid per M16's rule, no chart counterpart by construction.

**POWERINDIA (label ✗, BOS ✗).** M16 seeded BUY-EX17@09:35 (Yahoo) — the chart has no
BUY-EX17 (never appears on any image). BOS: M16 broke 32400 (09:25 high) with the 09:35
close 32435 (+0.11%); the chart never prints a bullish structure break at all — price
faded all day from the ~32545 open run, chart's teal levels are bearish. Alert valid per
M16 rules; label + level both absent on chart.

**BANKINDIA (label ✗, BOS ✗).** No BUY-EX11 on chart. M16's first break: bos 166.37
(09:25 high) cleared by the 09:35 close **166.40 — by 3 paise**; second DBOS 10:16 (bos
166.90 = 10:05 high, close 167.26). Chart shows neither (its structural highs differ; the
only BOS tag is bearish ~165.20 at ~12:00). The 3-paise break shows how shallow the
session-swing rule can go.

**GODREJCP (label ✗).** Recorded verdict: no SELL-EX3 on chart (image not in uploads).
M16: SWING_BOS — first close below the session low 883.10 (09:35 low) = 09:45 close
882.85 (0.25 beyond) → DBOS 09:50:50 delivered. Your chart's first bearish event is the
ORB break ~09:55. Shallow session-extreme break, label absent.

## 3. The two hard misses = movers gate at emit (COROMANDEL, ZYDUSLIFE)

The movers gate (`emit()` in m16_model): *an entry is delivered only if the stock is on
the NSE top-20 gainers (BUY) / losers (SELL) list at that moment*; blocked entries are
recorded for audit but **never enter the outbox and are deliberately never re-queued**
(code comment: "no delayed re-queue later"). On 17/12 it suppressed **220 of 293 recorded
events** — by far the dominant filter (the early SELL flood 09:45–10:00 is most of it).

**COROMANDEL — detected at exactly 10:00, killed by the gate.** M16's BUY-EX17@10:00 →
SWING_BOS bos 2060.30 (09:55 high) → close 2073.00 first beyond → DBOS observed 10:05:47
(47 s, fresh) — the same candle your chart's "Break" marks. Gate: `block, on_list=false,
"not on the gainers list (NSE, 20 rows)"`. Telemetry: at 10:05 COROMANDEL was **+0.83%
vs the #20 cutoff 0.94%** (rank ~22–25) — first made the list at **10:30 (#16)**. The
sector block on the event (CHEMICALS 12.79) was advisory context, **not** the cause. The
later RB (10:36, on-list #16) went out and lost. → the gate did what it's designed to do;
the signal simply wasn't a gainer leader at 10:05, and by 10:30 the 120 s freshness window
(closed 10:05 +120 s = 10:07) was long dead.

**ZYDUSLIFE — detected at exactly 10:15, killed by a STALE list snapshot.** BUY-REVERSAL3
@10:10 armed the watch (close 1262.00 just under bos 1263.70 = 09:15 high) → 10:15 close
1271.10 → DBOS observed 10:21:40 (age 100 s, fresh) — your expected candle. Gate read a
cache from **10:16:47 (315 s old)** → not on list → suppressed. But the **10:20 snapshot
had ZYDUSLIFE at #17 (+1.29%)** — it *was* on the list at emit time; the next cache
refresh landed seconds after the emit. → pure stale-cache timing artifact; the symbol
qualified under the unchanged rule.

## 4. The timing trio

**MAXHEALTH — fired EARLY vs your structure (and won).** M16 SWING_BOS on the 09:20
session high **1116.70** → 09:45 close 1117.90 → alert 09:50:34 (delivered, +35 WIN).
Your structure's level (~1120, the 09:50 swing; chart's BOS dashed line) broke
~10:00–10:05 → your expected 10:00. Different swing extreme → 10-min-earlier alert on a
shallower level. (Label also differs: M16 BUY-EX12@09:45 vs chart BUY-EX10/REV3.)

**SUPREMEIND — 22 min late vs your 09:50.** M16 label SELL-EX2@09:30 (chart has
SELL-EX1@09:50 — different label/time). Sequence: down-rally → the extreme only froze when
the pullback began (10:00), at the 09:55 low **2928** → fib pullback 10:00–10:10 → first
close below 2928 at 10:15 (2919.90) → running break intrabar 10:17:09, CC 10:20:21
(the re-queued double). Your 09:50 = the chart's ORB/SMC break ~09:55 at ~2945–2955.
M16's deeper frozen level + mandatory pullback = the delay. Both entries lost.

**APLAPOLLO — your 10:35 breakout was real; M16's live sampler missed the touch.**
Label BUY-EX@10:15 (chart shows BUY-EX ✓), armed 10:26:20, bos **1645.90 = the 10:15 high
— the same level your structure broke**. The **10:35 candle crossed it (high 1647.00)** —
your expected alert — but the running-break trigger reads the forming candle's *current
price* each live cycle, and no cycle observed price above 1645.90 during that candle
(spike-and-fade: close 1644.10; cycles did run — COROMANDEL's RB was caught 10:36:17 in
the same window). Next sustained cross → RB 10:58:04 delivered → the 10:55 candle closed
1645.50 < bos → CLOSE_FAILED 11:01:49 → loss. Root cause: sampling granularity vs a brief
wick-level touch (not semantics — the level was right).

## 5. Perfect / Hold sanity check

- **MCX** ✓ — DBOS 09:50:42 breaking 4005 (09:15 high); chart's first BOS tag same
  level/time. (Trade lost 0.43% — "Perfect" = alert correctness.) Side note: MCX's 10:05
  pullback re-entry was movers-blocked (+0.9% vs cutoff 0.94% — a near miss you didn't
  flag).
- **SHRIRAMFIN** ✓ — DBOS 09:51:05 breaking 871 (09:15 low, close 870.85); chart
  SELL-EX + structure agree. (Lost 0.66%.)
- **TRENT** ✓ — label close 3184.90 fell 0.90 short of 3185.80 → watch kept the level →
  10:10 close 3190 → alert 10:16:44 (+164 s, the #164 class); chart ORB/BOS
  ~10:10–10:15. (Won 1.05%.)
- **ABB "Hold"** — RB 10:03:13 crossing 7740 (09:45 high) mid-candle: matches your
  chart's ~10:00 push through ~7750/R2. CC re-queued 10:05:49 (that's one of the 5
  mirror-secret doubles). Label differs (M16 BUY-EX17 vs chart BUY-EX6/EX11). Mechanically
  the alert lined up with your structure; verdict left as you wrote it.

## 6. Cross-cutting numbers (17/12)

- 13 symbols: **4 false · 5 timing/miss · 3 perfect · 1 hold**.
- Label divergence 7/13 (all 4 false verdicts involve it).
- Movers gate at emit: **220/293 events suppressed**; caused 2 of the 5 miss complaints
  (COROMANDEL genuinely outside by 0.11 pp; ZYDUSLIFE qualified but read a 315 s-stale
  list).
- RB live-sampling miss: 1 (APLAPOLLO 10:35).
- Level/sequence differences (not bugs): MAXHEALTH early, SUPREMEIND late.

## 7. Fix options — none implemented, your call

1. **Refresh-before-gate** (fixes the ZYDUSLIFE class): before suppressing/allowing a
   *candidate entry*, if the cached movers snapshot is older than ~90–120 s, refetch once.
   Same top-20 rule, fresher data — **no rule loosening**. Would have delivered ZYDUSLIFE
   at ~10:21–10:22 (age ≤120 s). Does not help COROMANDEL-class (genuinely outside at
   fire time).
2. **Widen the movers rule** (rank ≤25 / cutoff margin) — would have caught COROMANDEL
   (+0.83% vs 0.94%). This **loosens a quality gate** → against your "no loosening, don't
   want more false signals" stance unless you explicitly override. Also: even then, the
   10:05→10:30 list delay means only a late "(not an entry)" note, not a timely alert.
3. **Running-break sampling** (fixes the APLAPOLLO class): test the running break against
   the forming candle's high (BUY) / low (SELL) instead of the current price, so a
   10:35-style touch fires. Trade-off: more wick-touch RBs → more close-failed risk
   updates; your pullback-reclaim precedent ("wick alone never fires") suggests you may
   not want this — needs an explicit ruling.
4. **Label parity** (the structural gap): (a) parity harness — replay a recorded
   broker-day through `master_scanner` and diff against your chart's labels (diagnostic
   only); (b) feed M16 the broker's bars instead of Yahoo (large lift); (c) check the
   **EX17 toggle** on your chart indicator — if it's off, M16's EX17 labels can never
   match. None loosens any rule.
5. **Minimum-break margin** for SWING_BOS (e.g., ≥0.1% beyond the extreme) would kill the
   BANKINDIA-class 3-paise break — a **tightening** (fewer, stronger signals) but changes
   shipped behavior → needs your explicit go.

Already pending from earlier (unchanged): mirror secret `M16_BOT_TOKEN_2`/`M16_CHAT_ID_2`
(404 → root of the 5 double-alerts, incl. COROMANDEL 10:40, SUPREMEIND 10:20, ABB 10:05),
and optional re-queue hardening.
