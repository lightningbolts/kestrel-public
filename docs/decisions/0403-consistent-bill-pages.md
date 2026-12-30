# 0403 Bill pages read the same way: source lines, bill numbers, stages and source names

## Context

The second Neon website review (2026-12-01) found bill pages and their parts still doing things
the first review's fixes (decisions 0392 to 0396) had settled elsewhere: source lines inside their
box, a "last read time not recorded" line on text that was never read, the adapter slug
`congress-renormalize` printed as a source, "the Legislature" on Congress pages, the home page's
source line holding about 45 "As of" clauses, and plain text for bill numbers and stages on the
comparison tables. K-331 fixes the bill page's own parts.

## Decision

1. **Source line after the box.** As decision 0394 section 10 set for other panels, the summary
   lengths panel, the plain summary, the detailed summary, related bills, where this policy spread,
   the AI synthesis and each fiscal note package draw their source line under the box, not in it.
   The weigh-in card keeps its line inside (it is the card a group embeds) but as its last line,
   after the embed code.
2. **No read, no read time.** When no version of a bill was read (Oklahoma, whose robots.txt bars
   Kestrel), the text box names its source with no read time ("From the bill text on the
   Legislature's website."), instead of "last read time not recorded".
3. **Source names.** `congress-renormalize` (the re-read of stored BILLSTATUS payloads, decision
   0400) is named "govinfo", like `govinfo-billstatus`. A federal bill's text cites
   `bill-text-us`, "the bill text Congress published on govinfo" (decision 0046), and the bill
   page's comment lines name Congress for a federal bill (`legislatureNoun`). The national table's
   Source cell starts with a capital letter when the source name opens the cell.
4. **One newest source on the home tile map.** "Other legislatures" cites its newest read, with
   every source under "Show all N sources".
5. **Bill page details.** The "How your legislators voted" form and its notes sit in a box like
   every other section. A page title drops the bill title's own final period ("HB 1000, Concerning
   the effective date, Kestrel", not "date., Kestrel"). The last action sentence ends with a
   period.
6. **Bill numbers and stages.** On the comparison page, the policy spread, related bills and the
   synthesis table, bill numbers carry `bill-no` and stages are a `StageBar`, as on the bill list.
7. **Fiscal notes and weigh-in.** Fiscal note packages sit in a `.stack`, so adjacent boxes no
   longer touch. FTE staff years use en-US digit grouping with at most two decimals. The weigh-in
   lines add "committee" after a committee name that has no such word ("the Appropriations
   committee").

## Consequence

Every bill page panel cites its source the same way, Congress pages no longer name a state
legislature, and no adapter slug reaches a reader. The plain summary label (`bill-summary`) still
says "the Legislature's website" on Congress pages, and the text page's version diff and the
after-enactment panel still cite `bill-text`; those files belong to other tasks (follow-up).
