# 0912 The workspace sidebar meets the wordmark, and details from the owner's screenshots

- Date: 2026-12-24
- Task: K-1044. Builds on decisions 0447 (page widths), 0492 (the account bar), 0499 (the sticky
  tree), 0525 (one easing curve; details open at once), 0528 (the reveal), 0767 and 0768 (the floor
  vote list), 0817 (bulk triage), 0823 (the bill table's least width) and 0863 (Kestrel's own
  controls).

## Context

The owner reported six things from screenshots of the live site (dark theme, wide desktop): the
bulk bar's menu labels floating over a list with nothing ticked; topic comparison checkboxes that
moved when ticked and lost the left side of their focus ring; no way back to every legislature on
Floor votes after choosing one; "Assembl / y" in the floor votes Chamber column, Michigan titles 20
lines tall on a list, and "2025-2026" wrapping in the topic table; the topic alert builder snapping
open and shut; and a workspace layout decision: the sidebar's rule should stand on the line where the
top bar's "Kestrel" starts.

## Decision

1. **The line (owner's decision).** At desktop widths (901 px and up) the line is the public header's
   side margin (`(width − 1,240) / 2 + gutter`, at least the gutter), or the sidebar's 256 px where
   that margin is narrower. The workspace bar's wordmark starts on the line; the sidebar fills the
   256 px left of it, its 1 px rule on the line; the view starts a gutter after the line and ends on
   the bar's right edge, which stays the public header's. So the line and the wordmark agree at every
   desktop width: 256 px from the window's edge up to 1,696 px wide, then the public margin. The
   footer, the loading skeletons and the side panel live in the view, so they follow. `/w`, the
   account pages and the full Ask Kestrel page share the bar: the first two start their frame on the
   same line, and the full Ask Kestrel page puts its own 256 px sidebar there, so the wordmark never
   moves between signed-in pages. Public pages and the phone and tablet sheet (900 px and below) do
   not change. All of it is `--ws-edge` and `--ws-line` in `styles/workspace.css`.
2. **Hidden means every part.** No stylesheet says `visibility: visible`; a part that shows again
   says `inherit`, so it shows only where its container does. `.sel-sizer > .sel-current` was
   painting the bulk bar's Owner, Position for and Position labels inside the hidden bar (and would
   have inside the Gantt tools before they are ready). The floating bulk bar fades and rises 8 px in
   and out (200 ms, `--ease`) once it has settled after hydration, keeps its box, and does nothing
   under reduced motion.
3. **One pick column.** A table's row boxes are the site's own checkboxes (decision 0863) in one pick
   column (`globals.css`): 44 px (52 px at 900 px and below or on touch), 8 px of padding, a label
   that fills the cell. The box sits 18 px in from the table's edge, so its focus ring clears the
   scroll box, and never moves ticked, focused or hovered. The topic comparison's own 18 px drawing,
   whose check shifted the box down 5.5 px, is gone. Start by topic's box sits 6 px in for its ring.
4. **No word breaks inside itself.** The floor votes Chamber column is as wide as the legislature's
   longest chamber name (`--chamber-ch`, set from the chambers, an inline value from data) and never
   breaks a word. The workspace bill table fits the workspace view from 1280 px with every optional
   column a list shows (pick, Position, Owner, Remove): the sponsor sits on a line under the title,
   Stage is 112 px, Last action 144, Position 160, Owner 104, so its least width is 932 px against the
   view's 941 at 1280. The Title takes the spare width with a 180 px floor and shows three lines at
   most with an ellipsis; an owner's name is one line, ending in an ellipsis with the whole name in
   its tooltip when it does not fit. Remove stays a worded button, because its confirm opens in its
   cell. Printed, a title and an owner's name are whole. Below 1280 px the table scrolls inside its
   box. The floating bulk bar keeps no blank room under the table while nothing is ticked: its dock
   reaches the bar's room past the table, so at the end of the list the bar rests below the last row,
   over the source line, and ticking still moves nothing. The
   whole title is in the page for screen readers, in the tooltip on the title and on the bill number
   for the pointer and the keyboard, and on the bill a tap opens. A session ("2025-2026") never
   wraps. A word may still break at its own hyphen, and a single word wider than its cell (a
   17-letter surname in a 124 px Sponsor cell) breaks as a last resort rather than overflowing.
5. **All legislatures.** Every legislature menu on a feed offers "All legislatures" first (the
   site's existing words). Floor votes was the one feed without it: `state=all` lists every
   legislature's floor roll calls, newest first, by keyset (`after` = the last roll call shown),
   with no count. Each chamber's floor index is read from the cursor for a page and one more row,
   then merged: about 10 to 20 ms warm at 1.5 million roll calls, any page deep. The cursor is the
   last row's day, UTC time to the microsecond, day order and id as shown, so a row whose time the
   normalizer fills in later neither repeats nor skips rows; a malformed cursor gives an empty page.
   Search there first asks the new trigram index on floor motions (`k1044_votes_motion_trgm`) and
   the bill indexes which roll calls match; up to 2,000 of each are read directly. More are walked
   only in the chambers that can hold a match (a matching motion's chamber, or a chamber of a
   legislature with a matching bill, learned from at most 50,000 matches of each), with bills tested
   against one hashed set; a removed bill never matches. 2,500 matching bills in one legislature
   take about 40 ms warm, with result=fail too (900 ms before). The Chamber column names the legislature
   over the chamber; the chamber switch, vote type and quick lists wait until one legislature is
   chosen. Pages about one place keep their menu: one state's dashboard, Civic tools, lobbying
   (federal and Washington figures are never added together), the people page's seat chart, a form
   that adds a bill or a lobbying entry. Executive orders keeps "All jurisdictions": governors, not
   legislatures. The rules index is left for a later task (see Consequence).
6. **Opening in place.** The topic alert editor, its preview's examples and the sentence box when it
   comes back unfold (`components/Unfold.tsx`, `styles/reveal.css`): the reveal's 220 ms fade and
   3 px rise, with the row growing from nothing so what is under it slides; Save and Cancel fold it
   away before focus moves. Opened by Read or Edit, the editor takes focus at its first field and
   the page glides to it; on close the saved row (which fades in) or the sentence box takes focus,
   as K-638 set. A draft the page opened with does not move; reduced motion gets none of it. The
   workspace's other forms that open in place are `<details>` (Edit position, Add a position, New
   list, the lobbying entry, Rename or archive, Saved views), which open at once by decision 0525.

## Consequence

The workspace view is wider at most desktop widths (1,020 px of content at 1,440 px, was 928 px),
and the wordmark sits 256 px in on signed-in pages below 1,696 px, where the public header's is
nearer the edge: moving between the public site and the workspace moves it, by the owner's choice.
The bill table shows every column whole from 1280 px; a list that also has a Client column scrolls
inside its box below about 1,460 px. A search for a word that more than 50,000 floor motions hold
walks every chamber, so a chamber without that word reads its whole floor index. The rules index (open comments, rule hearings and
filings for one register) has no "All" view yet: it needs keyset paging across every register's
filings and each row's own time zone, agency and document-type wording.
