# 0163: The Indiana fast adapter

- Task: K-127
- Date: 2026-11-26
- Builds on: decisions 0149 (section 1, the IN row), 0150 (the shared framework), 0045 and 0076
  (Indiana's key, and robots.txt read with it), 0014 (source precedence)

## Context

Decision 0149 ranks Indiana 22nd: the IGA API (`api.iga.in.gov`) with the legislature-issued key
`INDIANA_API_KEY`, at 1 hour, or 15 minutes if the API has a dated actions endpoint. The task
said to read the API documentation with the key first and record whether that endpoint exists.

On 2026-11-26 the owner approved the decision 0149 build order and chose to build every adapter
at once, one session per task. This adapter is one of those.

The K-127 session could not read the documentation or record fixtures:

- Every API call, robots.txt included, answers 403 "Invalid API key" without the key (decision
  0045), and the key exists only as a GitHub `production` secret.
- The documentation site `docs.api.iga.in.gov` is a script app, and its robots.txt answers 403
  too (checked 2026-11-26, one request). The HTTP client reads a 401 or 403 on robots.txt as
  disallow-all, so the session did not fetch the app's script to look for an endpoint list.

What is known comes from the pinned Open States Indiana scraper (`OPENSTATES_SCRAPERS_SHA`
7760a72f), which runs against the API in production. It was read for its URLs and field names
only. Nothing from it is imported or copied (rule 22). From the scraper:

- `/{session}/bills` lists every bill as `{billName, displayName, link, type}`, paged with
  `nextLink`. The scraper drops `per_page=50` from that link because paging misbehaves with it.
- `{link}` is one bill: `originChamber`, `description`, `authors`, `coauthors`, `sponsors`,
  `cosponsors`, `versions` (`printVersionName`, `stageVerbose`), `latestVersion` (`digest`,
  `subjects`, `shortDescription`), `actions.link` and `all_rollcalls`. A vehicle bill is empty.
- The actions link pages `{description, date, chamber.name}`.
- A roll call carries only yeas and nays. Member votes come only from a PDF behind a redirect.
- `/{session}/meetings` exists. The scraper never reads it, so its shape is unknown.

None of those resources is a list of what changed.

## Decision

1. **`kestrel_ingest.adapters.in_iga`**, source `in-iga`, on the K-105 framework. With no
   confirmed dated endpoint, it re-reads bills on a schedule, and the target is **1 hour in
   session** (the task's "without one" branch). Cron starts it every 5 minutes under `flock -n`.
   Each start does this:
   - It reads the session listing again every 30 minutes, and reads a newly listed bill at once.
   - It re-reads the bills on today's committee agendas and floor calendars (`/{session}/meetings`
     and `/{session}/calendars`), each at most every 15 minutes, up to 60 bills per start.
   - It then re-reads the bills read longest ago. Each start's share is the time since the last
     start over the hour (one twelfth of the session after 5 minutes), apart from what the hints
     took, so a start that `flock` skipped is made up. Every bill is therefore read within the
     hour, whatever the hints do.
   - Out of session it runs once a day and reads every bill.
   - One bill costs two requests (the bill, its actions). About 1,500 bills in a long session
     come to about 3,000 requests an hour at 1 per second, under the 3,600 the hour allows.
2. **The hint reader does not trust a shape.** The meeting and calendar listings are unverified,
   so the reader takes any listing item with a `link` and today's date in ISO or US form, fetches
   it, and takes every bill name in its text ('SB0002', 'HCR 4'). Endpoint failures are counted
   (`meetings_unavailable`, `calendars_unavailable`) but are not errors, because the rotation
   alone meets the target. A shape change in a bill or its actions does fail that bill
   (`ShapeChanged`) instead of writing a wrong row (decision 0149, section 1.9).
3. **Identity (rule 6).** A bill is its session year ('2027', the core.sessions identifier Open
   States uses; Indiana numbers bills each year), its type and its number. The API's HC, SC, HJ
   and SJ become HCR, SCR, HJR and SJR, as on the site and in Open States, so both sources land
   on one row. An action's date is the date part of the API's `date`. An action that names the
   governor has no chamber, as Open States stores it, so the action hash (rule 8) dedupes the
   two sources.
4. **Roll calls stay with Open States.** The API gives only a roll call's yeas and nays, and its
   member votes only in a PDF behind a redirect, which the Open States run already parses. The
   adapter writes no votes, and the committer keeps adding Open States's roll calls, because a
   secondary source adds the roll calls the primary lacks (decision 0014). Reading the roll call
   PDFs here is a later task.
5. **The key (decisions 0045 and 0076).** It is read from `INDIANA_API_KEY`, else from the Open
   States key file the deploy already writes. Without a key the runner prints `in-iga: skipped:
   no key (INDIANA_API_KEY)` and exits 0. `IgaHttp`, a `PoliteClient`, handles the key:
   - it sends `x-api-key` only to `api.iga.in.gov`, only over verified TLS, robots.txt included;
   - a 401 or 403 on robots.txt disallows the host, as the Open States wrapper does;
   - it never follows a redirect with the key;
   - a 401 or 403 on a call fails the run (`KeyRejected`).

   The key is never in a URL, so no raw object row or log line holds it. This amends decision
   0045's "no Kestrel service ever sees a key" for this one runner and this one key, as the New
   York adapter does for its own.
6. **Fixtures.** `tests/fixtures/in_iga/shape/` is hand-written in the scraper's field names and
   says so in its README. `python -m kestrel_ingest.adapters.in_iga.record` records the real
   payloads once with the key. This departs from decision 0149 section 1.7 ("recorded once from
   the real source") until the owner runs the recorder.
7. **Registry and precedence.** `in-iga` is Indiana's primary source in `fast/registry.py`, and
   Open States stays the backstop. The migration `k127_in_fast` and `schema.sql` add the 1-hour
   freshness target, and spec section 5 has the line. The cron line is in `infra/cron/crontab`,
   commented out.

## Consequences

- **Owner step, before turning the cron line on:** run the recorder once with the key during a
  session day. Then:
  - check `parse.py` against the real bill and actions;
  - check the hint reader against the real meeting and calendar listings;
  - read `root.json`, and the documentation with the key, for a dated actions endpoint.

  If one exists, a later change polls it and moves the target to 15 minutes. If the listing or
  the bill already carries a last-action date, the rotation can skip unchanged bills.
- Until the adapter runs, nothing changes for Indiana: Open States stays its only writer, and
  precedence treats Open States as secondary only for a bill the fast adapter already holds.
- The first run backfills the session silently: about 3,000 requests, or an hour at 1 per
  second. Later starts resume it.
- If the real response shapes differ, each affected bill fails with `ShapeChanged` and the run
  closes as partial. No wrong row is written, and the health page shows the lag.
- The 1-hour check that an action reaches `core.bill_events` needs the live worker and the 2027
  session (Kestrel-1 is offline). The 2027 session opened with Organization Day on 2026-11-17,
  and floor work starts in January.
