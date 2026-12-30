# 0459 Alabama reads ALISON on alaleg.gov

## Context

The Alabama adapter (`al-alison`, K-120, decision 0236) read the ALISON GraphQL API at
`alison.legislature.state.al.us`. On 2026-11-30 the Legislature moved ALISON to `alaleg.gov`.
Every run since has failed with `FetchFailed: alSessions: HTTP 308`. The new site is a new app
over a rebuilt API at `https://alaleg.gov/graphql`:

- It answers 403 to a request without `X-Requested-With: XMLHttpRequest`, the header the site's
  own pages send. No other header is needed: no `Origin`, no `Referer`, no key.
- Introspection is off. The fields were read from the public site's JavaScript bundle (its
  `legislationSearch`, `instrumentDetailsQuery`, `instrumentHistoryVote`, `meetings` and
  `meetingDetails` queries) and checked against the API's own error messages.
- `alaleg.gov/robots.txt` answers 200 with the site's app page: the host has no robots rules.

The owner approved sending the header on 2026-12-03 (K-400). The source stays free and keyless
(rule 1, decision 0369).

## Decision

1. **Host and header.** Every request is one POST to `https://alaleg.gov/graphql` with
   `X-Requested-With: XMLHttpRequest` and no `Origin` or `Referer`, through `PoliteClient` (rule 13
   User-Agent, robots check, one request a second, TLS verified). The raw object of each request
   stores three parts: the request, the headers sent (`{"Content-Type", "X-Requested-With"}`) and
   the response (rule 3).

2. **What the new API serves, and where the adapter reads it.**

   | Before | Now |
   | --- | --- |
   | `instrumentHistories` rows by date | Each instrument's own `history`. The change list asks for the bills whose `lastActionDate` is on or after the day it reads from, with their history, and the parser keeps the rows dated from that day. |
   | a history row's `yeas`, `nays`; `alRollCall` | The row's `voteSummary { yeas nays abstains passes votes { vote member { id fullName } } }` |
   | `sponsor` text, `sponsorId`, `cosponsorIds`; `alMembers` | `sponsor { id fullName lastNameFirstInitial body }` and `cosponsors { id fullName body }` inside the instrument; member ids are numbers |
   | `agendaItems` by bill or meeting; `alMeetings` | `meetings { agendaItems }`; the meetings ahead from `alUpcoming` |
   | `limit` up to 2,500 | `limit` up to 1,000 (`PAGE = 1000`) |
   | `since` as a string | `DateTime`: a day (`2026-05-11`) is read as midnight Central |

   Each history row is rebuilt into the flat shape the adapter compared before (instrument
   number, session, the row's fields, and `yeas` and `nays` from `voteSummary`), so the cursor's
   history digests keep their meaning. The move changed every file URL's host and nothing else;
   the digest reads a URL on `alaleg.gov` as it was on the old host. Checked on the recorded 2026
   First Special Session: every digest the old cursor held equals the digest of the same bill
   read from alaleg.gov, and so do the meeting digests.

3. **The change list and `lastActionDate`.** The change list now filters bills by
   `lastActionDate`, not rows by date. On 2026-12-03, 6 of the 2026 Regular Session's 1,638 bills
   had a `lastActionDate` other than their latest history date, 3 of them earlier. A row on such
   a bill can be missed by the windowed poll; the daily full sweep (every bill of the session)
   reads it, as it reads a row entered late under an older date.

4. **Meetings and agendas.** The meetings were renumbered in the move. A meeting's `linxId` is
   the id the old site used, and every agenda item's `meetingId` still names it. The adapter
   keys meetings and hearings by `linxId` (`al-alison/meeting/<linxId>`), so stored hearings
   keep their keys. The site lists an agenda item under the meeting whose `id` equals the item's
   `meetingId`, which on the new numbering is another meeting. `alAgenda` therefore asks for
   each meeting's `linxId` and its `id`, and keeps an item only for the meeting its own
   `meetingId` names. The meeting lists ask for meetings synced from the Legislature's system
   (`syncedWithLinx`): asking a custom meeting for its `linxId` fails the whole answer. A custom
   meeting, which the old site did not list either, is not read.

5. **Hearings come from the meetings ahead.** A bill's answer no longer carries its agenda
   items. A bill's hearings are the upcoming meetings whose agendas list it: the live poll reads
   them with the change list, and a backfill reads them once a run. A bill first read after its
   meeting has passed gets no hearing for it; hearings already stored stay, as they always have.

6. **Sponsors** (decision 0418). The member ids decision 0418 reads are served, inside the
   instrument. The prime sponsor is stored under `lastNameFirstInitial` ("Boyd (B)"), the
   printed form the old `sponsor` text carried, which now adds an initial for some members. When
   the bill's stored prime sponsor name is a printed form of the same member ("Boyd", or the full
   name), that name is kept, so a sponsor that matches no person is not removed and added again.
   Cosponsors come in family-name order now, not in the old order; the stored ordinals move
   quietly on a bill's next read, with no event. A member no longer serving has no chamber; the
   cosponsor then takes the bill's origin chamber, as before. A cosponsor with no name is counted
   (`cosponsors_unknown`), as before.

