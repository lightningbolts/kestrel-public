# 0094 Arkansas roll calls come from the legislature's own site

## Context

Open States' Arkansas scraper stopped collecting votes in April 2023. Core holds 2,516 Arkansas
bills from the 2024 fiscal session through the 2026 first extraordinary session, and not one
vote. The legislature publishes every floor roll call on arkleg.state.ar.us: each bill page links
the roll calls in its history, and each roll call page lists every member by position. The site
is free, needs no key, and its robots.txt allows us. The owner approved it as a source on
2026-11-24 (AGENTS.md rule 1).

## Decision

A new adapter, `kestrel_ingest.adapters.ar_arkleg`, adds the votes. Open States still owns the
bills.

- **What it reads.** For each Arkansas bill in core, it reads the bill page, then every roll call
  linked from the page that core does not hold yet. A stored roll call is never fetched again.
  The site's session code is the biennium's first year and the session
  (`2025` → `2025/2025R`, `2024F` → `2023/2024F`).
- **Runs.** The first run for each session is a backfill run: no events and no deliveries
  (rule 5). The cursor lists each done session with the time its backfill started, and every
  later run is live. A live run reads
  the bills with an action in the last 7 days, and records `vote.recorded` for each new roll
  call through `commit_bill_votes`, the same path the Congress runner uses (rule 26). A roll
  call taken before its session's backfill started is history, so it stays silent wherever it
  is first stored, even by a live run. A roll call that fails does not stop the bill's other
  roll calls: the bill goes on the cursor's retry list, and later runs fetch only the roll
  calls not stored yet, for up to six runs. Cron runs the adapter every two hours on the worker server. The archbox
  cannot run it: arkleg drops its TLS connections.
- **Votes.** `source_key` is `ar-arkleg:<session code>:<chamber>:<rcs>:<bill>`. `rcs` is the
  chamber's roll call number, which keeps counting through the biennium. The motion is the
  history action that links to the roll call, because the roll call page prints none. The time
  is the one printed in the page heading, in Central time (rule 7). Yeas are aye and Nays are
  nay (rule 9). Non Voting, Present, and Excused keep their own positions. `reported_counts`
  is keyed by position, so `counts_match` and `core.vote_tallies.casts_match` both check it.
- **People.** Each cast keeps the legislature's member key (`F. Allen`) as `source_member_id`.
  It links to the one person whose openstates/people links include that key and who served in
  that chamber on the day of the vote. If no one matches, or more than one person does, the
  cast is left unlinked. Each pass links unlinked casts again by their saved member key, so a
  legislator the people import adds later gets their earlier votes. This fetches nothing and
  records no event.
- **Thresholds.** An emergency clause needs two-thirds of the members elected (Ark. Const.
  art. 5, sec. 1). Depending on its purpose, an appropriation needs a majority or
  three-fourths, and the page does not say which, so its threshold is `other`. Every other
  measure needs a majority of the members elected (art. 5, sec. 22). The runner and the seed
  set the seat counts that these thresholds need: 35 senators and 100 representatives
  (art. 5, secs. 2 and 3).

## Consequence

The first run after deploy backfills about 2,500 bill pages and their roll calls, at one request
per second, in a few hours. Committee votes are not published on the site, so Arkansas has
floor votes only. Sessions before 2024 are not in core, so they get no votes either. If Open
States starts carrying Arkansas votes again, its rows would have different source keys and
would duplicate ours. Its votes for Arkansas would then need to be turned off.
