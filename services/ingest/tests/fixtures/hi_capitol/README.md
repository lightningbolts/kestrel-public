# Hawaii fixtures (K-145)

Recorded once on 2026-11-27 from `data.capitol.hawaii.gov` with
`python -m kestrel_ingest.adapters.hi_capitol.record <this dir> 2026 <measures>`, at 1 request per
second, with the decision 0003 recording User-Agent. `manifest.json` lists each file's URL, size
and SHA-256 as received. The pages are gzipped HTML, unchanged.

- `report-<type>.html.gz`: the six 2026 status reports (`active=true`), as the runner polls them.
- `measure-<TYPE><number>.html.gz`: eight measure pages.

The tests never call the site (AGENTS.md rule 14). Earlier states of a page are made from these
files in `tests/fast/hi_fixtures.py`, never recorded (decision 0173, section 9).
