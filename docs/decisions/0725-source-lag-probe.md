# 0725 Source lag probe: where each jurisdiction's delay comes from

- Date: 2026-12-10
- Task: K-760
- Builds on: decisions 0015 (Congress live runners), 0020 (Washington live runner), 0149 (fast
  adapter survey), 0303 (bill data freshness), 0341 (Colorado incremental live), 0366
  (continuous pollers), 0461 (idle pace between sessions)

## Context

Kestrel wants a change at the source to reach `core.bill_events` within 15 to 30 seconds where a
source allows it (K-761). Before converting adapters, the owner needs a measurement per source:
how much of the delay between the source's own timestamp and our `detected_at` is our poll
interval, and how much is the source posting late. Some sources have a cheap change check with a
stable validator; some only have a list whose bytes may be hashed; some have no cheap check at
all, and their adapter must re-read bills. The answer decides which adapters can poll per second
and which cannot.

## Decision

1. **One `Check` per source.** `fast/lag_checks.py` lists every adapter in
   `fast.registry.FAST_ADAPTERS`, the four Congress hint sources (already in the registry) and the
   two Congress runners in `congress/live.py`. Each `Check` holds the source, its jurisdiction,
   the kind (`conditional`, `feed_head`, `modified_since`, or `none`), the cheapest URL or URLs
   that change when the adapter would find work, how to read the source's own change time (an
   HTTP `Last-Modified`, a feed `pubDate`/`updated`, the House Clerk's action times, or a
   Content-Disposition stamp), and a one-line reason. The URL is the adapter's change list, feed or
   today's file, never a per-bill page. Where the code shows no cheap check, the kind is `none`
   and the note says why (FTP, a SOAP/GraphQL POST, a session id learned from a first request, or
   no change list at all). A test fails if any adapter has no `Check`.

2. **Keyed sources reuse their adapter's reader.** New York, Indiana and Arizona checks use the
   same environment variable and key-file reader as their adapters. New York's update feed is
   built by `ny_nysenate.endpoints.updates` and the key is added by `endpoints.keyed`, so the
   keyed URL is the request URL and the key-free URL is what the log records. A missing key
   prints a note and skips the source; it never fails the probe. (Virginia's partner API is not
   used by its adapter, and DC's adapter reads `dccouncil.gov`, not LIMS, so neither check needs
   a key.) Georgia's vote list needs the bearer token the site's own JavaScript derives; the
   probe sends no token, so Georgia's kind is `none` rather than a check that always answers
   401.

3. **Editions come from today, never a fixed year.** A URL placeholder for a year, session,
   biennium or assembly is filled from the day in the jurisdiction's own zone, using the
   adapter's helper where one exists (Virginia's `current_session`, New Jersey's `session_of`
   and `session_years`, Colorado's regular-session name, North Dakota's assembly year). No check
   hard-codes a year or assembly such as `69-2025` (decision 0678).

