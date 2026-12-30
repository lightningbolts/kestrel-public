# 0279 The person page reads counted voting records and walks roll calls newest first

## Context

On 2026-11-27 a heavy voter's page (`/people/<id>`) took 12 to 17 seconds on its first view and
0.3 s warm. The database is a Supabase Micro instance (256 MB of shared buffers, 14 GB of data),
and `core.vote_casts` alone is 7.9 GB, so nearly every read of it is cold. Production
`EXPLAIN (ANALYZE, BUFFERS)` found:

- The voting record (`voteRecord`) read `core.vote_cast_flags` three times: the session menu
  (1.7 s), the whole-session counts (4.7 s), and the page (3.7 s). The view works out a party
  majority for every cast it returns.
- The recent votes (`recentVotes`) joined the bill, run, jurisdiction, and session to all of a
  person's ~16,000 casts before `row_number()` kept 15 (4.3 s). Even a lateral that picks 15 vote
  ids first must fetch every one of those casts' votes to order them (2.1 s), because
  `vote_casts` holds no date.
- `loadPerson` ran about 11 queries one after another on one connection.

Counting the record each hour across every legislature would read most of `vote_casts` each
hour, which is the load decision 0146 removed from the dashboards.

## Decision

- `kestrel_ml.members` also writes `ml.member_session_votes` (per person and session: roll calls,
  the newest day, aye, nay, not voting, party breaks) and `ml.member_party_breaks` (the roll
  calls behind each break), by the rules of `core.vote_cast_flags` and `voteRecord`'s sides.
  It recounts a legislature only when decision 0146's rule says its inputs may have changed: it
  was never counted, or a run for it, or a multi-jurisdiction run other than the text worker's,
  finished since its count began or is still running. `ml.member_vote_refreshes` holds when each
  count began. Each legislature is replaced in its own transaction. `--all-votes` recounts all.
  The count finds the legislature's roll calls by session and their casts by vote, and turns off
  sequential scans for its own transaction: the planner otherwise read all of `vote_casts` for
  one legislature (24 s for Tennessee). By index, Oklahoma's 640,000 casts read about 23,000
  pages.
- `voteRecord` reads its session menu and session figures from `ml.member_session_votes`, and
  the Broke with party filter and count from `ml.member_party_breaks`. A search still counts its
  own rows, but by walking the session's roll calls, not the view. A page walks the session's
  standing roll calls newest first (`votes_session_roll_calls`), probes the person's cast on
  each, and stops at the page; each row's party majority is read for that row alone.
- `recentVotes` walks each chamber the person holds or held a seat in, and that legislature's
  joint chamber (the cast linker links a joint roll call to members of either chamber), newest first
  (`votes_chamber_roll_calls`), keeps the first 15 roll calls the person has a cast in, and only
  then joins bills and runs.
- `loadPerson` stays one cached read, but its header, votes, and bills groups run at once on
  three connections.
- New indexes: `core.votes (chamber_id, voted_on desc, voted_at desc nulls last, id desc)` and
  `(session_id, ...)` in the same order, both partial on standing roll calls, and
  `core.bill_sponsors (bill_id) where person_id is not null and removed_on is null`, which lets
  `sponsorsNotLoaded` stop at the first linked sponsor. Each is small and builds inside the
  migration's transaction, as revision 0008's did.
- `core.vote_casts` gets lower autovacuum thresholds (insert 2%, update 5%, analyze 2%), so more
  of it is all-visible and index-only scans skip the heap.

The covering index `vote_casts (person_id, vote_id) include (position, party_at_vote)` that
would replace `vote_casts_person_lookup` was left out: no read here needs it once the walks above
exist, and building 1.5 GB in a migration's transaction would hold back every cast writer for
many minutes. `vote_casts_person_lookup (person_id, vote_id)` stays as it is: it is the only
index on `core.vote_casts` that leads with the person, and it is not a duplicate of
`vote_casts_person (vote_id, person_id)`, which leads with the vote. Rebuilding a bloated
`vote_casts_person` is left for its own change: it needs a measured bloat figure first, and
`reindex concurrently` cannot run inside a migration's transaction (decision 0063).

## Consequence

- The voting record's menu and figures can lag a new roll call by up to an hour (the job's
  cadence) and show the session before a member's first roll call of a new session until then.
  The rows themselves, their tallies, and each row's party break are read live.
- A person whose casts sit in a chamber where they hold no seat, other than a joint chamber, shows
  no recent votes from it.
- Until the job has counted every legislature the person holds or held a seat in (a row in
  `ml.member_vote_refreshes`), the voting record counts from `core.vote_cast_flags` on open, as it
  did before. So the record never reads as empty in the hours after deploy, or for a new
  legislature, and is only slow until the first count lands.
- The first run counts every legislature, which reads most of `vote_casts` once, by index.
- A quiet hour recounts only the legislatures with a running or newly finished run; a daily
  multi-jurisdiction run (people, Census) recounts every one, about once a day.
