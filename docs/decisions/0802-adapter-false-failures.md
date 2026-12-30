# 0802 Quiet the false adapter failures

K-899, 2026-12-19

## Context

Production runs reported unfiled Arizona numbers, Hawaii summaries, untitled Idaho pages
and Connecticut's blocked bulletin list. Delaware's floor feeds (de-legis-passed) failed 553 of 2,829 runs in two days. The stored raw
objects show why: on those polls legis.delaware.gov answered 200 with a `text/html` page of about
2.6 KB (339 times in one day) instead of the RSS, and the same URL served the feed a minute later.
The stored page is Delaware's "Page not found" page, served with status 200
(`tests/fixtures/early_feeds/de_senate_page_not_found.html`); the feed itself is `application/xml`.

## Decision

- Arizona treats only the exact BillInfo fault "Invalid Bill Number value." for the requested
  number as unfiled. Count it as not_filed and update the read time for normal rotation.
  Other faults retain their error handling. Service permissions and pacing stay unchanged.
- Hawaii reads no notice for a summary or index link. The upcoming list's row stays (its date,
  time and room), so the stored meeting is not cancelled; archive discovery and saved backfill
  lists skip those files.
- Idaho counts an untitled page without meeting agendas in empty_committee_pages. An agenda
  without a committee title still raises a run error.
- Delaware treats an empty body, or a body that opens as HTML, in place of the feed as the
  source being unavailable (`FeedUnavailable`); the page is stored first (rule 3). The
  `Content-Type` header is not used: a feed served under the wrong header must still be read. When
  one feed is unavailable and the other was read, the run is partial, not failed, and no digest or
  readiness advances for the unavailable feed. The cursor keeps when each feed first went down
  (`down_since`, written only when a feed goes down or comes back): a feed down for over an hour,
  or both feeds down at once, fails the run, so the freshness check sees a lasting outage or a
  moved URL. Malformed XML and any other error still fail the run as before.
- Connecticut's HTTP client checks robots before sending a request. When it refuses the list,
  use the dated PDF for the Connecticut calendar day through the same client (decision 0563).
  A 404 leaves the cursor untouched so a later publication can be read. A PDF that was stored but
  does not parse is recorded as read, as before, so it is not downloaded again every minute.

## Consequences

The Connecticut PDF source remains available, so cron and freshness targets stay in place.
Previously loaded hearings remain. Without the list, live discovery cannot find a bulletin
posted after its publication day. Historical PDFs remain available to the existing backfill.
