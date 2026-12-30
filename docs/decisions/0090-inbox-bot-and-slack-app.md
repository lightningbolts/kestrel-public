# 0090 Inbox bot and Slack app as future tasks

## Context

The owner supplied a feature spec for an email bot at `bot@kestrel.joinclick.co` and a Slack app. With them, a user could track bills, log notes and positions, check votes, set alerts, and ask for reports without opening the site. The spec was written for a generic stack: Next.js on Vercel, `public.*` tables, Supabase migrations, Vercel Cron, and Supabase Edge Functions. Kestrel runs on a different stack, and its hard rules apply here too. This file records how the spec maps onto Kestrel, so the tasks (K-78 to K-83 in `docs/TASKS.md`) can be built without re-deciding each point.

## Decision

The spec becomes Phase 6 in `docs/TASKS.md`, tasks K-78 to K-83, with these adaptations:

| Pasted spec | Kestrel |
| --- | --- |
| Next.js on Vercel, `app/api/...` | `apps/web` on Cloudflare Workers; routes under `apps/web/app/api/...` |
| Vercel Cron, Supabase Edge Functions | Jobs in `ingest.jobs` on the worker server (rule 24), with the existing cron in `infra` |
| `supabase/migrations/*.sql`, `public.*` tables | Drizzle migrations for the `app` schema, plus `packages/schema/schema.sql` (rule 23) |
| `public.bills`, `public.roll_call_votes`, `workspace_bills`, `workspace_bill_notes` | `core.bills`, `core.votes`, `core.vote_casts`, `app.watchlist_items` (position, client), `app.notes` |
| New `workspace_alert_rules` table | The existing `app.alert_rules`; trigger types map to `event_types` from `core.bill_events` |
| "Crawler hook" that evaluates rules | The existing `match_event` dispatcher (section 10). No second path to alerts. |
| `slack_installations.bot_access_token TEXT` | Token stored encrypted (`bytea`), like `app.slack_connections.webhook_url_encrypted` |
| `bot_interaction_logs.raw_input` | Kept for a limited time only, then cleared; workspace-scoped with RLS |
| Positions Support / Oppose / Monitor / Neutral | The existing `support`, `oppose`, `monitor`, `amend`. "Neutral" is not added without the owner's approval. |
| Yea / Nay | Aye and Nay (rule 9, section 8) |
| Hearing times "scheduled for CURRENT_DATE" | The legislature's own local date (rule 7) |
| Footer "Last crawled" | The fetch time of the newest `ingest.raw_objects` row behind the answer, with the official source URL |

These rules apply to every task in the phase:

- Every new `app` table has `workspace_id` and row-level security, and it joins the workspace-isolation and pooled RLS tests (rule 15).
- Inbound webhooks are `public()` routes with their own rate limit and signature check (rule 17). A command runs only for a sender who matches a verified identity of a workspace member, and the bot still sets `app.user_id` for that member, so RLS applies.
- The language model fallback in the parser counts against the same per-user daily limit as other model routes (rule 18). A command the regex parser cannot read, sent by a user who has reached that limit, gets a "could not read this" reply, not a guess.
- Replies state only facts from the database. When a fact is missing, the reply says "Not available" (rule 10).
- Slack and email sends from local code use test modes and fake transports (AGENTS.md section 7, Safety).

## Open questions for the owner (block the tasks that name them)

1. Inbound email provider: Resend Inbound or Cloudflare Email Routing to a Worker. Both cost nothing at pilot volume. A paid Postmark plan would break rule 1 in spirit, so it needs approval. (K-79)
2. Whether a Slack app with OAuth replaces the incoming-webhook connection from K-16, or sits beside it. (K-82)
3. Which tier gets the bot. The spec's features match Team (Slack) and Advocate (instant email). (K-78)
4. How long `raw_input` is kept. The proposed default is 30 days. (K-78)

## Consequence

Phase 6 depends on K-08 and K-16 being closed, because the bot reuses their senders, delivery rows, and Slack connection. None of this work starts before the January session acceptance (K-23) unless the owner moves it up.
