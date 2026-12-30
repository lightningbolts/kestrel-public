# 0968: A state load that leaves sections blank is not a success

Date: 2026-12-27. Task: K-1191.

## Context

Three state loaders lost text without an error:

- Louisiana: most pages wrap each paragraph in spans, and the parser stopped at the first end tag.
  19,574 of 45,849 sections were stored blank, the abortion ban (La. R.S. 40:1061) among them.
- Nevada: a section's text begins in the paragraph that holds its heading, and that paragraph was
  dropped. 18,864 of 49,696 sections were blank, and the rest lost their opening words. The pages
  are windows-1252 and were read as UTF-8, which lost every quotation mark.
- West Virginia: a blank `<h4>` ended a section, so 843 were blank.

Each run ended as a success, so nothing reported it for nineteen days.

## Decision

- Fix the three parsers. Louisiana's `NOTE:` lines go to the notes, and a chapter's caption is no
  longer taken for its first section's heading.
- Count the sections a load leaves without text, unless the heading says why (repealed, reserved,
  expired and the like). At 20 or more, and over 2% of what the load read, the run records an
  error: it ends as partial, marks nothing removed, and leaves the code's row as it was.
- A reload that puts right text Kestrel stored wrong is a backfill: `--load-only` always, and any
  other load with `--repair`. It writes the text and no `law.changed` event. Marked live, these
  reloads would have told followers that thousands of sections had changed when only our copy had
  (rule 5). D.C.'s first reload showed it: comparing its 11,862 sections with the old text ran past
  the time limit, so nothing was written. That comparison now reads each section once.

## Consequence

Louisiana, Nevada and West Virginia need one reload each, and D.C. needs `--force --repair`. The pages are stored, so
`states --only la,nv,wv --load-only` reads them again with no new fetch. The text that parsed is
still written when the check fires, because a part of a code is better than none.
