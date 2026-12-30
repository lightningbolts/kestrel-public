# 0671 State codes: California, New York, Indiana, and Alabama; Kansas stays skipped

- Date: 2026-12-08
- Task: K-662. Builds on K-650 and decision 0661 (the state code source survey), K-651 and
  decision 0660 (the parallel state loader and the West Virginia Code), decision 0369 (free
  sources and keys are approved in advance), decision 0045 (the New York key), and decision 0618
  (linear cite regular expressions).

## Context

Decision 0661 surveyed every state code source and recorded California and Kansas as skips.
K-662 was asked to revisit the five states an earlier batch left out. Each one now has a free
official source, or a recorded reason not to build it:

- **California** is behind a Cloudflare challenge on `leginfo.legislature.ca.gov`, but the
  Legislature's bulk download host is open and already used by Kestrel's California bill
  adapter.
- **Kansas** was a skip because `ksrevisor.gov/statutes/` answers 403. The task asked for the
  Legislature's own `kslegislature.gov` site if it allows a read.
- **New York** has the Senate's Open Legislation API and a free key on the worker.
- **Indiana** was described as an API source in 0661, but the API carries no code; the General
  Assembly publishes the code as per-title files on `iga.in.gov`.
- **Alabama** was a GraphQL page source in 0661; the Legislature now points Kestrel at its own
  keyless REST API.

Only statute text is in scope. Annotations, editorial notes, and headnotes are never taken.

## Source survey (2026-12-08)

| State | Source | Strategy | Requests per full read | Cite | Verdict |
| --- | --- | --- | --- | --- | --- |
| CA | `downloads.leginfo.legislature.ca.gov/pubinfo_<year>.zip` | bulk zip (`CODES_TBL`, `LAW_TOC_TBL`, `LAW_TOC_SECTIONS_TBL`, `LAW_SECTION_TBL`, one `.lob` per section) | 2 (directory listing + newest zip) | `Cal. Lab. Code § 1102.5` | go-bulk |
| NY | `legislation.nysenate.gov/api/3/laws` and `/laws/{lawId}?full=true` | whole law per request | 1 + 137 | `N.Y. Lab. Law § 296` | go-bulk (keyed) |
| IN | `iga.in.gov/ic/<year>/Title_<n>.html` | whole title per request | 36 | `Ind. Code § 22-9-1-2` | go-bulk |
| AL | `alaleg.gov/api/code-of-alabama?page=<n>` | 500 rows per page | 120 planned (119 used) | `Ala. Code § 25-5-1` | go-pages (keyless JSON) |
| KS | `ksrevisor.gov/statutes/` and `kslegislature.gov/li/.../statute/` | — | — | `Kan. Stat. Ann. § 44-1004` | skip |

The California host has no `robots.txt` (404 on 2026-12-08), so the shared robots parser allows
the read; the statute text is public law. The New York API's robots file allows `*` and the key
is free (decision 0045). The Indiana host has no `robots.txt` (the single-page app answers any
path), and its code files are the Legislature's public law. Alabama's `alaleg.gov` has no
`robots.txt`, and its API is the Legislature's own keyless service. Decision 0369 approves these
free sources in advance.

Kansas is still a skip. On 2026-12-08 `ksrevisor.gov/statutes/` answered 403 to the Kestrel
User-Agent and to a browser User-Agent, and `kslegislature.gov/li/b2025_26/statute/` answered a
Cloudflare managed challenge (HTTP 403, "Just a moment...") for the landing page, a chapter, and
an article. No real fixture could be read, so no Kansas module is built. Kestrel keeps its stored
history and shows no Kansas code page (rule 10).

## Decision

