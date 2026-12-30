# Iowa fixtures (K-131, decision 0162)

Recorded once on 2026-11-26 on the archbox with
`python -m kestrel_ingest.adapters.ia_legis.record <dir> 91 20260930 20261001 20261002`
from `www.legis.iowa.gov`, with the rule 13 User-Agent at 1 request per second. `robots.txt`
disallows only `/chambers/`. `manifest.json` lists every URL with what the site answered,
404s included. Tests read these files and never call the site (AGENTS.md rule 14).

October 2, 2026 was a one-day special session of the 91st General Assembly.

| File | What it is |
| --- | --- |
| `daily-20261002.html.gz` | Session Daily for October 2: HF 2801 voted out of the House and the Senate and signed; SF 2508 voted out of committee and withdrawn; HSB 785 voted out of the House committee |
| `daily-20260930.html.gz`, `daily-20261001.html.gz` | Session Daily for two days with nothing filed: the nine sections, empty |
| `history-HF2801.html.gz`, `history-SF2508.html.gz`, `history-HSB785.html.gz` | Each bill's history page as of 2026-11-26 |
| `billbook-HF2801.html.gz`, `billbook-SF2508.html.gz`, `billbook-HSB785.html.gz` | Each bill's BillBook page, read for its `billVersions` list |
| `hjnl-20261002.pdf` | The House Journal of October 2: HF 2801 passed, 75 to 17, 8 absent or not voting |
| `sjnl-20261002.pdf` | The Senate Journal of October 2: amendments S-5261 and S-5262 to SF 2508 lost, 16 to 29; HF 2801 passed, 28 to 19 (the roll call crosses a page break) |
| `challenge-20261204.html.gz` | Not recorded by `record.py`: the 200 bot-check page the site's firewall answered in place of the Senate Journal of 2026-12-03 (a 404 by then), exactly as production stored it (raw object 1706660, SHA-256 94eaf872...). K-490 tests that it is read again, not parsed (decision 0542) |

The journals of September 30 and October 1 answered 404. A conditional GET of the House journal
with its own Last-Modified answered a full 200, so the runner compares the journal's SHA-256
instead.

The site keeps no earlier state of a page, so the earlier moments of October 2 that the database
tests need are cut from these files inside the tests (`test_k131_ia_legis_db.py`), not recorded:

- `daily_with` keeps only some Session Daily lines (a morning poll sees fewer lines);
- `history_through` keeps HF 2801's first two history rows (introduced, passed House) and drops
  the signed-bill links;
- `introduced_only` drops the enrolled versions from HF 2801's BillBook;
- the morning journals are 404s, as before they post.
