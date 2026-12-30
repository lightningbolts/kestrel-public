# 0839 A rules schema for every jurisdiction, and Washington's WAC and State Register

- Date: 2026-12-22
- Task: K-938. Builds on decisions 0071 (executive orders), 0329 (PDC lobbying), 0599 (the RCW
  from the Code Reviser), and 0613 (statute fetching).

## Context

Lobbyists follow agency rulemaking as closely as bills: a bill's real effect often arrives as a
rule a year later, and comment periods and hearings are where they act. Kestrel had no rules.
Washington's Code Reviser publishes both halves free on `lawfilesext.leg.wa.gov`, the same host
the RCW comes from (robots.txt is a 404, checked again on 2026-12-22):

- The Washington Administrative Code (WAC), a directory tree laid out like the RCW's, with a
  listing date and size for every file.
- The Washington State Register (WSR), one folder per year and issue, one `.htm` per filing, an
  issue table of contents, and `AgencyWac.htm`, the list of every agency name the register has
  used, the agency it files under, and its WAC titles.

`core.statute_*` could not hold rules: the statute load marks every node it did not see in a
jurisdiction removed, and `core.statute_codes` allows one code per jurisdiction.

## Decision

### Schema (Alembic `k938_rules`)

Tables in `core`, made for any jurisdiction, with the owner and grants every `core` table has
(the normalizer writes, the web, ingest and ML roles read; rule 2). Closed sets are `text` with a
`CHECK` (rule 27).

- `rule_codes` (one row per code: `wac` now; the CFR and other states later), `rule_nodes`
  (title, chapter, section; the shape of `statute_nodes` with child and section counts, a
  `status` of `current` or `repealed`, and the source's disposition words), `rule_texts` (one
  row per section per as-of date, like `core.statutes`), and `rule_statute_refs` (a section's
  statutory authority and the RCW cites in its text).
- `agencies` (name, jurisdiction, parent, WAC titles; unique normalized name per jurisdiction).
- `rule_filings` (one per register filing: kind, agency, title, summary, the filed, published,
  comment deadline, intended adoption, effective and expiry dates, the earlier filings it
  continues, the source URL, stamp, key, content hash, `changed_at`, and raw object),
  `rule_filing_sections` (adds, amends, repeals, or, for a preproposal, mentions),
  `rule_filing_statutes` (authority or implements, with the stored statute node when there is
  one), `rule_filing_bills` (with how it matched), and `rule_hearings` (date, time, place, link).
- `rulemakings`: the filings of one rulemaking from preproposal to final rule, with its stage
  and next date.
- `rule_events`, written only by `core.record_rule_event()`, which inserts on a unique
  (jurisdiction, type, subject, dedupe key) and returns null for a repeat, as
  `core.record_event()` does for bills (rule 26). Types: `filing.published`, `filing.changed`,
  `hearing.scheduled`, `section.added`, `section.changed`, `section.repealed`. Rule events are
  not bill events: `core.bill_events` needs a bill, and alerts on rules are a later task.

Indexes cover every foreign key and the reads a page will need: filings by jurisdiction and
date, open comment periods, by agency, by rulemaking, by cited section and statute in both
directions, by bill, full-text search on filings and texts, and a trigram index on titles.

### The WAC (`wa-wac`)

- Walk the root, each title's listing, and each chapter's listing; fetch only files whose
  listing stamp changed (rule 4), as the RCW walk does. Each title folder holds one whole-title
  file of over 1 MB; its heading is in the first few KB, so the title heading is read with a
  ranged request for the first 8 KB (`206 Partial Content`, stored like any payload, rule 3).
- A chapter file holds the chapter heading, its section table, and its "Disposition of sections
  formerly codified" list. A section in that list is stored with status `repealed` and the
  source's words (for example "Repealed by WSR 26-24-033, filed 11/23/26, effective 12/24/26");
  the Code Reviser removes the section file itself, so the chapter file is the only record of a
  repeal. A section neither listed nor disposed of is marked removed after a complete chapter
  read. A chapter file must name the expected chapter in its Citations field and have a
  heading plus at least one listed section or disposition; the title file must name its
  expected WAC title and have a CaptionsTitles heading. A malformed chapter or section payload
  is parsed before any write and, rather than publishing partial changes or events, the whole
  chapter is left for the next run with its old stamps. Removed chapter directories and title
  directories are reconciled after a complete validated listing, removing their descendant
  nodes and current statute references; removed sections likewise lose their references and
  regain them when restored. A table in a section is kept one row per line, cells apart by
  " | " with empty cells kept in place, so the text, its hash, and a later redline see the
  numbers in their columns. Repeated fields under one `Citations` field are appended in
  document order, never overwritten.

