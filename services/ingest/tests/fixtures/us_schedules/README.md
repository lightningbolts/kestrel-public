# US floor schedule and committee meeting fixtures (K-113, decision 0159)

Recorded once on 2026-11-27 (about 1:50 AM Eastern) on the archbox with

    python -m kestrel_ingest.adapters.us_schedules.record tests/fixtures/us_schedules \
      2026-11-25 2026-11-16 2026-11-23 2026-11-30 2026-12-07

with the rule 13 User-Agent at 1 request per second. `docs.house.gov` has no robots.txt (404);
`www.senate.gov/robots.txt` redirects to a "not found" page. The same run checked that a
conditional GET of the Senate list with its own ETag answers 304 with no body. Tests read these
files and never call the sources (AGENTS.md rule 14).

`manifest.json` maps every recorded URL to its file, status, media type, ETag and Last-Modified.
Each body is gzipped.

| Files | What they are |
| --- | --- |
| `week-20261116.gz` | Bills This Week for Nov 16, 2026, after its last update |
| `week-20261123.gz`, `week-20261207.gz` | The "File Not Found" page docs.house.gov answers (with 200) for a week not posted: the Thanksgiving week, and a week not yet published |
| `week-20261130.gz` | Bills This Week for Nov 30, 2026: 23 measures, the last four (H.R. 2347, 11142, 3495, 5267) added on Nov 25 |
| `feed-<code>.gz` | The meeting feed of each of the 23 House committees |
| `meeting-<EventID>.gz` | The meeting XML of each feed item dated Nov 25 or later: the Rules Committee's Nov 30 meeting on four measures (118863), a rescheduled hearing (119601), a postponed one (119610), and nine more |
| `senate-hearings.gz` | The Senate committee meeting list: 15 meetings from Dec 1 to Dec 3, among them Judiciary on S. 5289 (338905), Homeland Security on S. 5239 (338902), and Energy on 20 measures (338909) |

The sources keep no history, so the earlier states the tests need are made from these files
inside the tests, not recorded:

- the Nov 30 week as first published: its items with a `publish-date` after the file's
  `orig-publish-date` taken out;
- the Rules meeting before its last edit: H.R. 3495 and H.R. 5267 taken out and the start moved
  to 3:00 PM, with the feed's `pubDate` set back;
- a floor item dropped from the week: a `remove-date` set on H.R. 2332;
- the Senate list with one meeting taken out, for a meeting added and one cancelled;
- a meeting with a status letter the parser does not know.
