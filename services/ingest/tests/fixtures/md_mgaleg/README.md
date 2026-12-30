# Maryland fixtures (K-118, decision 0160)

Recorded once on 2026-11-27 (UTC) from `mgaleg.maryland.gov`, through `PoliteClient`
(robots.txt, 1 request per second, the Kestrel User-Agent):

    uv run python -m kestrel_ingest.adapters.md_mgaleg.record tests/fixtures/md_mgaleg

The recorder never fetches a file already in `manifest.json`, which holds each file's URL, fetch
time, HTTP status, media type, validators, and the SHA-256 of the body as received. Tests never
call the source (AGENTS.md rule 14).

| Path | What |
| --- | --- |
| `2026RS/legislation.json.xz` | The whole 2026 master list, 2,671 bills (8 MB raw; xz keeps it under the 1 MB file limit) |
| `2027RS/legislation.json` | The 2027 list before prefiling: an empty body |
| `2026RS/<bill>/details.html.gz` | Thirteen bill pages with their full history (the sample in `record.py`) |
| `2026RS/votes/{house,senate}/NNNN.pdf.xz` | Every floor tally sheet those pages link (30) |
| `2026RS/votes_comm/<bill>_<cmte>.pdf.xz` | Every committee voting record they link (13) |
| `floor/check-{house,senate}.json` | The floor page's change check, out of session |

Not recorded: `GetProceedings/{chamber}` answers HTTP 500 out of session. Its format is recorded
when the 2027 session opens on January 13, 2027. The floor tests serve a stand-in page that names
bills, because the runner reads only bill numbers out of it.
