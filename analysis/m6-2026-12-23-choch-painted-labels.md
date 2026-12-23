# M6 CHoCH — painted labels versus the scanner table (2026-12-23)

## Observed evidence

The user-supplied 5-minute MANAPPURAM NSE chart shows an ORB break and the
simultaneous `BUY-REVERSAL3` / `BUY-EX12` labels around the 10:30 bar. This is
chart evidence, not proof that the hosted M6 runner evaluated that bar or sent
a Telegram alert.

The separate M16 state contains `MANAPPURAM:2026-12-23T10:30:00+05:30:106`
(`BUY-REVERSAL3`, observed 10:35:46 IST). Its M16 setup later expired at the
confirmation cutoff; that is not an M6 result and was not changed here.

The earlier reconstructed M6 replay produced a 10:30 code-106 raw row, but the
single-cell table selector retained the earlier same-rank 09:30 SELL-EX5 row
and suppressed the 10:30 seed. That replay was conditional on reconstructed
frames; it did not certify the exact live 23/12 cache or runtime.

## Approved policy change

`m6_runner._choch_painted_seeds()` now supplies the default CHoCH seed set from
`master_scanner.run_symbol`'s `scan_labels` column:

- the primary `scan_code` is used when its name is painted;
- if a result disagrees with its label column, the first painted label with a
  known code is used rather than an unpainted primary;
- simultaneous labels still produce one evaluation per bar, avoiding duplicate
  alerts;
- the existing 90/290 measurement-preview rule remains: eligible before 09:45,
  wiped at and after 09:45;
- results without `scan_labels` retain compatibility with older test doubles;
  production scanner results include the column.

The old `_choch_table_seeds()` gate remains only for an explicit legacy rollback
(`M6_CHOCH_TABLE_SEED=1`). `M6_CHOCH_PAINTED_SEED=0` restores raw per-bar seeding
for diagnosis. With neither variable set, painted labels are the default.

No scanner engine, M16, ledger, entry-gate, or Telegram-delivery logic was
changed.

## Live-workflow follow-up

The M6 workflow's `session window guard` now runs before the cold-history
recovery and offline M6/CHoCH test steps. Previously those steps referenced
`steps.win.outputs.run` before `win` had been created, so they could be skipped.
A regression in `test_m16_runner.py::HistoryTransportTests` checks this ordering
and verifies that both M6 test commands are present. It runs in the shared PR
regression suite.

## Validation

- `python -u test_m6_choch.py` — passed, including a simultaneous-label row
  reaching the mocked CHoCH alert path and the workflow-order regression.
- `python -u test_m6_runner.py` — passed.
- `python -u test_master_scanner.py` — passed, including Pine label parity.
- `python -u test_m16_structure.py` and `python -u test_m16_runner.py` — passed
  (271 M16 runner tests, three skipped).

## Remaining evidence boundary

These are offline tests. They do not establish that the 23/12 hosted M6 run had
the exact live frame/cache, evaluated MANAPPURAM at 10:30, wrote an M6 entry, or
delivered a Telegram message. Those require the live run artifacts or a fresh
bounded live replay; this change does not claim otherwise.
