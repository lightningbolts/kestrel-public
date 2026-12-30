# 0599 The Revised Code of Washington from the Code Reviser's file server

- Date: 2026-12-05
- Task: K-168 (the Washington slice). Builds on K-167 (the roadmap), decision 0071 (orders: events
  belong to bills), decision 0369 (free sources are approved in advance), and decision 0251 (grants
  in a migration in schema.sql's order).

## Context

Kestrel already parses Washington bill text into sections and reads the cite of each amendatory
section (`core.bill_version_sections.amends_cite`, K-17). Production held 32,843 such sections
citing 6,629 distinct RCW sections across 4,216 bills on 2026-12-05, and `core.statutes` was
empty, so no page showed which law a bill changes. Spec section 18 names "RCW text from the Code
Reviser" (weekly) as the source, and spec section 19's acceptance check for Current law is that
every `amends_cite` in the Washington 2025-26 versions resolves to a stored statute. K-168 said the
exact source needed the owner's approval; decision 0369 since approves any free source whose terms,
robots.txt, and the law allow our use, so this file records the source instead of asking.

## Source survey (2026-12-05)

| Host | What it serves | robots.txt | Used |
| --- | --- | --- | --- |
| `app.leg.wa.gov/RCW/` | The official reading site: one page per title, chapter, and section | `User-agent: * / Disallow: /` | No. Never read by Kestrel. Its pages are the "official copy" a law page links to. |
| `lawfilesext.leg.wa.gov/law/RCW/` | The Code Reviser's own files behind that site: an IIS directory tree, one folder per title and chapter, one HTML file per title, chapter, and section, each listing line with the file's date and size | none (404), so nothing is disallowed | Yes |
| `lawfilesext.leg.wa.gov/law/RCWArchive/<year>/` | Each year's chapter tables of contents | none | No: tables of contents only, no section text |
| `lawfilesext.leg.wa.gov/law/RCWPDF/` | The same tree as PDF files | none | No: the HTML files carry the same text with its structure |

The statute text is public law; spec section 1's source table lists "RCW text from the Code
Reviser" as a public record. Kestrel stores only the text, captions, history, and notes the Code
Reviser publishes with each section. No key is needed. The Kestrel User-Agent and 1 request per
second per host apply (rules 12 and 13) through the shared `Fetcher`.

No bulk archive of the whole code is published: the chapter files hold only each chapter's table
of contents, and each section's text is its own file (about 50,000). So:

## Decision

1. **Adapter `wa-rcw`** (`kestrel_ingest.statutes`). A run walks the tree: the RCW folder, each
   title's folder (its title file folder and its chapter folders), and each chapter's folder.
   Every listing and every file goes through `Loader` (R2 and `ingest.raw_objects` first, rule 3).
   A file is fetched only when its listing stamp (date and size) differs from the stamp stored on
   its node, so a weekly run reads about 3,200 listings (about an hour) and the changed files. The
   first run reads every file (about 15 hours); it commits after each folder, so a stopped run
   resumes where it left off.
2. **Weekly, Sunday 10:17 UTC**, with a freshness target of 8 days (`ingest.freshness_targets`,
   not in-session only) on the health page. `job.sh rcw-start` starts the first read by hand, under
   the cron run's lock. The links are rebuilt daily at 13:47 UTC (`statutes links`), after the
   night's text jobs. Both run in the catch-up lane of `slot.sh`.
3. **Three tables, one writer** (rule 2: `kestrel_ingest.statutes.store`; Alembic
   `k168_rcw_statutes`):
   - `core.statute_nodes`: one row per title (`RCW 49`), chapter (`RCW 49.46`), and section
     (`RCW 49.46.020`) with its level (text with a CHECK, rule 27), parent, sort key, heading,
     the file read, the official copy's URL, and the listing stamp. A node the source stops listing
     gets `removed_at`, set only after a complete walk (every title, no cap, no failed listing),
     so a partial read never marks law as gone.
   - `core.statutes` (spec section 4, which held no rows) gains the session-law history, the Code
     Reviser's notes, `first_seen_at`, and the raw object and run. One row per section per as-of
     date: `as_of` is the day, in Washington's zone, the text was first read in that form. `sha256`
     covers title, body, history, and notes as canonical JSON, never the file's bytes, so a
     re-saved file with the same law writes nothing (rule 4); a change adds a row, and a second
     change on the same day replaces that day's row. A section with versions by effective date
     ("Effective until January 1, 2027." and "Effective January 1, 2027.") keeps every version in
     its body, each led by its caption.
   - `core.statute_bill_links`: one row per bill section and statute, with the kind of change:
     `amends` (from `amends_cite`), `repeals` (every RCW section cite in a repealing section),
     `recodifies` (the section cites on a recodifying section's first line), and `adds` (the
     chapter named in "A new section is added to chapter 49.46 RCW"; its cite is the chapter's).
     K-168's sketch also had `mentions`; nothing fills it yet, so the CHECK leaves it out until a
     task does. A link may name a statute not stored yet; the pages link only stored ones. The
     rebuild is a set difference, so a run with no change writes nothing.
4. **No events.** Statute changes write no `core.bill_events` (decision 0071). An alert on a
   watched statute is a later task.
5. **Pages.** `/law` lists the codes Kestrel stores, `/law/wa` the RCW's titles, and
   `/law/wa/RCW-<cite>` a title's chapters, a chapter's sections, or a section's text, history,
   and notes, each with the official copy's link, the as-of time and source, and the bills whose
   sections change it (linked to the version and section that does). Every bill count links to
   that list. The bill text page puts "Amends RCW 49.46.020" (or Repeals, Recodifies, Adds a
   section to chapter ... RCW) above each section, linked to the statute's page. The pages use the
   dashboards' `.dash` look (decision 0449), as the executive orders pages do.
6. **Acceptance check.** `python -m kestrel_ingest.statutes check --session 2025-2026` lists every
   cite amended in that session's versions with no stored statute and exits 1 if there is any.
   Run it after the first full read.

## Other states

Not in this change. Each state's code is its own later task, one at a time, after a survey like
decision 0071's (robots.txt, terms, whether the compiled code's annotations are claimed by a
publisher; only statute text is taken). Their free sources are approved in advance by decision
0369 when that survey finds the terms and robots.txt allow our use.

## Consequences

- The first production read takes about 15 hours of polite fetching. Until it finishes, `/law/wa`
  shows the titles read so far and the bill text links appear only for stored statutes.
- `app.leg.wa.gov` stays unread; if the Code Reviser ever adds a robots.txt to lawfilesext that
  disallows us, the shared `Fetcher` refuses the reads, the run fails, and the health page shows
  the source as stale. Kestrel keeps the stored law.
- A section the legislature repeals keeps its stored rows and page, marked as no longer listed.
