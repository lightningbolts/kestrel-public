# Maine Bill Tracker backend fixtures (K-139, decision 0171)

Recorded once on 2026-11-26 on the archbox with
`python -m kestrel_ingest.adapters.me_legislature.record tests/fixtures/me_legislature`
from `https://legislature.maine.gov/backendLM/breeze/data/`, through `PoliteClient` (robots.txt,
1 request per second, the rule 13 User-Agent). robots.txt allows `/backendLM/`; it disallows only
LawMakerWeb and two old search pages. The backend sent no ETag and no Last-Modified. Tests read
these files and never call the backend (AGENTS.md rule 14).

Maine was out of session: the 132nd Legislature adjourned sine die on 2026-04-29, and the 133rd
convenes on 2026-12-02. So the fixtures replay the end of the 132nd's second regular session
(decision 0149, section 1, rule 7): a backfill on 2026-04-14, after LD 127's House roll call 819
(stamp 339803, roll call 15978), and a live run on 2026-04-30.

The runner's own change-list URLs return the whole legislature. Each of those fixtures is the
real answer to a narrower query that stands in for the runner's URL: the same entity, the same
order, the same cursor, limited to three items. `manifest.json` gives both URLs for every file.

| File | Stands in for | What it is |
| --- | --- | --- |
| `sessions.json.gz` | `LegislativeSession` | Every session; the 132nd (SessionID 16) is the default |
| `members.json.gz` | `Member` | Every member code with its name and chamber |
| `last-stamp.json.gz` | the newest stamp | Stamp 339803, the newest as of the backfill |
| `last-rollcall.json.gz` | the newest roll call | Roll call 15978 (House roll call 819) |
| `governor-backfill.json.gz` | governor's actions since 2026-03-31 | Empty: neither bill had one by 2026-04-14 |
| `backfill-page.json.gz` | the first page of the 132nd's LDs | Derived, see below |
| `stamps-live.json.gz` | stamps after 339803 | LD 127's four later stamps and a House communication's |
| `rollcalls-live.json.gz` | roll calls after 15978 | LD 127's House roll calls 820, 824, 825 and Senate roll call 963 |
| `governor-live.json.gz` | governor's actions since 2026-04-16 | LD 323: law without signature on 2026-04-26, chapter 773 |
| `items-live.json.gz` | (the runner's own URL) | LD 127 and LD 323 as they stand now; the communication has no LD and is not returned |
| `stamps-quiet.json.gz`, `rollcalls-quiet.json.gz` | the next poll | Empty: nothing newer |

The three items:
- **LD 127** (SP 55), the Legislature's access to confidential records: between the two runs it
  gains four stamps and four roll calls, and dies in the House at sine die.
- **LD 323**, State Board of Education staff: enacted on 2026-04-13, then law without the
  Governor's signature on 2026-04-26. That changes only the bill's own fields, never a stamp,
  which is why the runner reads the governor's recent actions.
- **Item 280105255**, a House communication (the Finance Authority of Maine's annual report): a
  paper with no LD number, so not a bill.

`backfill-page.json.gz` is the one derived file. The backend keeps no history, so the bills as
the backfill saw them are made from the real read in `items-live.json.gz` by `record.as_of`:
stamps after 339803 and roll calls after 15978 taken out, and LD 323's governor's action (dated
after 2026-04-14) cleared. It is the "before" half of the change-detection pair.

`snapshots.json` is what `test_k139_me_parse.py` expects the bills to parse to.

The live runner's sweep (K-275, decision 0353) reads the legislature again by item id. The tests
answer its URL with the bills of a recorded item read: `items-live.json.gz` without the
communication (the sweep asks for LDs only), or `backfill-page.json.gz` for the bills as the
backfill stored them. No new file was recorded.