### The State Register (`wa-wsr`)

- Each run reads `AgencyWac.htm`, then each issue's listing and table of contents, then only the
  filings whose listing stamp changed. A live run reads this year's issues (last year's too in
  January); `--backfill` reads every year the listing has, `--since YEAR` from that year. Years
  come from the listing or today's date, never from code.
- **Kind** comes from the filing's own type line: preproposal statement of inquiry
  (`preproposal`), proposed rules (`proposed`, or `supplemental` when the filing says
  "Supplemental Notice to WSR" or "Continuance of WSR"), `expedited`, `emergency`, permanent rules
  (`final`), "Withdrawal of ..." (`withdrawal`), notice of public meetings (`notice`), and
  anything else, such as an agenda, a notice of appeal, or a policy statement (`other`).
- **published_on** is the issue's official publication date, the first and third Wednesdays of
  each month (RCW 34.08.020), worked out from the issue number (`26-24` is the third Wednesday
  of December 2026, December 16). The recorded 2026 issues 01 to 24 confirm the numbering
  follows that schedule even though the directory posted each issue up to six days earlier. The
  contents file or directory stamp never moves a stored date, so reposting contents does not
  change a filing.
- **Missing contents.** A filing whose issue contents file or contents row is not available
  keeps no listing stamp and keeps the contents-derived metadata (agency and published date) it
  already has, so it is read again until the row arrives. A filing that will never have a row
  is retried through 60 days after its issue date; after that its listing stamp is kept so it is
  not fetched on every run for ever.
