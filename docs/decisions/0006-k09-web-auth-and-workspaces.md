# 0006 Web app auth, workspaces, and the database helper for K-09

- Date: 2026-11-19
- Task: K-09

## Context

K-09 builds sign-in, the workspace switcher, invitations, watchlists, and the bill page in
`apps/web`. The spec and `schema.sql` leave these points open, or blocked them:

1. Under row-level security the web role cannot find its own `app.users` row by Clerk id, and
   an invitee cannot read the workspace they are invited to.
2. The `memberships_owner_bootstrap` policy looked up the new workspace, which `ws_read` hides
   until a membership exists, so creating a workspace always failed.
3. Rule 17 needs a rate limit on every route but names no numbers or mechanism.
4. The spec does not say how the Drizzle models stay in step with the hand-written migrations.
5. The design spec shows a five-column board; the technical spec has ten stages.
6. The design spec shows Decline on the invitation page and member role changes, but no
   rule for owners or the last owner.

The owner approved, before the work: `@clerk/nextjs` 7.9.25 (over 1 MB), the three
security-definer functions in item 1 of the decision, dropping the bootstrap policy, and the
rate limits below.

## Decision

1. **Clerk, test keys only.** `@clerk/nextjs` 7.9.25. The root `package.json` pins
   `@clerk/backend` 3.27.0, `@clerk/shared` 4.44.1, and `@clerk/react` 6.18.6 through pnpm
   overrides, so a lockfile refresh cannot move them. `.env.example` holds only the names of
   the keys and says to use `pk_test_` and `sk_test_` keys locally.
2. **Security-definer functions** (Drizzle migration 0001, also in `schema.sql` section 15):
   - `app.sign_in(clerk_id, email, name)` creates or updates the user. With a null email it
     only looks the user up, so a page can find the user without a Clerk API call.
   - `app.create_workspace(slug, name)` writes the workspace and the creator's owner membership
     together. The bootstrap policy is dropped.
   - `app.invitation_preview(token)` returns one open, unexpired invitation by token hash.
   Functions that read tables with forced row-level security set `app.user_id` to the inviter
   with `set_config(..., true)` for the read, then put the caller's id back.
3. **Two more definer functions, not approved in advance** (Drizzle migration 0002):
   `app.my_invitations()` lists the open invitations for the signed-in user's email, for the
   workspace menu, and `app.accept_invitation_by_id(id)` accepts one with the same checks as
   `app.accept_invitation(token)`. They follow the pattern of item 2. **The owner should review
   them in the pull request.** Without them, the switcher cannot show pending invitations.
4. **One database helper.** `apps/web/lib/db` is the only entry point. `asUser` opens a
   transaction and runs `set_config('app.user_id', $1, true)` before anything else; the id
   ends with the transaction on commit and on rollback. `inWorkspace` resolves the membership,
   throws `NotFound` for a non-member, and gives the caller `where()` and `audit()` helpers.
   Every app write adds an `app.audit_log` row. `date` columns come back as strings, so a
   legislative date never shifts with the server's time zone (rule 7). One connection runs one
   query at a time, so queries inside a transaction run in turn, never with `Promise.all`.
5. **Rate limits.** 300 requests a minute per signed-in user and 120 a minute per IP on public
   routes, through the Workers Rate Limiting bindings in `wrangler.jsonc`. `next dev` and tests
   use a fixed one-minute window in memory. `middleware.ts` runs `gate()` on every path except
   Next's static files: public paths get the IP limit, other paths return 401 without a session
   (JSON for API callers, a sign-in page otherwise), then the user limit.
6. **Public routes.** A page or handler opts out with `route.public(...)`, and
   `PUBLIC_ROUTES` in `lib/route.ts` lists the same paths. The auth sweep test fails when the
   two differ. Public routes in K-09: `/health`, `/invite/[token]`, `/sign-in`, `/sign-up`.
   Accepting an invitation (`POST /invite/[token]/accept`) requires a session.
7. **Models and snapshot.** The Drizzle models for `app` live in `packages/schema/src/app.ts`,
   with every constraint named as Postgres names it, and read-only `core` models in
   `src/core.ts`. Policies and functions stay hand-written (`drizzle-kit generate --custom`).
   `scripts/checks/drizzle_snapshot.py` (`make check-drizzle`, part of `make test`) fails when
   the models, the latest snapshot, and the migrated database disagree.
8. **Board columns.** One column per stage in the technical spec (eight pipeline stages),
   with Vetoed and Dead shown only when a bill is in them. The technical spec outranks the
   design spec's five columns.
9. **Members.** Nobody changes their own role or removes themselves from settings. Admins
   cannot change or remove an owner. A workspace always keeps one owner. Decline on the
   invitation page writes nothing; the invitation expires on its own.
10. **Email.** `lib/email.ts` writes to an in-memory outbox by default. A real provider runs
    only when `EMAIL_DRIVER=resend` is set in a deployed environment. Local code sends no email.
    An invitation token is 32 random bytes; the database stores only its SHA-256.

## Consequence

- New `app` flows that RLS blocks for the web role need a reviewed definer function, not a
  wider policy.
- A new route is gated unless it is marked public and listed; the auth sweep test catches a
  mismatch.
- Not built yet: the yellow "new since you last looked" highlight needs a last-seen table;
  the seat chart and district map on votes (K-15); hearings and the version diff on the bill
  page (K-12); the timeline's Gantt view; joining a workspace by email domain.
