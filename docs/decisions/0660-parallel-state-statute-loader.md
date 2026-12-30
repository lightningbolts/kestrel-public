# 0660 A parallel multi-state statute loader, and the West Virginia Code

- Date: 2026-12-08
- Task: K-651. Builds on K-168 and decision 0599 (the RCW), K-561 and decisions 0602 and 0610
  (the U.S. Code and links), decision 0613 (statute ingest speed), decision 0615 (linear links
  and per-batch commits), decision 0365 (keep-alive and gzip), decision 0369 (free sources are
  approved in advance), and decision 0327 (`HOST_RATES`).

## Context

Kestrel reads two codes, the Revised Code of Washington and the United States Code. Adding a
third meant copying the RCW walk or the U.S. Code walk again, and the shared
`/tmp/kestrel-statutes.lock` made two state crawls take turns even when they read different
hosts. The owner wants every state's code, and adding one must touch only its adapter, fixtures,
and test.

The site must also browse a state code without a new hard-coded branch per state. Washington and
the U.S. Code output must stay byte for byte what it is.

## Source survey: the West Virginia Code (2026-12-08)

| Host | What it serves | robots.txt | Used |
| --- | --- | --- | --- |
| `code.wvlegislature.gov/sitemap.xml` | Every chapter, article, and section URL with a `lastmod` | `User-agent: *` disallows `/wp-admin/` and allows `/wp-admin/admin-ajax.php` | Yes, the plan and the chapter stamp |
| `code.wvlegislature.gov/<chapter>/` | The chapter heading and the article list | allowed | Yes |
| `code.wvlegislature.gov/wp-admin/admin-ajax.php` | `action=get_articles` (headings) and `action=get_all_sections` (one article's sections and text) | explicitly allowed | Yes |
| `code.wvlegislature.gov/<n>-<a>-<s>/` | The official section page | allowed | Linked, never read for text |

The code is the Legislature's publication of the West Virginia Code; the statute text is public
law. Kestrel stores the section text and headings only, not any publisher's annotations or notes.
No key is needed, the default 1 request per second applies, and decision 0369 approves the source
in advance.

## Decision

1. **An adapter per jurisdiction** (`statutes/states/`). A module defines one `CODE` object with
   the jurisdiction id, abbreviation, code name, short name, cite prefixes, time zone, home URL,
   source, and hosts. It implements `plan(client)` (the units to fetch), `parse(unit, payload)`
   (tree nodes and sections), `cites_in_text`, `reference_cites`, and `path_slug`. The package
   imports every module in `states/`, so registration is automatic. A fetch unit names its method
   and body when the source loads text by POST; the West Virginia adapter uses that for the two
   `admin-ajax.php` actions.
2. **Fetch in parallel across hosts, not above a host's rate** (`statutes/parallel.py`). One
   thread drains each host in order and the hosts run together (or `--hosts-parallel` at a time).
   Every fetch still goes through `PoliteClient`, so keep-alive, gzip, robots.txt, `HOST_RATES`,
   `Crawl-delay`, and the shared cross-process pacing are unchanged. A chapter whose sitemap
   `lastmod` matches its stored node stamp is skipped with its articles; a changed chapter is
   read again, and the content hash keeps an unchanged section from writing a row (rule 4).
   Parsing runs in a thread pool off the fetch threads.
3. **One writer queue, `--db-concurrency` jurisdictions at most.** Parsed units go to one queue;
   a semaphore and a per-jurisdiction lock keep at most N jurisdictions inside a write at once
   (default 1). Batches use the existing `upsert_nodes_batch` and `record_statutes_batch` and
   commit per batch (decisions 0613 and 0615). Raw payloads still reach R2 and
   `ingest.raw_objects` before parsing (rule 3).
4. **Links for every state.** `store.refresh_links` now dispatches a registered state to a
   keyset-batched pass that reads each live bill section's `amends_cite` and the adapter's
   `cites_in_text`, and writes `core.statute_bill_links` as a set difference. The daily `links`
   command includes every registered state. Cross-references use the adapter's
   `reference_cites`.
5. **CLI.** `python -m kestrel_ingest.statutes states [--only wv,or] [--hosts-parallel N]
   [--db-concurrency 1] [--fetch-only] [--load-only] [--offline] [--force]`, with one lock file
   per jurisdiction (`/tmp/kestrel-statutes-<abbr>.lock`, directory overridable with
   `KESTREL_STATUTES_LOCK_DIR`) and one `ingest.runs` row per jurisdiction.
6. **Web registry.** `apps/web/lib/data/statutes.ts` holds the small generated registry that
   mirrors `statutes/states/` (Washington, the U.S. Code, and now West Virginia). `/law` lists
   each, `/law/wv` and its part and section pages work through the same tree and activity tables,
   and bill pages link the stored cites. The West Virginia slug is `WV-1-1-1`; the stored cite is
   `W. Va. Code § 1-1-1`. Washington and the U.S. Code paths and output do not change.
7. **Fixtures.** The real sitemap slice, chapter page, article list, and one article's section
   answer are committed under `services/ingest/tests/fixtures/k651_wv/`. No test calls the live
   site (rule 14).

## Consequences

- A state is added by one module, one fixture directory, one test, and one web registry entry.
- Hosts no longer wait on each other: West Virginia (one host) and every future state can be
  fetched in the same overnight window, while each host keeps its own 1 request per second.
- The writer queue is the only place that writes parsed statutes, so a Small compute instance
  never has more than `--db-concurrency` jurisdictions writing and its disk IO burst budget is
  respected.
- A re-run of an unchanged West Virginia chapter costs the sitemap plus that chapter's stamps,
  not the whole code; a changed chapter costs its chapter page, its article list, and its
  articles.
- The web registry is a committed map rather than a table, so it adds no migration and no write
  path to the web app (rule 2). A future task may replace it with `core.statute_codes` if the
  list grows past a handful of codes.
