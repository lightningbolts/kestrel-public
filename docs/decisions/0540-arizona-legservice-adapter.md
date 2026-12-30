# 0540: The Arizona fast adapter on the Legislature's legservice service

- Task: K-488
- Date: 2026-12-04
- Builds on: decisions 0149 (the survey, Arizona blocked), 0150 (the shared framework), 0045 and
  0369 (free keys from any issuer, skipped when missing), 0163 (the Indiana adapter, the model),
  0014 (source precedence), 0368 (identical payloads are not stored again)

## Context

Decision 0149's survey found no allowed fast source for Arizona
(`docs/reviews/fast-adapter-survey/audit/blocked.md`):

- `apps.azleg.gov/robots.txt` is `Disallow: /` for every agent, so the BillStatus JSON that Open
  States reads is closed to us;
- `www.azleg.gov/robots.txt` disallows `/xml/` for every agent, with `Crawl-delay: 120`.

Arizona has run on Open States alone since. On 2026-11-28 the owner wrote to the Arizona
Legislature's webmaster to ask for permission or a feed.

**The Legislature's written grant.** The webmaster at azleg.gov answered by offering the
Legislature's own web service, `https://www.azleg.gov/xml/legservice.asmx`, and on 2026-12-04
emailed a user ID and password for Kestrel, in reply to our request. That email is the
Legislature's written permission for Kestrel to use this service. It overrides the robots.txt
block on `/xml/` for this service, and only for this service: every other `/xml/` page, and
`apps.azleg.gov`, stay closed to us. The owner stored the login as the GitHub `production`
secrets `ARIZONA_API_USER` and `ARIZONA_API_PASSWORD`. No agent has seen them.

**Open questions.** Our follow-up questions are unanswered so far: the rate limit, whether a
changed-since method exists (one does: see below), whether votes are covered, and the terms of
use. Until the Legislature answers, the adapter paces itself at one call a second or slower
(rule 12), sends the Kestrel User-Agent (rule 13), and reads only what it needs.

## The service (read 2026-12-04 from its public `?WSDL` and help page)

An ASP.NET SOAP 1.1 service, namespace `http://azleg.gov/webservices/`, with 70 operations. Every
operation takes a `SOAPLegServiceHeader` (`UserName`, `Password`). Every answer is untyped XML:
the WSDL declares each `<Op>Result` as `<s:any/>`, so the field names are only known from real
answers. A bad login answers HTTP 500 with the SOAP fault `Invalid creditials provided.`, spelled
that way (recorded with a made-up login: `tests/fixtures/az_legservice/fault-login.xml`). The WSDL
is kept as `tests/fixtures/az_legservice/legservice.wsdl`.

| Need | Operations (parameters) |
| --- | --- |
| Sessions | `Sessions`, `SessionsbyID (SessionID)` |
| Bills | `BillsBySessionID (SessionID)`, `BillInfo (SessionID, BillNum)` |
| **What changed** | **`BillsUpdated (SessionID, UpdatedDate)`**: "all bills for a given Session that have been updated since a particular date". Also `FloorVotesFromDate`, `StandingFromDate`, `StandingVoteFromDate`, `DocumentsFromDate`, `AgendaBySessionIDFromDate`, `CalendarsFromDate` (SessionID, StartDate) |
| Actions | `StandingByBillNum` (committee reports), `FloorActionsByBill` (every floor committee: Committee of the Whole, third reading), with the dated fields of `BillInfo` |
| Votes | `FloorVotesByBill`, `FloorVotesByBillFromDate`, `StandingVoteForBillNum`, `StandingVoteForCommID(OnDate)`, `FloorVotesFromDate(ToDate)`, `StandingVoteFromDate(ToDate)` |
| Versions and documents | `DocumentsByBillNum`, `DocumentsByBillNumDocType` (A adopted amendment, B bill, F fiscal note, P proposed amendment, S summary or fact sheet), `DocumentsFromDate(ToDate)` |
| Sponsors and members | `BillInfo`, `SponsoredBills (SessionID, MemberID)`, `MembersBySessionID`, `MemberByID`, `MemberCommittees` |
| Committees | `CommitteeByLegislature`, `CommitteeByLegID`, `CommitteeByLegBody`, `CommitteeByLegType(Body)`, `CommitteeMembers`, `CommitteeActions(Qualified)` |
| Agendas and calendars | `AgendaBySessionID(FromDate)`, `AgendaByCommitteeID(FromDate)`, `AgendaByID`, `CalendarsBySessionID`, `CalendarsByBody`, `CalendarsByCommittee`, `CalendarsByCalendarID`, `CalendarsFromDate` |
| Testimony | `RequestToSpeakBySessionIDBillNum`, `RequestToSpeakBySessionIDFromDate`, `RequestToSpeakBetweenDates`; `ForAgainstNeutralBySessionID(FromDate)`, `ForAgainstNeutralBetweenDates` (bill positions) |
| Other | `SectionsAffectedBySessionId(BillNumber)`, `GetKeywordsBySessionId`, `GetKeywordByPhrase`, `ARS`, `VideosByDate`, `VideosBySession`, executive nominations |

