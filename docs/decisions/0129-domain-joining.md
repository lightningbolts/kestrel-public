# 0129 Domain joining

- Date: 2026-11-25
- Task: K-87 (finding F-35 of the 2026-11-25 user test)

## Context

Spec section 4 has `app.workspace_domains` (workspace, domain, join role, verified time), and
the audit log comment names "domain join" as an action, but nothing wrote or read the table. The
user test asked how colleagues get in without one invitation each (F-35). The spec does not say
how a domain is proven. The owner answered: use the admin's verified email domain.

## Decision

1. **The domain is the admin's own.** An owner or admin turns domain joining on with one
   checkbox under Members and settings. The domain is always the one of their own email, as
   Click's Auth server reports it (`getUser`, with `email_confirmed_at` set). It is never typed
   and never read from the form. With an unverified email, the checkbox shows disabled with a
   note. Turning it on writes one `app.workspace_domains` row (`join_role` 'viewer',
   `verified_at` now) and replaces any other domain, so a workspace is open to one domain at a
   time. Turning it off deletes the row. Each change writes an audit row (`domain.enabled`,
   `domain.disabled`). The checkbox is in settings only: this branch has no share dialog.
2. **Public mail services are refused.** A short built-in list of the big providers (Gmail,
   Outlook and Hotmail, Yahoo, iCloud, Proton, AOL, GMX, and a few others) is refused, in
   `lib/data/domains.ts`. Anyone can get an address there, so turning it on would open the
   workspace to everyone. **This is the coordinating agent's security call, not the owner's;**
   the owner may change the list or drop the rule.
3. **Joining goes through two definer functions.** `app.domain_workspaces(email)` lists the
   workspaces the caller may join, for the Your workspaces page, and `app.join_by_domain(workspace,
   email)` joins one (Drizzle migration 0009). The web app passes the verified email from
   `getUser`, and each function checks it is the caller's own `app.users` email, so a browser
   cannot name a domain. A join inserts only a viewer membership, whatever `join_role` says, and
   one audit row (`member.joined_by_domain`) with the new member as the actor.
4. **A workspace stays open only while a manager is at the domain.** `workspaces` and
   `workspace_domains` force row-level security on their owner, so the functions read them as an
   owner or admin of that workspace whose own email is at the domain, then put the caller's id
   back (`set_config(..., true)`), as `app.my_invitations` does. A workspace whose owners and
   admins have all left the domain is therefore closed to it until one of them turns it on again.
5. **Plan gates as for invitations (decision 0123).** Only the Team and Firm plans have domain
   joining. On the Team plan, members plus open invitations may not pass 10; the join takes the
   same advisory lock as the invite action (`kestrel.invite:<workspace>`), so a join and an
   invitation cannot both take the last seat. The function holds the Team limit of 10 in SQL,
   next to `SEAT_LIMITS` in `lib/billing/plans.ts`; the test checks both agree.

## Consequence

- No new route: the toggle and the join are server actions on `/w/[ws]/settings` and `/w`, which
  the auth sweep already covers.
- The settings page and `/w` call Click's Auth server once more per load to read the verified
  email.
- Copy is from Gemini Neon, word for word (`DOMAIN_COPY` in `lib/data/domains.ts`).
