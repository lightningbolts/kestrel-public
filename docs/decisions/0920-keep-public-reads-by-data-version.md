# 0920 Public reads are kept until their data changes

- Date: 2026-12-24
- Task: K-1052. Builds on decisions 0031 (public caches hold no user data), 0287 (serve the last
  entry when a read fails), 0473 and 0834 (edge cache), and K-924 (public bill page).

## Context

Supabase bills every byte the database sends, and we are over the plan's 250 GB a month. For 9 to 24
December the web role read the same rows again and again: about 270,000 law pages a day, mostly
crawlers, over a code that changes a few times a year; 102 million dashboard rows; and the casts,
committee seats and districts behind each public roll call.

`sharedRead` did not help a reader who comes back a week later, for two reasons:

1. OpenNext puts the build's id in every key of the data cache (R2 and the regional cache), so each
   deploy starts it empty.
2. An entry with no tag is served for at most an hour.

## Decision

1. **One store, keyed by the data's version** (`apps/web/lib/kept.ts`). An entry is one object in the
   existing R2 bucket, `kept/<kind>-<shape>/<hash of the inputs>`, with no build id. It holds the version of
   the data it was read from. A reader who asks for that version is served it; any other version reads
   again and writes over it, so old versions do not pile up. An entry is never served past 30 days.
   A key names public inputs only, never a user, a workspace or a cookie.
2. **Law pages** (`lib/data/lawPages.ts`). One small read per code, shared for five minutes and at
   most ten minutes old, gives the versions:
   - text, tree, cross-references: the newest load of the code that changed something. A successful
     run whose counters show no write is passed over; a failed run, or a counter the page does not
     know, counts as a change.
   - bill counts: when they were computed, and how many there are.
   - linked bills and rules: all of those and the rules' read times. A page also asks one row, at
     most every five minutes, whether its bills changed. An empty list is asked about like any other.
     A section asks about its own links, whether or not their bills stand, so a bill that was removed
     and comes back is seen. A chapter, a title and the code's page ask about the bills they list. A
     bill that comes back to one of those moves the legislature's line in the small read per code.
   `core.statute_codes.loaded_at` is not a version: the daily links step moves it every time.
   The page is the same for every reader; a signed-in reader's own overlay is still read apart.
3. **Roll calls**. The page keeps its casts under a stamp of the bill's votes, their casts and
   everyone who cast one; and the chamber's committee seats and district plans once for all of the
   chamber's roll calls, each under a stamp of its own.
4. **Dashboards**. Each panel's rows, and each map's districts, are kept by `computed_at`. A figure's
   own page is sent that figure, not its whole panel.
5. **Topics**. A new topic was slow because the page also counts each of its words alone, one after
   the other. On 505,000 made-up bills, "wildfire insurance" reads 137 pages of the table and
   "insurance" 21,944. Each word's count now comes from the entry its own page uses, whatever the
   filters. The counts ask for their table pages ahead (`effective_io_concurrency`, for that
   transaction only). The text search's window dates, about 3 s to find cold, now outlive a deploy.

6. **First views.** The store is asked beside the page's first read, reads asked for together share
   one transaction, and a read with no entry does not wait for its version. Locally, with a delay
   added to the database and the store, a law page's first view takes the same time or less. The
   first roll call opened in a chamber takes about 40 ms longer, once, to fill the shared entries.

There is no purge step: a purge that failed would leave old data up, while a version that moved
cannot.

## What each kept read shows, and what moves its version

"Load" is the newest run of the code's loader that wrote something or failed. "Counts" is each
session's newest `statute_activity.computed_at` and number of rows. An entry is also read again 30
days after it was read, or sooner where a row says so. The row of a query that only filters is listed
when a change to it would change the result.

