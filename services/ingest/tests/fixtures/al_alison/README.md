# ALISON fixtures: REST and GraphQL (K-120, decision 0157; K-400, decision 0459; K-432, decision 0490)

Recorded once on 2026-12-03 (Central time; `fetched_at` in `index.json` is UTC) on the archbox
with `python -m kestrel_ingest.adapters.al_alison.record <dir> <operation> <variables> ...`.
They went through `PoliteClient` at one request a second, with the fixture recording User-Agent
`Kestrel/0.0.0 (+https://github.com/lightningbolts/kestrel)`, which carries no contact address.

- A **GraphQL** request (`al*` operations) was one POST to `https://alaleg.gov/graphql` with the
  header `X-Requested-With: XMLHttpRequest` (approved by the owner on 2026-12-03) and no
  `Origin` or `Referer`.
- A **REST** request (operation `GET`, variables `{"path": ...}`, K-432) was one GET of
  `https://alaleg.gov/api/<path>`, the Legislature's documented "ALISON 3rd Party Access" API,
  with no header but the client's own. An answer other than 200 keeps its `status` in the
  index; `instruments/2026RS/HJR1` answered 204 with an empty body.

ALISON moved from `alison.legislature.state.al.us` to `alaleg.gov` on 2026-11-30 (decision
0459). The fixtures recorded from the old host on 2026-11-26 to 2026-12-01 were replaced: no
test reads them any more. `alaleg.gov/robots.txt` answers 200 with the site's app page, so the
host has no robots rules.

Tests read these files and never call the site (AGENTS.md rule 14).

`index.json` maps each `replay_key(operation, variables)` to the operation, the variables, the
file, the response's SHA-256 and the fetch time. Every response is the server's bytes, gzipped,
except the one marked `cut` below.

### REST (what the adapter reads since K-432)

| Path | What it is |
| --- | --- |
| `sessions` | All the site's sessions, with `current` and `ended` (no prefile flag). Same names, dates and `current` flags as `alSessions`. |
| `instruments/2026SS1` | The 9 bills of the 2026 First Special Session, their own fields only (no history, no sponsor ids). A null field is left out of the answer. |
| `instruments/2026RS` | **Cut.** The 2026 Regular Session list held 1,638 instruments (2.96 MB); the file keeps 11 of them (HB 1, HR 1, SB 361, SCF 13, HB 100, 101, 104, 110, 112, HJR 100, 102) as they were answered. The index entry's `cut` field gives the full answer's size, SHA-256 and row count. |
| `instruments/2026RS/HB1`, `HR1`, `SB361`, `SCF13` | One instrument each. |
| `instruments/2026RS/HJR1` | Not in the session: 204, empty body. |
| `meetings` | The upcoming meetings on 2026-12-03: one meeting made on the site, with no `linxId` and no `agendaUrl` (out of session). |
| `agendas` | The upcoming agenda items on 2026-12-03: none. |

`expected-rest-snapshots.json` is what each of these parses into (`test_k432_al_rest_api.py`).

### GraphQL (what REST lacks, and the old path the equivalence test compares against)