7. **Votes** (rule 9). Y is aye, N nay, A present, P not voting, as before. A roll call's casts
   are the members' `fullName`. Each `alBills` answer whose roll calls are written is stored once
   more under `al-alison-votes`, the source `pipeline.precedence` names for Alabama roll calls,
   and the votes point at that copy, as they pointed at their `alRollCall` answers. The recount
   (K-361, decision 0432) reads stored payloads of both shapes. Stored votes are not written
   again. The new names differ from the old for four members: "Greg Barnes" (was "Gregory
   Barnes"), "Mary Moore" ("M. Moore"), "Brock Colvin" ("William Brock Colvin") and
   "J.T. 'Jabo' Waggoner" ("J. T. 'Jabo' Waggoner"). In the 2026 Regular Session, where old and
   new roll calls would mix, decision 0432's proof can then find more than one member missing,
   and a short roll stays flagged instead of filled. A session read wholly from the new site
   prints one name per member.

8. **Test sessions.** The site lists test sessions: "Orgtest" (`2026OS2`) and "**Orgs Test**"
   (`2026OS`), both dated inside 2026-08-18 to 2026-11-01. A session whose name says "test" in any
   case, or whose abbreviation is a numbered organizational session (`2026OS2`; the Legislature
   holds one organizational session a term), is never read: it makes no `core.sessions` row and
   is never watched, even when the site flags it current. Organizational sessions such as
   `2027OS` were already skipped, because they pass no bills.

9. **The cursor.** A cursor written before the move loads as it is: the same keys, the same
   digests, the same `max_id`, the same agenda items. A meeting it kept has no new-site id
   (`site_id` is optional). The next start is a live poll, not a backfill. The adapter name, the
   source `al-alison` and the bill keys (`2026RS/HB1`) are unchanged.

10. **Not read.** Budget isolation resolution entries (`birs`) name the same roll calls as the
    history rows. Fiscal notes (`fiscalNotes`) are not read by this adapter. Decision 0301's
    Alabama row still names the old host; the fiscal note work that reads it will need the new
    one.

## Consequence

- The adapter runs again with no change to the schema, the cursor or the job schedule.
- Every stored Alabama bill version's URL is on the old host. When a bill is next read, its
  versions carry the new URL under the same key, and the normalizer treats a version whose URL
  changed as a new document: it clears the version's text, diffs and summaries and extracts
  them again, with no event. Only bills that change are read again (point 2), so this happens
  once per bill, as each one moves. Keeping the stored text across a host move would be a change
  to `pipeline.commit`, outside this task.
- A new unknown field or a missing one stops the run with `ShapeChanged`, as before.
