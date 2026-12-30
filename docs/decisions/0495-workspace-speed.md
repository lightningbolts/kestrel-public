# 0495 Load every workspace page in under a second

- Date: 2026-12-03
- Task: K-437

## Context

On 2026-12-03 every page of the production workspace "click-platforms" took 3.5 to 5.4 s to its
first byte, an empty client too, and the Followed legislators page 13.1 s. The shared layout
(`app/w/[ws]/layout.tsx`) reads its folder tree in one transaction, one query after another.
`pg_stat_statements` for `kestrel_web` named the cost: `peopleNewCount` (`lib/data/follows.ts`)
averaged 4.8 s over 135 calls (most 33.9 s), and `peopleFeed` 7.8 s.

Both read every cast and every sponsorship each followed person ever had, in every session, and
only then dropped the events detected before the reader's floor:

- **Sponsorships.** `core.bill_sponsors` has a person index only for current sponsorships
  (`bill_sponsors_person_bills`, `where removed_on is null`). The queries keep removed ones too, so
  each read scanned the whole table (1.5 million rows on the sample).
- **Votes.** Each cast went to its vote, then to `core.event_keys`, then looked up
  `core.bill_events` by `event_id` in every monthly partition and the default one, because the
  floor is a join column and cannot prune partitions. Ten legislators from a large chamber have
  about 40,000 casts.
- **JIT.** Where an estimate passed `jit_above_cost` (100,000), Postgres compiled the plan first:
  75 ms of the old feed's 536 ms on the sample. Production's estimates are larger.

## Decision

1. **Start from the newest events.** `peopleFeed` and `peopleNewCount` walk `core.bill_events` of
   the three types the feed shows (`bill.introduced`, `sponsor.changed`, `vote.recorded`). For each
   event a lateral subquery (`eventItems`) finds the followed people it is about, with the followed
   people as one array, so each event is checked once and not once a person:
   - an introduction or a sponsor added: the bill's linked sponsors through
     `bill_sponsors_person` (`bill_id`, `person_id`, `kind`), with the same `sponsorEvent` rules as
     before;
   - a roll call: the event's key names the vote's `source_key` or the `source_key` of a retired
     copy it replaced (decision 0095), so the live vote is the keyed row or the row its
     `replaced_by` names; then the followed people's casts on it through `vote_casts_person`.
     `core.record_event` writes the same `bill_id` and `type` to `core.event_keys` and
     `core.bill_events` (AGENTS.md rule 26), so `e.type` stands for `k.type`.
2. **A partial index for the walk.** Migration `k437_workspace_speed` adds `bill_events_people` on
   `core.bill_events (detected_at) where type in (the three)`, on every partition and on each one
   partman makes later. The feed reads it newest first through a Merge Append over the
   partitions and stops when it has a page; the keyset's first key also bounds `detected_at`, so a
   later page starts where the last one ended. The count reads only events detected after the
   earliest floor of the reader's follows, and checks each person's own floor on the items found.
3. **A capped count for the dot.** The folder dot needs only whether anything is new, so the layout
   calls `peopleNewCount(tx, 1)`, which reads newest first and stops at the first new item. The
   people page's toolbar still shows the exact number: the design spec shows no cap such as "99+".
4. **No JIT for the web role.** The migration sets `alter role kestrel_web set jit = off`
   (`schema.sql` next to its `search_path`). The new exact count's estimate on the sample passed
   `jit_above_cost`, and compiling took 0.77 s against 15 ms to run it. A web read is a short query
   (rule 25 puts the heavy ones in precomputed tables), so compiling never pays. The setting is
   per role, so each new connection, Hyperdrive's pooled ones too, starts with it. The local
   cluster's `kestrel_web` is shared by every local database, so the setting applies there to all
   of them, as it would in production.
5. **Results unchanged.** `test/k437-people-feed.test.ts` keeps the replaced queries verbatim and
   compares their results with the new ones for five readers in three workspaces: the whole feed,
   every page of a two-item paging, the exact count, and the capped count. The old count also
   counted items on a removed bill, which the feed never shows. The owner decided on 2026-12-03
   that the count leaves them out, so the exact count now equals the feed's new items and the
   test compares it with those instead of the old count.
6. **Nothing else in the layout is slow.** The other loaders (`folderTree`, `folderNews`,
   `viewedCount`, `followedPeople`, `workspaceMenu`, `unreadCount`, `savedBillOpen`) each took at
   most 9 ms cold and 3 ms warm on the sample, so they are unchanged, and the layout still reads
   in one transaction.

## Measurements

The sample: K-430's (`apps/web/test/k430-sample.sql`: 52 legislatures, 506,000 bills, 3 million
actions, 120,750 votes, 9.3 million casts), then `apps/web/test/k437-sample.sql`: 1.5 million
sponsor rows (three a bill), 394,892 events from 2025-12-01 to 2026-12-02 (279,922 action.added,
72,496 stage.changed, 20,740 bill.introduced, 14,028 sponsor.changed, 7,706 vote.recorded, one
vote in ten through a retired copy), 384,001 of them in the default partition as production's
earlier events are. Workspace `k437-platforms` matches production's: 30 tracked bills, 1 list, 2
clients, 10 followed legislators (five U.S. House members, three senators, two New York Assembly
members, about 4,000 casts each). Its owner never marked the folder seen (floor: the follow date,
2026-09-15); its member did on 2026-12-02. Workspace `k437-quiet` follows ten former Wyoming
members with no event since its floor (2026-01-01), the walk's worst case: it reads every event of
the three types since the floor and finds none.

