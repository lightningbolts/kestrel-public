# 0665 State code adapters: Maine, Rhode Island, Arizona, Delaware, and Idaho

- Date: 2026-12-08
- Task: K-655. Builds on K-651 and decision 0660 (the adapter interface), decision 0661 (the
  source survey), decision 0369 (free sources are approved in advance), and AGENTS.md rules 1,
  12 to 14, and 22.

## Context

K-651 added the state code adapter interface and the West Virginia example. K-655 adds five more
states under `services/ingest/src/kestrel_ingest/statutes/states/`: Maine, Rhode Island, Arizona,
Delaware, and Idaho. Decision 0661 surveyed each host as a page walk. This task asked for the
cheapest official free source, so it rechecked each host's robots.txt, its terms or disclaimer,
and whether a bulk or whole-title/whole-chapter file exists.

## Sources actually used

| State | Host and pattern | Strategy | robots.txt and terms | Cite stored |
| --- | --- | --- | --- | --- |
| ME | `legislature.maine.gov/statutes/<title>/title<title>.pdf` | one PDF per title (64) | `robots.txt` disallows only `LawMakerWeb` and two old search pages; `/statutes/` is allowed. The Revisor's "Maine Law & Disclaimer" page puts no bar on reuse; the statute text is public law. | `Me. Rev. Stat. tit. 5, § 4572` |
| RI | `webserver.rilegislature.gov/Statutes/TITLE<n>/<chapter>/<section>.htm` | title index, chapter index, then one section page (about 12,000) | `robots.txt` answers 404, which allows the read. No terms page. The pages carry LexisNexis publishing markup, but the host is the General Assembly's own server; only the statute text is stored, never the annotations. | `R.I. Gen. Laws § 28-5-7` |
| AZ | `azleg.gov/arstitle/`, then `arsDetail?title=<n>`, then `/ars/<title>/<section>.htm` | title listing plus one page per section (about 15,000) | `robots.txt` sets `Crawl-delay: 120` for `*`; the code paths are allowed. No terms page; the site's disclaimer says the official version is published by Thomson Reuters, so only the statute text is stored. | `A.R.S. § 23-1501` |
| DE | `delcode.delaware.gov/title<n>/c<nnn>/index.html` | title index, then one whole-chapter page (about 100) | `robots.txt` answers 404, which allows the read. The landing page's disclaimer says the site is the official version, prepared with LexisNexis editorial staff; only the statute text is stored, never the annotations or source notes. | `Del. Code Ann. tit. 19, § 711` |
| ID | `legislature.idaho.gov/wp-content/uploads/statutesrules/idstat/Title<n>/T<n>CH<nn>.pdf` | one whole-chapter PDF per chapter (about 600) | `robots.txt` allows `/statutesrules/` and disallows only `/wp-admin/`; the PDFs are under `/wp-content/uploads/`. The site's disclaimer and privacy policy put no bar on reuse; the statute text is public law. | `Idaho Code § 67-5909` |

## Deviations from decision 0661

1. **Maine and Idaho use their bulk PDFs, not the page walk 0661 listed.** Maine publishes one PDF
   per title with the title, chapters, and sections; Idaho publishes one PDF per chapter. Both are
   the same official publication the page walk would read, cost about 1% of the requests, and keep
   the same text. The parsers read the PDF with `pypdf`, which the repo already depends on. Section
   history and the bracketed Idaho source notes are kept apart from the body (Idaho's history is
   dropped from the body; Maine's `SECTION HISTORY` goes in `Section.history`).
2. **Arizona stays a page walk.** It has no bulk archive or whole-title text page; `arsDetail` is a
   listing that links each section file. The 120-second crawl delay makes a first full read slow,
   but decision 0661 accepted the source and the read is allowed.
3. **Rhode Island stays a page walk.** There is no bulk file, whole-title page, or title PDF; the
   title and chapter indexes only list links.
4. **Stamps come from the source's own marker where one exists:** Maine's "Data for this page
   extracted on" date, Delaware's "all acts enacted as of" date, and Idaho's "current through the
   <year> Legislative Session" year. Arizona's compilation statement (the Legislature and session)
   is used as its stamp. Rhode Island publishes no date, so its section units have no stamp and are
   read on every run.

## Cite forms in bill text

Each `cites_in_text` was checked against real bill text from the state and tested on the recorded
fixtures: Maine writes `3 MRSA §994` and `Title 1, chapter 13`; Rhode Island writes
`R.I. Gen. Laws § 28-5-7`, `§ 28-5-7`, and `section 28-5-7 of the general laws`; Arizona writes
`Section 16-411, Arizona Revised Statutes`, `A.R.S. § 16-411`, and `section 16-544`; Delaware
writes `Amend § 3314, Title 19 of the Delaware Code`, `§ 711 of Title 19 of the Delaware Code`,
and `19 Del. C. § 711`; Idaho writes `Idaho Code § 67-5909`, `section 67-5909, Idaho Code`, and
`I.C. § 67-5909`.

## Fixtures

`services/ingest/tests/fixtures/k655_<abbr>/` holds one real slice per state: Maine's landing page
and the first six pages of Title 1's PDF, Rhode Island's landing, title index, chapter index, and
one section, Arizona's title list, Title 1 listing, and one section, Delaware's landing, Title 1
index, and Chapter 1, and Idaho's landing, Title 1 index, currency page, and Chapter 1 PDF. No test
calls a live host (rule 14). The GPL boundary is unchanged: no Kestrel package imports Open States
code (rule 22).

## Consequences

- Five more codes load through the same interface, store, and link path as West Virginia. Each
  module is self-contained; no shared file had to change.
- Maine and Idaho cost one file per title or chapter; Delaware about one per chapter; Arizona and
  Rhode Island still cost one request per section. Arizona's 120-second delay means its first full
  read takes weeks, so it should be scheduled alone or in a long window.
- A run with no source change costs only the indexes for Maine, Delaware, Idaho, and Arizona, and
  the whole page walk for Rhode Island (it publishes no change marker).
- The tests record the expected node and section counts, the canonical cite, the heading, the body
  start, three bill-text phrasings, an ignored other-state cite, and the same fixture written twice
  with no new `core.statutes` row.
