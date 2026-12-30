# 0517 Fiscal note links that the bill adapters already read

- Date: 2026-12-04
- Task: K-464

## Context

The owner wrote on 2026-12-04: "There are still so many bills without fiscal note or testimonial sources." Production that day, for each legislature's newest session with bills:

| Legislature | Bills | With a fiscal note | With testimony |
| --- | ---: | ---: | ---: |
| New York | 25,556 | 0 | 0 |
| Congress | 20,356 | 1,182 (CBO links) | 0 |
| Massachusetts | 19,355 | 0 | 0 |
| Illinois | 12,983 | 0 | 0 |
| New Jersey | 11,703 | 0 | 0 |
| Puerto Rico | 5,904 | 0 | 0 |
| Pennsylvania | 5,291 | 0 | 0 |
| Michigan | 4,306 | 0 | 0 |
| Iowa | 4,231 | 0 | 0 |
| South Carolina | 4,054 | 0 | 0 |
| Washington | 3,757 | 2,351 | 0 |
| Maryland | 2,677 | 0 | 0 |
| Maine | 2,454 | 1,601 | 0 |
| Every other legislature | | 0, except Wyoming (20 of 24) and Utah (1 of 22) in their newest sessions | 0 |

Texas's 2,155 notes sit on its regular session; its newest session in the table above is a called session. `core.testimony` and `core.testimony_counts` hold no rows anywhere: Washington's sign-in pages are closed to crawlers and the records requests are pending (decision 0113). `core.bill_documents` is empty.

Two gaps were in Kestrel's own reading, not in the sources:

- **Maryland.** The bill page the adapter fetches for every bill has an "Analysis" row naming the Department of Legislative Services' "Fiscal and Policy Note" (`/<session>/fnotes/bil_000<d>/<bill>.pdf`). Ten of the thirteen recorded bill pages name one. The adapter read only the page's history table.
- **New Jersey.** The text database the adapter downloads every hour lists each bill's Office of Legislative Services fiscal estimates in `BILLWP.TXT` (DocType `FE`, with the date and the version costed in the comment). The adapter took the bill texts from that table and skipped the rest.

Since decision 0369, a free official source needs no approval per host, so the A-PDF and B legislatures of decision 0301 no longer wait on the owner.

## Decision

1. **One general path for links.** `BillSnapshot` gains `fiscal_links`: the fiscal notes the bill's own source names, each with its office (`source`), the office's key for the note, its label, its URL, the version it costs and its date when printed. The normalizer (`commit.write_fiscal_links`, through `fiscal.store`) writes each as one `link_only` row of `core.fiscal_note_packages`, keyed by (source, source_key), exactly as the CBO links are (decision 0301): no event, no `core.fiscal_notes` row, so the roll-up never counts them. A note the source stops naming is marked removed, but only among the offices that bill source names (`FISCAL_LINK_SOURCES`), and a note named again is restored. Any adapter that sees a note link now adds it to the snapshot; no per-state writer.
2. **The field is part of the bill's hash only when it is not empty**, like `related_bills` (decision 0381). A bill whose source names no note hashes as before. A bill that gains a note is a changed bill: its `changed_at` moves, which is what happened.
3. **Maryland** (`md-dls`): the Analysis row's `/fnotes/` link only, not the Attorney General's letters or commission reports beside it, keyed `<session code>/<file stem>` ("2026RS/hb0001"). DLS revises a note in place under the same file, so a revision changes the row's label to "(Revised)" and keeps its id.
4. **New Jersey** (`nj-ols`): each `FE` row of BILLWP, keyed `<year>/<folder>/<file stem>` ("2026/A0500/425_E1"), linked to the HTML copy on `pub.njleg.gov` beside the bill texts, labelled with the version it costs ("Fiscal estimate, 1R ACS").
5. **The bills already stored.** New Jersey's runner rereads the whole database whenever its bill tables change, so its bills take their links on the next changed file. Maryland's runner rereads a bill page only when the bill changes, so `python -m kestrel_ingest.adapters.md_mgaleg.live --fill-fiscal` reads the page stored last for each bill from the raw store (rule 3: no request to the Assembly) and writes only the links, as a backfill run with no events (rule 5). The next live read of each bill takes the link into its hash.
6. **The panel** lists Maryland and New Jersey with the offices Kestrel reads (`FISCAL_READ`), so a bill with no note says the office has not published one once the adapter has run, using the existing copy. A link-only note shows as "Fiscal note", followed by the version the source names, and "View official note".
7. **Testimony waits on the owner.** The spec's testimony record (section 18) is Washington's sign-in data, which waits on the records requests (decision 0113). The other legislatures that publish witness lists (Texas, Maryland's sign-up lists, North Dakota's and Oregon's submitted testimony) publish individuals' names with them, so the raw payload rule 3 requires would hold those names. Rule 11 bars names from tables, and decision 0113 kept them out of the raw store for Washington. Whether a witness list with names may be stored raw for another state, with only organizations and counts parsed out, is the owner's call; nothing is built until the owner decides.

## Consequence

- Most of Maryland's 2,677 bills of the 2026 session (10 of the 13 recorded bill pages name a note) and the New Jersey bills with an OLS estimate (11 of the 41 recorded bills, picked for their actions; OLS writes estimates on request) show a fiscal note link after deploy and one fill run.
- Michigan's House and Senate Fiscal Agency analyses are in the Open States documents for 2023-2024 only, and the Michigan adapter's document call returns bill texts, so Michigan's current session needs its own reader of the analysis listing. Pennsylvania, Iowa, South Carolina, Ohio and the other B and A-PDF legislatures of decision 0301 each need a reader of their note host; each is a task of its own (K-468 and on).
- The roll-up still counts only parsed notes. A Maryland parser (decision 0301's A-PDF tier) can later turn the `md-dls` links into amounts.