`test/k437-bench.test.ts` runs each loader as `kestrel_web` inside `inWorkspace` (row-level
security as in production). Cold is the first call after evicting the database's shared buffers
(the operating system's cache stays warm), warm the median of five more. Before is main at
19cff8cd with the default `jit = on`; after is this change. Full plans: `explain (analyze,
buffers)` of every statement, written by the bench to `K437_BENCH_OUT`.

| Read | Before cold | Before warm | After cold | After warm |
| --- | --- | --- | --- | --- |
| `folderTree` | 7.7 ms | 1.4 ms | 7.1 ms | 1.2 ms |
| `folderNews` | 5.1 ms | 1.7 ms | 5.1 ms | 1.6 ms |
| `viewedCount` | 5.5 ms | 1.9 ms | 2.9 ms | 1.3 ms |
| `followedPeople` | 6.7 ms | 1.5 ms | 4.9 ms | 1.1 ms |
| `workspaceMenu` | 2.8 ms | 0.6 ms | 2.9 ms | 0.6 ms |
| `unreadCount` | 1.3 ms | 0.3 ms | 0.6 ms | 0.2 ms |
| `savedBillOpen` | 0.7 ms | 0.5 ms | 0.6 ms | 0.4 ms |
| `peopleNewCount`, owner (757 new) | 297 ms | 235 ms | 27 ms | 14 ms |
| `peopleNewCount`, member (0 new) | 240 ms | 231 ms | 4.1 ms | 3.0 ms |
| `peopleNewCount`, quiet | 274 ms | 207 ms | 112 ms | 82 ms |
| the dot (capped count), owner | 237 ms | 230 ms | 5.2 ms | 3.4 ms |
| the dot (capped count), quiet | 214 ms | 186 ms | 134 ms | 82 ms |
| `peopleFeed`, owner, first page | 454 ms | 450 ms | 12 ms | 6.7 ms |
| `peopleFeed`, owner, second page | 870 ms | 883 ms | 17 ms | 13 ms |
| `peopleFeed`, quiet | 298 ms | 222 ms | 213 ms | 121 ms |
| whole layout data, owner | 258 ms | 247 ms | 9.6 ms | 6.4 ms |
| whole layout data, member | 246 ms | 242 ms | 7.2 ms | 6.1 ms |
| whole layout data, quiet | 239 ms | 187 ms | 103 ms | 83 ms |

Before, the dot is the uncapped count (main has no cap). The people page reads `followedPeople`,
the first page and the exact count: about 22 ms warm for the owner and 205 ms for the quiet
workspace after, against about 690 ms and 430 ms before. Targets: the layout's data under 150 ms
warm and 400 ms cold, the people page under 300 ms warm; met in every case.

The plans, condensed (owner):

Before, `peopleNewCount` (290 ms):
```
Result
  InitPlan (sponsors): Hash Join
    -> Hash Join (sp.person_id = f.person_id)
         -> Seq Scan on bill_sponsors sp (rows=1518048)              112 ms
    -> Hash: Append of Seq Scans on every bill_events partition (rows=34768)
  InitPlan (votes): Nested Loop (rows=757)
    -> Index Only Scan using vote_casts_person_lookup (rows=3952 loops=10)
    -> Index Scan using votes_pkey (loops=39522)
    -> Index Scan using event_keys_bill_id_type_dedupe_key_key (loops=39522)
    -> Append of 8 Index Only Scans on bill_events_*_pkey (loops=14306)   Buffers: 400k hit
```
After, `peopleNewCount` (15 ms):
```
Aggregate (rows=757)
  -> Nested Loop
       -> Append of Bitmap Index Scans on bill_events_*_detected_at_idx (detected_at > min floor) (rows=1629)
       -> lateral eventItems: Index Scan using bill_sponsors_person (bill_id, person_id = any)
          | event_keys_pkey -> votes source_key -> votes pkey -> vote_casts_person (vote_id, person_id = any)
```
Before, `peopleFeed` first page (536 ms, 75 ms of it JIT):
```
Limit -> Sort (top-N heapsort over 3824 items)
  -> the two item sets above without the floor, then bills, people, jurisdictions, sessions
```
After, `peopleFeed` first page (3.3 ms):
```
Sort -> Hash Join people
  -> Nested Loop bills, jurisdictions, sessions
       -> Limit (101) -> Incremental Sort (detected_at, event_id, person_id)
            -> Nested Loop
                 -> Merge Append of Index Scan Backward on bill_events_*_detected_at_idx (rows=195)
                 -> lateral eventItems
```
The quiet count reads every event since its floor (26,648 here) at about 3 µs each; that is the
cost bound now. It grows with the events detected since the reader's floor, not with the followed
people's history, and "Mark all as seen" moves the floor up.

## Consequences

- A reader's floor bounds the new count's work; a reader who has never marked the folder seen
  pays for every event of the three types since they followed. The capped count for the dot stops
  at the first new item, which a busy followed legislator gives at once.
- A new event type for the feed must join `FEED_TYPES` and the index's `where` in one migration.
- The index adds a small write to every event of the three types; `record_event` is otherwise
  unchanged.
- Follow-up, not done here: the layout reads its data in one transaction, one query at a time, and
  the workspace menu, unread count, and saved choice each open their own connection. At these
  times that is not the bottleneck; if a future loader is, reading the independent ones on
  separate connections, each with its own `set_config` in its transaction (rule 15), is the next
  step, and it changes only the data-loading lines of `app/w/[ws]/layout.tsx`.