- **Agency.** The table of contents names agencies the way `AgencyWac.htm` does and lists a
  board's filing under the board and again under its department, so the name that is not the
  filing's own agency line is the filing's agency ("Board of Nursing", parent "Health,
  Department of"). Names normalize by reading "X, Y" as "Y X", lower case, without punctuation or
  a leading "the", so "Agriculture, Department of" and "DEPARTMENT OF AGRICULTURE" are one agency.
- **Rulemakings.** The newest filing is ordered by filed date when every filing has one, else
  by register number; a missing filed date leaves the stage date null. A filing joins the
  rulemaking of the earlier filing it continues, named only by
  "... was filed as WSR", "Adopted under notice filed as WSR", "Supplemental Notice to WSR", or
  "Continuance of WSR" (and, for a withdrawal, the filing it withdraws). Other WSR numbers in a
  filing, such as "the commission recently adopted rules, under WSR 26-11-022", are not its
  chain. A filing that cites none starts its own rulemaking. The key is the earliest number in
  the chain; a filing that joins two chains merges them. The stage is the newest filing's kind
  (a withdrawal makes it `withdrawn`); the next date is a proposal's earliest hearing, comment
  deadline, or intended adoption, an expedited rule's objection deadline, or an adopted rule's
  effective date (an emergency rule's expiry when the filing states one). A notice and an
  `other` filing have no rulemaking.
- **Statute links.** Cites under "Statutory Authority for Adoption" (or a preproposal's "Statutes
  Authorizing ...") and "Statute Being Implemented", sections and chapters, lists included,
  link to the live `core.statute_nodes` row with that cite when one is stored.
- **Bill links, only on a certain match.** A session law, "chapter 18, Laws of 2026", matches the
  one Washington bill of that biennium whose `session_law_cite` is that chapter or whose final
  action reads "Chapter 18, 2026 Laws"; a bill number named with it ("SHB 2088 (chapter 18, Laws
  of 2026)") must be that bill, or nothing links. With no bill for the chapter, the named bill
  number links in the biennium of the law's year (`number_and_session`). A bill named with no
  session law links only when its sentence names one session year. Two candidates, a conflict,
  or no year link nothing. A bill reference deduplicates by bill identity including its
  biennium (rule 6), so "HB 1000 (chapter 18, Laws of 2025). HB 1000 passed in the 2023
  legislative session." keeps both references. A special session's law ("Laws of 2025, 1st sp.
  sess.") is not read.
- **No contact details.** The paragraphs that name people (comments to, assistance for persons
  with disabilities, agency personnel, proponent, "contact") are never read; title, summary, and
  hearing place are scrubbed of email addresses, phone numbers (including a contiguous ten-digit
  run, unless it is part of a recognised WAC citation), and the personal name given as a contact
  ("call Jane Smith at ..."), never an agency name, and a hearing place stops before a meeting
  ID or passcode. A filing's `source_url` is how a reader reaches the agency.
- **Titles from a purpose.** A filing with no title label is named from its purpose, preferring
  a whole clause (for a purpose such as "This rule-making order amends chapter 16-104 WAC,
  Shell eggs—Standards, grades and weight classes, by:" the title is "Chapter 16-104 WAC, Shell
  eggs—Standards, grades and weight classes"), else its whole first sentence, else a cut at a
  word with "…"; a title never stops on a dangling connector or punctuation.

### Change detection, events, runs

- A filing's `content_hash` covers every parsed field, the issue, the published date, and the
  agency; a WAC text's covers its title, body, and history. The same hash writes nothing, and a
  listing stamp that did not change is not fetched (rule 4). Events compare the filing's
  substantive fields apart from repaired contents metadata: filling in a missing contents row
  emits nothing, while a real amendment received while a row was missing still emits
  `filing.changed` and its `hearing.scheduled`. A section whose stored status is `repealed` is
  always fetched when its file is listed again, so a restored section returns to `current`.
- A backfill writes no events (rule 5). A run is a backfill with `--backfill` or `--since` (past
  years are history), or when nothing of its source is stored yet, so a first run never alerts
  on history. A live run writes
  `filing.published` for a new filing, `filing.changed` for a changed one, `hearing.scheduled` for
  each hearing date and time not stored before, `section.added` for a new section in a chapter
  already stored, `section.changed` for a new text, and `section.repealed` when a current
  section moves to the disposition list.
- `--dry-run` reads the listings only (stored like every fetch) and counts the files a run
  would fetch; it writes nothing to `core`.
- 1 request per second through `PoliteClient` (no entry in `HOST_RATES`, decision 0613), the
  Kestrel User-Agent, and fetches done one at a time. The crontab lines (the register daily at
  13:07 UTC, the WAC weekly on Saturday at 10:17 UTC, a day apart from the RCW walk on the same
  host) are committed commented out, to be turned on after the first backfills are run by hand.

### Backfill size (listings counted on 2026-12-22 at 1 request per second)

- **WAC, full backfill:** 228 titles and 2,994 chapters. A sample of 40 chapter listings held
  23.3 files each (932 files), so about 69,800 files (the chapter files and about 66,800
  sections). Requests: 1 root + 228 title listings + 228 heading-folder listings + 228 ranged
  heads + 2,994 chapter listings + about 69,800 files, about 73,500 in all: about 20.5 hours at
  1 request per second. A weekly run with nothing changed reads about 3,450 listings (about
  58 minutes).
- **Register since 2021:** 17,288 filings in 2021 through 2026 (2,976, 2,889, 2,890, 2,942,
  2,894, 2,697; the 2027 issue folders exist and are empty). Requests: the root, the agency table,
  7 year listings, 168 issue listings, 144 tables of contents, and 17,288 filings, about 17,600:
  about 4.9 hours. A daily run reads about 27 listings plus that day's new filings (an issue holds
  about 120 to 150).

## Consequences

- Rules, filings, and rulemakings are stored with their links, ready for a page and for alerts;
  no page or alert reads them yet.
- Another code (the CFR, a state's administrative code) adds a `rule_codes` row and an adapter,
  with no schema change.
- Fetching is serial. Pipelining fetches with parsing and writes, as decision 0613 did for
  statutes, would shorten the WAC backfill if its time matters.
- Only the register's 2026 layout was recorded. Older years are expected to share it (the
  register's own index says the per-issue files run from 05-19 on), but a year that does not
  parse logs its errors and writes nothing for those filings.
