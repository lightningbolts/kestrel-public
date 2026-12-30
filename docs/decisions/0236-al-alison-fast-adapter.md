# 0236: The Alabama fast adapter on the ALISON GraphQL API

- Task: K-120
- Date: 2026-11-26
- Builds on: decision 0149 (section 1, and the AL row), 0150 (the fast adapter framework), 0151
  (the survey amendment), 0092 (free vote sources), 0095 (a separate roll call source), 0014
  (source precedence)

## Context

ALISON (`alison.legislature.state.al.us`) is the Alabama Legislature's own bill system. The
public site reads everything from one GraphQL endpoint, `/graphql`, with no key and no login.
It is official and free, so rule 1 and decision 0092 allow it. Decision 0149 ranked it 15th, at
a 5-minute target.

The owner approved the decision 0149 build order on 2026-11-26. They chose to build every adapter
in the order in parallel, each in its own session, rather than one at a time.

The API has no documentation and introspection is off. On 2026-11-26 the queries below were read
from the site's own JavaScript bundle, then each was checked by hand against the live endpoint.

Robots: `alison.legislature.state.al.us/robots.txt` answers 200 with the site's app page, which
holds no rules. The `gql.legislature.state.al.us` host answers 404. `PoliteClient` reads both
as "allowed", and still sends one request a second with the rule 13 User-Agent.

The 2026 Regular Session ended on April 9. The 2026 First Special Session ran from May 1 to
June 16. The next session is the 2027 Regular Session, from February 2, 2027. So Alabama is out
of session while this task runs, and the live check waits for February (decision 0149, section 1,
rule 7).

## Decision

### 1. The source and its shape

- The adapter is `kestrel_ingest.adapters.al_alison`. `queries.py` holds every query, and every
  query is a read the public site itself sends. The API also carries admin mutations; the
  adapter sends none, and a test checks that no query text holds "mutation".
- **The shape may change without notice** (decision 0149, section 1, rule 9). Every response is
  checked before use. Each of these raises `ShapeChanged`:
  - a GraphQL error;
  - a missing list;
  - a list shorter than its own `count`, which is a cut-off answer;
  - a missing field, or a field of the wrong type;
  - an unknown vote code, bill number, chamber or instrument type.

  `ShapeChanged` stops the run as failed with the message. Nothing from that response is
  written, and the cursor does not move.
- Each request is one POST. Its exact bytes are stored as a `request` part beside the
  `response` part in one raw object (rule 3), so a stored payload always says what was asked.

### 2. The poll

- **Sessions.** The adapter watches the site's `current` and `prefile` sessions, plus any
  session whose dates cover today. It reads the session list once an hour.
  - Sessions map to Open States's identifiers by the session's name, because ALISON's
    abbreviations changed over the years. `2021SS` was the Second Special Session of 2021,
    `2023SS` the First of 2023, and `2026SS1` is the First of 2026. The identifiers come out as
    `2026rs`, `2026s1` and `2021s2`.
  - Organizational and test sessions are skipped.
  - The two sources then share one `core.sessions` row and one bill (rule 6). The adapter
    creates the row only when Open States has not.
- **The change list** is one `alChanges` request per watched session. It returns:
  - the history rows dated since yesterday (`instrumentHistories`, `calendarDate gte`);
  - the bills with an instrument id above the highest one seen (`instruments`, `id gt`);
  - the meetings from today on.

  A second request, `alAgenda`, lists the bills on those meetings' agendas.
- **What is read again.** A bill is fetched again when:
  - its rows since yesterday differ from the last poll's (an added, edited or removed row,
    compared by digest);
  - it is new;
  - it is newly on an upcoming agenda, or its meeting moved.
- **The daily sweep.** History rows carry a date, not a time, and a clerk can enter a row late
  under an older date. So the first poll of each day reads every row of the session and compares
  each bill's whole history.
- **Unchanged answers.** A change list or agenda whose bytes match the last poll's is not stored
  again (rule 4).
- **Batches.** Changed bills are read 50 to a request with `alBills` (the bill, every history
  row and its agenda items), then `alMeetings` for those meetings.

### 3. Bills and actions

- **The bill key** is the session and the number (`HB`, `SB`, `HJR`, `SJR`, `HR`, `SR`).
  `HR` and `SR` are simple resolutions. A joint resolution goes to both houses.
- **Action descriptions** copy Open States's form, "matter (committee)", so rule 8's
  `action_hash` matches across the two sources.
