# 0031 The web app reaches Postgres through Hyperdrive, with query caching off

- Date: 2026-11-21
- Task: none (production deploy)

## Context

The web app ran only locally, reading `KESTREL_WEB_DATABASE_URL` and
`KESTREL_BILLING_DATABASE_URL`. On Workers, a direct connection to the Supabase pooler pays a
TLS and Postgres handshake on every request. Hyperdrive keeps warm connections near the
database and pools them in transaction mode.

Hyperdrive caches read queries by default, keyed by query text and parameters. Row-level
security in `app` depends on `app.user_id`, set with `set_config(..., true)` earlier in the same
transaction (AGENTS.md rule 15). The cache key does not include it, so a cached read could hand
one user's rows to another. Every web query runs inside `asUser`'s transaction, but the docs do
not promise that transactions skip the cache.

## Decision

- Two Hyperdrive configurations, one per login role, both against the session pooler:
  `kestrel-web` (binding `HYPERDRIVE_WEB`, role `kestrel_web`) and `kestrel-billing` (binding
  `HYPERDRIVE_BILLING`, role `kestrel_billing`). The roles stay separate, as rule 20 requires.
- Both configurations have query caching off (`wrangler hyperdrive update <id> --caching-disabled`).
  Hyperdrive still pools connections. Public pages already read precomputed tables (rule 25).
- `lib/db/connection.ts` is the one place that picks a connection: the role's binding on
  Workers, otherwise the URL setting. `next dev`, tests, and scripts keep using the settings.
- Hyperdrive resets a connection when it goes back to the pool, and our `set_config` is local to
  the transaction, so the pooled RLS test still describes production.

## Consequence

- The two database URLs are no longer Worker secrets. They live in the Hyperdrive configs,
  created from `/etc/kestrel/web-db.env` on the worker server.
- Turning caching back on for any config is a security change and needs its own decision.
- Hyperdrive connects to the pooler with `sslmode=require`. Checking the certificate
  (decision 0029) also needs Supabase's CA uploaded to Hyperdrive with `--ca-certificate-id`.