4. **The probe writes only its JSONL.** `python -m kestrel_ingest.fast.lag_probe --hours H
   [--every 15] [--out PATH] [--only source,...]` makes one request per URL per check, at least
   one request a second per host, through one shared `PoliteClient` with the rule 13 User-Agent
   and robots.txt. It opens no `ingest.runs` row, writes no table, and puts nothing in R2. Each
   line records the probe time, source, URL, status, `changed`, bytes, the two validators, the
   source's own time and the newest feed item. A check's state is kept in memory under its source
   and URL position, not the expanded URL, so a URL that carries the clock (New York's update
   feed) still compares with its previous check. `changed` compares that state: a 304 is
   unchanged; otherwise the body's SHA-256 decides, so a new ETag on the same bytes is unchanged;
   a `feed_head` check compares the newest item id. A `conditional` check sends the previous ETag
   and Last-Modified, so a real source answers 304; a 304 that leaves a validator out keeps the
   last one, and its line keeps that last-modified as the source time, so the next poll does not
   download the body again. A `head` check has no body, so its
   `(ETag, Last-Modified, Content-Disposition)` triple is the change. The first check is a
   baseline with `changed` false. Every date, and the day `in_session` gets, is the jurisdiction's
   own, so `{today}` does not roll over at 00:00 UTC during an evening session.
   - A 429 or 503 backs that host off by 30 s, 60 s, 120 s, then 5 minutes. `PoliteClient` itself
     first retries a 429 up to three times (10 s, 30 s, 60 s); those retries block every source
     because all checks share one client, and the probe's backoff applies only after the client
     gives the 429 back.
   - Each check runs only while `fast.live.in_session` is true for its jurisdiction (Congress
     included). The session cache is read through one read-only `LeasedConnection` every 10
     minutes and released in between, so an idle probe holds no database connection. The
     connection is opened in session mode, so its read-only setting survives a transaction
     pooler. A session-query error is printed and retried at the next interval; it does not end
     the run.
   - **Byte budget.** A check whose unchanged response is over 1 MB and has no stable validator
     (Hawaii, Ohio, Idaho, the New Jersey and California zips, North Dakota's bills and roll
     calls) has a `min_every` of at least 300 s, so the probe cannot download gigabytes a day at
     15 s. The report shows it, and such a source is tier 2 at best.
   - **Items, not bytes, when the body carries its own clock.** A `modified_since` body can
     change on every poll without a real update: New York's quiet update window still returns the
     response's own timestamp, so its SHA-256 differs each time and `changed` was true on nearly
     every check. Such a check gives `Check.items`, which reads a body into (item digest, item
     time) pairs through the adapter's own parser and digest; New York's `processedDateTime` is
     wall time and is converted to UTC. `changed` is true only when a digest appears that was not
     in the previous response's set, and only the latest response's digests are kept, so the state
     stays bounded. `source_time` and `item` come from the newest new item, and the first check is
     still a baseline with `changed` false. The key stays out of the logged URL and out of the
     JSONL as before.

5. **The report reads stored results, not guesses.** `python -m
   kestrel_ingest.fast.lag_report --log PATH [--log PATH ...] --out PATH` joins each change the
   probe saw to the first `ingest.raw_objects.fetched_at` after it (through
   `ingest.runs.adapter`) and to the first `core.bill_events.detected_at` from the run that made
   that fetch or a later one of the same source. It writes one Markdown table per jurisdiction:
   check kind, requests and bytes per unchanged check (a 304 counts, at zero bytes), changes
   seen, the median and p90 of source time to probe, probe to our fetch, and our fetch to event,
   changes per active day, whether changes came in bursts (two changes within 5 minutes), and the
   check's minimum interval and note. "Changes per floor day" uses the days on which the probe saw
   a change, because the probe has no floor calendar and a day with no change has nothing to
   divide.

6. **The tiers.**
   - **1:** the source's own delay (its timestamp to the probe) is at most 60 seconds, and our
     polling (probe to fetch) is at least that large. A source this fast is worth polling per
     second.
   - **2:** our polling is most of the delay, and a cheap check exists. A faster poll or a cheaper
     check is the gain.
   - **3:** there is no cheap check, or the source's own delay is larger than our poll interval.
     Speeding up our poll alone would not help.
   A source with no source timestamp can still be tier 2 when it has a cheap check: its source
   delay is unmeasured, not zero, and the report says so with a dash. A source whose `min_every`
   is 300 s or more is capped at tier 2, because the probe cannot poll its large file per second.

7. **No cron.** The probe runs by hand on the worker for chosen days, so no line goes into
   `infra/cron/crontab` and no slot is held.

## Consequence

- The first days of probe output decide K-761's conversions: tier 1 sources can move to a
  sub-minute poll first; tier 3 sources need a source-side change or a different check, not a
  faster loop.
- A `none` check is measured only as "no cheap check" until its adapter gains one. The report's
  tier 3 is then a statement about the adapter, not about the source's posting speed.
- The probe is measurement, not history. Its JSONL is a local file, and the report is
  reproducible from the JSONL plus the read-only tables; losing either loses the measurement, and
  nothing in the product depends on it.
- The probe deliberately sends only GET (and one HEAD for Pennsylvania's stamp). Sources whose
  change list is a POST keep `none` until a later task adds a POST form to the probe; Georgia's
  token-protected vote list is `none` for the same reason, a missing credential rather than a
  missing URL.
- A whole-body SHA over-reports for Idaho, whose page frame changes on every request; the note
  says the adapter hashes only the measure table, so its `changed` count is an upper bound there.
- The large-file floor means the measured delay for Hawaii, Ohio, Idaho, the zips and North
  Dakota includes up to 300 s of the probe's own pacing when its check happens to run early. The
  report says so with the `min_every` column, and the tier cap keeps those sources out of tier 1.
