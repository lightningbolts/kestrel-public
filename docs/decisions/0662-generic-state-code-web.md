# 0662 Every loaded state code on the web, with no per-state web change

- Date: 2026-12-08
- Task: K-652. Builds on K-168 and decision 0599 (the RCW), K-561 and decision 0602 (the U.S.
  Code), K-651 and decision 0660 (the state adapter interface and West Virginia), and AGENTS.md
  rules 2, 10, 16, and 25.

## Context

The web held a hard-coded registry of codes (`apps/web/lib/data/statutes.ts`) with a branch per
state: the RCW's `RCW-…` slug, West Virginia's `WV-…` slug and cite regex, and the U.S. Code's
encoded cite. About 40 state adapters are being built in parallel. Each one must add a state
without touching the web, and a state with no stored code must still be a 404 rather than a
mock page.

## Decision

1. **`core.statute_codes` is the web's code list.** One row per stored code: abbreviation (the
   page's `<abbr>`), jurisdiction, name, short name, cite prefix, source adapter, time zone,
   official home URL, page slug prefix, live section count, and the load's finish time. The
   normalizer writes it when a load finishes (rule 2); the web role may select and nothing else.
   Washington and the U.S. Code are seeded in the migration with their current section count.
   The status row is a listing, not a content record: `loaded_at` moves on every clean finish,
   while a run with errors writes no row so a partial read is never advertised as current.
2. **The web merges, it does not copy.** The two built-in codes remain TypeScript constants
   because their pages predate the table and their output must not change. `loadCodes()` reads
   `core.statute_codes` once through the shared cache and merges the rows into `CODES`; every page
   calls it before `codeFor()`. A newly loaded state therefore appears with no web deploy, and an
   abbreviation with no row is still a 404 with no read.
3. **One state path shape.** A state's page is `/law/<abbr>/<SLUG_PREFIX>-<cite tail>`, where the
   loader stores `SLUG_PREFIX` (the abbreviation, upper case) and the cite tail is the stored
   cite's last space-separated term. The page resolves the slug by looking up the stored node
   whose cite ends with that tail, so the web needs no per-state regex. Washington keeps
   `RCW-49.46.020` and the U.S. Code keeps `42%20U.S.C.%201983`, byte for byte.
4. **In-text links come from the references table.** A state section's "Cites" and its in-text
   links read `core.statute_references`, which the loader already fills with each adapter's
   `reference_cites`. The web matches a stored cite in the text (whitespace free) and links it;
   it no longer parses a state's cite form. The RCW keeps its own pattern and its body scan
   (audit 2026-12-06, finding 26).
5. **The hub reads the table.** `/law` lists every code with a positive section count, its count,
   and the time of the load it came from (`loaded_at`). It counts nothing on open (rule 25). A
   code with zero sections has nothing to show and is not listed; its own page still explains
   that Kestrel has not loaded it and links the official site.
6. **West Virginia's branches are gone.** `wv` is an ordinary row: `WV-1-1-1` is the generic
   `<SLUG_PREFIX>-<tail>` path, and its cites come from the stored references.

## Consequences

- A new state adapter is one module, fixtures, a test, and the loader's row. No file under
  `apps/web` changes.
- The web's first law request after a cache window reads one small indexed table; the hub no
  longer runs a per-code tree query.
- Codes outside the two built-ins need a stored `core.statute_codes` row before their pages
  exist. A state whose load failed or has not run is absent, not an empty mock page.
- The built-in constants stay duplicated in the loader's WA/US code rows. Both are fixed, and
  the duplication keeps the two long-standing pages stable while the table path is adopted.
