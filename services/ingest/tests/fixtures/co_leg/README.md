# Colorado fixtures (leg.colorado.gov)

Recorded once on 2026-11-26 from the archbox with

    python -m kestrel_ingest.adapters.co_leg.record tests/fixtures/co_leg "2026 Regular Session" Memorial HB26-1116 SB25B-001

plus one fetch of the unfiltered memorial search (`/bill-search?measures%5B%5D=Memorial&sort=Last+Action+Descending`),
which the runner reads first to learn the session list. Every request went through `PoliteClient`:
robots.txt, 1 request per second, the rule 13 User-Agent, and `Accept: text/html` (the site
answers 406 without it). Each body is stored gzipped, exactly as served; `manifest.json` maps each
URL to its file.

- The 2026 memorial search (six measures: SJM26-001, -002, -003, SM26-001, HM26-1001, -1002) and
  each measure's bill page.
- HB26-1116 (2026 regular session: seven versions, passage through signature, Senate Rule 17
  counts) and SB25B-001 (the 2025 extraordinary session, `2025B`).
- Every floor (`/bill_votes/N`) and committee
  (`/committee_meeting_hearing_items/N/votes/M`) vote page those bill pages link: 17 pages, one
  of them a committee voice vote.
- HB26-1325 and its 17 vote pages, recorded on 2026-11-28 from the archbox with the same tool
  (`... record <dir> "2026 Regular Session" Memorial HB26-1325`; only the HB26-1325 pages were
  kept). Eight of its committee votes passed "without objection": every member tagged
  `voice-vote` but one tagged `Excused` (K-254, decision 0326).
- `expected-*.json`: the parser's snapshots, checked by hand against the bill pages.

Not recorded, because robots.txt disallows them: `/bill_files/*/download` (bill text), amendment,
committee report and session law downloads, calendars, journals, and `/cable/`.

The site sets a new `csrf-token` and `authenticity_token` on every response, so its ETag changes
each time and it never answers 304. `parse.stable_digest` strips those tokens.

The 2026 session ended on 2026-05-13, so no recorded "before" page exists. The change-detection
tests build one from the recorded pages: they drop the newest history rows, remove the floor vote
links, and set the search row's LAST ACTION back (`tests/fast/test_k122_co_leg_db.py`,
`before_routes`). Tests answer the site's URLs from these files and never call the site
(AGENTS.md rule 14).
