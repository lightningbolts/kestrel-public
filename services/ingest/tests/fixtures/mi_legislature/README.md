# Michigan Legislature fixtures (K-111, decision 0161)

Recorded once on 2026-11-26 on the archbox with
`python -m kestrel_ingest.adapters.mi_legislature.record tests/fixtures/mi_legislature <ObjectName> ...`
for the 14 bills in the feed and HB 6489, through `PoliteClient`: the rule 13 User-Agent, at one
request per second (the site's Automated Data Collection Policy). `legislature.mi.gov/robots.txt`
answers 404. The same run checked that a conditional GET of the feed with its own ETag answers
304 with no body. Tests read these files and never call the site (AGENTS.md rule 14).

| File | What it is |
| --- | --- |
| `feed.xml.gz` | `billupdate.xml`, built Wed, 25 Nov 2026 10:58:48 GMT: 14 bills (HB 4135, HB 4961, SB 1126, SB 1218, SB 1225 to SB 1234) |
| `listing-House.html.gz` | The 2025-2026 House introduced-bill listing: 2,489 bills, HB 4001 to HB 6489 |
| `listing-Senate.html.gz` | The 2025-2026 Senate introduced-bill listing: 1,234 bills, SB 1 to SB 1234 |
| `<ObjectName>-general.xml.gz` | GetBillGeneralInfo: the digest title and primary sponsor |
| `<ObjectName>-history.xml.gz` | GetHistoryActionsForBill: every history line |
| `<ObjectName>-documents.xml.gz` | GetDocumentsForBill: every version |
| `<ObjectName>-sponsors.xml.gz` | GetAllSponsorsForBill: every sponsor, one `<root>` each |

Bills of note: HB 4961 of 2025 (enacted as PA 24 of 2025; both chambers' roll call lines; history
lines whose times run backwards), HB 4135 of 2025 (enacted as PA 106 of 2026, almost a year
after the Senate passed it), SB 1218 (three sponsors), and HB 6489 (introduced November 12, 2026,
not in the feed).

Recorded on 2026-11-29 (K-253) with the same tool and client, for the bill files only:
`2025-SB-1`, `2025-SB-42`, and `2026-HB-6376`. The API names a bill under 1000 with a four-digit
number (`2025-SB-0001`, `2025-SIB-0001.pdf`), and GetDocumentsForBill lists HB 6376's introduced
PDF twice, row for row. The feed and listings recorded on 2026-11-26 were kept.

Checked on 2026-11-29 (K-263, decision 0342), not recorded: GetHistoryActionsForBill for HB 4961
answered byte for byte the recorded `2025-HB-4961-history.xml.gz`, twice, with
`Cache-Control: no-cache,no-store` and no ETag. The gap sweep's history hash relies on that.

The site keeps no history, so the earlier states the database tests need are made from these
files inside `tests/fast/test_k111_mi_db.py`, not recorded:

- `feed(built=...)`: the same feed with a later `lastBuildDate`, ETag, and Last-Modified, as the
  next build would carry.
- `listing(chamber, keep)`: a listing cut down to the recorded bills, so a backfill reads only
  what is recorded. The sweep test leaves HB 6489 out of the backfill's listing.
- `hb4135_before()`: HB 4135 with its history up to November 13, 2025 and its first three
  versions, as it stood before the House concurred on September 22, 2026.

## Bill pages (K-478, decision 0530)

`<bill>-page.html.gz`: the bill page `https://legislature.mi.gov/Bills/Bill?ObjectName=<year>-<type>-<nnnn>`
of each bill above (the number padded to four digits, as the site names SB 1 and SB 42), recorded
once on 2026-12-04 from the archbox with the rule 13 User-Agent at one request a second. HB 4135,
HB 4961, SB 1 and HB 6489 list fiscal agency analyses; HB 4961 also lists an LSB compiler note.
