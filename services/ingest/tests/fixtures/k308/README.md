# K-308 fixtures

Recorded once on 2026-11-30 (UTC). No test calls a live source.

`os_rows.json` holds rows of the Open States monthly dump
https://data.openstates.org/postgres/monthly/2026-11-public.pgdump (10,815,768,767 bytes,
SHA-256 `17a77a9d8bce114bb2a0b6859e76938a05a7374cd46f433d8075fe5e9fc82d2c`, last modified
2026-11-01): the K-03 dump itself (decision 0004), downloaded again from its public, keyless
address because this box holds no R2 credentials. The rows were copied out with `pg_restore -a`
into a scratch database built from the matching schema dump
(https://data.openstates.org/postgres/schema/2026-11-schema.pgdump), then written as JSON, so
every value has the dump's own type. The tests insert them with `json_populate_recordset`, as
`fixtures/openstates/os_rows.json` is.

- **New York, 2023-2024:** A 2627 (`ocd-bill/6769829f-...`) and S 1123 (`ocd-bill/27c1d7e5-...`),
  with their actions, sponsorships and `opencivicdata_relatedbill` rows. A 2627 lists S 1123 as
  `companion` twice and A 8656 of 2021-2022 as `prior-session`; S 1123 lists A 2627 as
  `companion` twice and A 8656 and S 8680 of 2021-2022 as `prior-session`. The 2021-2022 session
  row is included so its bills map to a numbering session; its bills are not.
- **Tennessee, 113th General Assembly, First Extraordinary Session (113S1, August 2023):**
  HB 7004 (`ocd-bill/40c5a82c-...`) and SB 7081 (`ocd-bill/43ffb723-...`), companions of each
  other, each listing two primary sponsors, "Lamberth" (Open States resolved him to William
  Lamberth) and "Stevens" (no person: Robert Stevens sat in the House and John Stevens in the
  Senate). The members come from the K-305 people files (`fixtures/k305/people/tn`).
- The jurisdiction rows and the chamber organizations of both states.

What the whole dump holds (counted when recording, not stored here): 385,152
`opencivicdata_relatedbill` rows, of which 280,301 `companion`, 88,232 `prior-session`, 16,575
`replaces` (Massachusetts dockets) and 44 `related` (Texas, 89th Legislature, 2nd Called
Session); no `replaced-by`. Tennessee: 46,929 bills and 22,826 relations, all `companion`,
18,983 of them with Open States' own `related_bill_id`.
