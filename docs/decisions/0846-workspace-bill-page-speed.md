# 0846 The signed-in workspace bill page

- Date: 2026-12-22
- Task: K-945

## Context

Signed in on production, 2026-12-22, four workspace bill pages took 0.92 to 1.41 s in total
(0.87 to 1.33 s to the first byte) on each of three rounds, with no improvement on the third visit.
`/w/<ws>/attention` took 0.53 s, while the public bill page's median was 0.42 s. That is a steady
cost on every visit, separate from the cold Worker start K-937 handles (decision 0838).

The public bill page had already been fixed by decision 0836: one cached entry for everything that
depends on the bill alone, read on one pipelined connection on a miss. The workspace bill page was
still paying for the public reads one by one and for its own private reads in sequence.

## What was measured

Round trips, connections and cache lookups were counted on the archbox against local Postgres
(`test/k945-workspace-bill.test.tsx`), using the same rule as decision 0836: a query sent while none
is on the wire, or any query of a client that queues them. Before counts are origin/main's page with
the same fixture: 57 round trips on a cold visit, 38 on a warm one, 6 cache lookups and 4 private
connections. The layout is counted separately by the same file.

Walls at 15 ms per database round trip and, as in decision 0836, 100 ms for a cache lookup are
simulated from those counts; no production timing was taken. The page alone:

| Case | Before | After |
| --- | --- | --- |
| Cold visit, round trips | 57 (855 ms) | 12 (180 ms) |
| Warm visit, round trips | 38 (570 ms) | 5 (75 ms) |
| Cache lookups | 6 | 1 (`bill-page-1`) |
| Private connections at most | 4 | 1 |
| Cold, adding 100 ms a lookup | 1455 ms | 280 ms |
| Warm, adding 100 ms a lookup | 1170 ms | 175 ms |
| Workspace layout | 4 trips, 1 connection, 0 lookups | 4 trips, 1 connection, 0 lookups |

### The old page's waves, in order (cold)

1. The title's own `loadWorkspace` transaction read the bill again.
2. The page's transaction ran `seenCutoff`, `reviewFor`, `billPage`, `billAlert`, `conflicts`,
   `billAnnotations`, `billNews` and `changesSince` one after another.
3. A second transaction marked the bill seen and recorded the view.
4. Another transaction queued the version diff.
5. Each shared read on its own: 6 cache lookups in waves, and separate public reads on misses
   (machine text, policy spread, fiscal notes, sign-ins, vote page, code sections).
6. Another connection read the user's track targets.
7. The workspace layout ran its own transaction beside the page.

### This change's waves, in order (cold)

1. One lookup of `bill-page-1` and, on a miss, one public connection read the whole entry: bill and
   versions together, the nested version reads, the nested vote-page reads, and commit. It holds no
   user data and shares the public page's purge tag.
2. Beside it, one private transaction on one pipelined connection as the user (`set_config` with
   `true`): begin and member check, then one flight of everything private that needs only the bill
   and workspace (cutoff, lists and items, versions, summaries, drafts, positions, clients, alert,
   annotations, news, track targets), then one flight of the diff, conflicts, mark seen, and the
   optional changes-since and view record in savepoints, then commit.
3. The title and page share that one load for the request, so the title reads nothing extra.

A warm visit is the cache hit and the private transaction's 5 round trips: nothing shared is read
from the database. The workspace layout is unchanged: one pipelined transaction, 4 round trips, no
cache lookups.

## Decision

1. **Reuse the public page's one entry.** `load.ts` calls `holdEntry` (`bundle.ts`) for
   `bill-page-1`, which now carries a `bill-page-read-at` stamp beside the public reads. The page's
   existing loaders still ask by their own names and receive the values through `shareInRequest`.
   If the entry cannot be read, each part is read on its own as before.
2. **One private transaction, one pipelined connection.** Everything that depends on the user,
   membership, lists, positions, drafts, notes, alerts, guests and marks is read and written in one
   `inWorkspace` transaction with `pipeline: true` and row-level security. Reads that need no
   earlier answer are sent together. The cutoff is read before the page shows news, and the mark
   never passes what the shared entry was read before, so an event committed after that read stays
   new. Optional reads (what is new, the view record) run in savepoints after the required ones on a
   pipelined connection; a failed savepoint is recovered only when it was created, and anything
   refused because of an earlier failure is sent again.
3. **A failed optional read leaves the page, the mark and the view in place.** The mark and view are
   still written; the error is logged. A prefetch marks nothing and records no view.
4. **The shared entry is never private.** Only bill-only reads and the time they were read go into
   `bill-page-1`; a test checks that no position, draft, note, member, client or user id reaches it.
5. **Not done: Suspense streaming of the lower panels.** After the one load, every panel renders from
   values already held in the request; there is no later read to stream behind a placeholder, and
   splitting the entry would add a cache lookup. No placeholder or layout shift was introduced.

## Consequence

- `bill-page-1` gains an entry with no key of its own; raising its shape version is still the way to
  change its contents.
- The workspace bill page opens at most two connections for its own work (one public for a miss, one
  private as the user), within decision 0831's limits, and the layout keeps its one.
- `lib/data/track.ts` now starts its workspace and list queries together so a pipelined connection
  sends both in one round trip; on any other client pg still runs them in order.
- A failed optional savepoint block is retried alone after its siblings settle; the transaction is
  never left aborted, and a failure inside one optional block does not lose the view record or mark.
- `test/k945-workspace-bill.test.tsx` holds the page to 12 cold / 5 warm round trips, 1 lookup and
  1 private connection, holds the layout to 4 round trips and 1 connection, checks the HTML against
  the old page for an owner, a member and a client guest, and checks the mark, prefetch, view and
  failed-read behaviour.
