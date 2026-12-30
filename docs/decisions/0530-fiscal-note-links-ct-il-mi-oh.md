# 0530 Fiscal note links from the Connecticut, Illinois, Michigan and Ohio adapters

- Date: 2026-12-04
- Task: K-478 (task group F2 of decision 0521)

## Context

Decision 0521 set the goal of a fiscal note source, or a stated reason for none, for every jurisdiction, and put Connecticut, Illinois, Michigan and Ohio in group F2. The evidence for each row is in `docs/reviews/2026-12-04-fiscal-testimony-sources.md`. Each was checked again on 2026-12-04 before building, from the archbox with the rule 13 User-Agent at one request a second.

## What each state publishes, and where

| State | Office (`source`) | Where | robots.txt | What the adapter reads |
| --- | --- | --- | --- | --- |
| Illinois | the agency that filed the note under the Fiscal Note Act, 25 ILCS 50 (`il-agency`; the panel names the General Assembly) | Printed in full on the bill status page, `www.ilga.gov/Legislation/BillStatus?GAID=18&DocNum=25&DocTypeID=SB&SessionID=114`: heading "Fiscal Note, House Floor Amendment No. 4 (Illinois Commerce Commission)" and the text. The same text is in the BillStatus XML (`<synopsistitle>`). | `*` disallows `/account /admin /search /api` only, `Crawl-delay: 10` (decision 0188) | The status page, already, for every bill it reads |
| Michigan | Senate Fiscal Agency (`mi-sfa`) and House Fiscal Agency (`mi-hfa`); the panel names the Legislature | The bill page `legislature.mi.gov/Bills/Bill?ObjectName=2025-HB-4135`, "Analysis": `billanalysis/Senate/pdf/2025-SFA-4135-G.pdf`, `billanalysis/House/pdf/2025-HLA-4135-2MW1TBLR.pdf`. Each analysis has a Fiscal Impact section. | none (404); the Automated Data Collection Policy allows one request a second (decision 0161) | Not before: the four LITWebServices calls name versions only. Now a fifth request per bill read. |
| Ohio | Legislative Service Commission (`oh-lsc`) | The documents page `www.legislature.ohio.gov/legislation/136/hb10/documents`, "Fiscal Notes": `/download?key=26705` ("Final Fiscal Note"), one per costed version | `User-agent: *` / `Disallow:` (nothing) | Not before: SOLAR has only the `local_impact_statement` flag (checked `/api/v2/general_assembly_136/` and a guessed `/fiscal_notes/`, 404). Now a fourth request per bill read. |
| Connecticut | Office of Fiscal Analysis (`ct-ofa`) | FTP `ftp.cga.ct.gov/<year>/fn/pdf/`: `2025HB-05002-R000222-FN.pdf` (the note on File No. 222; the number matches the bill's "FILE NO. 222" action), `2025HB-05001-R01-FN.pdf` (on the R01 text). Linked on `www.cga.ct.gov/2025/FN/PDF/...`, which a browser opens. | FTP: none. www: `/<year>/FN/` allowed (only `/asp/cgabillstatus/` and the like are disallowed) | One more FTP listing in the bills pass, beside the two bill text listings |

## Decision

1. **Link only** (decision 0301's link-only tier). Nothing is parsed; no note PDF is fetched.
2. **Illinois.** The status page parser keeps every note heading (`Page.notes`); `il_ilga.fiscal` links the "Fiscal Note" and "State Mandates Fiscal Note" headings to the status page. Pension, Racial Impact, Balanced Budget, Correctional, Judicial, Home Rule, Housing Affordability Impact, State Debt Impact and Land Conveyance Appraisal notes are not fiscal notes and are left out. A note is keyed by assembly, bill and heading (`104/SB25/Fiscal Note, House Floor Amendment No. 4 (Illinois Commerce Commission)`), a repeated heading gets ` #2`, and a note on an amendment carries the amendment as its version (`House Amendment 004`, the text file `ham004`). The note's text is on the stored page and is not copied: a later parser can read it with no new request.
3. **Michigan and Ohio** read the page with each bill, stored raw first (rule 3), through the shared client and per-host pacing (`kestrel_ingest.http`). A failed page fails the bill, which is retried as any failed bill, so a missing page never removes stored links. Ohio's `www.legislature.ohio.gov` sends the wrong intermediate certificate; `kestrel_ingest.tls` adds Sectigo Public Server Authentication CA OV R36 for it, still verified up to a system root, as for ilga.gov and cga.ct.gov. A Michigan analysis of several bills is keyed per bill (`2025-2026/HB4961/2025-HLA-4180-RKCTL62W`), since `(source, source_key)` names one package.
4. **The bills held before.** Illinois: `python -m kestrel_ingest.fiscal.link_fill il-ilga` reads the stored status pages (no request). Michigan and Ohio have no stored page yet: `python -m kestrel_ingest.fiscal.page_fill <adapter> [--limit N] [--dry-run]` fetches each held bill's page once, stores it, and writes every held bill's links from the stored pages as one `backfill` run (rule 5: no events). A stored page is never fetched again, so a second run fetches and writes nothing. Its module key `kestrel_ingest.fiscal.page_fill` runs in slot.sh's catch-up lane. Like link_fill after PR 570, `__main__` hands off to the imported module, and a test runs the command line with `runpy`.
5. **Connecticut** needs no fill: the live run commits every bill whose snapshot changed after any listing changed, and the new listing changes on its first read.
6. **The panel** lists the four states in `FISCAL_READ`: Connecticut's Office of Fiscal Analysis (OFA), Illinois's General Assembly, Michigan's Legislature, Ohio's Legislative Service Commission (LSC).

## Connecticut 2026: no notes on the FTP

On 2026-12-04 the CGA's `/2026/fn/pdf/` listing is byte for byte the `/2025/fn/pdf/` listing (1,208 files, all named `2025...`), and so is `/2026/fna/pdf/`; `RETR /2026/fn/pdf/2026HB-05001-R01-FN.pdf` answers 550. The 2026 notes are on the web (`https://www.cga.ct.gov/2026/FN/PDF/2026HB-05001-R01-FN.PDF` answers 200), but the web folder has no listing (403.14), the bill status page that names them is disallowed by robots.txt (`Disallow: /asp/cgabillstatus/`), and OFA's Fiscal Notes page (`/ofa/add-fiscalnotes.asp`) only points to the document search. So the adapter links only the files the FTP lists for the session's own year: none of the 1,283 2026 bills it holds today, and each note as soon as the CGA lists the session's files there. Linking 2026 notes would mean guessing file names from each bill's file numbers and checking each guess on the web; that is left for a later task.

## Consequence

- In the recorded fixtures: Illinois 5 of 7 status pages (12 notes; HB 3773 prints only a Correctional Note), Michigan 4 of 18 bill pages (12 analyses), Ohio 6 of 10 documents pages (18 notes), Connecticut 918 of the 2025 bills in the 2025 listing (1,208 notes) and none in the 2026 listing. Production counts follow the fill runs.
- Michigan reads five requests per bill instead of four, Ohio four instead of three (the page is on its own host). Both adapters' request-count tests now count the page.
- The roll-up still counts only parsed notes.
