# 0636 Detail pages alternate paper and white bands

- Date: 2026-12-07
- Task: K-609

## Context

Design spec section 4, "Bands and spacing", says a page is a stack of sections and alternates paper
and white with no borders. Measured in production on 2026-12-06, only the dashboards did this: the
bill, vote, person, committee, executive order, and law detail pages kept old one-off bands
(`.bill-band`, `.vote-band`, `.detail-band`) or a single paper column, so several pages ran two
whites or two papers together, and the person and committee pages had no white band at all. The
one-off rules also gave each page its own spacing, which is how the pages drifted apart.

## Decision

1. **One band stack.** `.bands` is a detail page's body after its head. Its direct children are the
   page's sections in order. Every child gets `margin: 0` and `padding: var(--section-gap) 0`; the
   first child's top padding is 40 px, and a paper last child has no bottom padding. Odd children
   stay paper (no background); even children paint `var(--raised)` with the dashboards' sideways
   border image (`border-image: linear-gradient(var(--raised) 0 0) fill 0 / 0 / 0 100vmax`,
   decision 0472). Colors follow `:nth-child`, so a section that does not render shifts them and two
   whites or two papers never touch.
2. **Only sections are children.** A source line, pager, or note moves inside the section it
   belongs to. A side column (`.aside-layout`, `.pp-cols`) is one child that holds a section and its
   aside. A section that sat under an aside becomes its own child and keeps the main column's width
   through `.band-main`; the band still paints the window's full width.
3. **No white on white.** Inside an even child, white cards (`.box`, `.box.pad`, `.rep-card`, the
   people filters, the alert card, a fiscal card) lose their fill and keep their `var(--line)` rule.
   A sticky first table column takes `var(--raised)` on a white child, as the dashboards do. On a
   paper child, white cards stay white.
4. **Pages.** The bill page stacks its two aside columns, Votes, then Bill text, the fiscal note, and
   Who signed in; the vote page starts with the result; the person page puts Bills sponsored beside
   its aside and the voting record on a band; the committee page does the same with Members in the
   chamber; the executive order and law pages put their summary card first and the code or text on
   the next band. The dashboards keep their own `.dash-bands`.
5. **Skeletons follow.** The `bill`, `vote`, `person`, `committee`, and `order` shapes and a new
   `law` shape draw the same `.bands` stack and child count as their pages (decision 0464), so the
   colors do not jump when the page arrives.

## Consequence

All three old band classes are gone. Detail pages share one spacing and one band rule, and a page
whose data drops a section keeps alternating. The tests check each page and skeleton for a `.bands`
stack of sections, the stylesheet for the raised border image and transparent cards on white, and
the skeletons for the pages' counts.
