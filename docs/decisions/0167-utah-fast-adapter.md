# 0167 Utah fast adapter

- Date: 2026-11-26
- Task: K-132
- Builds on: decisions 0149 (UT row, section 1), 0151 (UT amendment), 0150 (framework), 0045
  (legislature keys), 0014 (source precedence)

## Context

The owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter
in parallel, one session per task. This is the Utah one.

Decision 0151 changed Utah's plan. The bill page loads a keyless JSON file per bill,
`le.utah.gov/data/<session>/<bill>.json`, with an ETag, every action at a millisecond local time,
and the counts of each recorded vote. So a watch set of 30 or fewer bills can be read every
cycle. The glen `billlist`, which needs a free developer token the Legislature issues, gives
every bill's update time, and Utah asks that it be read at most once an hour.

Checked on 2026-11-26 with the decision 0003 recording User-Agent, at the site's Crawl-delay:
- `le.utah.gov/robots.txt` is `User-agent: *`, `Crawl-delay: 10`. It disallows
  `/DynaBill/svotes.jsp` (member positions), the floor and committee video archives, and
  `/templates/` and `/includes/`. `/data/` and `/billlist.jsp` are allowed.
- `glen.le.utah.gov/robots.txt` is a 404, so there are no rules.
- The bill JSON answers with `ETag` and `Last-Modified`. `billlist.jsp` is built per request and
  has neither.
- The keyless reading calendars are on `www.utleg.gov`, which answered 403 to the survey's
  User-Agent (decision 0151). glen's `calendars` needs the key. No calendar is read.
- The 2027 General Session runs January 19 to March 5, 2027, per the session box on
  `le.utah.gov`. Open States' pinned scraper has January 20 to March 6, marked "TODO: correct
  dates when published".
- The pinned Open States Utah scraper reads the same per-bill JSON. Its session identifiers are
  `2026` for the 2026 General Session and `2025S1` for a special session.

## Decision

1. **Package.** The package is `kestrel_ingest.adapters.ut_legislature`, with source
   `ut-legislature`. It is Utah's primary source in `fast.registry`. Open States keeps running
   as the backstop (decision 0014).
2. **Cycle.** Cron starts the runner every 5 minutes. `PoliteClient` honours the 10-second
   Crawl-delay, so a cycle reads at most 25 payloads, about 4 minutes, and ends before the next
   start. The 0151 limit of 30 would take 5 minutes, which is the whole interval, so the watch
   set is at most 25 bills.
3. **What a live cycle reads, in order:**
   1. The change lists, each at most once an hour:
      - the glen `billlist`, when `UTAH_API_KEY` is set;
      - `billlist.jsp`, which shows new bills and new substitutes.

      A bill whose time moved is queued.
   2. The watch set:
      - bills whose last JSON put them on a floor reading calendar (`lastActionOwner` names a
        calendar) or on a committee agenda for today (`agendaList`);
      - then bills customers watch;
      - then bills with an action in the last 24 hours.

      At least 5 requests stay for the queue.
   3. The queue: failed bills first, then bills a change list named. A bill that fails 6 runs is
      reported and dropped.
   4. Without the key, a rotation through every listed bill uses what is left. This is a slow
      backstop, about 1,000 bills at up to 25 a cycle. With the key, glen is the change list and
      there is no rotation.
4. **Bills customers watch.** These are read from `app.watchlist_items` through the dispatcher's
   role (`KESTREL_INGEST_DATABASE_URL`), which may already read that table. The runner itself
   still connects as the normalizer, which may not read `app`. The read is optional: without the
   URL, or when the read fails, the watch set has only the calendar and recent bills. No schema
   change is needed.
5. **The key is never stored.** The glen URL holds the token in its path. The raw object, the
   cursor and every error message use `<UTAH_API_KEY>` in its place. The glen payload gets no
   conditional GET, because its URL would be kept in the cursor.
6. **The glen shape is unknown.** The developer page documents only the URLs. No payload has been
   seen, because Kestrel has no token yet.
   - `parse_glen_billlist` accepts only a list of objects (bare, or the one list in an object),
     each with a bill number key and an update time key.
   - Anything else raises `ShapeChanged`. The run is then partial, the change list waits, and the
     watch set still runs.
   - Its tests use hand-written bodies, marked as such. A recorded fixture is owed once the owner
     has the key.
7. **Matching Open States.** Open States reads the same JSON, so actions are written its way:
   - the description as given, plus ` [owner]` when it names a committee or the rules;
   - the chamber from the action class: H the House, S the Senate, G the governor (no chamber),
     anything else no chamber;
   - the local date.

   Both sources then give each action one rule 8 hash, and precedence keeps one copy. Session
   identifiers follow Open States too (`2026`, `2025S1`). `ensure_ut` writes the session row in
   Open States' shape, with the official dates, and whichever source writes it first keeps it.
8. **Votes.**
   - A `voteID` with `voiceVote` "0" (floor) or "" (committee) is a roll call: ayes, nays, and
     absent or not voting, from `voteStr` ("71-0-4").
   - A voice vote ("1") has no counts. It is not stored, and its action says what happened.
   - Member positions are only on the disallowed `svotes.jsp`, so Utah roll calls have no casts.
   - The vote-sum test checks instead that every floor roll call adds up to the chamber's seats:
     75 in the House, 29 in the Senate.
   - When another source already holds the same roll call (chamber, date, ayes, nays) with member
     positions, the Utah copy is left out. The K-03 dump has such rows. Without this rule the
     primary's takeover would replace a roll call with names by one without them.
9. **Committees and hearings.** Committee votes and hearings use the committee ids in the bill's
   `agendaList` (`ut-legislature/SSTEDW`). Those committees sit beside Open States' copies, as
   with Oregon (decision 0157).
10. **Sessions.** The runner follows the current general session (`<year>GS`). From December it
    follows the next year's, because prefiled bills are numbered in December. The first run is a
    silent backfill of that session, about 1,000 bills in 2.8 hours. A later new session starts
    live, so each of its bills announces itself once. Special sessions stay on Open States.
11. **Freshness.** `ingest.freshness_targets` holds one row per adapter. Its target is 5 minutes,
    in session, for the watch set. Spec section 5 also states the 1-hour target for the other
    bills, which holds only with the key.

## Consequences

- With no key, only the watch set is fast. The rest of a session's bills are read within hours
  through the rotation and the hourly listing (new bills and substitutes), and within 6 hours
  through Open States.
- The owner signs up for the developer token and stores it as `UTAH_API_KEY` in the
  `production` environment (decision 0045). The first glen payload should then be recorded as a
  fixture. If its shape is not one `parse_glen_billlist` accepts, the parser needs a change
  before the hourly target holds.
- The watched-bills read needs `KESTREL_INGEST_DATABASE_URL` in the worker's environment, which
  the dispatcher already uses.
- The cron line is committed commented out. It is not deployed until the owner says so (decision
  0149, section 1).
- The `ut-legislature` and Open States committees for one Utah committee are two rows until a
  later task merges them.
