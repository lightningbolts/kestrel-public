# K-359 sponsor fixtures (decision 0430)

Recorded once on 2026-12-01 from the archbox with the recording User-Agent
(`kestrel_ingest.http.FIXTURE_RECORDING_USER_AGENT`), at 1 request per second, after each host's
robots.txt. `manifest.json` lists each file's URL, status, size and SHA-256 (of the body before
gzip). Tests read these files and never call a source (AGENTS.md rule 14).

| File | What it is |
| --- | --- |
| `ia-history-SF100.html.gz` | Iowa SF 100 (91st GA) bill history: "By Staed, Winckler, ... and Weiner", one list |
| `ri-H7100.pdf` | Rhode Island 2026 H 7100 as introduced: "Introduced By: Representatives Bennett, ... and Read", one list. `webserver.rilegislature.gov` has no robots.txt (404) |
| `ri-status-robots.txt` | `status.rilegislature.gov/robots.txt`: `Disallow: /` |
| `vt-status-H.1.html.gz` | Vermont H.1 (2025-2026) bill status page: lead sponsor LaLonde, then "Additional Sponsors" Cina, Ode, Sibilia. robots.txt allows `/bill/status/` (crawl delay 30) |
| `ok-robots.txt` | `www.oklegislature.gov/robots.txt`: `Disallow: /` for every crawler but named search engines |
| `or-measures-HB4177.json.gz` | Oregon 2026R1 HB 4177 from the OData `Measures` endpoint at the runner's URL since K-359 (`MeasureSponsors/Committee` expanded): its sponsor row carries committee `HRULES`, "Rules", House |
