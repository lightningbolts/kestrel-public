# New York fixtures (K-107, decision 0207)

- `assembly-2025-*.html`: recorded once on 2026-11-26 from `nyassembly.gov/leg/` with
  `python -m kestrel_ingest.adapters.ny_nysenate.record` (the Assembly's committee and floor
  votes; no key). Real source, rule 14. `assembly-2025-A11300.html` was recorded the same way on
  2026-11-30 (K-295): its Codes committee vote prints "Abstained".
- `shape/*.json`: **hand-written, not recorded.** Open Legislation needs the legislature-issued
  key `NEW_YORK_API_KEY` (decision 0045), which exists only as a GitHub `production` secret, so
  the K-107 session could not record from the API. These files follow the response shapes in
  the API's own documentation (`legislation.nysenate.gov/static/docs/html/bills.html`, read on
  2026-11-26): the bill response with `view=no_fulltext`, the `idsOnly` listing and the update
  feed. A3005's actions match the Assembly page's vote dates; S1234, A500 and the update feed
  are made up for the tests. They test the runner's logic, not the source.

To replace `shape/` with recorded payloads (one run, with the key in the environment):

    NEW_YORK_API_KEY=... KESTREL_BOT_DOMAIN=... SCRAPER_CONTACT_EMAIL=... \
      uv run python -m kestrel_ingest.adapters.ny_nysenate.record tests/fixtures/ny_nysenate/recorded \
      2025 S1234 A3005 A500 --updates 2025-03-04T10:00:00 2025-03-04T11:00:00

Then point the tests at the recorded files and pick a before-and-after pair from two update
windows. The key is never written to a file.

## Bill text (K-247, decision 0327)

- `text/assembly-text-2025-{S1234,A500,K100}.html`: recorded once on 2026-11-28 from the
  Assembly's text page, `nyassembly.gov/leg/?default_fld=&leg_video=&bn=<S01234>&term=2025&Text=Y`
  (no key). Its `<pre>` is the LBDC print text with its margin numbers and page headers, the
  text Open Legislation serves as `fullText`. Real source, rule 14. (`K00100` on the Assembly site
  answered with Senate Resolution 314; the test uses it only as a resolution without margin
  numbers.)
- `text/pdf-2025-{S1234,A500}.pdf`: recorded once the same day from
  `legislation.nysenate.gov/pdf/bills/2025/<printNo>` (no key), the file the text fleet reads.
- The bill responses with `fullText` are **not recorded**: the K-107 shape files with the recorded
  text put in, built by the test. With the key, record real ones in one run:

      NEW_YORK_API_KEY=... uv run python -m kestrel_ingest.adapters.ny_nysenate.record \
        tests/fixtures/ny_nysenate/recorded 2025 S1234 A500 --text

## Senate committee meetings (K-546, decision 0600)

- `senate-agendas/meetings-2025-03-03.json`: recorded once on 2026-12-05 from the Open
  Legislation meetings endpoint for the week of 2025-03-03 (17 Senate committee meetings, past).
  `meetings-2026-12.json` is an empty window.
- `senate-agendas/agenda-2025-7-housing.json`: the housing committee's agenda 7, every addendum
  and its bills; `agendas-2025.json` is the per-year agenda list (`/agendas/2025?limit=3`).
- `senate-agendas/agenda-2025-7-health.json` and `agenda-2025-7-corporations.json`: recorded
  on 2026-12-07 on the worker for K-622 (decision 0647). Health's addendum A moves its meeting
  from noon to 11:45; Corporations' addendum B postpones its meeting.
- The recorded requests had the free `NEW_YORK_API_KEY` in the `key` query parameter; the
  fixtures hold the responses only. Tests route the key-free URL and a test client strips the
  key, so no test stores a keyed URL.

