# 0347 Kentucky bill pages withdrawn before they had a title

- Date: 2026-11-29
- Task: K-269. Follows decisions 0157 (Kentucky fixtures) and 0238 (the Kentucky Legislative Record adapter).

## Context

`ky-lrc` had no `succeeded` run in the 7 days before 2026-11-29. Every run ended `partial` with the same 30 errors, `no Title row`, for 20 House and 10 Senate bills of the 2026 Regular Session (HB 15, HB 37, SB 42 and others). They were not prefiled 2027 bills. The 2027 lists are still 404 (decision 0318).

All 30 pages, recorded on 2026-11-29, have one layout. The bill heading is followed by a Last Action of `MM/DD/YY: WITHDRAWN`, a Bill Request Number and the sponsors. They have no Title row, summary, index headings, documents or vote link, and no action table. These bills were withdrawn before they had a title.

Production already holds all 30 from Open States. Each has the title `Withdrawn.` and one action: the Last Action text verbatim (`01/14/26: WITHDRAWN`), dated that day, in the origin chamber, classed `withdrawal`. Its sponsors come from the page.

## Decision

- A bill page with no Title row is read only when it has no action table and its Last Action is exactly `MM/DD/YY: WITHDRAWN`. Its title is `Withdrawn.`, the title Open States gives these bills. `core.bills.title` cannot be null, and the page has no other title to use. Its one action is the Last Action text, dated by its date. The chamber is the one the bill is in, as for every other Kentucky action.
- The action rule for `withdrawal` also matches the dated form `MM/DD/YY: WITHDRAWN`.
- Any other page without a Title row still raises `ShapeChanged`: another Last Action, no Last Action, or an action table. Nothing is guessed.
- The Bill Request Number is not stored. No column holds it, and Open States does not keep it either.

## Consequence

The 30 bills parse and the runs can end `succeeded`. The fast adapter writes the same title, action hash and sponsors that Open States wrote, so the takeover writes no event for them. Because it is not a backfill, it would otherwise write events (rule 5). If the Record later gives one of these bills a title or an action table, the page parses the normal way.
