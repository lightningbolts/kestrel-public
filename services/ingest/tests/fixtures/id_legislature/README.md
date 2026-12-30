# Idaho Legislature fixtures (K-155)

Recorded once from `https://legislature.idaho.gov/sessioninfo/2026/legislation/` on 2026-11-27
UTC by `python -m kestrel_ingest.adapters.id_legislature.record` (AGENTS.md rule 14), with the
decision 0003 recording User-Agent at 1 request per second. robots.txt allows `/sessioninfo/`
for every agent. `manifest.json` lists each file's URL, HTTP status, size and SHA-256. Neither
page sent an ETag or a Last-Modified. The tests never call the site.

The 2026 regular session, after sine die. The fifteen measures cover two enacted bills (H 500,
S 1221), a line item veto (H 968), a veto (H 674), a bill that failed in the House (H 569) and
one that failed in the Senate (H 610), bills sent to the 14th Order for amendment (H 526,
S 1441), measures held on the calendar or at the desk (SCR 114, H 746, S 1422), one never
referred (H 589), one taken off General Orders and re-referred (H 834), and two adopted with
voice votes and a roll call (HCR 20, HJM 9).

| File | What it is |
| --- | --- |
| `list-2026.html.gz` | The status list page (`endpoints.status_list`), 763 measures, 3.5 MB unzipped |
| `bill-<number>.html.gz` | One measure's page (`endpoints.bill`) |

`tests/fast/test_k155_id_legislature_db.py` serves these files at the runner's own URLs, cut to
each simulated run's time: history rows dated after the last posted journal day are taken out,
the list is cut to the fixture measures, and a measure whose history was cut gets a stand-in
status. To record again, run the recorder into a new directory and compare; never replace a
fixture without reading the diff.
