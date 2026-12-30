# 0630 Vote seat totals and long roll calls

- Date: 2026-12-06
- Task: K-602

## Context

The December 6, 2026 full UI/UX pass (`docs/reviews/2026-12-06-full-pass.md`) found that a vote
whose threshold is a majority of the members voting drew "98 / 48 for a majority" beside a sentence
that said "48 ayes were needed, a majority of the 94 members voting" (F5). A U.S. House vote's arc
totalled 433, the members who voted or did not, while the chamber has 435 seats and 2 vacancies,
although the makeup chart already draws the chamber's voting seats with vacancies as dashed dots
(F6; design spec section 6). A Washington amendment vote led with the clerk's code "1769 Dye Pg 4
Ln 33" instead of the amendment it names (F9). A 433-row roll call made the phone page 53,756 px
tall (F10). In dark mode the "Not voting" swatch was nearly invisible (F43). The pass also repeated
audit #14: the majority caption under the makeup chart showed as 7.5 px SVG text, though K-597 had
already moved it to HTML in `SeatChart.tsx`.

## Decision

1. **The centre line follows the threshold.** A vote whose threshold is `majority_voting` reads
   "{needed} needed ({voting} voting)", the same rule and the same number as the sentence above it.
   A majority of the seats shown (`majority_elected`, or `majority_committee` on a committee vote)
   keeps "{needed} for a majority". Any other rule keeps "{needed} for passage". The voting count
   is the casts whose position is aye or nay, as the sentence counts them.
2. **A floor vote's arc is the chamber's voting seats.** The arc takes the chamber's stated seats
   and draws members who did not vote as seat dots and vacancies as dashed dots, as the makeup
   chart does (decision 0263). A committee vote draws only the committee's members and passes no
   chamber count, so it never invents hundreds of vacancies.
3. **An amendment is titled by what it changes.** When the motion kind is `amendment`, a bill is
   named, and the motion reads as a number, a sponsor, and a page, line, or section (Washington's
   "1769 Dye Pg 4 Ln 33"), the title is "Amendment {number} by {sponsor title and name} to {bill}".
   The sponsor title comes from the chamber's member title. A motion that cannot be read stays as
   it came, and the page never says what the amendment would do unless the source says so.
4. **A long roll call folds after 50 members.** Every row stays in the server HTML, so a reader
   without scripts sees every member. With scripts on, CSS hides the rows after the 50th, and a
   native `<details>` disclosure styled as a button says "Show {n} more members", n being the
   rows left under the active filter and search. Search and the filter pills still read every
   member before the first 50 are drawn.
5. **The Not voting swatch keeps a rim.** It gets a 1 px `--line-strong` border in `votes.css`,
   where the vote key lives, so it reads in dark mode without changing the aye or nay swatches.
6. **The majority caption is HTML.** `SeatChart` already draws it in a `<p>` at `--text-small`,
   which the makeup chart and the committee page use. The dead 7.5 px `.seat-center` rule is
   removed, and a test keeps any SVG `<text>` from carrying the caption again.

## Consequence

A vote page's arc and sentence now agree, a chamber's vacancies stay visible on a vote, an
amendment has a title a reader can use, and a phone page folds a long roll call without hiding a
member from search or from a reader without scripts. Committee votes keep their own seat count.
The fold costs no client JavaScript: the browser's own disclosure toggles the rows.
