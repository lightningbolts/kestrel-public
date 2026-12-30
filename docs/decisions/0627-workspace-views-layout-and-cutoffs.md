# 0627 Workspace views: shared columns, per-legislature cutoffs, and action-date days

## Context

The workspace's four folder views are Activity, Table, Board, and Timeline (design spec
section 7). The December 6 UI/UX audit found that the Timeline drew Washington's session cutoffs
across bills from Congress, Michigan, Ohio, New Jersey, and Washington; the Activity view drew a
separate table per day, so its columns started at different x positions and the header repeated;
its feed doubled "to", repeated withdrawn actions and versions, and grouped every event by the
day Kestrel detected it even when the legislature had acted on another day. The Table wasted
width on an empty Client column and split a party suffix from its name, while view switches
jumped the reader's scroll.

## Decision

- A cutoff belongs to the legislature whose session it governs. When a folder holds bills from
  more than one legislature, each cutoff draws a tick only on the rows for that legislature, and
  the cutoff list is grouped under each legislature's name. With one legislature, the full-height
  dashed lines stay.
- The Activity view is one table with one `<colgroup>` and one header. Its day groups are
  `<tbody>` runs. The heading stays the day Kestrel saw the events, the feed's own order
  (decision 0510; grouping by action date put April 2025 votes above November 2026), and now says
  so: "Seen <weekday, date>". A row whose legislature acted on another day shows that date beside it. Consecutive identical events for one
  bill are one row with a count; a version published twice is one row.
- The workspace bill table uses fixed column widths, hides Client when no row has one, gives the
  position menu a fixed width that fits its longest grade, keeps the party suffix unbroken, and
  makes the sponsor name and suffix one person link.
- A view switch redraws the panel and keeps the scroll position.
- The Gantt axis drops any tick label that would touch the one before it at the current zoom, puts
  January's year on its own line, and offsets the Today flag so it covers no label.

## Consequence

The Timeline no longer implies deadlines that do not apply, the Activity columns line up under
every day, the feed reads once per fact, and the Table gives its title and last action room.
The activity feed keeps the raw event rows for its keyset cursor; only the displayed rows are
condensed, so paging never skips an event. Cutoffs for a legislature with no bill on screen are
not drawn, although they stay in the grouped list only when a shown bill's session owns them.
