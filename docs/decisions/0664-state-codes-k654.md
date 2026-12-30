# 0664 State code adapters: Oregon, Alaska, Vermont, Wyoming, New Hampshire

- Date: 2026-12-08
- Task: K-654. Builds on K-651 and decision 0660 (the adapter interface and West Virginia), K-650
  and decision 0661 (the source survey), decision 0369 (free sources are approved in advance),
  and decision 0618 (linear cite regexes).

## Context

K-651 added `statutes/states/` and the West Virginia Code. K-654 adds five more states. Each host
was read from this machine with the Kestrel User-Agent at one request a second, except where its
robots.txt asks for more (Vermont 30 s, New Hampshire 11 s). Only statute text is stored: no
annotations, headnotes, publisher notes, or source notes.

## Sources actually used

| State | Source and pattern | Read | Cite | robots.txt and terms | Deviation from 0661 |
| --- | --- | --- | --- | --- | --- |
| OR | `www.oregonlegislature.gov/bills_laws/ors/Forms/AllItems.aspx`, a SharePoint folder view that pages through every chapter file, then one `ors<chapter>.html` per chapter | whole chapter HTML, 688 files | `ORS 659A.030` | robots.txt 404 (allow all); no terms page; compiled law is public | 0661 said per-chapter HTML/PDF. The HTML file is used, and the folder view supplies the chapter list and each file's modified time as the stamp. |
| AK | `www.akleg.gov/basis/statutes.asp`, its `?media=js&type=TOC&title=<title>` title tables of contents, and its `?media=print&secStart=<chapter>.000&secEnd=<chapter>.999` ranged answer | one title TOC per title and one answer per chapter | `Alaska Stat. § 18.80.220` | robots.txt allows `/basis/` except a journal endpoint and old directories; `Content-Signal: search=yes, ai-train=no, use=reference`, which a reference display respects; no terms page; public law | 0661 said per-section. The browser's own ranged print endpoint gives a whole chapter per request, and the annual edition year is the stamp. |
| VT | `legislature.vermont.gov/statutes/` and each title page for discovery, then `/statutes/fullchapter/<title>/<chapter>` | whole chapter HTML | `Vt. Stat. Ann. tit. 21, § 495` | robots.txt `Crawl-delay: 30`, statute paths allowed; disclaimer calls the site an unofficial copy but the text is public law | 0661 said per-section. `fullchapter` gives every section of a chapter in one request; the site publishes no per-chapter change marker, so there is no stamp. |
| WY | `wyoleg.gov/statutes/compress/TitleNN.pdf`, the published "Statutes Download" files | one PDF per title, titles 1-42 and the noncodified statutes in 99 | `Wyo. Stat. § 27-9-105` | robots.txt 404 (allow all); no terms page; compiled law is public | 0661 said per-title HTML. The official download format is a PDF per title; its text is extracted with `pypdfium2`. Title 97 is the Wyoming Constitution, not a statute, and is skipped. The PDFs carry no change marker, so there is no stamp. |
| NH | `gc.nh.gov/rsa/html/NHTOC.htm`, each title's table of contents, each chapter's table of contents, then one section page under `/rsa/html/<title>/<chapter>/<chapter>-<section>.htm` | one request per section | `N.H. Rev. Stat. Ann. § 354-A:7` | robots.txt `Crawl-delay: 11`; no terms page; public law | None. No free bulk file was found, so 0661's per-section read stands. The source note is dropped and only `<codesect>` is stored. |

The Oregon folder view was the only way to enumerate all 688 chapter files without guessing
numbers; the second listing page was read once to confirm it. The Alaska title page also states the
annual edition (2025), which is the change marker. The Vermont and New Hampshire pages publish no
change marker.

## Decision

1. One `CODE` object per state in `statutes/states/`, implementing the K-651 interface. The
   registry finds each module by its `abbr`.
2. Use the sources above, because each costs fewer requests than 0661's per-section walk (except
   New Hampshire, where no bulk file exists). Every fetch still goes through `PoliteClient`, the
   R2/`ingest.raw_objects` path, and the one writer queue.
3. Canonical cites are those in the table. Bill-text forms map to them: `ORS 659A.030`; `AS
   18.80.220` and `Alaska Stat. § 18.80.220`; `21 V.S.A. § 495`, `Vt. Stat. Ann. tit. 21, § 495`,
   and `section 495 of title 21`; `W.S. 27-9-105`, `Wyo. Stat. Ann. § 27-9-105`, and `section
   27-9-105 of the Wyoming Statutes`; `RSA 354-A:7` and `N.H. Rev. Stat. Ann. § 354-A:7`. A cite
   from another state's code is not matched.
4. Stamps: the Oregon folder's modified time and the Alaska edition year skip an unchanged
   chapter on the next run. Vermont, Wyoming, and New Hampshire publish none, so every run reads
   their chapters again; the section content hash still keeps an unchanged section from writing a
   row (rule 4).
5. Recorded fixtures live under `services/ingest/tests/fixtures/k654_<abbr>/`; no test calls a
   live host (rule 14). A trimmed chapter, title, or section keeps each file well under 1 MB.
6. The web registry from 0660 point 6 is not changed here: these five states have no web entry
   yet, so their bill sections get stored links but no `/law/<state>` page until a web task adds
   one. Nothing is mocked (rule 10).

## Consequences

- The States command can read 688 Oregon chapters, 47 Alaska titles plus their chapters, every
  Vermont chapter, 43 Wyoming title PDFs, and every New Hampshire section. The two slow hosts
  (Vermont 30 s, New Hampshire 11 s) dominate a full run, as 0661 expected.
- Re-running Oregon or Alaska after an edition change is cheap: the folder listing or the edition
  year skips every chapter whose stamp still matches.
- Adding the next state still touches only its module, fixtures, and test; no shared file changed.
