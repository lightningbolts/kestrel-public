# 0989 One account when a new reader's requests come at once

- Date: 2026-12-28
- Task: K-1218. Extends decisions 0028 (Click sign-in) and 0826 (identity without React cache).

## Context

`app.sign_in` looked for the account, then inserted one when there was none. Two requests of the same new reader at the same moment both found none, and the second insert failed on a unique index. The reader got an error page (500).

The memo in `lib/auth.ts` hides this inside one Worker request, where the workspace frame and the page ask for the reader together. It cannot cover two requests, such as two tabs or a page and its first API call. Under `next start` there is no memo since decision 0985, so a user journey met it: an outsider's first page was a 500 in place of a 404.

## Decision

When there is no account, the function takes a lock on the account id for its own transaction, looks again, and inserts only if there is still none. A request that waited finds the account and goes on with the same checks as any later sign-in. A known reader's sign-in takes no such lock.

`insert ... on conflict (auth_user_id) do nothing` was tried and still failed: the email is unique too, and Postgres can meet that index first. An email that belongs to another account is still refused.

## Consequence

A new reader gets one account however many requests arrive together. The function's name, arguments, and grants are unchanged.
