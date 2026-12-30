# 0186: The Delaware fast adapter

- Task: K-143
- Date: 2026-11-27
- Builds on: decision 0149 (section 1, the DE row), 0150 (the fast adapter framework), 0151 (the
  survey amendment), 0014 (source precedence)
- Owner's approval: the owner approved the decision 0149 order on 2026-11-26, and chose to build
  every adapter in that order in parallel, each in its own session.

## Context

Open States reads Delaware about every 6 hours. Decision 0149 found an official, keyless source
that is faster: `legis.delaware.gov`, the General Assembly's own site, which needs no key and costs
nothing. Decision 0092 approves such a source in advance when it is accurate and near real time.

The site was checked on 2026-11-27, between the 153rd General Assembly (2025-2026) and the 154th
(2027-2028):

- `robots.txt` answers 302 to the site's 404 page, so no path is disallowed. The adapter reads
  through `PoliteClient` anyway: 1 request per second and the rule 13 User-Agent.
- `/RSSFeeds` links eight stage feeds (Introduced, Committee, Out of Committee, In Lieu, Stricken,
  House Passed, Senate Passed, Governor Signed). Each link answers 301 to `/rss/RssFeeds/...`.
  All eight were empty on 2026-11-27, because no General Assembly was sitting.
- `/DailyRecords/Detail?date=YYYYMMDD` holds each day's Introduced, Passed Senate, Passed House,
  House Defeated and Nominations rows inline. It also names the committees that reported or
  assigned bills that day. Each committee's rows come from a POST to
  `/json/DailyRecords/GetDailyCommitteeReports` or `GetCommitteeAssignmentWorkflow`. A day with no
  activity answers 200 with no rows.
- `/AllLegislation` names the current General Assembly in a hidden field (154 on 2026-11-27).
  `/json/AllLegislation/GetAllLegislation` lists its bills, 20 rows a page. It had 1,964 rows for
  the 153rd and none yet for the 154th.
- `/BillDetail?LegislationId=N` is the bill page: sponsors, long title, synopsis, the session law
  chapter, text links, and the links between a bill and its substitutes and amendments.
- The actions, roll call lists and member votes are JSON, read by POSTing the empty Kendo grid
  form (`sort=&group=&filter=`) to `GetRecentReportsByLegislationId`,
  `GetVotingReportsByLegislationId` and `RollCall/GetRollCallVoteByRollCallId`. A GET answers
  302.

## Decision

1. **Change lists.** Every poll reads the eight feeds and the Daily Record of today. When the last
   day read was earlier, it also reads that day's record, which has the rows posted late that day.
   It reads the committee lists each record names. Each list payload is stored raw first (rule 3),
   with one `ingest.raw_objects` row. A row's signature is its display text, its status and its
   step times. The cursor keeps the last signature of each row. A row whose signature moved names
   one bill. The feed links change with each General Assembly, so the RSS page is read once a day,
   together with the All Legislation page. A count other than eight feeds is logged as an error.
   The run does not fail.

2. **One bill is a family.** Rule 6 makes a substitute a version of its bill: HS 2 for HB 151 is HB
   151. The adapter reads the page of the id a row names, follows "View Parent Bill" up to the bill
   itself, then follows every "View Substitute" link down. It reads at most 8 pages, so a loop in
   the links cannot run forever. The bill and its substitutes commit as one snapshot, keyed
   `153/HB 151`. Its parts are the pages, the bill's actions, and each member's roll call list and
   roll calls, all in one `raw_objects` row. The bill's own action history already holds the
   substitute's actions, named "HS 2 for HB 151 - ...". So the actions come from the bill only, and
   the prefix is stripped before the action is classified. The texts of every member are versions.
   The sponsors are those of the newest member. An amendment is never a bill. A row that names only
   an amendment (SA 1 to SB 27) reads that amendment's bill.

3. **Votes.** The site's codes are Y (aye), N (nay), X (not voting), C (conflict of interest,
   stored as not voting) and A (absent). V (a vacant seat) is no cast. An unknown code fails the
   bill, because the adapter does not guess. The site's NotVotingTotal already counts the
   conflicts, so the reported counts are YesTotal, NoTotal, NotVotingTotal and AbsentTotal. The
   sum test holds for every recorded roll call. The requirement SM is `majority_elected`, 2/3 is
   `two_thirds_elected`, and 3/5 is `three_fifths_elected`. A roll call with no totals and no
   members (SCR 124 in the House, 2026-01-13) is a voice vote, stored with no casts. A chamber's
   second passage of a bill (after the other chamber amended it) is a concurrence.

4. **Sessions.** The General Assembly is the biennium: the 153rd is 2025-2026 (first year is
   2 × GA + 1719). Its core.sessions identifier is "153", with `bill_numbering` true. The runner
   writes it when the site names a new General Assembly. It starts on the second Tuesday of January
   of the first year and ends on June 30 of the second, when the Delaware Constitution ends the
   regular session. An existing row (from Open States) is left as it is. Out of session the runner
   reads once a day (decision 0149, section 1).

5. **The backfill.** The first run (no cursor) notes every change list row as seen. It then reads
   every bill of the current General Assembly from the full list and commits them as a backfill:
   no events and no deliveries (rule 5). It saves its place after each list page and each 25
   bills, so a stopped backfill resumes. At 1 request per second, the 153rd's about 2,000 bills and
   their roll calls take about 2 hours. Until the backfill ends, a poll is not run. A bill whose
   read fails is kept in the cursor and read again on the next run. Its rows are marked seen only
   after it commits.

6. **Precedence.** `de-legis` is the primary source for Delaware (`fast/registry.py`). A bill that
   Open States already wrote is taken over by its identity (session, type, number), as for
   Washington.

7. **Freshness target:** 5 minutes in session (`ingest.freshness_targets`, spec section 5). The
   cron line is in `infra/cron/crontab`, commented out until the owner's word.

## Consequence

- The tests run on the site recorded once on 2026-11-27: the RSS page and its feeds, the All
  Legislation page and list, the Daily Records of 2026-01-12 to 14 with their committee lists, and
  every bill those name (`tests/fixtures/de_legis/README.md`). The site keeps no history, so the
  tests cut each answer back to the day they play.
- These checks need a live run in session (from January 12, 2027, when the 154th General
  Assembly convenes):
  - The RSS item format. All eight feeds were empty when recorded, so `feed_changes` is a loose
    parse.
  - Whether today's Daily Record fills during the day, or only after the day ends. If only after,
    the feeds carry the 5-minute target alone.
  - That Open States' Delaware session identifier is "153"-style, so takeover and the session row
    match. Also, that Open States' action descriptions hash like ours.
  - That an action reaches `core.bill_events` within 5 minutes.
- Known gaps: roll calls on an amendment are not read (only each bill's and substitute's own); a
  substitute's earlier substitute (HS 1 when HS 2 replaced it) is read only when a page links it;
  and the full list may shift during a long backfill, which the daily poll then covers.
