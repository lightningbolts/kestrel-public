# 0340 Jobs hold a server connection only while a transaction is open

- Date: 2026-11-29
- Task: K-261. Follows decisions 0079 (shared host pacing), 0281 (the text fleet and the pooled connections), and 0310 (runs give their slot back).

## Context

The owner wants every jurisdiction about 5 minutes fresh. On 2026-11-29, most state adapters ran once in 24 hours, although their timers start every 2 to 5 minutes and a run takes under a minute of work. Each one waited for a `kc-slot` slot on the archbox and gave up after 50 minutes. A slot stands for database connections: the session pooler (port 5432) gives a client a server connection for as long as it stays connected. At one sample, 11 of the normalizer's 20 connections sat idle and 3 more sat idle in a transaction, while the processes waited on the network at one request a second per host.

Decision 0310 made long runs release their connection during long network waits, and left the transaction pooler to the owner (decision 0281). The owner has since raised the pool to 40 and asked for this fix.

Supavisor's transaction pooler (port 6543 on the same host) lends a server connection for one transaction and takes it back at the commit. A probe from the archbox on 2026-11-29 showed it works with our pg8000 connection: our statements are unnamed, `set local` holds for the transaction, and reads and autocommit statements behave as on 5432.

## Decision

- `kestrel_ingest.db.connect` and `connect_kwargs` send a connection for the Supabase session pooler (a host ending in `.pooler.supabase.com`, port 5432) to port 6543 when `KESTREL_POOL_MODE=transaction`. Unset, or any other value, changes nothing. Other hosts and ports are left alone, so a local database and CI are unchanged.
- `connect(url, session=True)` keeps the session pooler, for a caller that keeps server state between transactions: a session-level `SET` (the legislator, committee-link and cast-name relinks set a run-wide `statement_timeout`; the Washington acceptance check sets a read-only session) or a temporary table (the census block import, marked `needs_session` on its importer). On the transaction pooler that state would stay on a server connection that other clients then use.
- A test scans the ingest code and fails when a module runs a session-level `SET` (not `SET LOCAL` or `SET TRANSACTION`) or creates a temporary table without asking for the session pooler.
- The archbox sets `KESTREL_POOL_MODE=transaction` for its jobs and gives the live adapters many more `kc-slot` slots, since a waiting job no longer holds a server connection. The worker server can set it the same way when it returns.

## Consequence

- An idle or fetching job holds a client connection to the pooler but no server connection, so the 40-connection pool bounds open transactions, not processes. When more transactions are open than the pool holds, the pooler queues the next one instead of refusing the connection.
- A transaction left open across a network wait still holds a server connection for that wait. Adapters should commit before they fetch. The lease (decision 0310) still releases connections in long waits.
- Turning it off is one setting: unset `KESTREL_POOL_MODE`.
