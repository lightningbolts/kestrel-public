# 0521 Fiscal note links from ten more bill adapters

- Date: 2026-12-04
- Task: K-468

## Context

Decision 0517 (K-464) gave `BillSnapshot` a `fiscal_links` field that the normalizer writes as link-only `core.fiscal_note_packages` rows, and read Maryland's and New Jersey's notes. The coordinator asked to work down the legislatures with the most current-session bills and no fiscal notes until each has a source or a stated reason it has none. Production on 2026-12-04, before this change:

| Legislature | Session | Bills | With a fiscal note |
| --- | --- | ---: | ---: |
| Pennsylvania | 2025-2026 | 5,291 | 0 |
| Iowa | 2025-2026 | 4,231 | 0 |
| Missouri | 2026 | 3,173 | 0 |
| Louisiana | 2026 | 2,616 | 0 |
| Nebraska | 109 | 1,847 | 0 |
| Kentucky | 2026RS | 1,737 | 0 |
| Kansas | 2025-2026 | 1,483 | 0 |
| Delaware | 153 | 1,299 | 0 |
| Idaho | 2026 | 817 | 0 |
| New Mexico | 2026 | 812 | 0 |

A survey of the recorded fixtures showed that ten adapters already fetch a payload that links each bill's official fiscal note, and read past it.

## Decision

