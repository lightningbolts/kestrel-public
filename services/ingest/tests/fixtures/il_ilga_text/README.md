# Illinois bulk text fixtures (K-248)

Recorded once on 2026-11-29 (rule 14) with `python -m kestrel_ingest.text.record`; `manifest.json`
names each file's URL, time and SHA-256.

- `10400HB1016.htm`, `10400HB1016ham001.htm`, `10400HB1026.htm`: the ftp.ilga.gov repository's
  HTML for HB 1016 as introduced, its House Amendment 1, and HB 1026 (23 pages).
- `10400HB1016.pdf`, `10400HB1016ham001.pdf`: the printed PDFs of the first two, from
  `www.ilga.gov/documents/legislation/104/HB/PDF/`, to check that the HTML gives the PDF's page
  and line table.

The HB directory listing these files appear in is the K-154 fixture
`../il_ilga/text-listing-HB.html.gz`.
