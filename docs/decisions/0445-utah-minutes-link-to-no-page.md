# 0445 A Utah minutes link to no page means no minutes yet

- Date: 2026-12-02
- Task: K-375. Builds on decisions 0428 (Utah and Florida committee casts) and 0442 (the
  past-session fill).

## Context

The K-372 fill of 2026GS (`--fill-casts --session 2026GS`) failed 14 bills on every pass with
`ShapeChanged: not a committee minutes page`, among them HB0059, HB0119, HB0149, HB0183 and
HB0197. A bill fails as a whole, so its committee roll calls with good minutes stayed without
casts too, and the bill was read again on every pass.

Recorded on 2026-12-02 with the decision 0003 recording User-Agent at the 10-second Crawl-delay
(`services/ingest/tests/fixtures/k375_ut_minutes`):

- `HB0059.json.gz` (`le.utah.gov/data/2026GS/HB0059.json`). Its agenda list links three meetings.
  The two House Business, Labor, and Commerce meetings link real minutes
  (`/interim/2026/html/00001781.htm` and `00001845.htm`). The Senate Business and Labor meeting of
  2026-03-02 (meeting 20507, roll calls 41542, 41543 and 41544) links `"minutesURL": "/"`.
- `minutes-00001845.htm.gz`: the House minutes of 2026-02-20, an ordinary minutes page ("MINUTES
  OF THE ..."). Its motion "Rep. Burton moved to pass 1st Substitute H.B. 59 out favorably" has
  the 13-0-3 tally of roll call 40662 and its members.
- `minutes-root.htm.gz`: what the runner fetched for `"/"`, `https://le.utah.gov/`, the site's
  home page ("Home | Utah Legislature"). This is the page the parse refused.
- The bill JSONs of HB0119, HB0149, HB0183 and HB0197, read at the same time and not kept as
  fixtures, have the same shape: every one has a Senate committee meeting in March 2026 (Business
  and Labor on 03-02, or Government Operations and Political Subdivisions on 03-04) whose
  `minutesURL` is `"/"`, beside House meetings with real minutes links. HB0059 was last modified
  on 2026-05-04, so the placeholder is not a page waiting to be posted within the session: those
  meetings have no minutes link in the source.

No page of another shape was found: the failing "minutes" were all the home page.

## Decision

1. A `minutesURL` that names no page is no minutes: `/`, a bare host (`https://le.utah.gov/`),
   or any link whose path ends in `/` (a folder). The runner fetches nothing for it, so it adds
   no request and stores no raw part.
2. That meeting's roll calls keep their counts only, as a meeting with no `minutesURL` already
   did (decision 0428); they are not marked as failing the count check. The bill's other
   meetings still take their casts, and the bill commits without an error, so the fill keeps it
   in `filled` and a second fill reads nothing for it.
3. A link that names a page and serves something that is not minutes still raises
   `ShapeChanged` and fails the bill, as before, so a real shape change is seen and retried.
4. When the source later links real minutes for such a meeting, the bill JSON changes, the live
   poll reads it again, and the casts come without an event (decision 0428). A bill the fill has
   already kept in `filled` is not read again by the fill.

## Consequence

- The 14 bills the 2026GS fill failed should now commit: their House roll calls take their
  members, their Senate roll calls on meetings linked `/` keep counts only. A production rerun of
  the fill (`--dry-run` first) confirms the count; any bill that still fails has a minutes page of
  a shape this decision did not see, and its error names it.
- Senate committee roll calls of meetings linked `/` stay without members. The Senate's minutes
  for those meetings may exist elsewhere on le.utah.gov; finding them is a separate task.
