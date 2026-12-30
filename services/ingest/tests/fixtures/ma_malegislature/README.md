# Massachusetts fixtures (malegislature.gov)

Recorded on 2026-11-24 from the archbox with

    python -m kestrel_ingest.adapters.ma_malegislature.record <dir> 194 \
        --house 1 6 200 275 --senate 1 80 200 241

Each page is stored gzipped, exactly as served, except that the Senate PDFs have their embedded
font programs removed to meet the 1 MB file limit. The recorder checks that their extracted text
is unchanged (decision 0095).

- `194/house-<n>.pdf.gz`: House roll calls 1 and 6 (H 57, an amendment and an appeal of the
  chair's ruling), 200 (H 5375, a state loan), and 275 (H 5699, the court's latest)
- `194/senate-<n>.json.gz` and `194/senate-<n>.pdf.gz`: Senate roll calls 1 (the election of
  the President, no bill), 80 (H 4240, a veto override), 200 (H 5555, enactment needing
  two-thirds), and 241 (H 5700)
- `194/bill-<bill>.html.gz`: the roll call pages of H 4240, H 5555, and H 5700
- `194/senate-list.json.gz`: the Senate's list of roll calls
- `194/leadership.html.gz`: the House leadership page, which names the Speaker

Tests answer the site's URLs from these files and never call the site (AGENTS.md rule 14).
