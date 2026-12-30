# 0099 Version list, comparison steps, and Back on the bill text page

## Context

The bill text page (decisions 0056 and 0058) had two switches. "Bill text" was a segmented control
with one segment per version with text; "What changed" was a second segmented control with one
segment per step between adjacent versions, labelled "<earlier> to <later>". On a seven-version
Washington bill (HB 1960, 2025-26) the first row was seven segments wide and the second held six
long labels that wrapped onto two ragged rows and named every version twice. The design spec allows a
segmented control for 2 to 5 views. The owner judged the page not acceptable.

Back from the text page was also broken. Each switch was a link that added a history entry, and the
Back link's trail (decision 0058) counted every address as a step, so after several switches Back
walked through each version and comparison before leaving the page. The Back link was also a link
the side panel opens: a Back to the bill page opened the bill in the side panel, and the Back link's
`history.back()` then closed it again, so the reader stayed where they were.

## Decision

1. **One list for both switches.** The text page gets an aside, "Versions": the bill's versions with
   text, oldest first, on one rail, each with its date. Between two versions sits the step, a link
   showing its stored word counts ("548 words added, 176 removed", "Same wording", or "Not compared
   yet" when no diff is stored, which is not a link). A version link shows that version's text
   (`?version=`, `#text`); a step link shows that comparison (`?from=&to=`, `#diff`). Each keeps the
   other choice in the address, as before (decision 0056, item 6). The version shown has a filled
   dot and the step compared a heavier ink rail; both carry `aria-current`. Selection shows by color
   and rule only (design spec section 10).
2. **Where it sits.** Above 900 px the aside is the usual 320 px column, sticky in the window, so
   the list stays in reach while the reader scrolls a long text. At 900 px and below it comes
   first, above the text. A bill with fewer than two versions with text has no aside.
3. **Only stored steps.** The list offers only the steps between adjacent versions with text, the
   diffs the worker stores when the text arrives. A pair in the address that is not a step still
   shows its stored diff, or says it is not available, as decision 0056 set. Nothing is queued.
   The word counts come from one small read of `core.bill_version_diffs` (counts only, never the
   changes), cached under the bill's tag like the other text page reads.
4. **What changed.** The section opens with one line naming the comparison ("Step 3 of 6: Second
   Substitute to Third Substitute.") with Previous step and Next step links, or "Latest step" for a
   pair that is not a step. The workspace bill page, which uses the same view, keeps its From and To
   selects for any pair. Under the word counts, a "Go to change" line links to each numbered change;
   the table's header, the two version names, stays at the top of the window while the reader
   scrolls (so the table no longer sits in a sideways scroller; long words wrap instead); and at
   640 px and below each change stacks, the earlier version's words under its name, then the later
   one's. Inserted words stay underlined and removed words struck through and muted.
5. **Back.** The text page's switches (`next/link` with `replace`) and the "Go to change" links
   (which replace the address's hash) replace the history entry instead of adding one. The Back
   trail now counts a change of only the query string on the same path as replacing the last
   address, so the trail matches the history and the text page stays one step. The Back link is
   marked so the side panel never takes its click.

## Consequence

- Back from the text page returns to the page the reader came from (the bill page, a list) after
  any number of version and step switches; the browser's own back button does the same.
- Only the text page's own switches (`version`, `from`, `to`) fold into one step on the trail,
  because only they replace their history entry. Choices that push an entry (the bill list's
  filters, a workspace bill's tabs, the side panel) stay steps of their own, so Back steps back
  through them as the browser's back button does, on a page opened from outside Kestrel too, and
  returning to a list from a bill still brings its filters back. It never leaves the site.
- On the public page the Previous step, Next step, and Latest step links skip a step with no stored
  diff, as the Versions list does, since nothing would queue it. The workspace page still links
  every step, because opening a missing one there queues it.
- A "Go to change" link moves keyboard focus to the change it scrolls to, as a plain fragment link
  would, without adding a history entry.
- Without JavaScript every switch is a plain link and each one adds a history entry, as before.
