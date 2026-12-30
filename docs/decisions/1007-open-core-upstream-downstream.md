# 1007. Open-core upstream/downstream split (everything public except workspace features)

## Context

Decision 0712 scoped a narrow open-source split (rules, statute readers, and bill-status parsers mirrored out of the private repo). The owner now wants to open-source the entire Kestrel platform—public site, ingest pipeline, adapters, normalizer, statutes, rules, orders, fiscal notes, testimony, lobbying, and core database schema—while keeping workspace and account-backed features private, and wants to accept external contributions without maintaining custom mirror/cherry-pick tooling.

## Decision

1. **Upstream/downstream repository model (Option A).**
   - **`kestrel` (public upstream):** Contains the full open-source platform. Builds, migrates, tests, and deploys standalone as a complete public legislative tracker with zero dependency on the `app` schema or workspace code.
   - **`kestrel-cloud` (private downstream):** Tracks `kestrel` as `upstream`, merges `upstream/main` regularly, and layers on workspace, account, billing, AI, and production ops code.
   - External contributors open issues and pull requests directly against the public `kestrel` repo using normal GitHub workflows.

2. **Exact open vs. private boundary.**
   - **Database (`packages/schema`):** `core`, `ingest`, `ml`, and `os` (Alembic migrations and core TypeScript types) are public. The `app` schema (Drizzle migrations, RLS policies, `app.ts`, `ai.ts`, workspace/account/billing/share tables) stays private.
   - **Ingest (`services/ingest`):** Adapters, pipeline, normalizer, statutes, rules, orders, fiscal, testimony, lobbying, Congress, Open States, backfill, text extraction, maptiles, districts, people, `follow_events.py` (`core.follow_events`), `notify/` (generic email/Slack transport), and health stay public. `alerts/`, `reports/`, `insights/`, `positions.py`, `chat_retention.py`, `bot_retention.py`, `workspace_hooks.py`, and `app.*`-backed job handlers stay private. Public ingest talks to workspace extensions exclusively through a plugin hook registry (`kestrel_ingest/hooks.py`).
   - **Web (`apps/web`):** `app/(public)/*`, `app/embed`, `app/legislators`, `app/sitemaps`, `app/sitemap.xml`, `app/health`, and public `/api/*` routes are public. `app/w/*`, `app/account`, `app/auth`, `app/sign-in`, `app/sign-up`, `app/invite`, `app/oauth`, `app/mcp`, `app/assistant`, `app/unsubscribe`, private `/api/*` routes (`stripe`, `ai`, `assistant`, `inbox`, `share`, `calendar`, `unsubscribe`), and account-backed UI on public pages (`FollowButton`, `AskAiSection`/Assistant, `ShareButton`, session/auth chrome, `for-organizations` billing plans) stay private. Public pages render those controls through one extension module (`apps/web/lib/workspace-slots.tsx`) whose open-source defaults are no-ops.
   - **Infra (`infra/`):** Local Postgres setup, Open States scraper image, and `docker-compose.dev.yml` are public. `infra/archbox/`, production `cron/`, and production deploy configs stay private.

3. **License and CLA.**
   - The public `kestrel` repository is licensed under **AGPL-3.0**. Anyone may self-host, inspect, and contribute freely; anyone who modifies the software and operates it over a network must publish their modified source under AGPL-3.0.
   - Click Platforms LLC retains copyright over Kestrel, so its own closed downstream (`kestrel-cloud`) is not bound by AGPL-3.0.
   - External contributors sign a Contributor License Agreement (CLA) granting Click Platforms LLC the right to relicense contributions so accepted patches do not restrict the private downstream.

4. **Fresh history and pre-publish hygiene.**
   - The existing private repository history is never published. The public `kestrel` repository is initialized from a single clean commit containing only the open-core file tree.
   - A repo check blocks internal hostnames, contact addresses, secret names, `apps/web/lib/blockedSites.ts`, restricted fixtures, and workspace references from the public tree.

## Consequence

- Supersedes decision 0712's narrower mirror-based split.
- Four preparatory tasks (`K-1240` through `K-1243`) decouple ingest, web, schema/checks, and hygiene inside this repository before cutting over to the public upstream repo.
- `scripts/checks/licenses.py` continues to enforce Rule 22 (no Open States GPL imports in Kestrel packages).
- Every future public-layer change must keep the open build green without `packages/schema/drizzle` or workspace modules present.
