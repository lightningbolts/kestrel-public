# Utah Legislature fixtures (K-132, decision 0167)

Recorded once on 2026-11-27 (UTC) from le.utah.gov by
`python -m kestrel_ingest.adapters.ut_legislature.record tests/fixtures/ut_legislature 2026GS HB0001 HB0003 HB0005 SB0037 SB0296 HJR001 HR0001 HCR001`,
with the decision 0003 recording User-Agent, honouring robots.txt and its 10-second Crawl-delay.
`manifest.json` gives each file's URL, ETag, Last-Modified, size and SHA-256.

| File | What it is |
| --- | --- |
| `listing.html.gz` | `billlist.jsp?session=2026GS`: all 1,016 numbered bills of the 2026 General Session |
| `HB0001.json.gz` | Public Education Base Budget Amendments: signed; two floor roll calls, voice votes |
| `HB0003.json.gz` | Appropriations Adjustments: numbered and passed both houses on sine die; line item veto |
| `HB0005.json.gz` | A first substitute; signed |
| `SB0037.json.gz` | A committee roll call (4-0-4); the House struck the enacting clause |
| `SB0296.json.gz` | Two committee roll calls, a House floor amendment, Senate concurrence; signed |
| `HJR001.json.gz` | A joint resolution with conference committee votes |
| `HR0001.json.gz` | A simple House resolution |
| `HCR001.json.gz` | A concurrent resolution, signed by the governor |
| `minutes/minutes-<n>.htm.gz` | The committee minutes (`/interim/2026/html/<n>.htm`) of every meeting where these bills had a committee roll call, recorded 2026-12-01 for K-357, with their own `manifest.json` |

The database tests serve each bill as it stood at a time on March 6, 2026, by taking out the
actions and documents dated later (`test_k132_ut_legislature_db.bill_at`). The glen billlist is
not recorded: it needs the Legislature's key, which Kestrel does not hold yet. The glen bodies in
the tests are written by hand and say so.
