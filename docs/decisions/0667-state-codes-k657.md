# 0667 State code sources for Nebraska, New Jersey, South Carolina, Utah, and Iowa

- Date: 2026-12-08
- Task: K-657. Builds on K-651 and decision 0660 (the state code adapter interface), decision
  0661 (the 51-jurisdiction source survey), and decision 0369 (free sources and keys are approved
  in advance).

## Context

Decision 0661 surveyed every state code. K-657 builds the five states assigned to it. Each host
was read on 2026-12-08 with the Kestrel User-Agent at the shared rate. Where the survey's cheaper
source turned out to exist, the loader takes it; this file records the source actually used and
every deviation from 0661.

## Sources

| State | Source used | Requests for a full read | robots.txt and terms | Cite |
| --- | --- | --- | --- | --- |
| NE | `nebraskalegislature.gov/laws/browse-statutes.php`, `browse-chapters.php?chapter=N` (captions), `display-chapters.php?chapter=N` (text) | 2 per chapter, about 90 chapters | `Crawl-delay: 3`; disallows only the three search pages; disclaimer read, no bar; public law | `Neb. Rev. Stat. § 48-1104` |
| NJ | `www.njleg.state.nj.us/api/downloads/statutes/pub.njleg.gov/Statutes` (catalog) and `pub.njleg.gov/statutes/STATUTES-TEXT.zip` | 1 catalog + 1 zip (41 MB, 84 MB text) | `Allow: /`; disclaimer read, no bar; public law | `N.J. Stat. Ann. § 10:5-12` |
| SC | `scstatehouse.gov/code/statmast.php` → `titleN.php` → `tNNcNNN.php` | 1 master + 44 titles + about 500 chapters | disallows images, dashboard, query, and vote-history paths; code allowed; disclaimer read, no bar; public law | `S.C. Code Ann. § 1-13-80` |
| UT | `le.utah.gov/xcode/code.html` → the title list → one XML per title | 2 index files + one XML per title (96) | `Crawl-delay: 10`; disallows templates, includes, and a few audio pages; disclaimer says legislative text is free of copyright; public law | `Utah Code § 34A-5-106` |
| IA | `legis.iowa.gov/law/iowaCode` → the title pages → one XML per chapter | 1 index + 16 titles + about 1,000 chapters | disallows `/chambers/`; disclaimer restricts AP images, not the text; public law | `Iowa Code § 216.6` |

No key is needed for any of the five. The default 1 request a second applies except Nebraska's 3
seconds and Utah's 10 seconds, which `PoliteClient` reads from `robots.txt`.

## Deviations from decision 0661

1. **Nebraska** is still a page source, but the print-friendly whole-chapter page carries every
   section's text, so a chapter costs two requests (its caption list and its text) instead of one
   request per section. The site's `Last updated May 27, 2026` is the stamp.
2. **New Jersey** is a bulk source, not the per-title LIS gateway. The Legislature's download
   catalog exposes `STATUTES-TEXT.zip`, one file for the whole code, and its `DateModified`
   value is the stamp.
3. **South Carolina** matches 0661, but its chapter page also carries `HISTORY:` and
   `Editor's Note` blocks; the parser drops them. The site publishes no per-page date, so the
   units carry no stamp and a run reads the code again; the content hash writes nothing when a
   section is unchanged.
4. **Utah** uses one XML per title instead of per-section HTML. The title list names each title's
   version token, which is both the XML filename's stem and the stamp, so an unchanged title is
   skipped.
5. **Iowa** uses the per-chapter `_slim.xml` file the chapter list already links, not the HTML
   page. The Code year in the URL is the only listing-level marker, so it is the stamp; a new
   year reads every chapter again, and `--force` re-reads within a year.

## Text kept

Only the statute text and captions are stored. Nebraska's `Source:` and `Annotations` blocks, New
Jersey's `L.` history lines, South Carolina's `HISTORY:`/`Editor's Note` blocks, Utah's
`<histories>`, and Iowa's `history`, `references`, and `footnotes` blocks are dropped. No
annotation or editorial note from any publisher is read or stored.

## Consequences

- The five states add one module each (`statutes/states/ne.py`, `nj.py`, `sc.py`, `ut.py`,
  `ia.py`), one fixture directory each, and one test file. No shared loader file changes.
- A full read is one request for New Jersey, about 160 for Utah, about 180 for Nebraska, and
  about 1,000 for Iowa and South Carolina. The code is public law, so decision 0369 approves
  each source in advance.