| Kind | Tables and columns shown or ordered by | What moves the version |
| --- | --- | --- |
| `law-base` | `statute_nodes` cite, level, parent, heading, official_url, removed_at, depth, section_count | Load |
| | `statutes` title, body, history, notes, as_of, url, first_seen_at | Load |
| | `statute_references` from_cite, to_cite; the named nodes' cite, level, heading (always the same code's) | Load |
| `law-tree` | `statute_nodes` as above, sort_key, child_count | Load |
| | `statute_activity` bills, computed_at | The session's counts |
| `law-edges` | `statute_references` from_cite, to_cite; `statute_nodes` cite, parent, removed_at | Load |
| `law-linked`, a part with nothing under it | `statute_bill_links` cite, kind; `bill_versions` id, label, ordinal; `bill_version_sections` heading, ordinal | Counts; the part's own stamp, every five minutes |
| | `bills` identifier, title, bill_type, base_number, stage, last_action_on, removed_at; `sessions` identifier | The part's own stamp |
| | `rule_statute_refs` code, cite, kind, statute_cite; `rule_codes` short, name; `rule_nodes` level, heading, status, removed_at; `rule_filing_statutes` cite, kind; `rule_filings` document_number, kind, title, action, filed_on, published_on, comments_close_on, agency_id; `agencies` name | The rules' and filings' newest finished read |
| `law-linked`, a larger part; `law-root-bills` | `bills` and `sessions` as above, of a listed bill | The listed bills' stamp, every five minutes |
| | the same, of a bill that is not listed | A removed bill, or one that came back: the legislature's set of removed bills. A list cut at its limit: the legislature's newest `changed_at`. A date or stage the daily restage moved: its newest run that moved one |
| | `statute_bill_links`, `bill_versions`, `bill_version_sections`, `statute_part_bills`, `statute_code_bills` | Counts; else a day |
| `vote-core` | `votes` id, chamber_id, committee_id, voted_on, voted_at, day_seq, motion, direction, record_kind, reported_counts, removed_at, for this roll call and the bill's others; `chambers` name; `committees` name | The roll call's stamp |
| | `vote_casts` person, name_raw, position, party and district (from `person_roles` and `districts` when the cast has none), for all of them. Totals, party majorities, split districts and changed sides are counted from these | The same stamp |
| | `people` given_name, family_name, full_name, sort_name, for everyone on any of them | The same stamp |
| | `person_roles` start_date, end_date, seat_label in the chamber; `committee_members` committee, role and `committees` kind in the session, for this roll call's members | The same stamp |
| | member title, term length, date of the vote | Read on every open, and in the version |
| `chamber-roster` | `committees` id, name, active; `committee_members` committee, person, role | The roster's stamp |
| `chamber-tiles` | `districts` plan_year, valid_from, valid_to, code, seats; `district_tiles` col, row | The plans' stamp |
| `panels` | `dashboard_panels` scope, panel, jurisdiction_id, session_id, computed_at, sources, facts; `dashboard_figures` and `dashboard_type_figures` id, chamber, grp, label, measure, value, ord, and whether they count bills | The panel's `computed_at`: the job writes panel and figures in one transaction |
| | `sessions` name, identifier; `jurisdictions` timezone | In the version |
| `district-rows` | `district_shapes` district, code, name, members, figures, type_figures; `district_maps` name | The map panel's `computed_at`, written in one transaction with them; the name is in the version |
| | `districts` kind | A day |
| `text-windows` | `bill_text_search` version_date, the first date of each search window | A week. Old dates give the same results (`textWindows`) |

A topic's own counts are not kept here: they stay in `sharedRead`, by time. A figure's page, a cursor
page of the code's bills, and an old law address are the same.

Writing the table found these gaps, now closed: an empty list of bills was never checked; a bill
missing from a list was not seen to come back; the restage moves `last_action_on` and `stage` without
`changed_at`; replacing a bill's text drops its links until the next links step, which may bring the
same counts; a roll call's stamp left out `voted_at`, `day_seq`, `record_kind`, the chamber's and
committee's names, and the names, parties and districts on the bill's other roll calls; years of
service, committee kind and district tiles waited for the entry's age; and so did a session's name on
a dashboard.

## When a kept result changes shape

An entry outlives the release that wrote it, so new code can be handed an old one. `KeptValues` in
`lib/kept.ts` names every kind and the type it holds, and `SHAPES` gives each a number that is part of
its place in the bucket. **A change to what a kind holds raises its number in the same change.** That
means a field added, removed or renamed, and also the same field read or counted another way. The new
release then starts that kind empty, and the old one, still running during a deploy, keeps its own
entries. A read whose kind is not in `KeptValues` does not compile.
`test/k1052-kept-shapes.test.ts` spells out each type to its last field and compares it with the
recorded one, so a changed type under an old number fails. It cannot see a changed meaning under the
same type: the author must. The old number's entries can be deleted by their prefix.

## Consequence

- After a load that changes a code, its pages show the new text within ten minutes. A bill's new
  title or stage shows on a law page within about ten minutes, as before.
- In session, the daily links step moves some codes' bill counts each day. Those codes' pages then
  read their bills and rules again that day, though not their text.
- A change made to law, dashboard or roll call rows by hand, outside a job, may not move a version.
  Delete the prefix `kept/<kind>-<shape>/` in the bucket, or wait 30 days.
- A law page opened again after five minutes sends one statement and one short row, also for a section
  no bill names. Before this check, such a section sent nothing.
- Where there is no store (tests, `next dev`), nothing is kept and no stamp is asked for.
- An R2 read is a small cost of its own; R2 charges nothing for the bytes it sends.
- **Not fixed:** the first count of a very common word still visits one table page for each match.
  Only a narrower stored copy of the bills' counted columns, or counts made ahead by a job, would
  avoid it, and both need a migration.
