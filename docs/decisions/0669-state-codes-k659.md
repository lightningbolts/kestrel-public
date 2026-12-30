# 0669 State code adapters: Minnesota, North Carolina, Pennsylvania, Virginia, and Louisiana

- Date: 2026-12-08
- Task: K-659. Builds on decision 0660 (the state code interface and West Virginia), decision
  0661 (the source survey), and decision 0369 (free sources and keys are approved in advance).

## Context

K-651 added one `StateCode` module per jurisdiction: `plan()` names the files to fetch,
`parse()` turns one payload into tree nodes and sections, and `cites_in_text()` maps a bill
section's words to canonical cites. This task adds Minnesota, North Carolina, Pennsylvania,
Virginia, and Louisiana with that interface. Decision 0661 preferred bulk sources and then
whole-chapter pages; where a source has a whole-title page, this adapter uses it instead of a
walk of sections.

Every host below was read on 2026-12-08 with the Kestrel User-Agent
(`Kestrel/0.1 (+https://kestrel.joinclick.co/bot; bot@kestrel.joinclick.co)`), at most one
request per second per host unless the host's `robots.txt` sets a longer delay. The fixtures
under `services/ingest/tests/fixtures/k659_<abbr>/` are real slices of those answers.

## Survey

| State | Source used | robots.txt and terms | Fetch units (first full read) | Cite |
| --- | --- | --- | --- | --- |
| MN | `revisor.mn.gov/statutes/` table of chapters; each part lists its chapters, and `/statutes/cite/<chapter>/full` is the whole chapter | `robots.txt` allows the statutes; it disallows `/alpha/`, `/beta/`, and the search results. No terms page; the statutes are the Revisor's official publication of public law. | 1 index + about 30 part pages + about 200 chapters | `Minn. Stat. § 363A.08` |
| NC | `ncleg.gov/Laws/GeneralStatutesTOC` and one `ByChapter/Chapter_<n>.html` page per chapter | `robots.txt` allows the statutes and sets `Crawl-delay: 2`; it disallows `/WHPTest/` and `/Ethics/`. The site disclaimer claims only photographs; the statute text is public law. | 1 index + about 150 chapters | `N.C. Gen. Stat. § 143-422.2` |
| PA | `palegis.us/statutes/consolidated` and one `view-statute?75&iFrame=true&txtType=HTM&ttl=<title>` answer per consolidated title | `robots.txt` disallows `/cfdocs/` and `/legislation/bills/*`; `/statutes/` is allowed. Legal Notices and the DMCA page were read; the statutes are public law. | 1 index + about 75 titles | `42 Pa.C.S. § 2701` |
| VA | `law.lis.virginia.gov/vacode/` and one `/vacodefull/title<title>/` answer per title | `robots.txt` allows the Code and sets `Crawl-delay: 10`; it blocks GPTBot only. The LIS privacy page was read; the Code is public law and the site is keyless. | 1 index + about 76 titles | `Va. Code § 40.1-1` |
| LA | `legis.la.gov/legis/Laws_Toc.aspx?folder=75&level=Parent`, one title section list, and one `LawPrint.aspx?d=<id>` page per section | `robots.txt` answers 404, which allows the read; there is no terms page. The Revised Statutes are the Legislature's official publication of public law. | 1 index + 54 title lists + about 35,000 sections | `La. R.S. 23:332` |

## Decision

1. **Take the cheapest whole-page source for each state.** Minnesota and North Carolina publish a
   whole chapter on one page; Pennsylvania and Virginia publish a whole title on one page; only
   Louisiana needs one page per section. A same-edition rerun of Minnesota, North Carolina, or
   Virginia fetches the index and skips unchanged chapters or titles through the edition or
   session-law stamp. Pennsylvania and Louisiana publish no per-file change marker that `plan()`
   can read before fetching, so those units carry no stamp and are read again.
2. **Pennsylvania loads the consolidated statutes, not the unconsolidated acts.** Decision 0661
   surveyed `43 Pa. Stat. § 955` in the unconsolidated statutes. That site enumerates acts only
   through its search pages or postback tree, one act at a time, and does not expose a bulk list
   that `plan()` can read with GETs. The consolidated statutes are one file per title and are the
   General Assembly's official code. The adapter therefore stores `42 Pa.C.S. § 2701` and still
   recognizes unconsolidated `43 P.S. § 955` / `43 Pa. Stat. § 955` cites in bill text, so a bill
   section links them even though this run stores no unconsolidated act. This is the one deviation
   from decision 0661.
3. **Only statute text.** Minnesota history goes in the `history` field and its `see_note`
   paragraphs are dropped. North Carolina keeps the article headings and the history it prints
   with each section. Pennsylvania drops the publisher's comments, cross references, amendment
   notes, and the appendix of amendatory acts at the end of a title file. Virginia puts the source
   history at the end of a section in `history`. Louisiana puts the trailing `Acts ...` line in
   `history`.
4. **Cites in bill text use the state's own form.** The tests replay the phrasings each state's
   bills use: `Minnesota Statutes, section 363A.08`, `G.S. 143-422.2`,
   `42 Pa.C.S. § 2701` and `43 P.S. § 955`, `Va. Code § 40.1-1`, and `La. R.S. 23:332` /
   `R.S. 23:332`. Every adapter ignores another state's cites.
5. **Rate, robots, and User-Agent stay in `PoliteClient`.** North Carolina's `Crawl-delay: 2` and
   Virginia's `Crawl-delay: 10` come from robots.txt through the shared parser. The other hosts
   keep the default 1 request per second. No key is needed for any of the five states.
6. **Fixtures are small real slices.** Each state's index and one content page (one article or
   chapter section) are committed under `services/ingest/tests/fixtures/k659_<abbr>/`; no test
   calls a live host (rule 14). The tests also process one payload twice through the store and
   expect no new `core.statutes` row the second time.

## Consequences

- Five more codes have a tree and section text without one branch per state in the loader.
- A full Pennsylvania read is about 75 requests instead of 30,000 section pages; Minnesota,
  North Carolina, and Virginia are hundreds of requests instead of tens of thousands. Louisiana
  remains the expensive code because its site publishes no bulk file.
- Pennsylvania's unconsolidated labor and other titles remain stored history absent; their bill
  cites are recognized but stay unresolved until a later source or decision covers those acts.
