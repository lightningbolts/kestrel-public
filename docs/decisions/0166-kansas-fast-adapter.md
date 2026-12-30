# 0166 Kansas fast adapter

- Date: 2026-11-26
- Task: K-123. Builds on decisions 0149 (KS row), 0150 and 0151.

## Context

Decision 0149 ranked Kansas 18th, to be read from the legacy KLISS dump
`/li/api/v13/rev-1/bill_status/` (8 MB a poll). It asked whether that API would stay (section 3).
The owner approved the decision 0149 order on 2026-11-26 and chose to build every adapter in
parallel. K-123 is one of them.

We checked the source on 2026-11-26:

- **The legacy API is going away.** `/li/api/v13/rev-1/bill_status/` still answers 200 (1,522
  items), but it sends `deprecation: true`, a `sunset` of 2026-08-01, and a `successor-version`
  link. The legislature's migration guide says the old paths redirect (301) from August 1, 2026
  and answer 410 Gone after November 1, 2026. That answers the decision 0149 question: no.
- **The successor is `https://kslegislature.gov/api/v1/`.** It is the legislature's own
  official API and is free and keyless. Anonymous clients get 30 requests a minute. A free
  optional key that the legislature issues to anyone raises that to 300. Rule 1 would allow that
  key (decision 0045), but we don't need it and don't use it. The API sends no ETag and no
  Last-Modified. Cloudflare caches answers (`s-maxage=60`).
- **`robots.txt` answered 404** (an HTML page), so no path is disallowed. We pace to one request
  every 2.5 seconds, under the 30-a-minute limit, which is slower than rule 12's default.

## Decision

1. **Source: the v1 API, not the legacy dump or the Atom feeds.** Four endpoints, each for
   one biennium (`?biennium=b2025_26`):
   - `events/`: every action, newest first, each naming its bills. This is the change list.
   - `bill_status/`: 8 pages of 200 bills. `bill_status/<BILLNO>/` gives one bill.
   - `votes/?ordering=-rev_date`: roll calls, newest revision first.
   - `votes/<apn>/`: one roll call, with the members grouped yea, nay, present, absent and not
     voting.
   We didn't need the Atom feeds.
2. **Change detection.**
   - Each change list keeps a mark: the newest stamp, plus the digest of every entry within 10
     minutes of it. An entry is new if it is at or past the floor (mark minus 10 minutes) and its
     digest isn't in the mark. So an entry entered a little late, or with the same second as the
     mark, is still read. Ten minutes covers a clerk's late entry and keeps a normal poll to one
     page of 100.
   - The API can't answer 304, so a first page that is byte for byte the last one counts as
     unchanged: it is not stored again and not parsed. A quiet poll is two requests.
   - Up to 16 changed bills are read one by one. More than 16 are read from the 8 list pages.
   - Once a day, a sweep reads every list page as a backstop for an edit the events list doesn't
     show. A sweep also runs when the events read stops at 10 pages without reaching the mark.
   - The shared committer (`run_refs`) diffs each bill, so an unchanged bill writes nothing
     (rule 4).
3. **Times and dates.**
   - `occurred_datetime` and a roll call's journal stamp are Kansas local time, even when the API
     labels them `Z` or `+00:00`. We read them as America/Chicago.
   - A roll call's `rev_date` is true UTC. We use it only to order the votes list.
   - A roll call's `voted_at` comes from its journal stamp.
   - An action's date is its `session_date`, the legislative day (rule 7). It is not the time the
     clerk entered it. HB 2767 "Died on Calendar" was entered on May 5, 2026, but is dated April
     10, sine die. This matches the bill's history page and the Open States scraper.
4. **Roll calls** are written with `commit_bill_votes`, as the Arkansas and Minnesota adapters do.
   `precedence.ROLL_CALL_SOURCE` makes `ks-kslegislature` the roll call source for Kansas.
   - A roll call whose bill isn't in core yet reads the bill first.
   - Roll calls on no measure (Senate confirmations of appointments, such as bill number "1591")
     are skipped.
   - Casts are linked to people by the member id (`rep_anderson_avery_1`) in the
     `kslegislature.gov/.../members/<id>/` links that Open States lists. A cast with no match
     keeps its `source_member_id` and its name, so it can be linked later.
5. **Session.** Bills belong to the Open States session `2025-2026` (from biennium `b2025_26`),
   so both sources write one bill. If a new biennium has no session yet, the adapter adds it
   without dates. Without dates `fast.in_session` is false, so the adapter runs once a day until
   Open States, or someone by hand, dates the session.
6. **Backfill.**
   - With no cursor, the run first sets both marks, then reads every bill page and every roll
     call as a backfill (rule 5: no events).
   - It saves its place after each page, so a stopped backfill resumes.
   - In production it is about 1,500 roll calls at 2.5 seconds each, about an hour, under
     `flock`.
7. **Registry, target, and schedule.**
   - The registry makes `ks-kslegislature` Kansas's primary source.
   - The target is 5 minutes in session, set in `ingest.freshness_targets`
     (migration `k123_ks_fast_adapter`) and spec section 5.
   - The cron line in `infra/cron/crontab` runs every 2 minutes, not every 5, because Cloudflare
     caches answers for 60 seconds. The line is commented out until the owner says to turn it on
     (decision 0149, section 1).

## Open question for the owner

The Open States Kansas scraper reads the HTML history pages, and that text is different from the
API's. It adds tallies ("; Yea 101, Nay 18, Absent 5"), conferee names and committee names. So
`action_hash` (rule 8) won't match, and when Open States runs as the secondary source it would add
a second copy of each action, with an `action.added` event. That makes a false alert, the
StatePulse mistake. Before cron is turned on, the owner should choose one:

- **(a)** A follow-up to K-105: a secondary source on a state that has a fast adapter writes its
  extra actions without events. We recommend this one, because it helps every fast-adapter state.
- **(b)** Drop Kansas from the Open States schedule.

## Consequence

- The fixtures are recorded once (`tests/fixtures/ks_kslegislature/README.md`). The API keeps no
  history, so the "before" state of the change tests is cut from those files inside the tests.
- These still need a live run:
  - the 5-minute end-to-end time from action to event;
  - the first production backfill;
  - linking casts to people against real Open States people data;
  - the answer to the open question above.
- The legacy `/li/api/v13` paths are not used anywhere, so the November 2026 shutdown doesn't
  touch this adapter.
