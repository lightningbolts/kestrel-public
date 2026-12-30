# 0770. Keep same-day roll calls in source order

## Context

On March 12, 2026 the Washington Senate numbered five appointment votes 11 through 15.
The list showed 12, 14, 13, 15, 11 because a UUID orders inserts. Decisions 0131, 0279
and 0399 require newest-first lists and bounded walks of the floor, chamber and session indexes.
Open PR 912 also edits `apps/web/lib/data/floorVotes.ts` and `apps/web/lib/data/public.ts`.
K-860 changes only order expressions and the columns those expressions need in those files.

## Decision

Store nullable `core.votes.day_seq integer`. Higher means later. Keep a published time first,
then use the source sequence, then the UUID for a stable tie. All three partial indexes keep
their names and predicates. Each descending list, including the cached national home read, uses
`voted_on desc, voted_at desc nulls last, day_seq desc nulls last, id desc`. The cursor treats a
missing time as negative infinity and a missing sequence as -1, below every source position.
Chronological histories keep their forward direction.

A session roll number orders the day too. Journal pages can tie. A bill history position orders
only that bill's actions. Independent histories, sessions and chambers do not share one clock.
The numeric vote IDs used for Nebraska, South Dakota and Florida are source counters. Their
ordering is an inference and can reflect posting order. Keep unknowns null. Never use an OCD
UUID, bill number, vote tally, motion ID or ingestion order as a sequence.

| Writer | Evidence for new and stored votes |
| --- | --- |
| openstates | Numeric or labeled roll number in extras or identifier, then a labeled number in the motion, linked bill action order, or positive event order. A zero event order alone is the default. Read the real time in start_date in the jurisdiction's zone. An unnumbered event with no order stays null. A missing event can still have a numbered stored motion. |
| ny-nysenate | Ordinal of the unique passage, failure or committee action for this bill, day and chamber. The Assembly page gives dates and counts. Ambiguous or missing action matches stay null. The fixtures pair recorded Assembly HTML with the repository's hand-written Senate API response shape. |
| hi-capitol | Position in the measure's oldest-first status history. Committees on the same line tie. |
| ca-leginfo | vote_date_seq and the Pacific vote_date_time, both in the key. Midnight means date only. |
| al-alison | rollCallNbr in the chamber's history and key. |
| wa-wslws | SequenceNumber in the roll call XML and key. |
| nj-njleg-votes | Sequence_Number from the matching sessionVotes totals. The older ZIPs group by bill and lack this number. Their occurrence orders only repeats on the same motion, day and bill. |
| mn-legislature-votes | House journal page, falling back to the bill's same-day occurrence. Senate position across the journal. Replay the stored House detail or Senate PDF. |
| ms-billstatus | Numeric legislative day and roll number in the PDF filename. |
| ne-legislature | Numeric Legislative vote page key. |
| sd-legislature | VoteId on the action and vote detail. |
| id-legislature | History row position in the key. |
| ak-basis | Numeric part of the chamber vote number. |
| md-mgaleg | Floor SEQ NO. and corresponding PDF number. Committee sheets give a bill and committee with no sequence and stay null, including sheets with no linked committee ID. |
| me-legislature | SerialNumber in the stored item. RollcallID identifies the row. A missing serial stays null. |
| ma-malegislature-votes | House or Senate roll number in the key. |
| nm-nmlegis | RCS number in the roll call and key. |
| mo-legislature-journal | Position across the chamber's whole journal PDF. The key's ordinal counts just one bill. |
| pr-sutra | Position of the tally event in the measure's history. |
| nh-gencourt | Summary vote number matched by session, chamber, bill, day and tally. For docket-only votes use the action ordinal. |
| wi-legis | Numeric part of the av or sv roll number, including votes with an unreliable midnight time. |
| fl-flhouse | Numeric floor vote link ID. Keep any published time first. |

The existing timed writers continue to supply their times. Source order is display metadata
excluded from canonical snapshots. Normalization carries it through sorting. Neither action hashes
nor vote identities change.

## Consequence

Two revisions apply it. `k860_vote_order` adds the column alone, so the table's exclusive lock
ends at its commit. `k860_vote_order_idx` builds each new index under a temporary name while reads
go on, then drops the old one and renames the new one just before its commit. Dropping first would
have held an exclusive lock on `core.votes`, and blocked every vote page, for all three builds.

After both, the normalizer worker can start the one-off job with
`uv run python -m kestrel_ingest.backfill.vote_order --enqueue`. Run the same module without
`--enqueue` to continue a pending chain, honoring the standard queue's lease and retry delay.
Each job advances past 500 candidate IDs, including rows with no recoverable evidence. The
next cursor and the normalizer update commit with job completion. Re-enqueueing a completed
pass only fills remaining gaps. The job reads stored objects and Open States through SQL.
It neither crawls nor commits bill snapshots, and it writes no events or deliveries.
A missing archived object or failed parse uses the queue's normal retry and error reporting.
When the stored history has several plausible action matches, the repair leaves the vote alone.

Check coverage by writer after the worker finishes. Review unknowns against the limits above.

```sql
with calls as (
  select r.adapter, v.day_seq, v.voted_at,
         count(*) filter (where v.voted_at is null)
           over (partition by v.chamber_id, v.voted_on) as untimed
    from core.votes v join ingest.runs r on r.id = v.last_run_id
   where v.record_kind = 'roll_call' and v.committee_id is null and v.removed_at is null
)
select adapter, count(*) as calls, count(day_seq) as sequenced,
       count(*) filter (where voted_at is null and untimed > 1 and day_seq is null) as unknown
  from calls group by adapter order by adapter;

select source_key, day_seq from core.votes
 where source_key like 'wa-wslws:2025-26:Senate:%:2026-03-12'
   and split_part(source_key, ':', 4) in ('11','12','13','14','15')
 order by voted_on desc, voted_at desc nulls last, day_seq desc nulls last, id desc;
```

The second read should return 15, 14, 13, 12, 11.
