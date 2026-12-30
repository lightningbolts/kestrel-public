# 0207 The New York fast adapter

- Date: 2026-11-26
- Task: K-107
- Builds on: decisions 0149 (section 1, the adapter checklist; NY row), 0150 (the framework), 0151
  (no change to K-107), 0045 (the legislature-issued key), 0014 (source precedence)

## Context

Decision 0149 ranked New York second. The owner approved the decision 0149 order on 2026-11-26
and chose to build every adapter at once, in parallel sessions; K-107 is one of them.

The NY Senate's Open Legislation API (`legislation.nysenate.gov/api/3`) carries the bills of both
houses, with a timestamped change feed. Every call needs the free key the Senate issues to anyone
who asks. That key is allowed by AGENTS.md rule 1 as amended by decision 0045, and the owner
stored it as the `NEW_YORK_API_KEY` secret in the GitHub `production` environment. Nobody holds
it anywhere else, so the session that built this adapter had no key.

Checked on 2026-11-26, one request per second, with the Kestrel fixture User-Agent:

- `legislation.nysenate.gov/robots.txt`: `User-agent: *` with no `Disallow`. Allowed.
- A call without the key answers HTTP 401.
- `nyassembly.gov/robots.txt`: only `User-agent: GPTBot` / `Disallow: /`. Allowed for Kestrel.
- The Assembly's bill page, `nyassembly.gov/leg/?bn=A03005&term=2025&Committee%26nbspVotes=Y&Floor%26nbspVotes=Y`,
  lists the Assembly's committee votes (committee, date, AYE/NAY count, the committee's action,
  each member's vote) and floor votes (date, YEA/NAY count, each member's vote) as server HTML,
  with no key.
- The API documentation (`/static/docs/html/bills.html`) gives the bill response, the
  `idsOnly` listing and the update feed, and marks `fullBill` and `full=true` as removed on
  December 1, 2026. The bill response's `votes` block is documented with Senate committees only;
  whether it ever holds an Assembly vote could not be checked without the key. Open States reads
  the Assembly's votes from the Assembly site for the same reason.

## Decision

1. **Source.** `kestrel_ingest.adapters.ny_nysenate`, source `ny-nysenate`, is New York's
   primary source (`fast/registry.py`, so `pipeline.precedence` names it). Open States keeps
   running for New York as the backstop and fills only what this adapter lacks.
2. **The change list.** Every start reads `/api/3/bills/updates/{from}/{to}?type=processed`
   from the cursor, less a 5-minute overlap, to now, 1,000 updates to a page, never with
   `fullBill`. An update is stamped when Open Legislation processes it, so the overlap catches
   one that lands behind a later stamp; updates already committed are skipped by a digest of the
   bill, the source file id and the processed time. Each changed bill is then fetched once with
   `view=no_fulltext`. Updates of other session years are counted and skipped, except the next
   session's from December of an even year, when its bills are prefiled.
3. **Assembly votes.** After an Assembly action that comes with a vote (a committee report, a
   floor pass or loss, or the bill going to the other house), the runner also reads the
   Assembly's vote page and adds its votes to the same snapshot. "Yes" and "No" are stored as aye
   and nay (rule 9). The page gives no motion text, so a floor vote is stored as "Assembly Vote",
   kind `passage`. A position the parser does not know, or a page without the bill content,
   fails the bill with an error; names that do not add up to the printed counts leave the casts
   out and hold the vote's alerts (decision 0149, section 1, rule 9).
4. **Identity.** A bill is its two-year session (session year 2025 is `2025-2026`), its type
   letter and its base number. An amendment letter (S1234A) is a version (rule 6). This is the
   key Open States gives New York (`S 1234`), so both sources land on one bill. A committee is
   matched to the row Open States already stored by chamber and name, so it is not stored twice.
   Each version links to its PDF, `legislation.nysenate.gov/pdf/bills/<session>/<printNo>`,
   which Open Legislation serves with no key (checked on 2026-11-26: HTTP 200, a PDF), for the
   text worker.
5. **The key.** The runner reads `NEW_YORK_API_KEY` from the environment, else from the Open
   States key file the deploy already writes (`/var/lib/kestrel/openstates-keys.env`, owned by
   the deploy user, decision 0045), as text, never sourced. No deploy change is needed. Without a
   key the runner prints `ny-nysenate: skipped: no key (NEW_YORK_API_KEY)`, opens no database
   connection and exits 0, as decision 0045 asks. The key is added to each request and never
   kept: the stored raw object URL, every error and every printed line carry the key-free URL. A
   401 or 403 fails the run. This amends decision 0045's "no Kestrel service ever sees a key" for
   this one runner and this one key.
6. **Pacing.** One request per second per host through `PoliteClient` (rule 12), well inside the
   Senate's limit of 10 per second and 4 at once per key. A quiet poll costs 1 request.
7. **First run.** With no cursor the run lists the session year's bills (`idsOnly=true`) and
   writes each as a backfill: no events and no deliveries (rule 5), progress saved every 25
   bills. About 20,000 bills plus the Assembly pages take several hours at 1 per second. The live
   feed starts where the listing began.
8. **Freshness and cron.** Target 5 minutes in session (`ingest.freshness_targets` by migration
   `k107_ny_fast`, `schema.sql`, spec section 5). Cron starts it every 2 minutes under `flock`;
   the line is in `infra/cron/crontab`, commented out, until the owner turns it on.
9. **Fixtures.** The Assembly pages are recorded from the real source (rule 14). The Open
   Legislation payloads could not be recorded without the key. They are hand-written to the
   documented shapes in `tests/fixtures/ny_nysenate/shape/`, marked as such, and test the
   runner's logic, not the source. `python -m kestrel_ingest.adapters.ny_nysenate.record`
   records real ones in one run once the key is at hand.

## Consequences

- Still open, and listed in the pull request:
  - recording Open Legislation fixtures with the key, and pointing the tests at them;
  - checking against real responses whether the bill response ever carries Assembly votes (then
    the Assembly page is not needed for those), and that the action texts match the classes in
    `parse.py`;
  - checking that Open States's New York action text and chamber match this adapter's, so the
    action hash dedupes the two (rule 8); an action whose text differs shows twice until then;
  - the live check of the 5-minute target, in session from January 2027, with the worker online.
- Open States's New York sessions cover the whole biennium with dates, so `in_session` is true
  all year and the runner polls every 2 minutes all year. A quiet poll is one small request.
- The Assembly page's layout is not an API and may change without notice; the parser stops with
  an error when it does.
