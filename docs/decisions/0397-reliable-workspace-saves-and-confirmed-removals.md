# 0397 Reliable workspace saves and a confirm before anything is removed

## Context

A review on 2026-11-30 (K-324) checked the workspace's forms against design spec sections 4, 7 and
8 and found these problems. The amendment draft editor saved from the text a render captured, so two
quick edits could send two saves at once, and a slow first save could land after, and overwrite, the
newer second one. A save still waiting when the page closed was lost. Workspace forms had no pending
state, so a double click submitted twice. A refusal from a redirecting action showed only in the
2.2 second toast. Removing a member, revoking an invitation, turning off Slack, removing a bill from
a list, removing a lobbying log entry and deleting a report each took one click. The draft status
menu, which shares a draft with the client's guests, could show a status from stale props. A
signed-in member who opened an invitation sent to another address could only press Accept, which
failed. The position editor's open state came from the last save's result, so a re-render could
close it. The workspace vote page kept its own copy of the vote tables. Two insights filters were
plain `<select>`s. The lobbying page offered the Washington L-2 to every workspace.

The spec is silent on how a workspace's state is known (a workspace has no state column) and on
draft or list deletion, which Kestrel does not have.

## Decision

1. **Draft autosave.** `lib/saveQueue.ts` keeps one save per section in flight. A change made while
   a save is out waits for it, and then only the newest text goes. `DraftEditor` queues each changed
   section from an effect on the committed text. It flushes on unmount, and on `beforeunload` while
   anything is waiting or out it flushes and asks the browser to confirm leaving.
2. **`SubmitButton`** (`components/SubmitButton.tsx`) reads `useFormStatus` and is disabled while
   its form is pending. Every workspace form that runs an action uses it. Filter forms that only
   navigate (GET) and `<noscript>` buttons keep a plain button.
3. **Errors stay.** The settings, Slack and list remove actions redirect a refusal with `?error=`
   instead of `?done=`. The page shows it through `FormAlert` (`role="alert"`) until the next
   submit, which leaves for a new address. The error lines of the action-state forms carry
   `role="alert"`.
4. **Confirm pattern C-11** (`components/ConfirmButton.tsx`). The first button only asks, in place:
   "{action} {thing}?", with a {action} button that submits the form and a Cancel button (also
   Escape) that closes the question and sends nothing. Focus moves to Cancel, then back. It guards
   remove member, revoke invitation, turn off Slack, remove a bill from a list, remove a lobbying
   entry and delete a report. Kestrel has no delete for a list or a draft, so none was added; if one
   is built, it uses this pattern. The history page's "Clear history" keeps its own confirm.
5. **Draft status.** `setStatus` returns the stored status (`returning status`). The menu shows
   that status, and after a refusal it goes back to the last saved one.
6. **Invitations.** When the signed-in account's email differs from the invitation's, or accepting
   failed for that reason, the page shows the existing "different address" line and a "Sign in to
   accept" button. The button posts to `/auth/sign-out` with `next` set to the sign-in page for the
   invitation. The sign-out route follows `next` only when it is a path on this site (one leading
   slash, no second slash or backslash, no spaces); anything else goes home.
7. **Position editor.** Each editor keeps its own open state (`onToggle`). A refusal opens it. The
   bill page keys it by bill and holder.
8. **Workspace vote page** renders `VoteDetail`'s sections and `VotePanel`, as the public page
   does. `VoteDetail` gains `voteHref` (links stay in the workspace) and `sessionBreaks` (the
   workspace's party breaks column). The workspace page now matches the public page in four places:
   the Aye and Nay keys under the tally are plain text, a committee report shows no chair mark or
   "report says" count, the committee picker is the public page's form, and the empty roll call uses
   the public wording.
9. **Insights filters** (legislature, district map) are `MenuSelect`s that submit on change, with a
   `<noscript>` Show button (decision 0067).
10. **Lobbying.** The report section always shows copy C-13 (`L2_QUALIFIER` in `lib/lobbying/l2.ts`).
    The L-2 (Export CSV, print, firm roll-up link, the L-2 line, filing status and rows) is offered
    only to a Washington workspace. A workspace with no state of its own counts as Washington's when
    a list it has not archived tracks a Washington bill, or when it tracks no bill yet, since
    Washington is the home state. The CSV export is a 404 for any other workspace.

## Consequence

A draft section's saves reach the server in the order they were typed, and the last text wins.
Double clicks send one request. Nothing in the workspace is removed without a second click. A firm
that tracks only another state's bills no longer gets a Washington form; once Kestrel formats other
states' reports, the rule in item 10 becomes a per-state choice. The tests are
`apps/web/test/k324-workspace-saves.test.tsx`, `k324-lobbying-state.test.tsx` and
`k324-workspace-vote-detail.test.tsx`.
