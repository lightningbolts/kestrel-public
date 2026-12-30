# 1000. Statutes is a page of its own

- **Date:** 2026-12-28
- **Task:** K-1232

## Context

Bills, votes, hearings, orders, rules and lobbying each have a page with a search, filters and a list. Statutes was a table on the Law page, so the menu's Statutes link landed partway down another page. The owner asked for it to be laid out as Rules is, and chose what it lists: the codes, then the newest bills that change the law.

## Decision

- `/statutes` lists every loaded code, then the newest bills that change any of them, 50 at a time. Its filters are the legislature (with All legislatures) and, for one legislature, the session.
- The list across legislatures walks `core.bills` from the newest and keeps bills on their code's stored list (`core.statute_code_bills`). It needs no new table: on production it read 229 bills for a page, in 0.19 seconds with nothing cached. It shows no total, because counting would read every listed bill. One legislature's list shows its total.
- `/law` stays the overview. Its statute search moved to `/statutes`, and `/law?q=` redirects there. `/law#statutes` still lands on the Statutes card.
- A code's own pages stay at `/law/<state>` with their Treemap, Icicle, Outline and Web views.

## Consequence

Every kind of law has one page with the same layout. Old links keep working.
