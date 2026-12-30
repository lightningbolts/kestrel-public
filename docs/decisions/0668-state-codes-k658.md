# 0668 State codes for Kentucky, Maryland, Wisconsin, Illinois, and Indiana

- Date: 2026-12-08
- Task: K-658. Builds on K-651 and decision 0660 (the adapter interface and the West Virginia
  Code), decision 0661 (the source survey), decision 0369 (free sources are approved in advance),
  and decision 0618 (linear-time cite regexes).

## Context

K-651 added one state code, West Virginia. This task adds five more through the same interface:
Kentucky, Maryland, Wisconsin, Illinois, and Indiana. For each state the survey in decision 0661
named a source, but it approved page walks where a cheaper official bulk or whole-chapter page
exists. This file records the source actually used, the robots.txt and terms check, and every
deviation from the survey.

## Sources actually used

| State | Source | Requests for a first read | Change marker | robots.txt and terms |
| --- | --- | --- | --- | --- |
| KY | `apps.legislature.ky.gov/law/statutes/`: the chapter index, one page per chapter (section links), one PDF per section | 1 + chapters + sections | the chapter page's "KRS database was last updated" date | robots.txt 404 (no rules); the LRC disclaimer says the statutes are public law |
| MD | `mgaleg.maryland.gov/mgawebsite/Laws/`: `api/Laws/GetArticles`, `api/Laws/GetSections`, and one `StatuteText` fragment per section | 1 + one section list per article + sections | none (no date in the free HTML) | robots.txt 404 (no rules); the privacy notice has no bar; the code is public law |
| WI | `docs.legis.wisconsin.gov/document/statutes/toc` and one PDF per chapter | 1 + chapters | the edition's "Published 12-4-26" date | robots.txt allows the statutes pages (it disallows only frames, feeds, and search); public law |
| IL | `www.ilga.gov/legislation/ILCS/Chapters`, one act-list page per chapter, and one whole-act `details?...&ChapAct=FullText` page per act | 1 + chapters + acts | none on the page; the FTP repository's file dates were reviewed but not used | robots.txt allows the ILCS pages and asks for `Crawl-delay: 10`; it points bulk readers at `ftp.ilga.gov`; public law |
| IN | `api.iga.in.gov/{year}/ic/titles...`: titles, articles, chapters, with section text in the chapter answer | titles + articles + chapters | none known | every call, robots.txt included, needs `INDIANA_API_KEY` (decisions 0045 and 0076); a missing key skips Indiana |

## Deviations from decision 0661

1. **Wisconsin is a chapter PDF, not 25,000 section pages.** The TOC names a chapter PDF that
   carries the whole chapter in one request. The PDF's annotations and case notes after each
   section's `History:` line are dropped; only the statute text is stored. The fixture is chapter
   35 (64 TOC entries, 57 sections) at 310 KB, not the 960 KB chapter 111.
2. **Illinois is one whole-act page, not 30,000 section pages.** The public `details` page with
   `ChapAct=FullText` returns the complete act in one HTML answer (for example, the Religious
   Freedom Restoration Act page used as the fixture). The FTP repository was considered first and
   its `Section Sequence.txt` names about 80,000 documents; reading them one by one is more than
   twice the survey's estimate, so the whole-act page wins. The ILGA page has no last-modified
   marker, so the adapter relies on the section content hash (rule 4) rather than a stamp.
3. **Maryland is per section, not per article PDF.** The site's whole-article PDF is several
   megabytes and repeats publisher annotations; the free HTML section fragment is the public text
   alone. The free HTML has no catchlines, so a section's heading is empty and its article's title
   is stored on the article node.
4. **Kentucky has no bulk alternative.** The official site offers the chapter index and per-section
   PDFs only; the section PDFs are small and carry no annotations.
5. **Indiana is key-gated and its fixtures are hand-written.** `INDIANA_API_KEY` exists only as a
   production secret, so the session could not record the API. Like decision 0163's Indiana bill
   adapter, the fixtures under `services/ingest/tests/fixtures/k658_in/` follow the documented
   field names and say they are not recorded; a recorder run with the key replaces them. The
   shared statute loader sends no extra headers on a GET unit, so the adapter's units are POST
   units carrying `x-api-key`; the API must accept POST for the same resource. If it does not, the
   loader needs a per-unit GET-header path before Indiana can run live.

## Consequences

- Four more codes are loadable with the same loader, store, and links path as West Virginia, and
  the registry finds them by importing `statutes/states/`.
- Wisconsin and Illinois first reads are hundreds and thousands of requests instead of tens of
  thousands. Kentucky and Maryland remain page walks because their official free sites publish no
  cheaper form.
- Maryland sections have no catchline, which is a property of the source, not a parser gap.
- Indiana stays out of a live run until the key is present and the POST-header workaround is
  confirmed (or the loader gains GET headers). The parser, cites, and idempotent store path are
  tested on the documented shapes now.

## Indiana held back

Indiana was removed from this change before merge: its fixtures were written by hand from the
API's documented field names, and rule 14 requires fixtures recorded from the real source. The
Indiana adapter moves to its own task, recorded on the worker where `INDIANA_API_KEY` lives, with
loader support for a keyed GET.
