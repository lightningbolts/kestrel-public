# 0610 Congress bills link to the U.S. Code sections they change

- Date: 2026-12-05
- Task: K-574. Builds on K-168 and decision 0599 (the RCW links), K-561 and decision 0602 (the
  U.S. Code store and activity), decision 0071 (events belong to bills), and decision 0340 (the
  transaction pooler).

## Context

The law explorer already shows which bills change each RCW section: `core.statute_bill_links` is
rebuilt from Washington bill sections by `statutes/store.refresh_links`, using the text parser's
`amends_cite` and `change_kind`. The U.S. Code loader stores the same nodes, sections, and text for
the federal jurisdiction, but Congress bill sections carry no `amends_cite`, so no U.S. Code
section listed a bill and no Congress bill linked to the code. Production held 224,366 Congress
bill sections; about 86,800 of them (26,500 bills) name a U.S. Code cite in amending language.

## Decision

1. **Parser `statutes/us_links.py`.** `links_in(body)` normalises the PDF text (line-break hyphens,
   curly quotes, dashes, whitespace), then reads only the cite that is the subject of a passive
   amending verb: "is amended", "are each amended", "is further amended", "is repealed", and the
   same forms with "are". It writes the U.S. Code store's cites: `<T> U.S.C. <N>` with the section
   number as printed and subsection parentheses dropped, `<T> U.S.C. ch. <N>`, and `<T> U.S.C.`
   for a whole title. A passing reference ("as defined in section 2 of title 5") is not a change.
2. **A chapter's instructions change its sections.** When the subject is a chapter or title, every
   "in section N" in its amendment instructions is amended too ("Chapter 6 ... in section 603").
   A quoted "§ 613" or "§ 612a" that follows an adding or inserting cue is a new section (`adds`),
   not an amendment of the section it is inserted after.
3. **Rebuild in batches.** `refresh_links` keeps Washington's SQL path unchanged. For the federal
   jurisdiction it reads live bill sections with a keyset cursor on the section id, 500 bodies at
   a time, runs `links_in`, and compares each batch with the stored rows through `unnest` arrays.
   A wanted row that already exists is left alone and a stale row is deleted, so a run with no
   change writes nothing. No temporary table is used, so the job runs on the transaction pooler
   (decision 0340). Links whose version is no longer live are removed before the batches start.
4. **The daily job.** `python -m kestrel_ingest.statutes links` now rebuilds Washington and the
   U.S. Code, then `refresh_activity` for every jurisdiction. The activity rollup already counts a
   chapter's and a title's bills from the links' parent cites; no new table or migration is needed.
5. **Web.** `SECTION_STATUTES_SQL` returns each link's cite, kind, and code abbreviation; TypeScript
   builds the address with `statutePath`, so the RCW keeps `/law/wa/RCW-49.46.020` and the U.S.
   Code gets `/law/us/42%20U.S.C.%201983`. `statuteBills` matches a chapter's or title's bills
   through the stored tree as well as the RCW's dotted prefixes, so a U.S. Code chapter lists the
   bills changing any section under it. The Congress bill page lists the U.S. Code sections its
   latest version changes, with `KIND_LABELS`, and links each to its law page.

## Consequence

- The next daily `statutes links` run reads every Congress section body once in batches and fills
  the U.S. Code links; later runs read the same bodies and write only differences. The first run
  takes longer than the current Washington-only rebuild because it reads 224k bodies.
- A Congress bill's text page gains "Amends 42 U.S.C. 1983" above the section, and its bill page
  gains a short list of the code sections the latest version changes. The law pages link back to
  the bill's own `/bills/us/...` page.
- `recodifies` stays unused for the U.S. Code until a task needs the redesignation wording; the
  CHECK already allows it.
