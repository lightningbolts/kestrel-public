# 0453 The workspace home, folders, and bill page in the redesign's look

- Date: 2026-12-02
- Task: K-382. Builds on decision 0447 (the redesign foundation) and the K-379 area pattern
  (decision 0450).

## Context

K-377 restyled the shared parts. The Workspace, WorkspaceTable, WorkspaceBoard, WorkspaceTimeline,
and WorkspaceClient boards give the workspace home, a list, and a client folder their own layout: a
240 px folder tree, a head with Share and Export beside the title, a row of named controls, unboxed
tables with a rule above each row, a rounded card for the new-since-you-looked line, and the board's
columns under an ink rule. The bill page inside a workspace and the workspace picker have no board.
The task keeps every route, query, control, link, and keyboard path as they are, and adds no client
script.

## Decision

1. **One area class.** The restyle applies inside `.ws-area`, a wrapper the five pages put around
   their content: the workspace home, a list, a client, a bill in a workspace, and the picker. Inside
   it a `.box` around a table or an empty line loses its frame, and tables take a rule above each row,
   as `.bill-area` does for the bill pages. The workspace's other pages (settings, reports, drafts,
   dashboards) belong to other tasks and keep their look.
2. **Share and Export move to the page head**, beside the title, as on the boards. They are the same
   two links to the same pages, now drawn by `FolderShare` in the page's `actions` slot, and a client
   guest still sees neither. The toolbar keeps View, Chamber, Sort by, Density, and Zoom, each with its
   name above it. `test/k87-workspace-views` moved its Share and Export checks to `FolderShare` in its
   own commit.
3. **The folder's source line** sits beside Older activity at the foot of the Activity view, and under
   the table, board, or timeline in the other views, so it closes the panel it describes.
4. **The activity feed** keeps its columns and links. "Alerted" sits on its own line under the bill
   number (owner, 2026-12-02), and each day's name is a heading at the sub size over its table.
5. **Yellow marks only the new.** The new-since-you-looked line keeps its words and puts the yellow
   mark on the new phrase; nothing else in the area is yellow.
6. **Cutoff lines stay ink and dashed.** The WorkspaceTimeline board draws session cutoffs in amber.
   Amber means oppose (AGENTS.md section 8), so the chart keeps the dashed ink line and its legend.
7. **The current folder keeps its weight.** The board sets the current folder in bold. A weight change
   moves the text when the selection changes (`test/stable-layout`), so the current folder takes the
   track tint and keeps the regular weight.
8. **The account bar is sticky above 640 px only.** Its translucent backdrop would become the
   containing block for the alert bell's full-screen panel at phone width, so on phones it scrolls
   with the page.
9. **No board, no new layout.** The bill page in a workspace and the picker take the area styling
   (unboxed tables, sub-size section heads, raised form cards) and keep their order and panels.

## Consequence

The workspace area matches the boards without a new query, route, script, or word of copy. Pages
outside `.ws-area` are untouched, so other tasks can restyle them on their own. What the boards show
and the app lacks is listed under "Not built" in the K-382 pull request, not built here.