## Decision

1. **`kestrel_ingest.adapters.az_legservice`**, source `az-legservice`, Arizona's primary source
   in `fast/registry.py`, with Open States as the backstop (decision 0014). Target: **15 minutes
   in session** (migration `k488_az_fast`, `schema.sql`). Cron would start it every 5 minutes
   under `flock -n`. Each start does this:
   - It follows the regular session that covers today. From December 1 that is the next year's
     session, because bills for January are prefiled from mid-November. The service's SessionID
     comes from `Sessions`, else from the IDs Open States already uses (57th Legislature: 129 and
     130). A session the service does not list yet is counted (`session_unknown`), and nothing is
     written.
   - With no cursor, it backfills: `BillsBySessionID`, then every bill, silently (rule 5), saving
     progress every 25 bills.
   - Live, it reads `BillsUpdated` since yesterday. A listed bill is read again when its update
     stamp moved, or, if the list carries no stamp, at most every 30 minutes. The session listing
     is read every 30 minutes, and a newly listed bill is read at once. A rotation re-reads every
     bill at least once a day, so a change `BillsUpdated` misses still arrives. A failed
     `BillsUpdated` costs only that list (`updated_unavailable`).
   - One bill is three calls: `BillInfo` (which also lists the bill's documents, so
     `DocumentsByBillNum`, a log of every add and delete, is not read), `StandingByBillNum` and
     `FloorActionsByBill`. A session of about 2,000 bills is some 6,000 calls, about 1¾ hours at
     one a second, resumed across starts.
2. **Identity and actions match Open States.** A bill is the Open States session identifier
   (`57th-2nd-regular`), its type and its number (rule 6). Kestrel's Arizona types are HB, SB, HCR,
   SCR, HJR, SJR, HR, SR, HM, SM, HCM and SCM. Actions use the descriptions, chambers and
   classifications Open States stores for Arizona, so the action hash (rule 8) dedupes the two
   sources:
   - the dated `BillInfo` fields (`House_1st_Read`, `Senate_2nd_Read`, `House_1st_Waived`,
     `House_Consent_Calendar_Date`): 'House First Reading.', 'Senate Second Reading', and so on.
     'Prefiled.' is the `Introduced_Date` of a bill introduced before its session opened (the
     second Monday of January); a bill introduced in session has no filing action, as in Open
     States. Caucus dates and the Senate consent calendar write nothing, as there;
   - committee reports (`StandingByBillNum`: 'DP', 'DPA', 'DPA/SE', 'W/D'; C&P and PFC write
     nothing) and floor actions (`FloorActionsByBill`: 'PASSED', 'FAILED', 'DP', 'DPA') on their
     date. A Committee of the Whole 'DP' carries no classification; a third reading adds
     reading-3. Rows with the same date, chamber and code are one action with every row's
     classes;
   - 'Transmit to Senate' on the sending chamber; 'Transmit to Governor', 'Transmit to Secretary
     of State', 'Signed by Governor' and 'Vetoed by Governor' (`Governor_Action` S or V) with no
     chamber.

   The service gives no chamber on a committee or floor row. A committee row's chamber is where
   the bill was when it was assigned, from the `TRANSMIT_TO` times. A floor row with a roll call
   is the Senate when 30 or fewer members voted and the House otherwise (the chambers have 30 and
   60 seats), which covers conference and final votes no transmittal records; one without a roll
   call (Committee of the Whole, concurrence) takes the transmittal rule. Checked against
   production on 2026-12-04: for the eight recorded bills (HB 2001, HB 2003, HB 4161, HCR 2001,
   HR 2001, SB 1001, SB 1216, SCM 1001) every action matches what Open States stored, date,
   chamber, text and classes.

   The adapter is not `owns_actions`: Open States's rows stay alongside (decision 0014).
