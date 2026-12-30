# Virginia LIS fixtures (K-116, decision 0233)

Recorded once from LIS on 2026-11-26 with `python -m kestrel_ingest.adapters.va_lis.record`, at
1 request a second with the rule 13 User-Agent. Tests never call LIS (rule 14).

| File | What it is |
| --- | --- |
| `bills-20271.csv.gz` | 2027's BILLS.CSV from `lis.blob.core.windows.net/lisfiles/20271/` (475 bills; ETag `0x8DF4C19624F6D9B`, Last-Modified 2026-11-27 00:00:01 GMT) |
| `history-20271.csv.gz` | 2027's HISTORY.CSV (ETag `0x8DEEDD5E21C3D79`, Last-Modified 2026-07-30 01:00:01 GMT) |
| `bills-20261.csv.gz` | 2026's BILLS.CSV, for HB 201's title and patron |
| `events-<id>-<session>.json.gz` | The public history API's answer for one LegislationID read under one session code |
| `events-98900-20261` | HB 201 (2026): a whole history to the Governor's signature, with deleted rows |
| `events-98950-20261` | HB 247 (2026), recorded on 2026-12-04 for K-477: three Fiscal Impact Statements |
| `events-98700-20271` | HB 68: carried over from 2026, read as 2027 |
| `events-102475-20271`, `102495`, `102510` | SB 842, SB 847, SB 854: 2027 prefiles |
| `events-102499-20271` | A missing id: HTTP 400 with `ResourceNotFound` |
| `events-98900-20271`, `98950-20271` | HB 201 and HB 247 (2026) read under 20271, as the 2027 backfill walk stored them: their 2026 rows, no statements (K-494, recorded 2026-12-04) |
| `events-101300-20261`, `-20271` | HJ 148 (2026), a commending joint resolution: no statements (K-494) |
| `events-102000-20271` | SR 120 (2026), a simple resolution (K-494) |
| `events-102484-20262`, `-20271` | SB 4001 of special session I (LIS code 20262, Open States' 2026S1) (K-494) |
| `negotiate.json` | An anonymous negotiate of the hub `/LegislationEvent/events` |
| `poll-1-200.bin` | The poll after the JSON handshake: `{}` and 0x1E |
| `poll-2-504.bin` | An idle long poll cut by the gateway at 90 seconds |

The hub sent no `ReceiveEvent` out of session, so the tests build that frame around recorded
history rows (the SignalR JSON protocol's invocation, type 1).

LIS rewrites its CSVs and histories in place and keeps no earlier copy, so each "before" state in
`test_k116_va_lis_db.py` is made from a recorded file inside the test: SB 842's history without
its referral, and SB 847's BILLS.CSV row and history without theirs. History ids the backfill
walk reads that were not recorded answer as the recorded missing id did.
