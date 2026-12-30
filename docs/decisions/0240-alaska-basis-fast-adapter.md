# 0240 Alaska fast adapter on the BASIS API

- Date: 2026-11-26
- Task: K-136
- Builds on: decisions 0149 (section 1, the shared rules), 0150 (the fast adapter framework),
  0151 (no change for Alaska), 0014 (source precedence), 0107 (dated child sessions)

## Context

Alaska comes from the Open States scrapers, about 6 hours behind in session. The Legislature
publishes BASIS, a documented, keyless REST API (`https://www.akleg.gov/basis/BasisPublicServiceAPI.pdf`)
that reads the live bill status database. It is an official, free source with no key, so decision
0092 approves it in advance. The owner approved the decision 0149 build order on 2026-11-26 and
chose to build every adapter in parallel, one session per task; this is the Alaska one.

The source was re-checked on 2026-11-26 (Thanksgiving, out of session) with the rule 13
User-Agent, at most one request per second:

- `robots.txt` allows `/publicservice/` and `/basis/Bill/Text/`. It disallows `/PDF/`, where the
  API's own version links point.
- A request takes its query in headers: `X-Alaska-Legislature-Basis-Version: 1.4` and
  `X-Alaska-Legislature-Basis-Query`. Several query parts may go in one header, joined by commas.
- `Actions;startdate=<day>` returns every bill with an action whose journal date (`JrnDate`) is on
  or after the day, with only those actions: a change list in one request. A 7-day window cost
  well under a second; a whole session of actions took 47 seconds, so the runner never asks for
  that.
- One bill with its actions, roll calls, sponsors and versions is one request (0.1 to 3 s).
- Roll calls list every member's cast (Y, N, E, A) by vote number (`H0240`). The action line
  prints the tally ("PASSED Y23 N17"). There is no vote change list, and the API gives no time
  of day for actions or votes, and no ETag or Last-Modified.
- An error answers HTTP 200 with a body that is not valid JSON (a trailing comma).
- Posting lag could not be measured: Alaska is in interim until January 19, 2027. The live check
  waits for the 35th Legislature (decision 0149, section 1, rule 7).

## Decision

1. **`kestrel_ingest.adapters.ak_basis`** is the primary source for Alaska (`fast.registry`), with
   source `ak-basis`. Open States keeps running as the backstop and fills only what BASIS lacks.
2. **The poll.** In session, every cron start (every 2 minutes) reads the change list from the
   last day read less 7 days, because a line can be entered after its journal date. The cursor
   keeps a digest of every action line it has committed, so only bills with an uncommitted line
   are fetched, one request each. Out of session, once a day. A quiet poll is 1 request.
3. **Late roll calls.** A bill whose recent action line prints a tally with no matching roll call
   is fetched again every 10 minutes for up to 3 days. A joint-session veto override line is one
   tally for two chamber roll calls, so it never waits.
4. **The stored URL.** `PoliteClient.get` gains a `headers` argument. A payload's
   `ingest.raw_objects` URL is the request URL with the query as its fragment
   (`...bills?session=34&json=true#Bills;bill=HB10,Actions,Votes,...`): a fragment is never sent
   to a server, so the URL still names the resource, and the row records what was asked.
5. **Identity and dates.** The numbering session is the Legislature, `34`, as Open States names
   it; bills key on type and number (rule 6). An action's date is its journal date, the date the
   source gives (rule 7). Actions are in journal order: by date, then the source's sequence, which
   stays out of the action hash (rule 8).
6. **Sessions.** The API's sessions resource gives each regular and special session's dates. A
   daily read writes them as dated child sessions of the Legislature (`34-2nd-regular`,
   `34-1st-special`), so Alaska counts as in session only while one of them sits (decision 0107).
   From January of an odd year the runner looks for the next Legislature, and once BASIS has it,
   reads it live, so its first bills are news, not a silent backfill.
7. **Classes.** Each action code maps to a class (`parse.CLASSES`, read from all 857 bills of the
   34th Legislature). Code 060, "FAILED PASSAGE", gets no class: a failed vote is often rescinded
   or reconsidered the same day (HB 110 failed, was rescinded, passed, and became law), and a
   `failure` class would mark the bill dead and send a false alert. A bill that stays failed dies
   when its Legislature ends.
8. **Roll calls.** A roll call takes the counts of the action line on its day, in its chamber,
   whose tally its casts add up to; the line's wording gives the result. A roll call no line
   matches keeps no counts and no result rather than a guessed one.
9. **Versions** link to the bill text page, `/basis/Bill/Text/<session>?Hsid=HB0010A`, which
   robots.txt allows, not the API's `/PDF/` links.
10. **Members.** Casts and sponsors keep BASIS member codes (`ALR`) as the source member id. No
    roster load links them to people yet; that waits for a later task (decision 0102).

## Consequences

- The freshness target is 5 minutes in session (`ingest.freshness_targets`, spec section 5).
- The cron line is in `infra/cron/crontab`, commented out. Nothing is deployed to Kestrel-1 or
  the archbox until the owner says so (decision 0149, section 1, rule 8).
- Still needs a live run, in session (from January 19, 2027): the time from a floor action to its
  `core.bill_events` row, how soon roll calls follow their action lines, and whether the 7-day
  lookback is enough. The first production run is a backfill of about 860 requests.
- Committee report signatures ("DP: ...") are not stored as votes yet. When they are, they are
  signatures, never ayes or nays (rule 9).
