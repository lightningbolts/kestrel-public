# 0028. Sign in with a Click account

## Context

The spec named Clerk for sign-in. Kestrel is owned by Click Platforms LLC, and Click's own app (`click-web`) signs people in with Supabase Auth: Google, Apple, and email with a password, in the Supabase project `click` (`lrgcwnmcscimkmslihxp`). The owner wants one account for both products, so a Click user signs in to Kestrel without a second account.

## Decision

- Kestrel signs people in with Click's Supabase Auth through `@supabase/ssr`. Clerk is removed.
- Sign-in methods are Google, Apple, and the email and password of an existing Click account. Email sign-up stays on Click (`CLICK_SIGN_UP_URL`), because Click's sign-up form collects fields Kestrel does not. Google and Apple create a Click account on first use, as they do on Click.
- The middleware verifies the session JWT with `getClaims()`. Click's project signs tokens with ES256 keys, so the check uses its published keys and makes no call per request. The verified `sub` is the account id.
- `app.users.clerk_user_id` becomes `app.users.auth_user_id`, the Click account id (Drizzle migration 0005). `app.sign_in` takes that id. The email and name come from the verified claims (`email`, and `user_metadata.full_name` or `name`).
- Workspaces, memberships, and roles stay in Kestrel's own `app` tables. Kestrel never reads or writes Click's database.
- `CLICK_SUPABASE_URL` and `CLICK_SUPABASE_PUBLISHABLE_KEY` are public values, set in `apps/web/wrangler.jsonc` and read at run time.
- A shared session across `joinclick.co` and `kestrel.joinclick.co` needs both sites to write the session cookie for `.joinclick.co`. Kestrel does so when `AUTH_COOKIE_DOMAIN=.joinclick.co`. That stays unset until `click-web` sets the same cookie domain, because otherwise the two sites write two cookies with one name. Until then a person signs in once on each site, with the same account. Update: click-web merged the same setting (lightningbolts/click-web#175), read from its build variable `AUTH_COOKIE_DOMAIN`, and `apps/web/wrangler.jsonc` now sets `AUTH_COOKIE_DOMAIN=.joinclick.co`. Deploy click-web with its build variable set before Kestrel's first deploy.

## Consequence

- Kestrel depends on Click's auth service being up. A Click outage blocks new sign-ins but not the public site.
- Click's Supabase project must allow Kestrel's callback URLs, `https://kestrel.joinclick.co/auth/callback` and `http://localhost:3000/auth/callback`, in its redirect allow list. The callback URL carries no query string, so these exact entries match; the return path rides in the short-lived `kestrel_next` cookie, scoped to `/auth/callback`.
- No Clerk account reached a deployed database, so migration 0005 links no old accounts. It refuses to run if `app.users` holds a Clerk id (`user_...`), rather than strand that user's workspaces.
- Email sign-up opens Click in a new tab, and the Kestrel tab keeps the return path (an invitation, say) for the sign-in that follows.
- Deleting a Click account does not delete the Kestrel user. `app.users.deleted_at` stays Kestrel's own switch.
- Local development signs in against Click's live auth project. Use a test Click account.
