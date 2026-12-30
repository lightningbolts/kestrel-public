# 0486 Line up a legislator's roll call rows

- Date: 2026-12-03
- Task: K-428

## Context

The owner flagged the Votes table on an Ohio House member's page (rows of Dec 2, 2026: HB 652,
SB 306, SB 202, SB 181, SB 151, SB 61, and HB 3). Four things read badly:

1. A row that broke with its party padded its date 12 px to clear the 3 px `--warn` mark, so that
   row's date sat right of every other date.
2. Each row linked its roll call from the source's motion text. Ohio's motion is often just
   "Passed", so with "Passed, 93 to 0" in the Result column each row said Passed twice, and the
   link took a third line.
3. `a.bill-no` underlined "HB 652" across the mono space, so the gap read as part of the link, and
   the mono number sat at a different size than the title beside it.
4. Rows ran three lines for a one-line title.

The design spec (section 1, Person) says the voting record is a ruled table; section 5 gives broke
rows a 3 px `--warn` bar at the left edge. It does not say where the roll call link goes.

## Decision

- **One gutter for every row.** The voting record's table (`.t.vote-rows`) pads every first cell,
  and its heading, 12 px at the left; at 640 px and below every stacked row gets the 12 px instead.
  A broke row adds no padding of its own. Every date starts at the same x, and the 3 px mark sits
  in the gutter 9 px clear of the text.
- **The motion shows only when it says more than the result.** A motion that is only the row's own
  outcome word (Passed, Pass, Adopted, Carried, Agreed, Agreed to, Prevailed for a passing roll
  call; Failed, Fail, Not adopted, Lost, Rejected, Defeated for a failing one, ignoring case and
  punctuation) is not shown, and the result ("Passed, 93 to 0") links the roll call instead. Any
  other motion ("Refused to concur in Senate amendments", "Passed as amended", "Do pass") stays
  the link and the result stays plain, so the roll call is linked exactly once per row. We chose
  the result over the date: the result is the roll call's own figure, and AGENTS.md section 8's "every number
  links to the bills behind it" reads most naturally on the tally. A committee name still shows
  after the bill line. A row with no bill keeps its motion, since nothing else names it.
- **The bill number reads with the title.** In the voting record the number takes the title's small
  size at 0.93 em with -0.03 em tracking (the pattern the bill page's eyebrow and the search use),
  and each word of the number is its own span carrying the underline, so the space between "HB"
  and "652" is never underlined.

`VoteRecord` renders only on the public person page; the workspace has no view of it, so the rule
applies there alone. The vote page (`VoteDetail.tsx`, `.vote-page tr.broke`) is unchanged.

## Consequence

A typical Ohio row is two lines (bill line, nothing more) instead of three. A new outcome-only
motion text from another legislature shows as a link until its word joins the list in
`components/VoteRecord.tsx`. The column widths are unchanged.
