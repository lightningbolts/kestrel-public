# 0187 Rhode Island roll calls and text versions from the legislature's own hosts

- Task: K-153
- Date: 2026-11-27
- Builds on: decisions 0151 (which added this task, RI row), 0150 (the fast adapter framework),
  0149 (section 1, the checklist every fast adapter follows), 0095 (a state's own roll call feed
  takes over the bill source's copy), 0092 (free official vote sources are approved in advance),
  0057 (version keys)

## Context

The owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter
at once, one parallel session per task. This is the K-153 session's record.

Rhode Island's bill status host, `status.rilegislature.gov`, has `Disallow: /` for every agent,
so Kestrel never fetches it and Rhode Island's bills, actions and sponsors stay with Open States
(which runs under its own robots check, decision 0043). Two hosts of the General Assembly are
allowed (both answer 404 for `robots.txt`, checked again on 2026-11-27 while recording):

- `votes.rilegislature.gov`: each chamber's list of the session year's days
  (`/Votes/House`, `/Votes/Senate`), a page per day with one card per roll call (the calendar
  item, the bill, the motion, the tallies), and a report per roll call (`/Votes/House/Report/
  22991`) with the time to the second and each member's vote. The pages are rendered on the
  server; the host sends no ETag or Last-Modified.
- `webserver.rilegislature.gov`: the year's House and Senate text indexes
  (`/BillText26/HouseText26/HouseText26.html`, `/Billtext26/SenateText26/SenateText26.html`),
  one row per document with a PDF and an HTML link. They answer a conditional GET of their own
  ETag with an empty 304 (checked while recording).

Open States' Rhode Island scraper (read on GitHub, not imported) writes bills as `HB 7001` and
`SB 2001` in session `2026`, takes its roll calls from the older `webserver.rilegislature.gov/
HVotes` pages, and copies version links from the disallowed status host, with no version date.

The source is the legislature's own, free and keyless, and posts each roll call as it is taken,
so decision 0092 approves it in advance. Each report carries a note that it "is not an official
record ... The final and official vote is reported in the Journal". The tallies are the chamber's
own electronic roll call, and the journal prints the same roll call later.

## Decision

1. **One adapter, `kestrel_ingest.adapters.ri_rilegislature`** (the task's `ri_votes`, named by
   0149's `<code>_<host>` layout), source `ri-rilegislature`. It owns no bills, so its
   `fast.registry` entry has `primary=False`, like the hint sources. It is Rhode Island's
   roll call feed in `precedence.ROLL_CALL_SOURCE` and its version feed in the new
   `precedence.VERSION_SOURCE`. Its freshness target is 15 minutes in session
   (`ingest.freshness_targets`, spec section 5).
2. **Each poll (cron every 5 minutes; once a day out of session).**
   - Both day lists, stored raw only when their SHA-256 changed.
   - Each listed day not read yet, today and yesterday (votes post through the day), and any day
     cut short or waiting for a bill: the day page, stored raw when it changed.
   - Each card on a bill core holds and not stored yet: its report, stored raw, then written with
     `commit_bill_votes`. A card whose bill core lacks waits, with no request, for up to 288
     runs (a day). A card that names no bill is counted and skipped: attendance roll calls, the
     consent calendar as a whole, and a reference the page cut short (`ITEM 14 2525 SUB A as
     amended` loses its year and chamber, on the report too). Kestrel does not guess the
     chamber from the number, and Open States keeps those roll calls.
   - A conditional GET of both text indexes. A changed index is stored raw, and each document a
     bill lacks becomes a version (`commit.commit_feed_versions`).
   - A run spends at most 900 requests (15 minutes at 1 a second); the next start resumes.
3. **Bills.** The card's `2026-S 2955` is session `2026`, chamber letter `S`, number 2955. Rhode
   Island numbers bills and resolutions in one series per chamber, so the stored bill is the one
   whose type starts with that letter (`SB`, `SR`, `SCR`) and has that number. If there is none,
   or more than one, nothing is written.
4. **Votes.** Y is aye, N is nay, NV is not voting, and R (recused) is present: the member is in
   the chamber and does not vote. The printed tallies are the reported counts, so the vote-sum
   check runs on every roll call. The site prints no outcome, and the passage thresholds are the
   chambers' own rules, so the threshold is `other` and the result is left empty, not computed.
   'IN CONCURRENCE' (passing the other chamber's bill, or agreeing to its amendments) is passage.
   Casts are linked by surname to the one member serving in that chamber that day. A presiding
   officer printed by title (`Mr. Speaker`, `Madam President`) stays unlinked, because the
   report does not say who presided.
5. **Versions.** The key is the site's own document name (`S2955`, `H7008A`, `H7008Aaa`); the
   label is `Introduced`, `Sub A`, `As Amended`, `Sub A As Amended`, and so on; the URL is the
   PDF; the date is empty, because the index gives none. One document under two hosts or schemes
   is one document (`precedence.doc_name`: its file name, lower case):
   - the feed adds no document the bill already has from any source;
   - the bill source (Open States) adds no document the feed holds (`commit._write`), so one
     document is announced once whichever source sees it first.
   A new version on a live run records `version.added` and queues its `fetch_text` job, so the
   K-85 and K-86 text path (PDF, plain-text fallback, OCR) reads it on the worker (rule 24).
6. **History (rule 5).** The first run is a backfill: it reads every listed day and both
   indexes, stores their roll calls and versions, and records no events and queues no text jobs.
   It may take several starts: the June 11 House day alone links about 100 reports. The cursor keeps when it started,
   and a roll call taken before then is history wherever it is first stored, as is a document
   the backfill listed whose bill arrived later.
7. **A changed page stops the run.** A page without the headings, cards, tallies or rows the
   parser knows raises `ShapeChanged`. The run fails with that error and writes nothing from the
   page.
8. **Cron.** The line is in `infra/cron/crontab`, commented out, until the owner says to turn it
   on (decision 0149, section 1).

## Consequences

- A Rhode Island floor roll call reaches `core.votes` and `vote.recorded` within one poll of
  its posting (5 minutes, inside the 15-minute target), and a new text version within one poll
  of its index row. Open States' later copy of the same roll call (same chamber, date, ayes and
  nays) is taken over without a second alert (decision 0095).
- Posting lag is not measured: the 2026 session ended in June, and the Senate's November 5
  sitting held attendance roll calls only. The live check waits for the 2027 session in January,
  when the indexes move to `BillText27`. The runner reads the index of the current year.
- A roll call on a reference the page cut short has no Kestrel copy from this feed. Open States
  still brings it, hours later.
- A report corrected after it was first stored is not read again.
- Fixtures were recorded with the rule 13 User-Agent at 1 request per second: both day lists,
  four days with every report they link to, two June 11 reports with cut-short references, and
  both text indexes (about 220 KB gzipped).
