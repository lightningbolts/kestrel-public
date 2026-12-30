# Arkansas fixtures (arkleg.state.ar.us)

Recorded on 2026-11-24 from the worker server with
`python -m kestrel_ingest.adapters.ar_arkleg.record <dir> <session> <bill> ...`. Each bill page
and every roll call page it links to is stored gzipped, exactly as served:

- `2025/`: HB1001 (passed both chambers), HB1220 (passed, then the House concurred in Senate
  amendment 1), HB1560 (failed in the House, with members recorded Present)
- `2024F/`: HB1001 of the 2024 fiscal session (site session code `2023/2024F`)

Tests answer the site's URLs from these files and never call the site (AGENTS.md rule 14).
