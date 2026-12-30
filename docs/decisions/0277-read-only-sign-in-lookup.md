# 0277 A read-only sign-in lookup for every signed-in request (K-191)

## Context

Every signed-in request maps the Click account id to an app.users id. It called `app.sign_in`
with no email, which opens a read-write transaction and takes a row lock (`select ... for
update`) to look the user up. On production that call took 182 ms on average, on every signed-in
page view, against the owner's goal that every action takes under a second.

## Decision

- A new function, `app.user_for(auth_user_id)`, is `stable security definer` and returns the
  user's id when the account exists and is not deleted, or null. It reads only. Like
  `app.sign_in`, it is a security definer because `users_read` shows the web role only the row of
  the user already set in `app.user_id`. Execute is revoked from public and granted to
  `kestrel_web`.
- `currentUserId` calls it through `userFor` in a `begin read only` transaction. Only when it
  returns null does the app call `app.sign_in`: with the session's email to create a new user, or
  with none, which returns null for an account not seen before and raises "account deleted" for a
  deleted user, as before.
- `verifiedAccount` (invitations, domain joining) still calls `app.sign_in` with the email from
  Click's Auth server, because it must update the stored email and name.

## Consequence

A page view by a known user makes one read-only transaction and no write. A first sign-in makes
one extra read before the write. A deleted user still gets the same error.
