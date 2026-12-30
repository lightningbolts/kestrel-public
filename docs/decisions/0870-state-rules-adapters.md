# 0870 State rules adapters: Virginia, Iowa, Illinois, Louisiana

## Context

Decision 0862 asks for rules adapters for every usable source, built and tested but left off in production. This is the first batch of states. Terms and `robots.txt` were read again on 2026-12-23 before any fixture was recorded.

| State | Code | Register | `robots.txt` | Terms |
| --- | --- | --- | --- | --- |
| Virginia | Law Library JSON API | RSS feed, issue contents, notice pages | 10 seconds on law.lis; none on register.dls | Both print a Commonwealth of Virginia "All rights reserved" footer; the Law Library offers the API to developers |
| Iowa | Word file per chapter | Word file per rulemaking document | only `/chambers/` closed | no bar on reuse (AP photos excepted) |
| Illinois | JCAR files on ftp.ilga.gov | not built | 10 seconds; the folders used are open | no bar on reuse |
| Louisiana | Word file per title part | monthly Word file | none | LAC 1:I.§315: rule text may be reproduced; notes, contents and other apparatus need written consent |

## Decision

- All four states write the shared `core.rule_*` tables. No migration: no closed value set grew.
- `rules/state.py` holds what the adapters share. Each state module parses its source into those shapes. `rules/docx.py` reads Word files for Iowa and Louisiana.
- **Louisiana:** store rule text and headings only. Authority notes, historical notes and tables of contents are not read, so Louisiana sections have no history line and no statute links from authority notes. Storing them needs the Office of the State Register's written consent.
- **Illinois:** the code only. The Illinois Register files were not judged clean enough for this batch.
- **A register needs its code.** A register run reads nothing until that state's code is stored, so the rules pages never list a state without code.
- **Change detection.** Illinois and Louisiana use listing or `Last-Modified` stamps, then a content hash. Iowa skips a walk when the publication date has not moved, then hashes each file. Virginia's API has no stamps: a chapter's sections are read again only when its section list changed, or a stored final or emergency filing naming it has taken effect since. An amendment that the Virginia register never announced is therefore missed until a run with `--force`.
- **Backfill.** A first load writes no events. Events start after one whole walk finishes without an error.
- **Off in production.** The schedule lines are committed commented out (storage, decision 0862). Nothing starts a first load by itself.

## After review

One rule now holds for every state source: **an answer that does not prove it is the page asked for changes nothing.** It removes no rule, moves no cursor, stamp or publication date, and the run records an error, so it is read again.

| Answer | Proof asked of it |
| --- | --- |
| Virginia API list or section | the title, agency, chapter and section numbers asked for |
| Virginia issue contents | its own volume and issue, and at least one notice |
| Iowa agency, chapter and bulletin lists | the heading (with the publication date), the whole table, and for chapters the agency number |
| Illinois folder listing | the folder's own path in its heading |
| Louisiana issue file | at least one item with a log number |

- **Empty lists** (`rules/state.py`). A list with no entry removes nothing and is an error where entries are stored under it; an empty list of titles is always an error. Where nothing is stored it writes nothing, no node and no stamp, and is not an error, so a source's real empty folder does not keep a first load from finishing.
- **Proven empty.** An Iowa chapter list whose every row says Reserved, and a Louisiana chapter whose sections all say Reserved, show that nothing is there. The removal limit still applies.
- **Illinois numbers.** A file that takes the number of another file of its Part, read again or not, refuses the whole Part.
- **--titles.** A run of chosen titles removes nothing, so in Louisiana it also saves no file stamp: the next whole run reads those files again.
- **Known gap.** A part that disappears whole from a Louisiana file is not removed, because a title can have several files. Check it before Louisiana is turned on.
- **--since.** A register run with `--since` never records a whole walk.
- **Counts.** Every code run counts sections again (only changed counts are written), so a stopped run's counts are repaired by the next.

## Measured

Measured 2026-12-23 into a local Postgres from the real sources. Bytes are row sizes scaled by each table's size with its indexes, after a `vacuum full`.

| First load of a sample | Sections | Rows | Bytes with indexes | Per section | Requests | Time |
| --- | --- | --- | --- | --- | --- | --- |
| Virginia, part of title 1 | 200 | 521 | 0.41 MB | 2.1 KB | about 545 | about 1.5 hours |
| Iowa, agency 11 | 370 | 1,130 | 1.20 MB | 3.2 KB | 47 | 47 s |
| Illinois, title 1, Parts 100, 220, 230, 240 | 241 | 447 | 0.59 MB | 2.5 KB | 244 | 41 min |
| Louisiana, titles 1 and 4 | 567 | 1,454 | 1.70 MB | 3.0 KB | 3 | 8 s |

The Virginia load was stopped inside a large chapter, so its requests and time include sections it had fetched and not yet written. An unchanged second run of the Illinois sample took 3 requests and 31 s and wrote nothing.

| Register, one issue | Filings | Requests | Time |
| --- | --- | --- | --- |
| Virginia 43:08 (every two weeks) | 20 | 22 | 23 s |
| Iowa bulletin of 2026-12-09 (every two weeks) | 112 | 114 | 115 s |
| Louisiana 2608 (monthly) | 53 | 2 | 3 s |

The 185 filings and their child tables took 1.9 MB with indexes, about 10 KB each. A year of the three registers is about 4,000 filings, or about 40 MB.

### Full load, estimated

| State | Size of the source | Sections | Database | First load |
| --- | --- | --- | --- | --- |
| Virginia | not counted | 30,000, assumed | about 65 MB | at least 4 days at 10 s a request |
| Iowa | 1,758 chapter files, counted by a dry run | about 15,000, from 8 a chapter in the sample | about 50 MB | about 30 min |
| Illinois | 54,476 section files, counted by a dry run | about 54,000 | about 135 MB | about 6.5 days |
| Louisiana | 153 Word files, counted by a dry run | about 40,000, from the two files sampled | about 120 MB | under 30 min |

About 370 MB for the four codes, before the registers. The Virginia total and the Louisiana total are the weakest: check them on the first load. The raw files are stored outside the database.

## Consequence

Turning a state on is an owner decision: run the first load by hand with `--backfill`, then uncomment its line. Virginia's copyright footer and Louisiana's §315 limit should be weighed before either is shown publicly.