1. **Ten offices, link only** (decision 0301's link-only tier; nothing more is fetched, and no note is parsed):

   | Legislature | Office (`source`) | Where the adapter already reads it | Key |
   | --- | --- | --- | --- |
   | Pennsylvania | House and Senate Appropriations Committees (`pa-approp`; the panel names the General Assembly) | Bill History XML `<supportingDocuments>`, per printer's number | `2025-2026/FN/HB0017P0002` |
   | Iowa | Legislative Services Agency (`ia-lsa`) | bill history page, "Fiscal note" action rows | `91/FN/1616835` |
   | Louisiana | Legislative Fiscal Office (`la-lfo`) | BillInfo "Notes" menu (and its full list when cut short), labels starting "Fiscal Note" | `26RS/1473014` |
   | Nebraska | Legislative Fiscal Office (`ne-lfo`) | view_bill page, `view_fiscal.php` link | `109/63128` |
   | Kentucky | Legislative Research Commission (`ky-lrc`) | bill page "Fiscal Impact Statement(s)" rows, including substitutes and amendments | `26RS/hb1/HCS1FN` |
   | Kansas | Division of the Budget (`ks-dob`) | bill_status JSON `versions[].associated_documents.fiscal_note` | `b2025_26/fisc_note_hb2760_00_0000` |
   | Delaware | Controller General (`de-cg`) | BillDetail fiscal note row with a PDF (F/N and F/I), bill and substitutes | `153/648028` |
   | Idaho | Statement of Purpose / Fiscal Note (`id-sop`) | bill page SOP link | `2026/H0589SOP` |
   | New Mexico | Legislative Finance Committee (`nm-lfc`) | bill page Fiscal Impact Report link (not agency analyses) | `26 Regular/HB0153` |
   | Missouri | Oversight Division (`mo-oversight`) | House bill XML `<FiscalNote>` entries, one per version | `2026/4920H.02I.ORG` |

2. **One fill for every adapter.** The adapters reread a bill only when it changes, so `python -m kestrel_ingest.fiscal.link_fill <adapter>` reads the payloads stored last for the adapter's bills from the raw store (rule 3: no request), and writes their links through `commit.write_fiscal_links` as a `backfill` run (rule 5: no events). A second run writes nothing. Each adapter registers a `READER` in its `fiscal.py`. Maryland keeps its own `--fill-fiscal` from decision 0517.
3. **Hashes.** As in decision 0517, the field enters a bill's hash only when it is not empty. Bills with notes hash differently on their next live read, and their `changed_at` moves; no event is written for a note.
4. **The panel** lists the ten offices in `FISCAL_READ`, so a bill with no note says the office has not published one once the adapter has run.
5. **Every jurisdiction.** The owner set the goal on 2026-12-04: fiscal notes and testimony for every jurisdiction (50 states, D.C., Puerto Rico, Congress). Each row's evidence (URL checked, robots.txt, whether the adapter already fetches the link) is in `docs/reviews/2026-12-04-fiscal-testimony-sources.md`. Testimony follows decision 0522: raw pages to R2, organizations by name and individuals as counts. "Queued" names the task group in point 6.

   | Jurisdiction | Fiscal source | Testimony source | Status (fiscal / testimony) |
   | --- | --- | --- | --- |
   | Alabama | LSA fiscal notes, keyless `alaleg.gov/api/fiscal-notes/{session}` | none published | queued F3 / no public source |
   | Alaska | note PDFs under `/PDF/`, which robots now disallows | bill documents (no position) | link only F6 / queued T5 |
   | Arizona | JLBC notes on azleg.gov | `apps.azleg.gov` robots `Disallow: /` | queued F5 / blocked |
   | Arkansas | BLR fiscal impact statements | none published | queued F3 / no public source |
   | California | committee analyses (fiscal) on leginfo | committee analyses list support and opposition | queued F3 / queued T4 |
   | Colorado | Legislative Council notes (downloads robots-blocked) | testimony summary HTML linked from bill page | link only F6 / queued T4 |
   | Connecticut | OFA notes, FTP `/2025/fn/pdf/` | FTP `/2025/tmy/<committee>/`, file names carry org and position | queued F2 / queued T2 |
   | Delaware | Controller General (bill pages) | committee minutes PDFs | built K-468 / queued T3 |
   | District of Columbia | OCFO fiscal impact listing; no D.C. bill adapter yet | LIMS robots `Disallow: /` | needs a D.C. adapter first / blocked |
   | Florida | Senate and House bill analyses | appearance records are scanned handwriting with home addresses | queued F3 / blocked |
   | Georgia | OPB fiscal notes | none published | queued F3 / no public source |
   | Hawaii | none published (decision 0301 tier C) | measure page testimony links | no public source / queued T4 |
   | Idaho | Statement of Purpose / Fiscal Note | committee minutes PDFs | built K-468 / queued T3 |
   | Illinois | fiscal note text inside the BillStatus XML the adapter reads | witness slips JSON in hearing pages, counts per position | queued F2 / queued T2 |
   | Indiana | LSA fiscal notes | none found (API needs a key: not signed up) | queued F3 / no public source |
   | Iowa | LSA (bill history) | lobbyist declarations, For/Against per client (not hearing testimony) | built K-468 / owner call, see point 7 |
   | Kansas | Division of the Budget (bulk JSON) | keyless `api/v1/testimony/`, org and position | built K-468 / queued T1 |
   | Kentucky | LRC (bill pages) | uploaded testimony files only | built K-468 / queued T5 |
   | Louisiana | LFO (bill pages) | witness cards not posted | built K-468 / no public source |
   | Maine | OFPR | keyless testimony JSON, organization per bill | built / queued T4 |
   | Maryland | DLS (bill pages) | witness lists per heard bill | built K-464 / queued T4 |
   | Massachusetts | committee amounts on budget bills only | none published | queued F5 (sparse) / no public source |
   | Michigan | HFA and SFA analyses on the bill page | House committee testimony | queued F2 / queued T4 |
   | Minnesota | fiscal notes behind a bot wall (decision 0301) | committee documents (no position) | link only F6 / queued T5 |
   | Mississippi | none published (tier C) | none published | no public source / no public source |
   | Missouri | House Oversight (built); Senate notes behind a per-bill handler | House witness forms in the stored XML; Senate witness report PDF | House built K-468, Senate queued F5 / queued T3 |
   | Montana | scanned PDFs (decision 0301) | none found for session committees | link only F6 / no public source |
   | Nebraska | Fiscal Office (bill pages) | committee statement PDF, Proponents/Opponents/Neutral with organization | built K-468 / queued T3 |
   | Nevada | fiscal notes on NELIS | exhibit titles only | queued F5 / queued T4 |
   | New Hampshire | note inside the `-FN` bill text | House sign-in counts; Senate none online | queued F4 / queued T5 |
   | New Jersey | OLS (text database) | none published | built K-464 / no public source |
   | New Mexico | LFC (bill pages) | none published | built K-468 / no public source |
   | New York | none: memo "NO LFIN" (tier C) | hearings by topic, not per bill | no public source / no public source |
   | North Carolina | link in the stored bill payload | minutes are paper volumes | queued F1 / no public source |
   | North Dakota | fiscal note forms | testimony table, URL in the stored API JSON | queued F4 / queued T1 |
   | Ohio | LSC notes | SOLAR `meetings/<id>/testimony/`, org and stance | queued F2 / queued T1 |
   | Oklahoma | robots `Disallow: /` | robots `Disallow: /` | blocked / blocked |
   | Oregon | keyless OData `MeasureAnalysisDocuments` | OData `CommitteePublicTestimonies`, org and position | queued F4 / queued T1 |
   | Pennsylvania | Appropriations Committees | committee documents (no position) | built K-468 / queued T5 |
   | Puerto Rico | OPAL note named in SUTRA; files robots-blocked | none published | link only F6 / no public source |
   | Rhode Island | none per bill (tier C) | listing pages name submitters; PDFs robots-blocked | no public source / queued T5 |
   | South Carolina | link in the stored status report and `fiscalimpact.php` | only ad hoc handouts | queued F1 / no public source |
   | South Dakota | keyless API | minutes with Proponents/Opponents lines | queued F4 / queued T3 |
   | Tennessee | robots `Disallow: /` | robots `Disallow: /` | blocked / blocked |
   | Texas | LBB | witness lists over FTP | built / built K-469 |
   | Utah | LFA | minutes name organizations (no position) | built / queued T4 |
   | Vermont | JFO | JSON "Representing" (no position) | queued F4 / queued T4 |
   | Virginia | link in the stored bill payload | House public comments (counts) | queued F1 / queued T5 |
   | Washington | OFM | sign-in data waits on records requests (decision 0113) | built / blocked until the requests return |
   | West Virginia | listing allowed, notes under a disallowed path | none published | link only F6 / no public source |
   | Wisconsin | link in the stored bill payload | ROCP appearances For/Against/Info, stored by the adapter | queued F1 / queued T2 |
   | Wyoming | LSO | none for session committees | built / no public source |
   | Congress | CBO links | docs.house.gov hearing witness lists (org, no position) | built / queued T4 |

6. **Task groups,** one pull request each, split by adapter so no two touch the same files:
   - F1: link fills from payloads already stored: North Carolina, South Carolina, Virginia, Wisconsin.
   - F2: Connecticut, Illinois, Michigan, Ohio.
   - F3: new fetches of B-tier notes: Alabama, Arkansas, California, Florida, Georgia, Indiana.
   - F4: keyless APIs and forms: North Dakota, South Dakota, Oregon, Vermont, New Hampshire.
   - F5: Missouri Senate, Arizona, Nevada, Massachusetts.
   - F6: link only from listings Kestrel may read: Alaska, Colorado, Minnesota, Montana, West Virginia, Puerto Rico.
   - T1: structured org and position: Kansas, North Dakota, Ohio, Oregon.
   - T2: Wisconsin, Illinois, Connecticut.
   - T3: PDFs with regular lines: Nebraska, Missouri, South Dakota, Idaho, Delaware.
   - T4: organizations without position, or per-bill pages: Utah, Maine, Vermont, Congress, Nevada, California, Colorado, Hawaii, Michigan, Maryland.
   - T5: counts or document links only: New Hampshire House, Virginia House, Kentucky, Alaska, Minnesota, Pennsylvania, Rhode Island.
7. **Iowa's lobbyist declarations** are registered lobbyists' positions for clients, not hearing testimony. Whether they belong in `core.testimony` or with lobbying records is the owner's call; until then they are not built.

## Consequence

- In the recorded fixtures: Pennsylvania 5 of 8 bills, Iowa 2 of 3, Louisiana 2 of 9, Nebraska 3 of 6, Kentucky 3 of 8, Kansas 1,324 of 1,483 (the full bulk listing), Delaware 10 of 54 pages, Idaho 15 of 15, New Mexico 11 of 12, Missouri 10 of 22 House files have notes. Production counts follow the fill runs.
- Nebraska's reader finds a bill's page through the adapter's cursor, so it fills only the legislature the adapter is reading (the 109th). Delaware's reader finds the page through the cursor's id map in the same way.
- The roll-up still counts only parsed notes. A parser for any of these offices can later turn its links into amounts.
