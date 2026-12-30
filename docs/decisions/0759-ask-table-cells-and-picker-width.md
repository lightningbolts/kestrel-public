# 0759 Ask table cells and the model picker on narrow screens

## Context

After K-849 went live, Ask answers on a phone broke table cells inside words and wrapped dates onto two lines. The rule that caused it, `overflow-wrap: anywhere` on the answer, is right for prose. At tablet width, the model picker was capped at 40% of the composer minus the send button, so it showed "Your key:...".

## Decision

- Table cells in Ask answers wrap only between words.
- When `numericColumns` is on (only the Ask answer sets it), a body cell of 16 characters or fewer that is not right-aligned gets `md-nowrap` and stays on one line.
- A table wider than the answer scrolls inside its own box, as K-849 set up.
- The composer's footer is a size container. When it is narrower than 640 px, the picker takes its own full-width row above the question, as on a phone (K-795). Wider, the picker keeps its 40% share, which holds the whole label.

## Consequence

Dates, votes and short labels read on one line at every width. A wide table scrolls sideways on a phone instead of breaking words. Markdown elsewhere on the site keeps its markup.
