# 0159 The North Carolina fast adapter

- Task: K-112
- Date: 2026-11-26
- Builds on: decisions 0149 (section 1, the NC row), 0150 (the fast adapter framework), 0151,
  0092 (free vote sources approved in advance), 0014 (source precedence)
- Owner's approval: the owner approved the decision 0149 build order on 2026-11-26 and chose to
  build every adapter in parallel, one session per task.

## Context

North Carolina comes from the Open States scrapers, about 6 hours behind in session. The General
Assembly publishes keyless RSS feeds, documented on `www.ncleg.gov/About/Webservices`, and among
them is a change list: `ChamberActionsByDay/<year>/<H|S>/<from>/<to>/RSS`, every action one
chamber took in a date range. Decision 0151 left the NC row unchanged.

The source was checked again on 2026-11-26 while recording fixtures:

- `www.ncleg.gov/robots.txt` allows every path used here and sets `Crawl-delay: 2`.
  `webservices.ncleg.gov` has no robots.txt (404).
- Neither host sends an ETag or Last-Modified (the feeds are generated per request behind
  Cloudflare), so a conditional GET is not possible.
- A feed item's title carries a .NET type name (`HB 34 - <>f__AnonymousDelegate0...`) instead of
  the bill title. Its link (`/BillLookup/2025/H34`) names the bill. Its guid (`H34_155775`) is
  the action's own id and is unique per action. Its pubDate is midnight Eastern: a date, no time.
- `BillHistory/<year>/<bill>/RSS` gives the title and every action with its chamber. It does not
  give sponsors, versions, or roll calls. The bill page (`BillLookUp/<year>/<bill>`) gives all
  three, and each roll call row links its transcript.
- Every sampled transcript's names add up to its printed counts once a group printed as "None"
  is read as empty.
- The House numbers all its measures from one sequence (H1 is HR 1, H2 is HB 2), and so does the
  Senate. The session's bill list (`LastActionByYear/2025/All/RSS`) has 2,342 bills.

## Decision

1. **The adapter is `kestrel_ingest.adapters.nc_ncleg`** (source `nc-ncleg`), on the K-105
   framework. It is North Carolina's primary source in `fast.registry`; Open States keeps running
   as the backstop.
2. **Change list.** Each start reads both chambers' ChamberActionsByDay feeds from 2 days ago, or
   from the last day read if that is earlier, to today. That is two requests at the 2-second
   crawl delay. The feeds carry dates only, and a late entry can carry an earlier date, so the
   window always re-reads the last two days. The cursor keeps every action id it has committed
   within the window. A bill is fetched only when the feed shows an action id the cursor has not
   seen, or when an earlier run failed it (up to 6 runs, then it is reported).
3. **Per changed bill:** its BillHistory feed (on webservices, at 1 request a second), its bill
   page (on www, at 2 seconds), and each roll call transcript the page lists that has not been
   read before. The task names only BillHistory and the transcripts. The bill page is added
   because sponsors, versions, and the list of a bill's roll calls are found only there, and a
   snapshot is the whole bill.
4. **Roll calls are read once.** The cursor keeps each transcript's SHA-256 with a digest of its
   row on the bill page (time, subject, counts, result). When the row is unchanged, the
   transcript is read back from the raw store and not from the site. That read is not a new
   fetch, so it writes no new `ingest.raw_objects` row. A corrected roll call changes its row,
   and the transcript is fetched again.
5. **Identity.** The session key is the biennium's first year (`2025`), as in Open States. The
   bill key is the link's chamber and number, with the type from the history feed's title (House
   Bill, House Joint Resolution, House Resolution, and the Senate's three). HR and SR are simple
   resolutions. `ensure_nc` writes the jurisdiction, chambers, and session only where no row
   exists. The 2025 session is dated from January 8, 2025, the day the House adopted its
   temporary rules (HR 1). It has no end date because it has not adjourned sine die.
6. **Votes.** Ayes are aye and Noes are nay (rule 9). An excused absence is `absent` and an
   excused vote is `excused`, as Open States maps them. A veto override needs three fifths of
   those present and voting (N.C. Const. art. II, sec. 22). The threshold list has no value for
   that, so an override's threshold is `other`. A tabling motion or a previous question is
   procedural. A transcript whose names do not add up keeps its counts, drops its casts, and is
   marked `count_failed`, so its alerts wait for review.
7. **Shape checks.** The bill page and the transcripts are HTML with no published schema. Each
   parser raises `ShapeChanged` when a section, label, or position heading it reads is missing
   or new. One check: every roll call link on the page must have its row. The bill then fails
   and is retried; no partial bill is stored. The pages may change without notice.
8. **First run.** With no cursor, the run reads the feeds (so the first live run knows the action
   ids it has seen) and the bill list, then writes every bill as a backfill: no events and no
   deliveries. Progress is saved every 25 bills. At the crawl delay, the backfill takes about
   3 seconds a bill plus 2 seconds a roll call, several hours in all.
9. **Cron.** `*/2 * * * *` under `flock -n`. The line is in `infra/cron/crontab`, commented out
   until the owner turns it on.

## Consequences

- In session, a quiet poll costs two requests. An action reaches `core.bill_events` in the run
  after the General Assembly posts it, within 2 minutes plus about 3 seconds a changed bill. That
  meets the 5-minute target unless a burst of more than about 60 changed bills lands in one
  window.
- Not covered:
  - **Extra sessions.** North Carolina numbers an extra session's bills apart from the regular
    session's. They are left to Open States; the adapter reads the regular session only.
  - **Late roll calls.** A roll call posted after its action, when the bill has no later action,
    waits for the bill's next action or the Open States backstop. Votes are electronic and post
    at once, so this is expected to be rare. The live check should confirm that.
- What needs a live run (Kestrel-1 is offline and the General Assembly is not sitting):
  - the 5-minute freshness check against a real posting;
  - the full backfill against production, which matches Open States' stored NC bills by key.
    Bills match by key; actions match by `action_hash`, which assumes Open States stored the
    same action text the bill page shows;
  - turning on the cron line.