- **Action order.** The history lists a bill's rows newest first; the adapter stores them oldest
  first.
- **Prefiled bills** also get Open States's "Filed" action on the prefile date.
- **Classification.** Every wording in the 2026 Regular and First Special Session histories maps
  to Open Civic Data classes. Among them:
  - "Read for the first time and referred" is introduction, reading-1 and referral.
  - "Motion to Read a Third Time and Pass - Adopted" is reading-3 and passage.
  - "Motion to Adopt" adopts or fails an amendment when the row names one, and else a
    resolution.
  - A resolution that the second house "concurs in and adopts", with no amendment named, passes
    there.
  - "Concur In and Adopt House Amendment" is concurrence.
  - "Delivered to Governor" is executive-receipt.
  - "Enacted" is became-law, with its "Act 2026-612" as the session law citation.
  - "Indefinitely Postponed" is failure.
- **Hearings** are the committee meetings whose agendas list the bill.

### 4. Roll calls

- A history row with `voteType` R names a roll call. Each roll call that core does not hold yet
  is read once with `rollCallVotes`, then written with `commit_bill_votes`.
- They are written under their own raw source, `al-alison-votes`, which is Alabama's
  `ROLL_CALL_SOURCE` in `pipeline.precedence`, as Arkansas's votes are (decision 0095). A bill
  snapshot therefore never removes them.
- **The vote key** is session, chamber, roll call number and bill
  (`al-alison:2026SS1:House:2:HB1`). Each chamber numbers its roll calls on its own, so the
  House's 1267 and the Senate's 1267 are two votes.
- **Positions.** Y is aye and N is nay. A (abstain) is present. P (pass) is not voting.
  Reported counts are keyed by position.
- **The threshold** is `other`, because the history does not say what a vote needed: a majority
  of those voting, of the members elected, or three-fifths for a budget isolation resolution.
- **A disagreeing roll call.** When a row's yeas and nays differ from its roll call's, that roll
  call is logged as an error, the run ends partial, and the bill is read again on the next run.

### 5. First run, schedule, precedence

- **The first run** backfills every bill of each watched session, with no events and no
  deliveries (rule 5). It saves the list and its place after each batch, so a stopped run
  resumes.
  - A bill that fails three backfill runs is handed to the live poll's retry list.
  - A session that appears after the adapter's first run is read live, because all of it is
    news.
- **The schedule.** Cron starts the runner every 2 minutes. In session it polls at each start;
  out of session, once a day (decision 0020).
  - The cron line is in `infra/cron/crontab`, commented out until the owner says so.
  - The freshness target is 5 minutes in session, in `ingest.freshness_targets` (migration
    `k120_al_freshness`) and in spec section 5.
- **Precedence.** `al-alison` is Alabama's primary source through `fast/registry.py`. Open States
  stays the backstop.

## Consequences

- A history row reaches `core.bill_events` at the first poll after ALISON shows it. That is at
  most one cron interval, 2 minutes, plus the poll itself.
- **A quiet poll costs 2 requests**, plus one an hour for the sessions. The daily sweep of a
  regular session's whole history is one large response a day.
- **The tests run on fixtures recorded once** (`tests/fixtures/al_alison`, README there): the
  whole 2026 First Special Session, and 2026 Regular Session bills for the parser. They cover:
  - parser snapshots and the change list;
  - backfill silence, and that a stopped backfill resumes;
  - change detection, with the exact events, a new bill and a removed row;
  - idempotency, both the same list twice and the same payload twice;
  - vote sums, and a disagreeing roll call;
  - running once a day out of session;
  - a shape change stopping the run.

  Earlier days are made inside the tests from the recorded session, because ALISON keeps no
  history.
- **What still needs a live run in session** (the 2027 Regular Session, from February 2, 2027):
  - the time from a clerk's entry to its history row on ALISON;
  - the change list's size and speed at the height of a regular session;
  - how soon agendas and meetings are posted;
  - whether a regular session's daily sweep stays within one response (the server cut nothing
    in the special session);
  - that the backfill of the 2027 session on the worker finishes in one start.

  Deploying the cron line also needs the owner's word and a running worker.
- **If ALISON changes a query's shape**, runs fail with `ShapeChanged` until `queries.py` and
  `parse.py` are updated from the site's new bundle. Open States keeps Alabama covered at its
  own lag in the meantime.
