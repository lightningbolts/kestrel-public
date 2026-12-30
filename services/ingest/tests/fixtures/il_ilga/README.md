# Illinois General Assembly fixtures (K-154, decision 0188)

Recorded once, on 2026-11-27, from www.ilga.gov and ftp.ilga.gov by

    uv run python -m kestrel_ingest.adapters.il_ilga.record tests/fixtures/il_ilga \
        Monday Tuesday Thursday HB1016 HB1026 HB4950

through `PoliteClient` (robots.txt, the 10 second Crawl-delay, the rule 13 User-Agent). Each
body is gzipped (`<name>.gz`, gzip mtime 0); `manifest.json` gives each file's URL, status,
media type, ETag, Last-Modified and fetch time. `robots-www.txt.gz` is the www.ilga.gov robots.txt
of the same day.

- `legislation.html`: `/Legislation`, the 104th General Assembly's GaId 18 and SessionId 114.
- `report-<Weekday>.pdf`: the Status of Bills report. Monday November 23 (9 bills and one
  appointment message), Tuesday November 24 (HR 1107, HR 1108), Thursday November 26 (no data).
  A second, conditional GET of the Monday file answered 304.
- `status-<bill>.html` and `xml-<bill>.xml`: the status page and BillStatus XML file of each bill
  those reports list, and of HB 1016, HB 1026 (the bills in
  `../openstates/il_104th_sponsors.json`) and HB 4950 (56 actions, five versions).
- `xml-listing.html`: the BillStatus XML directory (13,198 files).
- `text-listing-<type>.html`: the text directory of each of the eight bill types.

No test calls ilga.gov (rule 14). Record again only if the site's shape changes; the parsers raise
`ShapeChanged` when it does.

## Fiscal notes (K-478, decision 0530)

Recorded once on 2026-12-04 from the archbox with the rule 13 User-Agent, ten seconds apart
(`Crawl-delay`): the status pages `fiscal-status-<bill>.html.gz` of SB 25, HB 2827, HB 3247,
SB 1950 and HB 3596 (each prints fiscal notes, among other notes) and HB 3773 (only a
Correctional Note), 104th General Assembly (GAID 18, SessionID 114). Gzipped with mtime 0.
