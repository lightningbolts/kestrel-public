# 0666 State code adapters: Montana, Nevada, New Mexico, Connecticut, Massachusetts

- Date: 2026-12-08
- Task: K-656. Builds on K-651 and decision 0660 (the adapter interface), and on the K-650
  survey in decision 0661. Read with AGENTS.md rules 1, 12 to 14, and 22.

## Context

Decision 0661 surveyed the 51 jurisdictions and named Montana, Nevada, New Mexico, Connecticut,
and Massachusetts as `go-pages`. K-656 builds them on the K-651 interface. Each source was read
again from this machine on 2026-12-08 with the Kestrel User-Agent, at most one request per second
per host, and the parser was then written against the recorded fixtures. The interfaces in
`statutes/states/__init__.py`, `parallel.py`, and `store.py` were not changed.

## Sources actually used

| State | Source | Strategy | robots.txt and terms | Cite |
| --- | --- | --- | --- | --- |
| MT | `mca.legmt.gov/bills/mca/` | title, chapter, part, and section index pages; one request per section page (no bulk archive, no listing stamp) | robots.txt answers 404, so everything is allowed; no terms page; the help page calls each section a separate page; public law | `Mont. Code Ann. § 39-51-101` |
| NV | `leg.state.nv.us/NRS/` | the home page lists titles and chapters; one page per chapter carries all its sections | robots.txt disallows reports, exhibits, one fiscal note, and `/App/Opinions/`; the NRS path is allowed; no terms page; public law | `Nev. Rev. Stat. § 613.330` |
| NM | `nmonesource.com/nmos/nmsa-unanno/` | the by-date listing gives each chapter's item; one unannotated PDF per chapter | robots.txt disallows four unrelated item pages only; no terms page; the unannotated collection is the Commission's text of public law | `N.M. Stat. Ann. § 28-1-1` |
| CT | `cga.ct.gov/current/pub/` | `titles.htm`, one page per title, one page per chapter carrying all its sections | robots.txt disallows `/html/`, `/asp/`, images, and other folders; `/current/pub/` is allowed; no terms page; public law | `Conn. Gen. Stat. § 31-12` |
| MA | `malegislature.gov/Laws/GeneralLaws` | the index lists parts, a part page lists titles, `GetChaptersForTitle` lists a title's chapters, a chapter page lists sections, and one page per section carries the text | robots.txt disallows nothing; the terms page reserves images only; public law | `Mass. Gen. Laws ch. 151B, § 4` |

## Deviations from decision 0661

1. **New Mexico uses the unannotated collection**, not `nmos/nmsa`. The annotated collection's
   pages are a PDF viewer too, and the unannotated PDF carries the statute text without the
   Commission's annotations or editorial notes, which the task and rule 10 require. The listing
   is `nav_date.do` for 2026, with chapter item ids; each chapter's text is
   `.../<item>/1/document.do`.
2. **Massachusetts reads a small AJAX answer for a title's chapter list**
   (`/Laws/GeneralLaws/GetChaptersForTitle?partId=&titleId=&code=`). The chapter list is not in
   the part page's HTML; the page loads it when a title is expanded.
3. **No source has a usable bulk file.** Montana's help page says each section is its own page
   and offers no archive. Nevada, Connecticut, and Massachusetts publish chapter or section
   pages only. New Mexico's only whole-chapter file is the PDF, which the adapter reads. Only
   the parts of the index pages needed to plan a read are fetched.
4. **No page source publishes a per-chapter change stamp.** The Connecticut sitemap lists site
   pages but no statute chapters and no `lastmod`; Montana, Nevada, and Massachusetts publish no
   listing date; New Mexico's listing is by year, not by chapter. Every plan returns units with
   `stamp=None`, so a run re-reads the pages and the content hash (rule 4) keeps an unchanged
   section from writing a row. A later source change can add a stamp without touching the store.
5. **Montana's plan walks the small index pages** to enumerate section URLs and then returns only
   section units. The section page itself carries the title, chapter, part, and section headings,
   so `parse` emits the whole path from one page and the index pages are never fetched twice.
6. **Only statute text is stored.** Montana's `History:` line, Nevada's `SourceNote`,
   Connecticut's source/history/cross-reference/annotation paragraphs, New Mexico's `History:`
   lines, and Massachusetts' page furniture are dropped. Annotations are never stored.

The per-state cite parsers read the forms each state's bill text uses: `49-2-303, MCA` and
`Mont. Code Ann. § 49-2-303`; `NRS 613.330` and `section 613.330 of NRS`; `Section 28-1-7 NMSA
1978` and `N.M. Stat. Ann. § 28-1-7`; `Conn. Gen. Stat. § 31-12`, `section 31-12`, and `chapter
557`; and `section 4 of chapter 151B of the General Laws`, `MGL c. 151B, § 4`, and `Mass. Gen.
Laws ch. 151B, § 4`. A cite from another state's code does not match.

## Consequences

- Five more `go-pages` jurisdictions have a stored code, one module each, with decoded fixtures
  under `services/ingest/tests/fixtures/k656_<abbr>/`. No test calls a live host (rule 14).
- A full first read is about 15,000 section requests for Montana, 700 chapter requests for
  Nevada, 81 PDF requests for New Mexico, 1,000 chapter requests for Connecticut, and about
  20,000 section requests for Massachusetts. The shared `PoliteClient` keeps every host at one
  request a second (or its `Crawl-delay`), and the worker's parallel loader keeps hosts apart.
- Re-runs re-read the pages because no source gives a per-chapter stamp. The hash check keeps an
  unchanged section from writing a row, so the cost is network time, not database churn.
- The GPL boundary is unchanged: each adapter reads its own official host through SQL-free
  parsing, and no Kestrel package imports Open States code (rule 22).
