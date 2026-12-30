# 0493 Every change a user makes shows at once, with no reload

- Date: 2026-12-03
- Task: K-435. Builds on decisions 0067 (forms work without scripts), 0397 (a refusal stays under
  the form until the next submit), 0040 (Track and Follow), 0132 and 0492 (the alert bell).

## Context

The owner's rule, 2026-12-03: "As a general rule, everything that can be mutated by the user should
automatically update without any sort of reload. It should be seamless."

On main, 11 of the 18 files in `apps/web/lib/actions/` ended a form action with `redirect(...)` to
the same page with `?done=` or `?error=`. Next follows that as a soft navigation, but the address
changed, the page scrolled to the top, focus was lost, and a removed row stayed on screen until the
new page arrived. Track, Follow, and Add to list waited for the server before the button changed.
Mark all read in the bell waited for the server before the badge cleared.

## Decision

1. **One in-place form.** `components/ActionForm.tsx` wraps a workspace form whose action is a
   server action. Before hydration, and with scripts off, it renders a plain `<form>` that posts to
   the action, which redirects back with `?done=` or `?error=` exactly as before (decision 0067).
   Once hydrated, a submit adds the `_inplace` field (`lib/inPlace.ts`) and calls the action
   directly. The action then returns `{ ok, message, to? }` instead of redirecting. The address,
   scroll, and focus stay.
2. **One ending for every action.** `lib/actions/settle.ts` has `settle(form, path, outcome)`: it
   returns the outcome in place, or else redirects to `path` with the note. `openNew(form, to)` is
   the ending for a change that makes a new item the reader goes on to: in place, the client moves
   there with `router.push` (no reload); otherwise it redirects.
3. **The server stays the truth.** Each action still calls `revalidatePath` for exactly the data it
   changed: the workspace layout (`/w/<slug>`, `"layout"`) when the folder tree's counts or the
   bell can change, or only its page (`/w/<slug>/settings/slack`, `/w/<slug>/reports`,
   `/account`). Next sends the refreshed server components in the same response as the action's
   result, so every panel that shows the change updates in place, and a reload shows the same.
4. **Optimistic where the result is predictable.** A removal (`<ActionForm remove>`) hides its row
   (`tr:has(form[data-gone])`) through `useOptimistic` while the action runs. The refreshed list
   drops it for good, and a refusal shows it again. Pick buttons flip their check at once and flip
   it back on a refusal. The bell's badge drops at once on Mark read and Mark all read, and goes
   back to the count it had if the save fails.
5. **Words.** A success shows the action's existing words in a toast from one `ToastHost` in the
   root layout (`showToast`), so the toast outlives a row that unmounts. A refusal shows its
   existing words under the form, where they stay until the next submit (decision 0397). A request
   that fails outright counts as a refusal with "Something went wrong. Try again.", the words the
   actions already use. No new copy. Where a page has always shown a refusal in its `?done=` toast
   (the people folder, history, conflicts), the no-script landing keeps doing so, and in place the
   refusal shows under the form.
6. **Rules unchanged.** Every action still checks the session and does its work through
   `inWorkspace` in `lib/db` (rule 16), so an id from the client is never trusted alone. Rate limits
   (middleware.ts), audit log writes, and the Stripe-only plan writer are unchanged. Sign-in
   redirects inside an action are still followed by Next.
7. **Other tabs and teammates.** No polling is added. A change made elsewhere shows on the next
   navigation, or wherever the page already refreshes itself (the bell's panel reads fresh on open).

## Every mutation and how it now updates

| Mutation | Where | In place now |
| --- | --- | --- |
| Track a bill, add it to a list, take it off | `PickButton` (TrackButton) | Check flips at once; rolls back on refusal; layout revalidated (tree counts) |
| Follow or unfollow a legislator | `PickButton` (FollowButton) | Same as Track |
| Unfollow from Followed legislators | people folder, `ActionForm remove` | Row hides; toast; layout revalidated |
| Remove a bill from a list | `BillTable`, `ActionForm remove` | Row hides; toast; layout revalidated |
| Mark all as seen | `SeenBar`, `ActionForm` | Toast; highlights and tree counts refresh |
| Create a list | `NewListForm`, `ActionForm` | Opens the new list via the router; tree already has it; refusal under the form, typed name kept |
| Set a position (grade) | `PositionSelect` | Already optimistic with rollback (unchanged) |
| Save a position with a note | `PositionEditor` | Already in place through `useActionState` (unchanged) |
| Bill alert and follow alert settings | `BillAlertForm`, `FollowAlertForm` | Already in place (unchanged) |
| Add a note on bill text | `DiffView` note form | Already in place through `useActionState` (unchanged) |
| Delete a note on bill text | `DiffView`, `ActionForm remove` | Note hides; bill page revalidated |
| Edit a draft's sections and effect | `DraftEditor` | Already in place (unchanged) |
| Rename a draft, set its client | draft page, `ActionForm` | Toast; page and layout revalidated |
| Comment on a draft | draft page, `ActionForm` | Toast; comment list refreshes |
| Move a draft to a new version | draft page, `ActionForm` | Toast; layout revalidated |
| Export a draft to Word | draft page, `ActionForm` | Toast; export list refreshes |
| Save, run, delete a report | reports page, `FormBox inPlace` / `ActionForm` | Toast; delete hides its row; reports page revalidated |
| Log a lobbying contact, carry forward, mark filed | lobbying pages | Already in place through `useActionState` (unchanged) |
| Remove a lobbying entry, clear a filed mark | lobbying pages, `ActionForm` | Entry row hides; lobbying pages revalidated |
| Acknowledge a conflict | conflicts page, `ActionForm` | Toast; layout revalidated; "only owners and admins" under the button |
| Remove a bill from history, clear history | history page, `ActionForm` | Row hides; toast; layout revalidated |
| Invite members | settings, invite form | Already in place through `useActionState` (unchanged) |
| Resend or revoke an invitation | settings, `ActionForm` | Toast; revoke hides its row |
| Change a member's role, remove a member | settings, `ActionForm` | Toast; remove hides its row |
| Add a client | settings, `ActionForm` | Toast; client list and tree refresh |
| Turn domain joining on or off | settings, `FormBox inPlace` | Toast |
| Connect or turn off a Slack channel, save a Slack alert | Slack settings, `FormBox inPlace` / `ActionForm` | Toast; Slack page revalidated |
| Revoke a connected assistant | `/account`, `AssistantsTable`, `ActionForm remove` | Row hides; toast; `/account` revalidated |
| Mark one alert read, mark all read | `AlertBell` | Row and badge change at once; a failed Mark all read puts the count back |

Changes that go somewhere new keep their navigation, which Next already performs without a reload:
create a workspace, create a draft, accept an invitation from the menu, join a workspace by domain.
Billing goes to Stripe's hosted pages and stays as it was. There is no rename-a-workspace action in
the app today, so there is nothing to change for it.

## Consequence

- A new workspace form should use `ActionForm` (or `FormBox inPlace`) and end its action with
  `settle` or `openNew`, never a bare `redirect` back to the same page.
- `test/k435-in-place.test.tsx` runs each listed `ActionForm` mutation's real action through the
  form, with the data layer stubbed. It checks there is no navigation, the toast words, the
  revalidated paths, the hidden row, the rollback and the refusal words, and the no-script
  redirect. `test/k435-pick.test.tsx` covers the pick buttons. The repo has no DOM library, and
  K-435 adds no dependency, so these tests call the components with a small hook harness
  (`test/k435-hooks.ts`).
