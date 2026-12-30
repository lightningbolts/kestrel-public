# 0993: One Track and Follow control, on every page and in search results

- **Date:** 2026-12-28
- **Task:** K-1225
- **Changes:** decision 0845 (Follow on public pages was a link to a page of forms, so that the pages stayed the same for every reader), decision 0046 (the alert note under Follow and the alert card on a legislator's page), and decision 0841 (Track beside a search result was a link).

## Context

A legislator had a button that followed in place, with a note that floated over the text below it. An organization, a lobbyist, an agency, a rulemaking, a code chapter, a law, and executive orders had a link to another page with its own forms. Tracking a bill put an "Open in workspace" button beside Track, which moved the buttons after it, and untracking moved them back. Search results had Track on bills only, without saying whether the bill was tracked. Each part had passed its own checks; no check compared them.

In search, an organization that files for itself has one filer record in each legislature. The five lobbying results were often one organization's own filings in five states, without the page that covers them all.

## Decision

1. **One control.** `components/PickButton.tsx` draws every Track and Follow. `TrackButton` is for bills, `FollowButton` for everything else. A new thing to track or follow uses one of them.
2. **Nothing on the page moves.** Both words share one cell, so the button keeps its width. All that a change adds is in the menu: the lists or workspaces, the reader's alert, the item's page in each workspace, and the row that stops.
3. **Off, one place: a press acts at once. On: a press opens the menu.** A second click no longer undoes the first.
4. **Several workspaces.** The menu names each one, with its own check, its own alert, and its own link. A workspace the reader can only read is shown checked and fixed. Each alert opens in place under its own workspace.
5. **The alert is saved as it is changed,** in order, the last press winning. A refusal puts back what the server has.
6. **Public pages render the reader's follow state.** A request with a session never takes a page from the edge cache (`lib/edgeCache.ts`), so signed-out readers still get the shared page. The page still carries no workspace or list name (decision 0820); the menu asks for them when it is opened.
7. **Search results carry the control** for bills, sitting legislators, organizations, lobbyists, agencies, rulemakings, code chapters, and laws. An executive order's result does not: following covers all of a state's orders, not the one in the row.
8. **An organization is listed once.** A filer whose only client is an organization in the results, under the same name, is that organization. A firm with other clients keeps its own row, and two filers with one name are both kept, because they can be two people.
9. **Yellow is the only mark for new activity.** The Alerted tag is gone from the activity feed. The bell and the alert history still show what was sent.

## Consequence

- Stopping from a single workspace or list takes two presses instead of one.
- A signed-in view of these pages makes one more small read, and a signed-in search makes at most two.
- `/account/follow` stays for adding a rulemaking to a list and for what each place's lobbying alerts cover.

In every menu and select, labels and headings start on one left edge, and the check stands at the right (the owner, 2026-12-28). A check before the label left headings and choices on two edges.