3. **Roll calls, testimony, fiscal notes and hints are not written yet.** Their operations are
   mapped above, and the recorder records the two vote calls, the agendas and the calendars. The
   committer keeps adding Open States's roll calls (decision 0014). Writing them here, plus
   Request to Speak counts (rule 11: organizations by name, individuals as counts), fiscal notes
   (DocType F) and the agenda hints, are follow-ups once real answers exist.
4. **The credentials (decisions 0045, 0369).** They are read from `ARIZONA_API_USER` and
   `ARIZONA_API_PASSWORD`, else from the key file the deploy writes. With either one missing, the
   runner prints `az-legservice: skipped: no credentials` and exits 0.
   - The deploy pipes both secrets to `infra/worker/openstates-keys.sh` on the worker and the
     archbox. That script writes them base64-encoded (`ARIZONA_API_USER_B64`,
     `ARIZONA_API_PASSWORD_B64`), so a password with any character survives Docker's env file
     and the script's plain-character check.
   - `AzLegHttp`, a `PoliteClient`, sends the login only in the SOAP header of a POST to the one
     service URL, only over verified TLS. It never follows a redirect, which would carry the
     body. The URL stored for a call is the service URL with the operation and its parameters
     (`…asmx?op=BillInfo&SessionID=130&BillNum=HB2001`), so no raw object, error or log line
     holds a credential. A fault text is redacted before it is raised.
   - A refused login (HTTP 401 or 403, or a fault about the credentials) fails the run.
5. **robots.txt.** `AzLegHttp.allowed` lets through exactly `https://www.azleg.gov/xml/legservice.asmx`
   on the written grant. Every other www.azleg.gov URL keeps PoliteClient's robots.txt rules, so
   its 120-second Crawl-delay still applies to them. The grant is for this adapter's client
   only: it is not in the global `ROBOTS_EXCEPTIONS`, because that would open the whole host.
6. **Fixtures (rule 14).** Every fixture is real. The owner ran
   `python -m kestrel_ingest.adapters.az_legservice.record` on 2026-12-04 (session 130: eight
   bills, the listings, `Sessions`, the vote, document, agenda and calendar calls); the files
   are response bodies only, with no credential. `tests/fixtures/az_legservice/README.md` says
   which are trimmed (the listings, to the eight bills) and which 'before' files are a recording
   cut at a time (HCR 2001 as of June 11, for the change-detection test). The WSDL and the login
   fault are real too.
   - `BillInfo` is one `BILL` element (attributes and leaf children, with `SPONSOR`, `DOC` and
     `TRANSMIT_TO` children); `StandingByBillNum` is `S` elements; `FloorActionsByBill` is
     `TRAN` elements with their `VOTE`s. `BillsUpdated` takes an ISO date and gives each bill a
     `LastUpdated` stamp. Field names match without regard to case or underscores.
   - A missing field the parser needs fails that bill with `ShapeChanged` and writes no wrong row.
7. **The cron line in `infra/cron/crontab` is on.** Its first run is the silent backfill (rule 5);
   the coordinator may also start it by hand (`python -m kestrel_ingest.adapters.az_legservice.live`),
   and `flock` keeps one at a time.

## Consequences

- If the service's shape changes, each affected bill fails with `ShapeChanged` and the run closes as
  partial. No wrong row is written, and Open States keeps Arizona current meanwhile.
- When the Legislature answers about rate limits and terms, record the answer here or in a new
  decision. A rate it sets below one call a second goes into `endpoints.MIN_INTERVAL`.
- The 15-minute target is unproven until the 58th Legislature's first session (January 11, 2027)
  shows how soon `BillsUpdated` lists a change.
