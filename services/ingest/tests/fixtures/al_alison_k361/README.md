# ALISON roll calls for K-361 (decision 0432; K-400, decision 0459)

Two recordings of the same three House roll calls of the 2026 Regular Session. Tests read these
files and never call the site (rule 14).

- **Before the move** (2026-12-01): `python -m kestrel_ingest.adapters.al_alison.record <dir>
  alRollCall <variables> ...`, one POST each to `https://alison.legislature.state.al.us/graphql`,
  through `PoliteClient`, with the rule 13 User-Agent at one request a second. The adapter no
  longer sends `alRollCall`; the recount still reads the responses it stored then, and the tests
  read these three for that.
- **After the move** (2026-12-03): one `alBills` POST to `https://alaleg.gov/graphql` for the
  three bills the roll calls belong to (HB 130, HB 210 and HB 491), with the header
  `X-Requested-With: XMLHttpRequest`, through `PoliteClient` with the fixture recording
  User-Agent at one request a second. Each roll call's totals and votes come inside its history
  row (`voteSummary`).

Neither the old ALISON hosts nor `alaleg.gov` has robots rules (`../al_alison/README.md`).

They sit apart from `../al_alison/` because the K-120 tests check that every roll call recorded
there lists one cast per member and adds up. One of these does not, which is what K-361 is about.

| Roll call | Bill and row | Reported (yeas, nays, abstains, passes) | Listed | What it shows |
| --- | --- | --- | --- | --- |
| House 100 | HB 210, third reading, 2026-01-21 | 70, 0, 31, 3 (104) | 104: 70 Y, 31 A, 3 P | A roll of 104 that adds up. Kristin Nelson is not listed. |
| House 300 | HB 130, third reading, 2026-02-05 | 96, 0, 6, 3 (105) | 104: 95 Y, 6 A, 3 P | One aye short. The tally counts 105 members, and the list leaves out Kristin Nelson. |
| House 600 | HB 491, third reading and passage, 2026-02-26 | 14, 0, 83, 8 (105) | 105 | A later roll that lists Kristin Nelson. |

The two recordings agree on every count and position. They print three members' names
otherwise: "Gregory Barnes" and "Greg Barnes", "M. Moore" and "Mary Moore", "William Brock
Colvin" and "Brock Colvin" (the old `memberName`, then the new `member.fullName`; decision 0459).
