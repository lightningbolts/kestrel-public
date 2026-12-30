# 0253: The House floor schedule and the House and Senate committee meetings

- Task: K-113
- Date: 2026-11-26
- Builds on: decision 0149 (section 1, the checklist every fast adapter follows, and the three
  US schedule rows), 0151 (the amendment; nothing in it changes K-113), 0150 (the fast adapter
  framework), 0092 (free official vote and bill sources approved in advance)
- Owner's approval: the owner approved the decision 0149 build order on 2026-11-26 and chose to
  build every adapter in parallel, one session per task

## Context

A lobbyist wants to know, days ahead, when a bill they follow is on a committee agenda or on the
House floor schedule. Kestrel had no source for either at the federal level: BILLSTATUS records
a hearing or a floor vote only after it happens.

Three official sources carry the schedules. None needs a key, all are free, and all are the
chambers' own record (decision 0092, AGENTS.md rule 1). Checked while recording the fixtures on
2026-11-27:

| Source | robots.txt | What it gives | Conditional GET |
| --- | --- | --- | --- |
| Bills This Week, `docs.house.gov/floor/Download.aspx?file=/billsthisweek/<Monday>/<Monday>.xml` | None (404) | The Majority Leader's floor schedule for the week: each measure, its category (suspension or under a rule), and a `remove-date` when it is dropped | No validators (the download handler sends `Cache-Control: private`) |
| The Bills This Week Atom feed, `docs.house.gov/BillsThisWeek-RSS.xml` | None (404) | Every update of every week since January 2020 | `If-Modified-Since` answers 304; its ETag does not |
| House committee meeting feeds, `docs.house.gov/Committee/RSS.ashx?Code=<code>`, 23 committees | None (404) | Each committee's recent meetings, newest change first, with the meeting XML as the enclosure; `pubDate` moves when a meeting is edited | No validators |
| House meeting XML, `docs.house.gov/Meetings/<...>.xml` | None (404) | Date, time, room, status (`S`cheduled, `R`escheduled, `P`ostponed, `C`ancelled), and one `BR` document per measure | ETag and Last-Modified |
| Senate hearings, `www.senate.gov/general/committee_schedules/hearings.xml` | `/robots.txt` redirects to a "not found" page, so no rules | The coming Senate committee meetings, each with an `identifier`, a `last_update`, the committee code, the measures in `AssociatedDocument`, and the `matter` text | ETag and Last-Modified; 304 checked |

## Decision

1. **One adapter, `us-schedules`** (`kestrel_ingest.adapters.us_schedules`), with the
   `parse`, `live` and `record` modules every fast adapter has (decision 0149, section 1).
   It writes `core.hearings` and `core.hearing_items` through `pipeline.commit.commit_meeting`,
   the one writer of bill tables (decision 0008). It is a registered fast adapter with
   `primary=False`: BILLSTATUS owns the Congress bills, and this adapter never makes one.

2. **The week XML, not the Atom feed.** The Atom feed is 39 MB (1.5 MB gzipped) and keeps
   every update since 2020, so each change would store 39 MB raw (rule 3) several times a week.
   Every week in it is named by its Monday (201 weeks checked). So each run reads this week's and
   next week's XML directly: 2 small requests, stored raw only when the bytes changed (rule 4).
   A week not yet posted answers 200 with an HTML "File Not Found" page; the runner counts it
   and moves on.

