# Minnesota fixtures (house.mn.gov and mnsenate.gov)

Recorded on 2026-11-24 from the archbox with

    python -m kestrel_ingest.adapters.mn_legislature.record <dir> \
        --house 2025-2026:HF0124 2025-2026:SF1552 2025s1:HF0001 \
        --senate 20250410020 20250428026 20260514075 2025060901_ss1

Each House page is stored gzipped, exactly as served. Each Senate journal keeps only the pages
near its roll calls and has its embedded font programs removed, to meet the 1 MB file limit; the
recorder checks that its roll calls read the same as the whole journal's (decision 0097).

- `house/sessions.html.gz`: `/Votes/Summary`, whose session list gives each session's key
- `house/list-302.json.gz` and `house/list-304.json.gz`: the vote lists (`POST
  /Votes/GetVoteSummary`) for 2025-2026 and the 2025 special session
- `house/302-HF0124.html.gz`: HF 124, passage and repassage as amended by the Senate
- `house/302-SF1552.html.gz`: SF 1552, a Senate file passed by the House
- `house/304-HF0001.html.gz`: HF 1 of the special session, an amendment that failed 64 to 67
  and passage 68 to 65 on one day
- `senate/journal-list.html.gz`: the Senate's journal list
- `senate/20250410020.pdf.gz`: April 10, 2025, HF 1355 and HF 124
- `senate/20250428026.pdf.gz`: April 28, 2025, three amendments and passage of SF 2370, SF 2511,
  and HF 1163
- `senate/20260514075.pdf.gz`: May 14, 2026, SF 5073 and the repassage of HF 3426
- `senate/2025060901_ss1.pdf.gz`: the special session, 45 roll calls, one on a resolution

Tests answer the sites' URLs from these files and never call the sites (AGENTS.md rule 14).
