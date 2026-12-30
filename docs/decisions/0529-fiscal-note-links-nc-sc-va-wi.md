# 0529 Fiscal note links for North Carolina, South Carolina, Virginia and Wisconsin

- Date: 2026-12-04
- Task: K-477

## Context

Decision 0521 queued task group F1, "link fills from payloads already stored", for North Carolina, South Carolina, Virginia and Wisconsin, on the evidence in `docs/reviews/2026-12-04-fiscal-testimony-sources.md`. Each source was checked again for this task, from the archbox with the Kestrel User-Agent at 1 request a second (rules 12 and 13).

| Legislature | Where the note is named | robots.txt | Adapter already reads it? |
| --- | --- | --- | --- |
| North Carolina | Bill page (`www.ncleg.gov/BillLookUp/2025/S257`) editions card, "Fiscal Note" column: PDFs under `/Sessions/2025/FiscalNotes/<House\|Senate>/PDF/`, e.g. `SFN257v4.pdf` (fiscal), `SIN257v4.pdf` (incarceration), `SAR257v4.pdf` and `SAH257v4.pdf` (actuarial, retirement and health), `SFN257v4r1n1.pdf` (revised) | `Disallow: /WHPTest/`, `/Ethics/`; `Crawl-delay: 2` | Yes, every bill page |
| South Carolina | `www.scstatehouse.gov/fiscalimpact.php?type=BILL&session=126&bill_number=<n>`, "Fiscal Impact Statement History": one row per Revenue and Fiscal Affairs Office statement, posted time and a PDF under `/sess126_2025-2026/fiscalimpactstatements/` (`H3021 2026-04-29 amended.pdf`) | Disallows only `/images/`, `/jpeg/`, `/gif/`, `/dashboard/`, `/sys/`, `/query`, `/votehistory`, `/pdfvotehistory.php` | **No, not for every bill** (below) |
| Virginia | History API events' `BillHistoryReferences` with `ActionReferenceType: "Impact"`: `SponsorName` `HB201S1F122`, `ReferenceText` "Fiscal Impact Statement from Department of Planning and Budget (HB201)", PDF on `lis.blob.core.windows.net/files/<id>.PDF` | lis.virginia.gov serves no robots.txt (the SPA answers); the blob host has none | Yes, every bill history |
| Wisconsin | Proposal page (`docs.legis.wisconsin.gov/2025/proposals/ab3`) link "Fiscal Estimates and Reports" to `/document/fiscalestimates/2025/REG/AB3`, the list of each agency's estimate (`/2025/related/fe/ab3/ab3_dpi.pdf`, "Fiscal Estimate From DPI") and the Fiscal Bureau's reports | Disallows only `/frame`, `/scroll/`, `/feed/`, `/breadcrumbs/`, `/preferences`, `/search` and one LRB report PDF | Yes, every bill page |

**South Carolina needs a per-bill fetch.** The coordinator asked whether the "View Fiscal Impact" link in the stored status activity report is enough. It is not. `fiscalimpact.php` is the statement listing, but the report links it only for some measures: of the six recorded fixture bills, H 4813 (introduced statement posted 2026-02-03) and S 1043 (posted 2026-04-30) both have statements, appear in the May 5 to 7, 2026 reports, and have no link there (the House report links 13 of 133 measures, the Senate report 14 of 106). The bill page embeds only the introduced statement's cover sheet as text, not a link. So the stored payloads cannot give full coverage.

## Decision

1. **Four offices, link only** (decision 0301's link-only tier; no note is fetched or parsed):

   | Legislature | Office (`source`) | Reader | Key | Panel label (`version_key`) |
   | --- | --- | --- | --- | --- |
   | North Carolina | Fiscal Research Division (`nc-frd`) | bill page, in the adapter's snapshot and `link_fill nc-ncleg` | `2025/SFN257v4` | `Edition 4: Fiscal Note` |
   | South Carolina | Revenue and Fiscal Affairs Office (`sc-rfa`) | `fiscalimpact.php`, read by its own runner | `126/H3021 2026-04-29 amended` | `Amended 2026-04-29` |
   | Virginia | Department of Planning and Budget (`va-dpb`) | history API, in the adapter's snapshot and `link_fill va-lis` | `20261/HB201S1F122` | `HB201S1` (the agency added when it is not DPB) |
   | Wisconsin | Legislative Reference Bureau (`wi-lrb`) | proposal page, in the adapter's snapshot and `link_fill wi-legis` | `2025/REG/AB3` | none: one list per bill |

   The panel keeps the newest package per `version_key`, so each note kind of each edition (North Carolina) and each statement (South Carolina, Virginia) carries its own label. Virginia's office is named for the Department of Planning and Budget, which writes the statements in every recorded history (agency code 122); a statement from another agency keeps that agency in its label and title. Wisconsin's list is published by the Legislative Reference Bureau on its documents site; the agencies' estimates and the Fiscal Bureau's reports are inside it, so Kestrel links the list, dated by the first "Fiscal estimate received" history row.

2. **North Carolina, Virginia, Wisconsin:** the adapters put the links in `fiscal_links` on their next read, and `python -m kestrel_ingest.fiscal.link_fill <adapter>` gives the bills already stored their links from the raw store (decision 0521, point 2). Virginia's reader finds each bill from its stored histories (`ingest.raw_objects` by URL; the newest copy of each), because only the runner's cursor maps a LegislationID to a bill, and only for the session it reads now.

3. **South Carolina:** `python -m kestrel_ingest.adapters.sc_statehouse.fiscal [--limit N] [--dry-run]` reads, per bill of the current biennium, the listing page of those never checked, changed since their last check, or unchecked for 7 days (the order of the Maine runner, `fiscal.states_live.due_bills`), up to 400 a run, through `PoliteClient` (the shared per-host pace) with raw storage first (rule 3). It writes through `commit.write_fiscal_links` under its own adapter name, `sc-rfa-fiscal-notes`, which `FISCAL_LINK_SOURCES` maps to `sc-rfa`; `sc-statehouse` maps to no office, so the bill adapter's commits never remove these links. Runs are backfills until one finds nothing more due, then live; neither writes an event. The crontab runs it daily at 13:33 UTC through `slot.sh`. Its `__main__` hands off to the imported module (decision 0521's fill failed under `python -m` on a second copy of its classes; PR 570), and a test runs it with `runpy` as `__main__`.

4. The panel lists the four offices in `FISCAL_READ`, dated by `nc-ncleg`, `sc-rfa-fiscal-notes`, `va-lis` and `wi-legis` runs.

## Consequence

- Fixtures (recorded once from the archbox, gzipped): North Carolina adds `page-S257.html` (12 notes of four kinds over three editions); Virginia adds `events-98950-20261.json` (HB 247, three statements); South Carolina adds `fiscal-<bill>.html` for H 3021, H 4086, H 4813, H 5641, H 5668, S 1043 and S 26. In the recorded fixtures: North Carolina 3 of 4 bill pages have notes, Virginia 2 of 7 histories (the 2027 prefiles have none yet), Wisconsin 9 of 11 proposal pages (AB 905 and AR 15 have none), South Carolina 4 of 7 listings. Production counts follow the fills and the first runner runs.
- Bills with notes hash differently on their adapter's next live read (decision 0517, point 3); no event is written for a note.
- South Carolina's runner costs one request per bill due: the first full read of the biennium takes as many daily runs as its bill count needs at 400 a run (backfill runs until then), then the changed bills and a weekly recheck.