3. **What is stored.**
   - **A floor week** is one `core.hearings` row of kind `floor`, `us-schedules:house-floor:<Monday>`,
     dated midnight Eastern on the Monday, location "House floor", with one item per measure.
     Each item's text is the measure, its title and its category
     ("H.R. 2332 – SHARE Act of 2026, as amended (Items that may be considered under suspension
     of the rules)"). The schedule names the week, not the day, so the row has no time of its own.
   - **A House meeting** is `us-schedules:house:<EventID>`, with the committee or subcommittee
     govinfo already uses (`AG22` is `govinfo/hsag22`). Each `BR` document is one item. Its
     `legis-num` is sometimes only an ordinal, so the bill comes from the description's own
     citation or the govinfo file name (`BILLS-119hr2347eas`). Report lines ("::") are skipped.
     A markup's items are `executive_action`; a hearing's are `other`.
   - **A Senate meeting** is `us-schedules:senate:<identifier>`. Its measures come from the
     `AssociatedDocument` rows with a bill prefix and from the citations in `matter`.
     Nominations (`PN`) are not measures. A business meeting's items are `executive_action`.
   - No congressional hearing item is `public_hearing`, because testimony is by invitation, so
     these meetings never show under "Hearings you can speak at".
   - A meeting with no measure keeps its subject as its one item, so the calendar says what it
     is.
   - A line about a bill Kestrel does not hold yet keeps its text with no bill. It is linked to
     the bill, with its `hearing.scheduled` event, the next time the meeting changes.
   - The House status maps `S` to `scheduled`, `R` to `changed`, and `P` and `C` to `cancelled`.
     Any other letter stops that meeting with a logged error (the run is partial), not a guess.
   - A Senate meeting still ahead that leaves the list is marked `cancelled`. The Senate list
     carries no status, and a dropped meeting is cancelled or postponed. A list with no meetings
     at all cancels nothing, because that is more likely a fault.

4. **Events**, on a live run only (rule 5), through `core.record_event()` (rule 26):
   - `hearing.scheduled` when a bill Kestrel holds first appears on a meeting or a floor week.
     Its dedupe key is the meeting's source key, so a bill alerts once a meeting.
   - `hearing.changed` for every bill on the agenda when the meeting's time, room or status
     changes. The key is the source key and the meeting's new hash. As for Washington's
     hearings, the hash covers the meeting, not its agenda.
   - `hearing.changed` with `removed: true` when a bill is taken off an agenda or a floor week.
   - The alert reads "On the House floor schedule for the week of Nov 30, 2026", "Taken off
     the House floor schedule for the week of ...", or "Taken off a hearing agenda: <committee>,
     <time>". Other wording is unchanged.

5. **Polling.** Cron starts the runner every 5 minutes:
   - the two weeks (2 requests) and the Senate list (1 conditional GET) on every start;
   - the 23 House feeds every 15 minutes. Only a feed whose bytes changed is parsed. Only a
     meeting dated from yesterday on whose `pubDate` moved is fetched (1 request each).
   - The first run (no cursor) is a backfill: rows, no events (rule 5).
   - Every payload is stored raw before parsing (rule 3) and only when it changed (rule 4).
   - All requests go through `PoliteClient`: the rule 13 User-Agent, robots.txt, and 1 request
     per second per host.

   The first sweep costs about 40 requests. A quiet start costs 3, or 26 when the feeds are due.
   The freshness target is one `ingest.freshness_targets` row, 15 minutes in session, because
   the table holds one target an adapter. Spec section 5 lists both targets: 15 minutes for the
   floor schedule and 30 for committee meetings. A House meeting edit is stored within 15 to 20
   minutes, and a Bills This Week or Senate change within 5 to 10.

6. **Cron.** The line is in `infra/cron/crontab`, commented out. A merge to `main` installs that
   file on the worker, and the owner turns the line on (decision 0149, section 1).

## Consequences

- A bill on a committee agenda or the House floor schedule alerts days ahead, from the
  chambers' own schedules. The bill page's hearing panel and the hearings calendar show the US
  meetings beside the states'.
- The House committee codes are fixed in `parse.HOUSE_COMMITTEES` (the 119th Congress list from
  `docs.house.gov/Committee/Committees.aspx`). A new Congress can add a committee; a feed that
  stops answering is a logged error.
- Re-adding a bill to a meeting it was dropped from sends no second `hearing.scheduled`. The key
  is one a meeting, and the agenda keeps no history of removed lines.
- The Senate floor schedule is not in this task. The LIS floor part of K-151 covers the Senate
  floor.
- What still needs a live run (Kestrel-1 is offline): a Bills This Week update stored within
  15 minutes, and a new or changed House meeting within 30 minutes, measured against the
  sources' own update times, once the owner turns on the cron line.
