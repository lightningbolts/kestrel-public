# Wyoming OData fixtures (K-137)

Recorded once from `https://api.wyoleg.gov/v1/odata/` on 2026-11-27 UTC by
`python -m kestrel_ingest.adapters.wy_wyoleg.record` (AGENTS.md rule 14), with the decision 0003
recording User-Agent at 1 request per second. `manifest.json` lists each file's URL, HTTP status,
size and SHA-256. The tests never call the API.

The 2026 budget session. The ten bills cover an enacted bill with committee and floor votes
(HB 2), a failed introduction (HB 6), a bill that died in committee (HB 15), one that failed in
Committee of the Whole (HB 19), a concurrence (HB 75), a failed third reading and reconsideration
(HB 83), a withdrawn bill (HB 137), a veto and a failed override (HB 178), the budget with line
item vetoes (SF 1), and a joint resolution (SJ 1).

| File | What it is |
| --- | --- |
| `list-2026.json.gz` | The runner's change list for 2026 with no date filter (`endpoints.bill_list`), 335 bills; the tests cut it to the ten fixture bills |
| `bill-<number>.json.gz` | The runner's request for one bill (`endpoints.bill`) |
| `expected/bills.json` | The parsed snapshot of each bill, one bill per line, checked by hand against the payloads |

`tests/fast/test_k137_wy_wyoleg_db.py` serves these files at the runner's own URLs, cut to each
simulated run's time: actions and roll calls after it are taken out, with the fields that follow
from them (chapter, enrolled act, veto messages), and the change list is made from what is left.

To record again, run the recorder into a new directory, compare, and re-check
`expected/bills.json` by hand. Never regenerate the snapshot without reading the diff.

## 2027 rules resolutions (K-206)

`2027/` holds the 2027 change list and the bill payloads for HR 1, HR 2 and JR 1, recorded once
on 2026-11-28 UTC with the decision 0003 recording User-Agent at 1 request per second. The API
files them under `billType` 'HJ' and 'SJ' (decision 0290). `2027/manifest.json` lists each
file's URL, size and SHA-256.
