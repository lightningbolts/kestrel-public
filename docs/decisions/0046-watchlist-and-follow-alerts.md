# 0046 Personal watchlist and configurable follow alerts

## Context

Decision 0040 (K-33) left three items open for the owner:

- a signed-in user with no workspace got a link to `/w` instead of a watchlist;
- the "1 watchlist" half of the Public tier ("1 watchlist of 25 bills, daily email digest", technical spec 11) was not enforced;
- following a legislator wrote no alert rule, and the matcher's `people` scope had no screen.

K-38 closes them. The spec says what the Free plan includes, but not how a first workspace is made, what a follow alert covers by default, or how it is stored.

## Decision

### The first Track or Follow

- **A user with no workspace** who clicks Track this bill or Follow gets one transaction (`inPersonalWorkspace` in `lib/data/personal.ts`) that:
  - takes `pg_advisory_xact_lock(hashtext('kestrel.personal:' || user id))`, so two first clicks are ordered and the second finds the workspace the first made;
  - makes a workspace through `app.create_workspace`, the same path and slug code the create form uses (`lib/data/newWorkspace.ts`). The user is owner. App code writes no plan; the column default (`public`, the Free plan) applies (AGENTS.md rule 20);
  - names it "<First name>'s workspace" with the slug from the first name, then `-2` to `-5`, then a random tail. With no account name it is "Personal";
  - writes `workspace.created` with `personal: true`, then the bill or the follow and their own audit rows.
- **Track** puts the bill on the workspace's only open list. When there is no list, it makes one named Watchlist (`list.created`). The toast is the usual "Tracking HB 1427".
- **A user with one workspace and no list** gets the Watchlist made there on the first Track, but only when their role can edit. A viewer gets "Your role does not allow adding bills." A client guest is refused the same way.
- **A user with several workspaces, or a workspace with several lists,** still chooses from the menu. A stale page that sends the one-click path there gets "Choose a workspace from the menu." or "Choose a list from the menu."

### The Free plan's one list

- A Free workspace has at most one open (not archived) list. `checkListLimit` in `lib/data/limits.ts` enforces it under the same per-workspace list lock, in the New list action and in the on-demand Watchlist. The message is "The Free plan has one list, and <name> has one, <list>. Add bills there, or upgrade the workspace to make more lists."
- Archived lists do not count. Existing Free workspaces that already have several lists keep them; they cannot add another.
- `createList` itself does not check, because test seeds make several lists in Free workspaces as fixtures, as with the bill limit in 0040.

### Follow alerts

- **Storage.** A follow alert is the user's own rows in `app.alert_rules`, one per (user, workspace, person, channel), with scope `{"people": [<person id>], "follow": true}`. No new table. `rules_own` already limits each user to their own rules.
  - Off pauses every row (`paused_at`) and keeps the choices for when it is turned back on.
  - A channel taken off keeps its row with empty `event_types`, which matches nothing. Rows are never deleted, because `app.deliveries.rule_id` cascades and a delete would erase the delivery history.
- **Defaults.** The spec is silent, so the follower's alert is on, covers votes and sponsorships, and goes in Kestrel. On a paid plan it also goes by email when the user already has an active email rule with event types in that workspace. The query names the workspace as well as relying on row-level security (rule 16). Other members get no alert until they turn one on.
  - Votes are `vote.recorded`. Sponsorships are `bill.introduced` and `sponsor.changed`, the K-33 matcher's meaning, which includes a sponsor being removed. The form's help text says so.
  - **Email follow alerts are instant, on paid plans only.** The spec gives Free a daily email digest and instant email from Advocate, but the digest sender does not exist yet (decision 0018): a daily rule's deliveries would wait as pending forever. So the Free plan offers follow alerts in Kestrel only, and the form shows email as unavailable with "Email alerts on legislators start on the Advocate plan." When the digest sender ships, Free can offer email as a digest. Review of PR #58 found the first version promised a digest that never sent.
  - **The plan is read when it matters, not stored in the rule.** Stripe webhooks are the only writer of the plan (rule 20), and they do not touch alert rules, so a rule's cadence cannot be trusted to follow the plan. Every follow rule is written as instant, the sender treats every follow rule as instant whatever its row says, and saving a follow alert rewrites an older row to instant. The matcher skips an email follow rule in a Free workspace, and the sender suppresses a pending follow email in one, so a downgrade stops follow email at once and an upgrade sends no backlog (Free never queued any). Saving on Free drops email from the choice.
  - Slack is not offered. Slack rules are made by admins and post to a shared firm channel (decision 0021), and a follow alert is one person's.
- **The `follow` flag.** The matcher counts a person for a `follow: true` rule only while the rule's workspace has an `app.follows` row for them, and only when `follows.added_at <= event.detected_at`. This needs `grant select on app.follows to kestrel_ingest` (Drizzle `0008`). A `people` rule without the flag keeps its K-33 meaning.
  - **An introduction alerts once.** A new bill writes a `bill.introduced` event and a `sponsor.changed` addition for each sponsor it arrived with. For a follow rule, an addition for a sponsor who was on the bill at its introduction is part of the introduction and does not match. This is the followed-legislators feed's test (`atIntroduction`, decision 0040): no other run recorded the addition, and the sponsorship's date is empty or on or before the introduction. A sponsor a later run adds still alerts. Plain `people` rules are unchanged.
- **Checked again at send time.** The instant sender waits out a 2-minute merge window, so a follow can change while an email is queued. Before sending, each pending follow delivery must still have its rule on that channel with the event's type chosen, the workspace must still follow the person since before the event was detected, and the workspace must not be on Free. A delivery that fails is suppressed ("follow alert stopped"); the rest of its message still goes out, and sent history is kept.
- **Unfollow** pauses the unfollower's own follow rules and deletes the follow. Because the matcher checks the follow, every member's follow alert on that person stops. A later follow starts them again, counting only events detected after the new follow.
- **No alerts on history.** Backfill runs still write no deliveries (rule 5), and an event detected before the follow never matches.
- **Screens.**
  - The Follow toast reads "Following Rep. Jane Doe. Alert me: votes and sponsorships, in Kestrel", with a Change link to the alert.
  - The person page's Following state opens a small form: on or off, Activity (Roll call votes, Sponsorships), and How to tell me (In Kestrel, By email).
  - A new Your alerts screen (`/w/<ws>/settings/alerts`) lists every legislator the workspace follows with the user's own alert. Client guests see a note, because they cannot see follows.
- **Menu keys.** The Track and Follow menus key a real item by workspace slug (and list id). The item a first click makes uses `+new`, which no slug can hold, so a workspace whose address is `new` is never mistaken for it (`lib/pickKeys.ts`).
- **Saving** needs a follow, refuses a client guest, needs at least one activity and one channel when on, and writes `alert_rule.create` or `alert_rule.update` to the audit log under a per-user, per-person advisory lock.

## Consequence

- A new user can track or follow in one click, and a Free workspace now matches the spec's "1 watchlist of 25 bills".
- One member's unfollow stops every member's follow alert on that person. This is the price of tying the alert to the shared follow.
- There is no in-app notification list in the web app yet. In-app follow deliveries are stored, and the K-08 dispatcher marks them sent, but nobody sees them until that screen exists. This is open for the owner.
- Slack for follow alerts, and whether creating a workspace through the normal form should also write `workspace.created`, are open for the owner.
