# 0825 Public bill page reads and visit writes

## Context

Metadata and the bill page both need classification. The page waited for a separate classification query and a visit write, and opened separate connections for related reads.

## Decision

Share classification through React cache and the bill-tagged public cache. Start it alongside the other bill reads. Read district members and any other state on one public client. Read tracking and workspace membership in one read-only asUser transaction. Use the Worker’s waitUntil for signed-in visits, still excluding prefetches. Await the write when waitUntil is unavailable.

## Consequence

Bill invalidation covers classification. Personal data stays outside the shared cache. The visit still uses a separate write connection and can finish after the response. Visit failures remain nonfatal.
