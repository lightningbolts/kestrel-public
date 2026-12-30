# 0877 Connections graphs are shared reads

- Date: 2026-12-23
- Task: K-983

## Context

`/connections` and `/api/connections` read a graph with about a dozen queries and kept nothing, so every visit past the one-minute edge cache, and every signed-in visit, ran them all: 2.5 to 4.2 s for the opening graph in production, 1.75 to 3.0 s for a busy bill. The loaders show what they have when one query fails or times out.

## Decision

- Both read through `sharedRead` (decision 0062): fresh for 5 minutes, then served while it refreshes, for up to 6 hours. A graph states its own as-of time. A bill's graph carries the bill's tag, so a change to the bill drops it. An id is keyed in lower case, so one record has one entry.
- A graph in which any query failed, or whose lobbying could not be read, is shown to that reader and never stored. When a whole graph older than 6 hours is stored, that reader gets it instead, with its own as-of time (decision 0287): it is complete, and the partial one is not.
- The workspace's positions are laid over the shared graph per reader, as before. Nothing about a user or workspace is in the stored copy or its key.
- The path between two records is still read each time.

## Consequence

A record's lobbying, votes, or rules can be up to 6 hours old on the first visit after a quiet spell; the next visit has them. The first reader of a record still waits for its queries.
