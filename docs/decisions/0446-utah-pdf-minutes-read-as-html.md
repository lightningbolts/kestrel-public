# 0446 A Utah minutes link to the PDF copy is read as its HTML copy

- Date: 2026-12-02
- Task: K-376. Builds on decisions 0428 (Utah committee casts), 0442 (the past-session fill) and
  0445 (a minutes link to no page).

## Context

After K-375, the 2026GS fill (`--fill-casts --session 2026GS`) still failed three bills on every
pass with `ShapeChanged: not a committee minutes page`: H.B. 491, H.B. 561 and S.B. 172. All
three were heard by the House Transportation Committee on 2026-02-25, and that agenda entry links
`"minutesURL": "/interim/2026/pdf/00001915.pdf"`, the PDF copy of the minutes. The runner fetched
the PDF (`%PDF-1.4`, 272,007 bytes) and the HTML parse refused it, so each whole bill failed.

Recorded on 2026-12-02 with the live User-Agent (`services/ingest/tests/fixtures/k376_ut_minutes_pdf`):

- `HB0491.json.gz`, `HB0561.json.gz`, `SB0172.json.gz` (`le.utah.gov/data/2026GS/<bill>.json`):
  each links the PDF for that meeting and HTML minutes (`/interim/2026/html/<n>.htm`) for its others.
- `minutes-00001915.htm.gz` (`le.utah.gov/interim/2026/html/00001915.htm`): the same minutes as
  an ordinary HTML minutes page, with every motion's tally table and members.

The same minutes show two faults in matching motions to roll calls:

- "Rep. Romero moved to pass HB0561 out favorably as amended" was typed as an amendment because
  its words contain "amend", so the committee report roll call (40977) preferred another motion
  of the "report" type with the same tally.
- "Rep. Thurston moved to adjourn", printed after the last agenda item, was taken as a motion on
  that item's bill (H.B. 561), with the 11-0-1 tally of the bill's own votes. Roll call 40977
  took the adjourn motion's members. The members were the same at that meeting, but at another
  meeting the adjourn tally can differ in members from the bill's vote.

## Decision

1. A `minutesURL` of the form `/interim/<year>/pdf/<n>.pdf` on le.utah.gov is read as its HTML
   copy, `/interim/<year>/html/<n>.htm`. The runner fetches and stores the HTML page under that
   path; the PDF is not fetched. Any other link is read as it is.
2. A minutes motion's type comes from the words after "moved to", with "as amended", "as
   substituted" and a substitute's citation ("1st Substitute H.B. 59") left out: "moved to pass
   ... out favorably as amended" is a report.
3. A motion to adjourn, to recess, or to approve minutes names no bill, whatever agenda item it is
   printed under, so it never takes a bill's roll call.
4. A link that names a page and serves something that is not minutes still raises
   `ShapeChanged` and fails the bill (decision 0445).

## Consequence

- The three bills commit on the next fill. Their six roll calls of 2026-02-25 (40955, 40960,
  40961, 40968, 40969, 40977) take their 12 members each, and their other meetings fill too.
- Past sessions whose minutes link only a PDF are read the same way when filled.
- A roll call already stored with another motion's members is corrected when its bill is read
  again; the fill does not read bills it already keeps in `filled`.