1. **California is one bulk zip.** `plan()` reads the Apache directory listing, takes the newest
   `pubinfo_<year>.zip`, and uses its last-modified date as the unit stamp. `parse()` reads the
   code names from `CODES_TBL` (the archive has no `LAW_CODE_TBL`), the section rows from
   `LAW_SECTION_TBL`, and each section's CAML HTML from its `.lob`. The `CONS` row is skipped:
   the California Constitution is not a code. The cite shortens each code the way the state does
   (`Lab.`, `Civ.`, `Gov.`, `Pen.`, ...), so a cite is `Cal. Lab. Code § 1102.5`. A bill's
   "Section 1102.5 of the Labor Code", "Labor Code section 1102.5", and
   "Cal. Lab. Code § 1102.5" all resolve to it.
2. **New York is one whole law per request.** `plan()` reads the law list and returns one
   `?full=true` unit per law. The free key is read from `NEW_YORK_API_KEY` (else the worker's
   key file) and added only at request time by the new optional `StateCode.prepare(unit)` hook:
   the unit's `url` stays the raw object's identity and never holds the key, and a failed keyed
   request is logged under the key-free URL. Without a key `plan()` prints
   "ny: NEW_YORK_API_KEY is not set; skipping the New York code (rule 1)." and returns no units.
   `parse()` walks the law's document tree into a title root, its articles, and its sections;
   the cite is `N.Y. Lab. Law § 296`.
3. **Indiana is one HTML file per title.** The ALISON API's code endpoint carries no code, but
   `iga.in.gov/ic/2025/Title_<n>.html` is the whole title. The 2025 edition is the current one on
   2026-12-08; a later task moves `YEAR` when the 2026 edition is published. The host returns its
   single-page shell unless the request carries the code page as `Referer` and the
   `https://iga.in.gov` origin, so each unit carries those headers. `parse()` reads the title,
   article, chapter, and section headings and the section paragraphs, keeps the history
   paragraph apart from the text, and builds `Ind. Code § 22-9-1-2`; bill text writes
   `IC 22-9-1-2`.
4. **Alabama is the keyless REST API.** `plan()` walks 120 pages. The API publishes no total and
   no page-level stamp, so page 120 is a fixed ceiling (the code ended at page 119 on
   2026-12-08); each page still carries every row's own `updatedAt`. `parse()` turns the flat
   rows into title, chapter, article, division, and section nodes by their `type`, `displayId`,
   and `sortOrder`, and keeps each section's HTML text and history. The cite is
   `Ala. Code § 25-5-1`; bill text writes "Section 25-5-1, Code of Alabama 1975".
5. **Fixtures are recorded once and trimmed.** `tests/fixtures/k662_ca/` holds a directory-listing
   slice and a small zip with four codes and six sections copied from the real archive;
   `k662_ny/` holds the real law list and two whole laws; `k662_in/` holds a slice of the real
   Title 22 HTML; `k662_al/` holds the real first page cut to Title 1, Chapter 1, and three
   sections. No test calls a live host (rule 14). The cite parsers use linear patterns
   (decision 0618).
6. **The loader's one optional hook.** `statutes/states/__init__.py` documents
   `prepare(unit) -> (url, headers)` and adds `prepare_unit()`, which defaults to the unit's own
   URL and headers. `StatuteLoader.fetch_unit()` takes an optional `prepare` callable and records
   the payload under `unit.url`; `cmd_states` passes each code's hook. This is the only change
   outside the new state modules, fixtures, test, and this task.
7. **Kansas stays out.** No module, no fixture, no page. A later task may retry if the Revisor
   or the Legislature starts serving the code to the Kestrel User-Agent.

## Consequences

- A California run costs two requests when the zip is unchanged; a New York run costs the law
  list plus 137 laws; Indiana costs 36 title files; Alabama costs 120 pages. Each host keeps its
  own 1 request per second through `PoliteClient`, and the parallel loader can run the four
  states in the same window.
- A missing New York key skips New York instead of failing the run (rule 1); the key is never in
  a stored URL, a raw object row, or an error.
- The Alabama page ceiling is a maintenance cost: when the code grows past 120 pages, a later
  task raises `PAGES`. The API gives no cheaper count.
- Kansas has no law page, and its bill sections show no statute link until a source becomes
  readable. Nothing is mocked (rule 10).