| Operation | Variables | What it is |
| --- | --- | --- |
| `alSessions` | none | The GraphQL session list, kept to compare with REST's. Includes the two test sessions `2026OS` ("**Orgs Test**") and `2026OS2` ("Orgtest") |
| `alBillParts` | `2026SS1`, all 9 bills; `2026RS` HB 1, HJR 1, HR 1, SB 361; `2026RS` SCF13 | What the adapter still asks GraphQL for each bill: its id, sponsor and cosponsors with member ids, every history row, and every roll call's votes |
| `alBills` | the same three requests | The whole instrument the GraphQL-only path read before K-432, kept for the equivalence test. HB 1 was prefiled; its prime sponsor is Barbara Boyd (100513, printed "Boyd (B)", "Boyd" on the old site) and it has 14 cosponsors (K-347). SB 361 has 11 floor amendments, a committee substitute, a concurrence, an act and 18 roll calls. HJR 1 is absent. SCF13 is a Senate confirmation, instrument type `CF` (K-199, decision 0285), which the adapter skips. The special session's resolutions include voice votes ("Adopted Voice Vote"). |
| `alUpcoming` | from 2026-05-04, offset 0, limit 1000 | The 5 synced committee meetings of May 5 and May 7, 2026: site ids 2868 to 2874, `linxId` 2416 to 2420. The fake serves them in REST's shape. |
| `alAgenda` | meetings 2416 to 2420 and 2868 to 2874 | Those meetings' agenda items, each under the meeting whose `linxId` is its `meetingId`. The fake serves them as REST's flat `/agendas` list. |
| `alChanges` | `2026SS1` since 2026-05-11, after id 34395402 | A live change list: SB 1 (its act, May 12) and HR 3 as a new bill |
| `alChanges` | `2026SS1` since 1900-01-01, after id 0, limit 3 | The first page of a paged full sweep: 3 of the session's 9 bills with their history rows, and 3 of its 9 new bills (K-268) |
| `alHistories` | `2026SS1` since 1900-01-01, offsets 3 and 6, limit 3 | The sweep's next two pages: 3 bills each, 56 history rows in all with the first page (K-268) |
| `alNewBills` | `2026SS1` after id 0, offset 3, limit 3 | The second page of the new bills (K-313) |
| `alHistories` | `2026RS` since 1900-01-01, offset 1000, limit 1000 | The last page of the 2026 Regular Session's full sweep: 638 of 1,638 bills, 4,713 history rows. The API refuses a `limit` over 1,000. |

Some roll calls are identical. For example, House 3 and House 4 of the special session are the
same members voting the same way. The same is true of Senate 4, 5 and 6.

`old-cursor.json` is not a response: it is the cursor the adapter saved before the move, at the
end of the K-120 story below (Tuesday, May 12, 2026, 10:00 AM Central), made by the old code from
the old fixtures. `test_k400_al_alaleg.py` loads it and checks that the next start is a live poll
that reads no bill again.

## What the tests make from these files

`tests/fast/al_fake.py` is a stand-in for the server. ALISON keeps no history, so it serves the
recorded special session as it stood on an earlier day (the cut). The K-106 tests make earlier
states of the House floor file the same way. At a given cut:

- history rows dated after the cut are taken out;
- a bill first read after the cut (HR 3, May 8) is not listed;
- an act number and its effective date appear only from the day of the bill's "Enacted" row;
- an enrolled or engrossed text appears only from the day of its "Enrolled" or "Engrossed" row.

The fake answers each query by filtering those bills the way the server does:

- `alChanges` and `alHistories` by each bill's last history date (the site's `lastActionDate`)
  and by instrument id, with the roll call totals and without the votes;
- `alBillParts` and the REST instrument GETs by bill number, a REST bill made from the recorded
  REST row with the cut's fields (an absent bill answers 204);
- REST `/agendas` to the bills listed at the cut.

It also checks that every GraphQL request carries the header and nothing else.
`test_the_recorded_change_list` checks that the fake gives the same bills and new bills as the
recorded `alChanges` response.

The fake also changes a few things:

- **The session list.** It serves REST's list with every session's `current` cleared and `ended`
  set, so no session is prefiling. Only the session
  whose dates cover the test's day is then watched. On 2026-12-03 the site still flagged the 2026
  Regular Session current, and it is too large to record whole.
- **Edits made by the tests.**
  - `test_a_history_row_reaches_the_events_on_the_next_poll` shows SB 1's May 8 House passage
    before its enrolling rows.
  - `test_a_row_taken_away_reads_the_bill_again` drops one of HB 1's rows.
  - `test_a_prime_sponsor_stored_under_the_old_print_keeps_its_row` prints SB 2's sponsor as the
    old site did.
- **A confirmation.** With `confirmation=True`, it adds the recorded Regular Session SCF13 to the
  special session, the way ALISON lists confirmations among the bills.
- **Unknown shapes.** With `broken=<operation>`, it answers that operation with an unknown shape.
