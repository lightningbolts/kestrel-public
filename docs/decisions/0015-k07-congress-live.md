# 0015 Congress live runners

- Date: 2026-11-20
- Task: K-07

## Context
K-04 loaded BILLSTATUS and the legislators as backfill runs. K-07 keeps Congress fresh: BILLSTATUS within 30 minutes of a GPO batch, and roll call votes within 60 minutes (spec section 5). The spec names the source of the votes as the `unitedstates/congress` scraper. It does not say how the runners find new work, what happens when a vote arrives before its bill, or how the first run behaves. Votes also arrive apart from the bill record, so they need a way through the one committer (decision 0008).

## Decision
1. **Module and commands.** `services/ingest/src/kestrel_ingest/congress/live.py` runs `python -m kestrel_ingest.congress.live billstatus` and `... votes`. The parsers are in `congress/votes.py`. Cron runs each through `infra/worker/run.sh` under `flock -n`, so a slow run is never overlapped: BILLSTATUS every 10 minutes and votes every 15 minutes (at 7, 22, 37, and 52 past the hour). The intervals leave room inside the 30 and 60 minute targets for a failed run and a retry.
2. **BILLSTATUS watcher.** The runner reads `https://www.govinfo.gov/rss/billstatus-batch.xml`. Each item is one GPO batch, its `guid` is `BILLSTATUS-<UTC time>` (string order is time order), and its description links the BILLSTATUS file of every bill in the batch. The runner fetches the file of every bill linked from batches newer than its cursor, de-duplicated, and sends each through `pipeline.runner.run_refs` and `commit_snapshot`.
   - **Same identity as K-04.** Adapter id and raw source are `govinfo-billstatus`, the same as the backfill, so the live run owns the actions and versions the backfill wrote and compares against them (decision 0008, child rows by source).
   - **Cursor.** `{"through": <newest guid read>, "retry": {<url>: <attempts>}}`. The cursor moves even when a bill fails. The failed URL is kept and retried by the next runs, up to 6 runs, and is then reported in the run's errors and dropped. One bad file never holds back the rest.
   - **Gap check.** The feed keeps about 100 batches (about 17 days). If the batch in the cursor has left the feed and every batch in it is newer, batches may have been missed. The run is marked partial with an error that asks for a BILLSTATUS backfill of the Congress.
   - **No cursor.** The first run reads every batch in the feed as a live run. After the K-04 backfill this finds the recent changes the backfill already holds, so only real differences write events. Changed by decision 0033: with no cursor and no finished BILLSTATUS backfill, the first run is a backfill and writes no events.
3. **Votes from the official XML, not the `unitedstates/congress` scraper.** That scraper reads the same two public files: the House Clerk's `https://clerk.house.gov/evs/<year>/roll<NNN>.xml` and the Senate's `https://www.senate.gov/legislative/LIS/roll_call_votes/vote<congress><session>/vote_<congress>_<session>_<NNNNN>.xml`. Reading them directly needs no extra container and no Python 2-era dependencies. It is still a free, keyless, official feed (rule 1). The adapter id is `us-votes`, the id the web app already maps. The raw sources are `house-clerk` and `senate-lis`.
   - **House.** The Clerk has no index, so the runner asks for roll `last + 1` until one is not posted. A roll not posted yet answers HTTP 200 with the body `<xml>Error sanitizing file ...</xml>`, and the runner stops there. The runner finishes the cursor's year, then starts the new year at roll 1.
   - **Senate.** The runner reads the session's vote menu, `vote_menu_<congress>_<session>.xml`, and fetches each vote numbered after its cursor. The menu can list a vote before its file is posted. In that case the Senate answers HTTP 200 with an HTML page titled "Roll Call Vote Unavailable". The runner stops at that vote and reads it on the next run. It finishes the cursor's session, then moves to the current one. The Senate's edge network sometimes answers 403 to one request in many, so Senate requests are 2 seconds apart, and a 403, 429, or 5xx is retried twice, after 5 and then 10 seconds.
   - **Cursor.** `{"house": {"year", "last"}, "senate": {"congress", "session", "last"}, "retry": {...}}`.
   - **Robots and pacing.** Neither host publishes a `robots.txt`. `PoliteClient` treats that as allowed and keeps to at least one request per second per host, with the rule 13 User-Agent.
4. **Vote mapping (rule 9, spec section 15).**
   - Yea, Aye, Yes, and Y are aye. Nay, No, and N are nay. Present and Not Voting are kept as they are. Any other cast stops the vote: for example, a Speaker election is cast by name. That vote is counted as `skipped_unsupported` and is not stored.
   - Reported counts use the committer's labels (`yea`, `nay`, `present`, `not voting`), so `counts_match` is computed as before. The Senate's `absent` count is its Not Voting casts.
   - The threshold comes from the House vote type (a "2/3" vote is two-thirds of those present) and from the Senate's `majority_requirement` (3/5 is three-fifths of senators chosen and sworn).
   - The motion kind and direction come from the question text, and only the clear cases set a direction.
   - Dates are the vote date in Eastern time (rule 7). The time goes in `voted_at`.
5. **Members.**
   - House casts match people by bioguide id.
   - Senate files carry only a LIS member id, which `core.people` does not store. Senate casts therefore match by state and last name among senators serving on the vote date. When two match, the first three letters of the first name decide. When none or several match, the cast keeps its name and has no person.
6. **Writing votes through the committer.** `pipeline/commit.py` gains `commit_bill_votes`, about 100 lines that reuse `write_vote`. It is the only new writer, and the single-writer test now lists it.
   - It finds the bill by Congress, type, and base number, then upserts the votes. It records `vote.recorded` through `core.record_event()` for each vote that is new, and records no events on a backfill run.
   - It never touches the bill row, its `content_hash`, or `changed_at` (rule 4).
   - It skips a vote whose stored payload has the same SHA-256, so the same payload twice writes nothing.
   - Votes on no bill (nominations, quorum calls) go through the existing `write_loose_votes`, which writes no events.
   - Every payload, including the vote menu and the "not posted" answer, is stored with its `ingest.raw_objects` row before it is parsed (rule 3).
7. **A vote that arrives before its bill.** The bill is usually written by the next BILLSTATUS batch, within about 4 hours. The vote waits in the cursor's retry list, and each run fetches it again and tries again. After 3 days it is stored on no bill, and the run reports it as an error. A failed fetch or parse is retried for 6 runs and then reported.
8. **The first votes run is a backfill.** With no cursor, the run is a backfill run of the current session: every House roll of the current year and every Senate vote of the current session, with no events (rule 5). A vote that this run sends to the retry list keeps a `backfill` mark, so it stays silent when a later live run stores it.
9. **Freshness targets are not seeded here.** `ingest.freshness_targets` is still empty for every adapter, and filling it needs a migration. K-13 (adapter health) is the task that reads it. The values for these runners are `govinfo-billstatus` 30 minutes and `us-votes` 60 minutes, with `in_session_only`.

## Consequence
- Vote corrections are not seen. The runners read each roll call once, and a Clerk or Senate correction posted later is missed. If corrections prove common, a nightly job can read the last week's votes again; `commit_bill_votes` already stores a changed payload and skips an unchanged one.
- An amendment vote attaches to the bill it amends: the Senate's `amendment_to_document_number`, and the House's `legis-num`.
- A Senate cast with no unique match has no person. A senator who shares a state and a last name with another, with the same first three letters, would go unmatched; no such pair serves today. Storing LIS ids in `core.people` would remove the guess, but it needs a migration and a source for the ids.
- K-07 stays open in `docs/TASKS.md` until both runners have met their targets for 24 hours on the worker server.
