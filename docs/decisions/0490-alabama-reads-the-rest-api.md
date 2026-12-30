# 0490 Alabama reads the Legislature's documented REST API

## Context

The Alabama adapter (`al-alison`, K-120, decision 0236) read everything from the GraphQL API
behind the ALISON site at `https://alaleg.gov/graphql`, with the header the site's own pages
send (decision 0459). That API is undocumented and its introspection is off.

On 2026-12-03 the Legislature pointed the owner to a documented API on the same host:
"ALISON 3rd Party Access", an OpenAPI 3 description at `https://alaleg.gov/api/docs/`, server
`https://alaleg.gov/api`, every operation a GET, no key and no header needed. It stays free
and keyless (rule 1, decision 0369). Probed that day at one request a second (K-432):

| Endpoint | Answer |
| --- | --- |
| `/sessions` | 200. Every session with `name`, `abbreviation`, dates, `current` and `ended`. The same sessions, names, dates and `current` flags as GraphQL. No prefile flag. |
| `/instruments/{session}` | 200. Every instrument of the session with its own fields: number, type, body, titles, subject, dates, act number, effective date, companion, text links, `lastActionDate`, `updatedAt`. No history rows, no votes, and sponsors only as names (`sponsorName`, `cosponsorNames`), with no member ids. 2026RS: 1,638 rows, 2.96 MB, about 1.3 s. An unknown session answers `[]`. |
| `/instruments/{session}/{nbr}` | 200 with one instrument; **204 with an empty body** for one the session does not hold. The number is case-insensitive. |
| `/meetings` | 200. The meetings from recent days on, each with its `linxId` (the synced meeting's id); a meeting made on the site has `linxId: null`. |
| `/agendas` | 200. The upcoming agenda items as one flat list, each with `meetingId`, session, instrument number and `hasPublicHearing`. |
| `/histories` (every documented form: by session abbreviation, id or name, `2025RS`, `2026SS1`, the session-only form, with a query string) | **500** every time. |
| `/birs/2026RS` | **500**. |
| `/fiscal-notes/2026RS/HB1` | 200: the bill's fiscal notes as PDF links. |

REST also leaves a null field out of its answer (a missing text link, a meeting's missing
`agendaUrl`), where GraphQL sends `null`, and gives an instrument's `id` as a number where
GraphQL gives a string.

## Decision

1. **REST for everything it serves; GraphQL only for what it lacks.**

   | Read | From |
   | --- | --- |
   | The session list | REST `/sessions` |
   | A session's bill list (the backfill, `--backfill`, the daily field sweep) | REST `/instruments/{session}` |
   | Each bill's own fields | REST `/instruments/{session}/{nbr}`, or the session's list when a run reads more than `BULK_AT` (40) of its bills |
   | The meetings | REST `/meetings` |
   | The agendas | REST `/agendas` |
   | The change list | GraphQL `alChanges`, `alHistories`, `alNewBills` |
   | Each bill's history, roll call votes and sponsor ids | GraphQL `alBillParts` |

   **The fields still read from GraphQL**, exactly:

   - `alChanges` / `alHistories` (`instruments`, filtered by session, `lastActionDate` since a
     date, paged by id): `changed { count data { id instrumentNbr history { calendarDate body
     matter amdSub amdSubFileUrl committee voteType rollCallNbr voteSummary { yeas nays abstains
     passes } } } }`. REST has no history at all (`/histories` answers 500), and its instrument
     list takes no date or id filter.
   - `alChanges` / `alNewBills` (instruments with id above the last seen): `newBills { count data
     { id instrumentNbr } }`.
   - `alBillParts` (instruments by session and number): `id sessionAbbreviation instrumentNbr`,
     `sponsor { id fullName lastNameFirstInitial body }`, `cosponsors { id fullName body }`, and
     every `history` row with the fields above plus `voteSummary { votes { vote member { id
     fullName } } }`. REST gives sponsors only as names, and the sponsor rows are keyed by the
     ALISON member id (decision 0418); it has no votes.

   `alSessions`, `alBillList`, `alBills`' own fields, `alUpcoming` and `alAgenda` are no longer
   sent. Stored `alBills` answers still parse, so `--recount` reads the raw objects stored before
   K-432.

2. **One bill, read both ways, is the same bill.** A bill's instrument is REST's fields merged
   with `alBillParts` (their ids must agree, else `ShapeChanged`). It is checked against the old
   instrument shape and goes through the same `bill_snapshot` as before. The adapter key
   `al-alison`, the bill keys, the meeting keys (`linxId`), the action hashes, the roll call keys
   and the cursor's history digests are unchanged. On every recorded bill, both paths make the
   same snapshot, roll calls, casts and hearings, and committing one after the other writes no
   row and no event (`test_k432_al_rest_api.py`).

3. **Prefile.** REST has no prefile flag. A session prefiles when it has not `ended` and starts
   after today. The watched sessions are REST's `current` session, those prefiling, and any
   session whose dates cover today. On 2026-12-03 this adds 2027RS, which GraphQL did not flag
   as prefiling; its first run is a backfill of what it holds (rule 5).

4. **The agenda's `meetingId`.** Each REST agenda item's `meetingId` names its meeting's
   `linxId`, as in GraphQL (decision 0459). The columns are the same, but the list was empty on
   2026-12-03 (out of session), so this is inferred, not seen. A meeting with no `linxId` is
   made on the site, not synced, and is skipped as before.

5. **A bill REST does not hold yet.** A bill the change list names and REST answers 204 for is
   counted (`bills_missing_rest`) and read again next run, not written from half its fields.

6. **Fields changed with no history row.** REST's instrument list carries fields (a text link,
   an act number) that can change with no history row, which the change list cannot see. Once
   a day, the full sweep also reads the session's REST list and keeps a digest of each bill's
   fields in the cursor (`state[session].fields`). A bill whose digest moved is read again. A
   bill with no digest yet (the first sweep after K-432, or a cursor from before it) takes one
   silently, so the switch reads no bill again. `lastActionDate` and `updatedAt` are not used to
   choose bills: GraphQL's change list already filters by `lastActionDate`, and `updatedAt`
   changes with no change a reader sees.

7. **Raw first** (rule 3). A REST answer is stored as one `response` part, under the same
   source; its URL says what was asked. A 204 is stored with an empty body. A meeting list or
   agenda list whose bytes match the last poll's is not stored again (rule 4).

8. **Request cost.** Every request goes through `PoliteClient`: the rule 13 User-Agent, the
   robots check, one request a second. A quiet live poll is three requests (`alChanges`,
   `/meetings`, `/agendas`), as before. The daily sweep adds one REST list per session. A run
   that reads up to 40 bills of a session sends one small GET per bill; more, and the whole list
   (about 3 MB in a regular session) costs less than 41 requests at one a second.

## Consequence

- The adapter depends on GraphQL only for the change list and each bill's history, votes and
  sponsor ids. If the Legislature fixes `/histories` and adds member ids or votes to REST,
  those can move too; until then the header of decision 0459 stays.
- Fiscal notes are not read. `/fiscal-notes` answers, but `core.fiscal_note_packages.source`
  allows no Alabama source (a migration), and the notes are PDFs that need a parser. This is a
  follow-up task. Decision 0301's Alabama row still names the old host.
- `/birs` (bill impact reports) answers 500 and is not read.
- The fixtures hold the REST answers recorded on 2026-12-03, with the 2026 Regular Session list
  cut to 11 of its 1,638 rows so no file nears 1 MB (fixture README).
