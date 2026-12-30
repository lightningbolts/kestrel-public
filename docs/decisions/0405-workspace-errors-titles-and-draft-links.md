# 0405 Workspace errors that stay, checked draft links, and titled item pages

## Context

The second website review (2026-12-01, K-333) found these faults in the workspace. The draft page
put a stored `bill_versions.url` straight into an `href`, against decision 0392. The report actions,
the draft actions, the New list form and the domain join on `/w` sent refusals back as `?done=`, a
toast that is gone in 2.2 seconds; decision 0397 had moved only the settings, Slack and list remove
actions to `?error=`. A draft effect statement whose save threw kept "Saving" on screen. Accept and
Join on `/w` were plain buttons that could submit twice. The reports form offered "Share the files
with the client's guests" with no client picked. Moving a draft onto a newer version took one click.
The workspace bill, client, draft and list pages had no title of their own (the list page was a fixed
"Bill list"). A "#new-list" link did nothing at phone width, where the field is in the closed folder
drawer. A position's "Set" line printed the raw UTC date.

The design spec does not name a time zone for a workspace, and has no label for a link from the
workspace bill page to the public bill page.

## Decision

1. **Outside links.** The draft page draws the version link through `<OutLink>`; an unsafe address
   draws the version's name as plain text.
2. **Errors stay.** Every refusal from the report actions (`lib/actions/reports.ts`), the draft
   actions (`lib/actions/drafts.ts`), `createListAction` and `joinByDomainAction` redirects with
   `?error=`, and the reports, draft, workspace home and `/w` pages render it in `<FormAlert>`.
   Successes stay `?done=` toasts. A refused comment lands at the top of the draft page, where the
   alert is, not at `#comments`.
3. **Forms.** The draft editor's saves go through `settle()`, so a save that throws ends as "Not
   saved" with its error. Accept and Join on `/w` are `<SubmitButton className="btn small primary">`.
   The reports form's Client menu and share box are one client component
   (`app/w/[ws]/reports/ClientShareFields.tsx`); the box shows only once a client is picked. Moving a
   draft to a newer version asks first (`<ConfirmButton>`). The draft page's Details forms sit in a
   `.stack`.
4. **Titles.** The workspace bill page is titled "HB 1000, Short title", as the public bill page is;
   the client, draft and list pages are titled with the item's name. Each `generateMetadata` reads
   only the item, through `loadWorkspace`, so row-level security applies, and a missing item is not
   found.
5. **New list links.** `WorkspaceFrame` watches for a "#new-list" link click or hash; at phone width
   it opens the drawer and focuses the field, and wider it focuses the field.
6. **Positions.** The "Set" line uses `formatDay` in the bill's legislature's zone. A workspace has
   no zone of its own; decision 0114 says a line about one legislature uses that legislature's zone.
   A viewer's position links its draft's title to the draft.
7. **Tables and sources.** Row buttons in the reports, conflicts and `/w` tables are `btn small`;
   conflict bill numbers are `bill-no`; the folder timeline's date cells drop `num` so they align
   under their left-aligned headers; an empty History or Votes tab on the workspace bill page ends
   with the bill's source line. The bill page crumb names the legislature through
   `legislatureName()` (decision 0396).
8. **Public page link.** Not added: the design spec names no label for it. It is listed as prose
   needed in the K-333 pull request.

## Consequence

A refusal anywhere in the workspace now stays on screen until the next submit. A new redirecting
workspace action follows the same `?done=` / `?error=` split. Each workspace item page's
`generateMetadata` costs one extra small read per page view.
