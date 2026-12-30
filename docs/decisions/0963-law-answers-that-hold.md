# 0963 A law answer is given twice, and a blank says why

- **Task:** K-1185
- **Date:** 2026-12-26
- **Changes:** decisions 0940 (one call a state, 14 sections chosen by heading, a failed answer dropped without a word) and 0962 (only the version just before is shown).

## Context

The first comparison of energy law read 42 states and left most questions blank: the four questions had answers from 8 to 18 states. Three causes were found in the stored results.

- The section that answers was not sent. Sections were chosen by heading alone. California's headings are numbers and Maryland's are empty, so nothing was sent for either. Oregon's ORS 105.880 ranked 24th for 14 places.
- Answers were dropped without a word when a check failed, so a state looked as if its law had none.
- Some answers were wrong. Texas was given "no protection" for solar from a tax section, though Prop. Code 202.010 limits bans on it.

## Decision

- **Search the text.** The plan gives each question phrases that a statute answering it would print. A GIN index on the first 200,000 characters of `core.statutes.body` finds them. Each question gets its five best sections in turn, then sections under a heading on the topic fill up to 24. A search that times out fails the state, to be tried again; it is never stored as read.
- **Ask once more.** An answer with an unknown key, a section that was not sent, a quote not in it, or no answer at all is asked for again, with what was wrong. Quotes match by words in order; spacing, case and punctuation may differ, and the law's own text is what is stored.
- **Check every answer.** A second call sees each answer's section alone, with the words relied on and not the answer given. Only the same answer both times is kept. A reply that cannot be read fails the state.
- **"No rule" needs the law's words.** The plan marks such answers, and both calls are told that silence never shows one.
- **Blanks say why:** "No matching law found", "No answer in the law read", "Answer not confirmed" (with a link to the section, when there is one) or "Not read yet". Stored in `app.topic_law_states.gaps`.
- **Warnings** stand before the map and in the assistant's result, and are stronger on an older comparison.
- The overall view needs an overall place for at least half of the states read.
- `LAW_VERSION` is `l4`. The newest older version with any state read is shown until the new one is ready.

## Consequence

- A state takes up to 3 requests instead of 1, about 128 for 42 states, on the reader's own key. The page says so before it starts. The daily limit stays 300 requests, so about two whole comparisons a day.
- The same model checks itself, so it can make the same mistake twice. The page says this.
- Close calls between two neighboring answers become "Answer not confirmed". A blank with a link is better than a guess.
- The index build stops statute loads, not readers, while the migration runs, and adds an estimated 300 MB.
