# 1001. Rule codes have the four views, shaded by register filings

- **Date:** 2026-12-28
- **Task:** K-1233

## Context

A code of statutes can be read as a treemap, icicle, outline, or web, shaded by the bills that change each part. A code of rules had only lists. The owner asked for the same views on rules and chose what shades them: the register filings that change each part.

## Decision

- `core.rule_activity` holds, for every part of a rule code, how many filings add, amend, or repeal it or anything under it. A filing counts once per part however many sections it changes. A filing that only mentions a section is not counted. The row with an empty cite counts the whole code. Every rules run rebuilds its own code's counts when it ends, and `python -m kestrel_ingest.rules counts` rebuilds all of them, for the first fill and for repair.
- The rule pages use the statutes' own view components, told by a `subject` that they draw rules. There is one treemap, icicle, outline, and web in the code, not two.
- Filings have their own shade steps (1 to 4, 5 to 19, 20 to 99, 100 or more). Filings cover years, not one session, so the bill steps would give almost every title the darkest shade.
- A code, title, chapter, part, or subpart opens as an outline and offers the other views. A single section keeps its text and has no views, as it has nothing under it.
- With fewer than 20 filings behind a view, every block has one color, as for bills.
- Until the first count of a code, the page says that its filings have not been counted.

## Consequence

The page's own table, "Filings that change it", also lists filings that only mention a part, so its total can be higher than the count above the views.
