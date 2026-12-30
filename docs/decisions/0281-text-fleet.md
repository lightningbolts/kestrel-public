# 0281 Text fleet: every site at once on three database connections

## Context

On 2026-11-27, 98,786 of 912,905 live bill versions (10.8%) had text, and `fetch_text` jobs finished at about 1,100 an hour. At that rate the gap would take a month to close. Three things held it back:

- Each text worker held one of the normalizer's 15 pooled connections from claim to commit, through the fetch, the polite wait, and the parse. The archbox jobs share 4 of those connections through `kc-slot`, so few workers ran at once.
- Saving one text took 20 to 50 round trips, one insert per section, at 56 ms each from the archbox.
- The hourly backlog (decision 0221) was skipped all day for want of a free connection, so only 11 sites had pending jobs while about 40 had versions with no text.

The direct database connection is IPv6 only and the archbox has no public IPv6, so the pool limit stands. The transaction-mode pooler and the paid IPv4 add-on are left to the owner.

## Decision

Add `python -m kestrel_ingest.text.fleet`, one process that fetches text for every site at once:

- It claims about a minute of due jobs for each free site (decision 0093) in one statement (`jobs.claim_host_blocks`), and books that minute in `ingest.host_pacing` (`jobs.reserve_hosts`), so other workers that honor shared pacing (decision 0079) stay off the site meanwhile. A site the fleet already holds is claimed again whatever its pacing row says, because the fleet books that time itself.
- Each site has its own thread and its own polite client, with no database connection. It keeps one request per second per host, or the site's `Crawl-delay` (rule 12), and asks for another booking before its block runs out.
- Each payload goes to R2, and its `ingest.raw_objects` row is written, before it is parsed (rule 3). Parsing runs in a process pool. Two writer connections publish the text through the same `publish_text` the job worker uses, and a third connection claims, books, and settles jobs in batches. That makes three connections in all.
- The fleet queues the backlog (decision 0221) itself, once an hour and whenever the queue runs low, so the backlog no longer waits for a free `kc-slot`.
- When the fleet stops, the jobs it claimed but did not fetch go back to pending with the attempt not counted. The first TERM stops claiming and finishes fetched texts for at most 60 seconds, inside systemd's 90-second stop timeout. A second TERM a moment later is the same stop (decision 0274) and is ignored. A later TERM ends the loop at once and closes the run as failed. Each run row lasts at most an hour, so `stale_runs` can close one left by a KILL.
- The claim statement has a 30-second limit, well under the pool's two-minute statement timeout. Its scans use `jobs_host_claim`.
- `commit.set_version_sections` inserts a version's sections in one statement.

The fleet repeats `fetch_text`'s checks: a missing version, a document type we do not read, robots.txt, an unreachable host, and a bot challenge each fail for good, and an HTTP error or a network error backs off.

## Consequence

The fleet should finish 20,000 to 30,000 jobs an hour, limited by the largest sites at one request per second (about 3,600 an hour each). The gap should close in one to two days once every state is queued. It replaces the archbox `kc-text-fetch` workers when it is started; the two must not run against the same sites at once except through `ingest.host_pacing`. `publish_text` still takes about 15 round trips per text; a set-based rewrite is a separate change.
