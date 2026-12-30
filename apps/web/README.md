# apps/web

Next.js app on Cloudflare Workers. Writes the `app` schema only. See AGENTS.md rules 15 to 20
and `docs/decisions/0006-k09-web-auth-and-workspaces.md`. Sign-in uses Click accounts through
Click's Supabase Auth (`docs/decisions/0028-click-sign-in.md`).

- `lib/db` is the only way to the database. `asUser` and `inWorkspace` set `app.user_id` with
  `set_config(..., true)` inside each transaction. Never query around them.
- `lib/route.ts` holds the `route.public(...)` wrapper and `PUBLIC_ROUTES`. Every other route
  needs a session; `middleware.ts` runs the gate and the rate limit.
- `lib/data` holds the queries for each screen; `components` holds the shared panels.
- Email goes to an in-memory outbox unless `EMAIL_DRIVER=resend`.

Copy `.env.example` to `.env.local` and fill in the two `CLICK_SUPABASE_` values from
`wrangler.jsonc`. Tests run against the local
database from `make db-up` (set `KESTREL_DB_NAME` for a worktree database):

```
make test
```
