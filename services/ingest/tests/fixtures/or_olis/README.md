# Oregon OData fixtures (K-119)

Recorded once from `https://api.oregonlegislature.gov/odata/odataservice.svc/` on 2026-11-27 UTC
by `python -m kestrel_ingest.adapters.or_olis.record` (AGENTS.md rule 14), with the decision 0003
recording User-Agent at 1 request per second. `manifest.json` lists each file's URL, HTTP status,
size, row count and SHA-256. The tests never call the API.

Session `2026R1`; bills HB 4014, HB 4145, HB 4177, HCR 201, SB 1501 and SB 1514. Between them
they cover a bill that died at the desk and one that died in committee, an enacted bill, a veto, a
concurrent resolution, Joint Ways and Means votes, and a floor vote whose text came before its
member rows.

| File | What it is |
| --- | --- |
| `listing-2026R1.json.gz` | The runner's session listing (`endpoints.session_measures`), 304 bills; the tests cut it to the six fixture bills |
| `measures.json.gz` | The runner's first batch request for the six bills (`endpoints.measures`): Measures with sponsors, documents, history actions and floor votes |
| `agenda.json.gz` | The second batch request (`endpoints.agenda_items`): agenda items with committee votes, the meeting and the committee |
| `changes-<table>.json.gz` | One change list per `endpoints.CHANGE_TABLES` entry for 2026-03-06 from 14:20 to 17:00 Pacific, kept to the six bills |
| `expected/batch.json` | The parsed and normalized snapshot of each bill, checked by hand against the payloads |

The change lists carry two clauses the runner does not send: an upper bound (17:00), so the files
stay the same whenever they are recorded, and the bill filter, so no other bill's payload is
needed. `tests/fast/test_k119_or_olis_db.py` serves these files at the runner's own URLs and cuts
each one, and the batch payloads, to the simulated run's time by `CreatedDate` and `ModifiedDate`:
a backfill at 14:30, then live runs at 14:58 and 16:45.

`measures.json.gz` was recorded before K-359 added `MeasureSponsors/Committee` to the runner's
request (decision 0430), so its sponsor rows carry no committee: the parser names HB 4177's
committee sponsor from the agenda items. `tests/fixtures/k359/or-measures-HB4177.json.gz` is the
request as the runner sends it now. The DB tests serve these bodies at the runner's current URLs.

To record again, run the recorder into a new directory, compare, and re-check `expected/batch.json`
by hand. Never regenerate the snapshot without reading the diff.
