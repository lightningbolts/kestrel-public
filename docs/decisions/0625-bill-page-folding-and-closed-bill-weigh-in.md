# 0625 The bill page folds its fiscal notes and says when a bill is closed

## Context

The UI/UX audit (December 6, 2026) found the bill page 10,641 px tall on desktop and 15,046 px on
a phone. Every agency note of every OFM fiscal package was expanded in a bordered box, so the
fiscal section alone could hold dozens of tables. The box broke design spec section 4, which keeps
a box only around bill text. The same section still used middle dots and em dashes.

The audit also found "How to weigh in" on an enacted bill saying "No hearing scheduled." and
offering an embed box. A bill that has become law, been vetoed, or died for the session takes no
more testimony, so those actions only mislead.

Separately, "What it does" printed a raw enacting clause ("AN ACT Relating to …;") when the bill
had no summary, and an Ohio bill printed about 60 section numbers before its purpose. The stored
description and the stored text-match score are both useful, but neither should lead the page with
internal detail.

## Decision

- Fiscal notes show the newest package first with its totals table. Each agency note folds under a
  line that names the agency, and every older package folds under a line that names the package.
  No box, no middle dot, no em dash. A note whose figures could not be read says "We could not read
  this agency's fiscal note into a table; open the PDF to view it." and links the PDF.
- A bill whose stage is enacted, vetoed, or dead replaces the weigh-in box's contents with one
  sentence and hides the sign-up, comment, and embed actions. An enacted bill names the date and,
  when an action in its history carries one, the session-law citation ("Chapter 260, 2026 Laws").
- "What it does" strips a leading "AN ACT Relating to" and a trailing semicolon. An Ohio-style
  "To amend sections <list> of the <code> to <purpose>" leads with the purpose and folds the list
  under "Amends N sections of the <code>". A description that only repeats the title is hidden.
- The hearings table drops its Status column when no row has a status and names its agenda column
  "Type".
- One roll call on the bill page draws the seat arc; the rest keep the tally bar and party table.
  The keyboard help is screen-reader text tied to the chart with `aria-describedby`. The link to
  the vote page says "Open the full vote". The majority line is HTML at `--text-small`.
- The tally keeps "Not voting" and names the reasons in parentheses ("Not voting 2 (Excused 2)").
  A cast whose party no member matched reads "Party not on file", never "Not matched".
- The vote page's H1 is the bill ("HB 2114, Defective license plates"); the motion is the lede.
- Timeline axis ticks that would overlap are dropped, each year sits on its own line under its
  month, stage labels stack with room, and a count bubble has an accessible label and a legend.
- **W15:** the percentage is a stored score from `core.related_bills` (written by the ML matcher),
  not arithmetic in web code, so the ML job is not changed. When the score is 0.95 or more and the
  two titles share no content word, the label reads "High overlap" instead of "100% shared text":
  the shared text is boilerplate, not the same policy. Lower scores keep their percentage. The rule
  lives in `lib/overlap.ts` and applies everywhere a related bill is labelled: the Related bills
  box on the public and workspace bill pages and the bill connections list.
- Fiscal lines that had an em dash take a colon ("Queued: figures not extracted yet.",
  "Fiscal note: Revised"), so no line reads as a comma splice.

## Consequence

The bill page is a fraction of its former height, and a closed bill no longer offers testimony
links that cannot work. The stored text-match score is unchanged, so the matcher can improve later
without a data migration; until then, the label never overstates a boilerplate match as a shared
policy. A reader who wants an agency's table or an older package opens one disclosure, and the
page still shows each package's source line.
