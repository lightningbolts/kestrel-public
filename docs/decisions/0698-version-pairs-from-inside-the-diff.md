# 0698: Version pairs are picked from inside "What changed"

## Context

The bill text page (decisions 0056, 0058, 0099) shows the Versions rail beside the text and "What changed" below it. The rail is sticky only inside its own row, beside the text, and the step pager sat at the head of "What changed". A reader scrolled into the changes had to scroll back up to either one to compare another pair. The owner asked on 2026-12-09 why the version changes are not reachable from inside the diff. The spec says what the rail and the diff show, not where their controls stay.

## Decision

1. The step pager ("Step 1 of 3", Previous step, Next step, and Latest step for a pair that is not a step) moves into the comparison's sticky toolbar (decision 0466) whenever the comparison has changes to draw. When it has none (same wording, no stored diff, a scan), there is nothing to scroll and the pager heads the panel as before. There is one step pager on the page, never two.
2. On a screen wider than 900 px the text page draws the Versions rail a second time, beside "What changed", sticky under the header like the first. It marks the pair shown. Its step links update the comparison in place (no jump to #diff, no history entry); its version links still open that version's text at #text. At 900 px and below the columns stack, so this rail is hidden; the toolbar's pager is the version-pair control that stays in view on a phone.
3. A step picked from the toolbar or that rail never scrolls the page on its own (the pager holds its row, decision 0526). Once the new comparison is in place, a reader who was below its start is put at its start, so the toolbar stays exactly where it was stuck and the first change sits under it. A reader still above the comparison is not moved. A link picked in the rail then goes back to where it was clicked, with room added under the footer when the new comparison is shorter (a step with the same wording), as the pager does (decision 0526), so the rail never jumps.

## Consequence

The toolbar is one row taller; on a phone the pager's summary is cut to one line to keep the changes in view. The workspace bill page, which draws the same comparison, gets the pager in its toolbar too. Both rails read the version and step data the page already loads, so no query is added.
