# North Dakota API fixtures (K-144, decision 0157)

Recorded once on 2026-11-27 on the archbox with
`python -m kestrel_ingest.adapters.nd_legis.record <dir>` from the Legislative Council's keyless
JSON API (`https://ndlegis.gov/api/...`), with the rule 13 User-Agent at 1 request per second.
`robots.txt` allows `/api/`. Tests read these files and never call the site (AGENTS.md rule 14).

The whole `bills.json` (7.8 MB) and `roll_call.json` (10.7 MB) are over the 1 MB file limit, so
the committed files were cut from the recording with
`python -m kestrel_ingest.adapters.nd_legis.trim <dir> tests/fixtures/nd_legis 1001 1003 1104 1160 1540 1628 2008 2405 3001`.
The trim keeps each file's own top-level fields, the nine bills as recorded, and the 25 roll calls
that those bills' actions link or that name them. Nothing else is changed.

| File | What it is |
| --- | --- |
| `assemblies.json.gz` | Every assembly from the 62nd; the newest is `69-2025` |
| `bills.json.gz` | Nine measures of the 69th assembly (2025-26) |
| `roll_call.json.gz` | Their 25 roll calls, with each member's vote |
| `headers.json` | Each file's URL and `Last-Modified` (the host sends no ETag) |

| Bill | Why it is here |
| --- | --- |
| HB 1001 | Enacted after the House concurred in Senate amendments; three roll calls |
| HB 1003 | Signed with an item veto; a floor vote on a committee report |
| HB 1104 | Withdrawn in committee |
| HB 1160 | A reconsideration |
| HB 1540 | Vetoed, the veto sustained, then filed with the Secretary of State |
| HB 1628 | The September 2026 special session, numbered in the same assembly |
| SB 2008 | Failed on the Senate floor |
| SB 2405 | A special session bill that passed the Senate and failed in the House |
| HCR 3001 | A concurrent resolution that failed in the second chamber |

The change-detection tests make the earlier state from these files: HB 1001 cut back to its
Senate passage (its last roll call taken out), and SB 2008 not yet filed.
