# SUTRA fixtures (K-150)

Recorded once from `https://sutra.oslpr.org` on 2026-11-27, with
`python -m kestrel_ingest.adapters.pr_sutra.record`. The recorder honours robots.txt, waits 1
second between requests, and sends the fixture-recording User-Agent. `manifest.json` gives each
file's URL, fetch time, HTTP status, media type, and SHA-256. The bodies are gzipped HTML, as
served. No test calls the live site (rule 14).

| Files | What they are |
| --- | --- |
| `lists/2026-11-17_2026-11-17-p1` to `p4` | The measures with an event dated 2026-11-17: 165 measures on 4 pages. Page 4 holds 15 Senate resolutions (ids 163053 to 163067), each filed that day with only its "Radicado" event. |
| `lists/2026-11-17_2026-11-20-p1` to `p4` | Events dated 2026-11-17 to 2026-11-20: the same 165 measures and 162050 (RC0786, an executive session on 2026-11-18). |
| `lists/2026-11-26_2026-11-26-p1` | A day with no events: an empty list. |
| `measures/<id>` | Every measure in the lists above. Also 153232 (PC0267, Ley 1-2025, a measure that became law), and 163068 and 163069, which SUTRA answers "Medida no encontrada". |

Measures the tests read closely: 152806 (PC0164, 24 events, through both chambers, House concurrence 35-16, enrolled), 161717 (NM0445, a nomination confirmed by both chambers), and 163066 (RS0693).

The DB tests derive their states from these files, and say so in the test file:

- A "before" page is a recorded page with its last events cut out.
- Today's list is served from a subset of the recorded pages.
- The lookback list is served from the empty 2026-11-26 page.
- A probe for an id with no measure is served the 163068 page.

The document links (`/SutraFiles*`) are disallowed by robots.txt and were not fetched.
