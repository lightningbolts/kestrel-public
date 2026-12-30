# 0454 The workspace's other pages in the redesign's look

- Date: 2026-12-02
- Task: K-383. Builds on decision 0447 (the redesign foundation) and decision 0453 (the workspace
  area, `.ws-area`).

## Context

K-382 brought the workspace home, a list, a client, a bill in a workspace, and the picker to the
Workspace boards inside one area class, `.ws-area`. The workspace's other pages (the dashboard and
its drill-downs, the fiscal roll-up, amendment drafts, settings, Your alerts, Slack, reports, the
lobbying log and the firm roll-up, client conflicts, Recently viewed, followed legislators, a chamber,
and a vote) have no board of their own. The brief gives them the styles of the Workspace boards and
the Controls board, with no new copy, route, query, control, or script.

## Decision

1. **Every page sits in the area.** Each page puts its content in `.ws-area` with a page class
   (`ws-insights`, `ws-drafts`, `ws-draft`, `ws-settings`, `ws-reports`, `ws-lobbying`,
   `ws-conflicts`, `ws-history`, `ws-people`, `ws-chamber`, `ws-vote`), so it takes K-382's frame:
   the page padding and head, tables without boxes and with a rule above each row, empty notes
   without a frame, forms as raised rounded cards, and pill pagers.
2. **Section heads are the sub size** (22 px) with their count or note on the right, as "Pick up
   where you left off" is on the Workspace board; the section size (36 px) under a 48 px title made two
   steps of nearly one size. Sections are 56 px apart (40 at 900 px and below).
3. **The dashboard's panels keep the section size**, 72 px apart (48), with the State board's
   `k-head`, as the public dashboards do (decision 0449): the workspace dashboard is the same kind of
   page, one panel after another. Each panel keeps its source and its "Updated" line at its foot, as
   K-378 and K-382 keep a panel's source line closing the panel it describes.
4. **Small fits.** A chart's frame and the figure strip lose their box; a table's own form row (New
   client) sits flush under the table's last rule; Your alerts' rows take rules instead of a box; an
   aside's heads take the workspace bill page's lede size over a 1 px ink rule; the amendment editor's
   conflict note and the Clear history menu become rounded cards. Recently viewed's columns size to
   their words and its stage label wraps under its pips, so the table fits beside the folder tree at
   1,280 px instead of clipping its time and Remove columns.
5. **Print is untouched.** No rule in this change is a print rule; the lobbying report and the PDF
   and Word reports keep their own layout.

## Consequence

The whole workspace now has one look. No query, route, control, link, script, or word changed. A
page added under `/w/[ws]` later should put its content in `.ws-area` to match.
