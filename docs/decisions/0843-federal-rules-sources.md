# 0843 Federal rules: the Federal Register and the CFR

- Date: 2026-12-22
- Task: K-942. Builds on decision 0839 (the rules schema and Washington's sources), 0071 (the
  Federal Register API client), 0602 (the U.S. Code), and 0613 (statute fetching).

## Context

Lobbyists also follow federal rulemaking. K-938 built `core.rule_*`, `core.agencies`,
`core.rulemakings`, and `core.rule_events` for every jurisdiction but loaded only Washington's
WAC and State Register. The federal sources are free and keyless:

- `https://www.federalregister.gov/api/v1/documents.json` lists documents by publication date.
  Its types are RULE, PRORULE, and NOTICE; a single query stops at 10,000 results, so the
  loader walks date windows. The API returns no authority line, only the document URL and (in
  the extra `full_text_xml_url` field) the full-text XML whose `<AUTH>` elements hold authority
  citations.
- eCFR bulk XML through `https://www.govinfo.gov/bulkdata/json/ECFR` (sent
  `Accept: application/json`): the root lists one folder per CFR title with a last-modified
  time; a folder JSON names the title's XML. Only changed titles are fetched. ecfr.gov's
  full-text API is not used because its robots.txt disallows it.

K-938's tables could not hold a Federal Register filing's RINs, dockets, action line, comment
URL, or more than one agency, so revision `k942_federal_rules` (after `k938_rules`) adds them.

## Decision

### Schema (Alembic `k942_federal_rules`)

- `core.rule_filings` adds `action text`, `comment_url text`,
  `regulation_id_numbers text[] not null default '{}'`, and
  `docket_ids text[] not null default '{}'`, with GIN indexes on the two arrays.
- `core.rule_filing_agencies` holds every agency a document names, in source order
  (`filing_id`, `agency_id`, `ordinal`); `rule_filings.agency_id` is the lead agency.
- A CFR filing's `cfr_references` are `rule_filing_sections` rows with `code = 'cfr'`, cite
  `<title> CFR part <part>` (or `ch. <chapter>`), action `amends` for a rule document and
  `mentions` for a notice or withdrawal.
- A CFR title's authority lives on its part's `<AUTH>` element, so `rule_statute_refs` stores
  it once on the structural node (`3 CFR part 100`) instead of repeating it on every one of
  the 227,308 sections. U.S.C. cites match `core.statute_nodes.cite`; Public Law cites are
  kept as `Public Law <congress>-<number>` cites (there is no bill link on a code node).
- **Migration lock (review finding 16).** `k942_federal_rules` directly follows
  `k938_rules`, which creates `core.rule_filings` empty, and no loader or writer runs between
  migrations; the expected initial row count is zero. Measured on the local Postgres 17 at
  that count, the `ALTER TABLE ADD COLUMN` took 0.57 ms and the two GIN index builds took
  0.28 ms and 0.13 ms inside the one transaction (well under the 10 s `lock_timeout`). Splitting
  the column additions from `CREATE INDEX CONCURRENTLY` adds migration steps and an
  out-of-transaction build for no reader-blocking benefit, so the migration stays one revision.

### The Federal Register (`us-fr`)

- **Window and types.** Query RULE, PRORULE, and NOTICE together for a publication-date window
  (inclusive `gte`/`lte`), `per_page=1000`, oldest first. A query whose count reaches 10,000
  is split in half until each window is below the cap, then its `next_page_url` pages are
  read. Every response is stored raw before parsing. A live run reads the last 7 days; a
  backfill starts at 2023-01-03 (the 118th Congress); `--since` takes a year (January 1) or an
  ISO date.
- **Rule-related NOTICE.** A NOTICE is kept only when its action or title names a correction,
  withdrawal, comment-period extension or reopening, hearing, proposed rule/rulemaking, and it
  carries a RIN or a CFR reference. A NOTICE without either is skipped, so the API's flood of
  exchange, collection, and settlement notices is not stored.
- **Fields and kind.** Each document keeps the listed API fields plus `full_text_xml_url`.
  `type` -> `source_kind`; kind is: proposed for PRORULE (supplemental if the action/title says
  supplemental), final for RULE (emergency if it says emergency), withdrawal whenever the
  action/title withdraws, notice for a kept NOTICE, else other. `publication_date` is stored
  as both `filed_on` and `published_on` (the Register has no separate filed date);
  `abstract` is `summary`.
- **Content hash, full text, and retries.** The content hash covers only the API fields. An
  unchanged listing therefore writes nothing and does not fetch the full-text XML again (rule
  4). A new/changed document fetches its full-text XML before writing; a failed XML fetch or
  parse leaves the filing unwritten or unchanged and logs an error so the next run retries it
  (rules 3, 4). A missing `full_text_xml_url` is an unavailable full text, not a verified empty
  one: it updates listing metadata but preserves the stored authority and bill links until a
  replacement full text is fetched and parsed (its root must be RULE, PRORULE, or NOTICE). A
  verified full text with no `<AUTH>` replaces those links with the empty set. `--force` reads
  the full text again and rebuilds links (a bill or statute stored since can then match)
  without emitting a filing event when nothing changed.
- **Retry cursor.** Incomplete publication windows (a failed listing fetch/page or a failed
  window walk) and the publication dates of documents whose full-text fetch or write failed
  are persisted in `ingest.cursors` under `us-fr`/US and retried on later runs independently of
  the rolling 7-day live interval. A resolved window is removed; a successful idle run writes
  no cursor row.
- **Agencies.** Every agency in `agencies` is upserted into `core.agencies` for the US
  jurisdiction by normalized name, with its parent linked from the API's `parent_id`, and
  linked to the filing in `rule_filing_agencies`. The lead agency is the first sub-agency
  named with its parent in the same document, else the first agency. The agency cache and the
  Federal Register id cache are snapshotted per item and restored when that item rolls back,
  so a retried filing never reuses a rolled-back agency UUID.
- **Rulemakings.** Every kept filing joins a rulemaking: an existing one sharing any RIN, else
  one sharing any docket, else its own; a document that joins two merges them. The key is the
  earliest filing's first RIN, else its first docket, else its document number. Stage comes
  from the newest stage-bearing filing (notice kinds do not replace a proposal's stage); a
  withdrawal makes it withdrawn. The next date comes from the newest filing that has one: a
  final rule's effective date, a proposal's comment deadline, an emergency rule's expiry, or a
  rule-related notice's comment deadline/effective date. Thus a correction, a withdrawal, or
  a reopened/extended comment period moves the rulemaking's next date. When a corrected
  document changes its RINs or dockets, both the previous and new rulemakings are refreshed and
  emptied ones removed; membership is recalculated by connected identifiers so a filing that
  previously joined two groups and no longer does splits them back into their connected
  components.
- **Authority links.** Every `<AUTH>` element in the full-text XML is parsed into canonical
  U.S.C. cites (lists, `et seq.`, ranges expanded, subsections stripped) and Public Laws.
  U.S.C. cites go to `rule_filing_statutes` (`kind = authority`), with `statute_node_id` set
  when `core.statute_nodes` has that US cite. Public Laws go to `rule_filing_bills` (`how =
  session_law`, `cited = Public Law <congress>-<number>`) when one `core.bills` row of that
  Congress has that `session_law_cite` or a became-public-law action; zero or several matches
  link nothing.
- **Events and runs.** A live run emits `filing.published` for a new filing and
  `filing.changed` for changed content; a backfill (`--backfill` or `--since`) and a first run
  before any complete walk emit none (rule 5). A run with no errors records `walk_complete`.
  `--dry-run` reads only listings, counts kept documents needing full text (`would_fetch`),
  skips notices, and writes nothing to `core`.

### The CFR (`us-cfr`)

- **Folders and stamps.** Fetch the root JSON with `Accept: application/json`, parse one
  folder per title (skipping the resources entry), and store a title node's `source_stamp` as
  the root's `formattedLastModifiedTime`. A run fetches a title's folder JSON and XML only
  when that stamp changed (all titles with `--backfill`/`--force`, or titles modified on/after
  `--since`). A weekly live run with no change is one root request. `--dry-run` reads the root
  and counts changed titles.
- **Streaming parse and validation.** `ElementTree.iterparse` over the XML bytes, clearing
  every completed element, keeps peak RSS around 235 MB for all 49 titles (Title 40 is 154 MB);
  the payload is stored raw first (rule 3). The bulk XML splits a long title into volumes, each
  with its own DIV1 TITLE; all volumes become the one title node, and repeated parts/structural
  nodes and repeated section cites keep their first appearance. Before any change is written,
  the complete XML is validated in one streaming pass: root `DLPSTEXTCLASS`, a matching
  `<IDNO TYPE="title">` and DIV1 volume NODE, an `ECFRBRWS` body, and at least one section. A
  well-formed error page, wrong title, or empty title is rejected without reconciling removals
  or saving the title stamp. The write pass runs only after validation succeeds, and a title whose
  new section list is missing more than `max(3, 25%)` of its live sections is refused.
- **Nodes.** Title is `<n> CFR`. DIV2-DIV7 structural elements (subtitle, chapter,
  subchapter, part, subpart, subject group) are stored at level `chapter` (the schema's three
  levels) with hierarchical cites; a part is `<n> CFR part <N>`, matching a Register
  reference. DIV8 SECTION is level `section`, cite `<n> CFR <section number>` (for example
  `3 CFR 100.1` or a range `3 CFR 102.104-102.109`); headings strip their `§` / `PART` /
  `CHAPTER` prefixes. DIV9 appendices are not stored. `official_url` is the ecfr.gov path
  (title/chapter/part/section); `source_url` is the bulk XML URL.
- **Texts and removals.** Each section writes `rule_texts` as of today in America/New_York
  (the US zone), with the XML paragraphs as body and CITA/NOTE elements as history; the same
  hash writes nothing. When a changed title is read completely and validated, stored structural
  nodes and sections under it that no longer appear (including a whole removed part) are marked
  removed (`removed_at`), their current `rule_statute_refs` rows are deleted so reverse statute
  lookups cannot return a removed node, and the title/part/section counts are recomputed. A
  failed title fetch or parse leaves the title stamp unset so it is retried.
- **Authority.** AUTH elements on structural nodes are parsed with the same authority parser
  into `rule_statute_refs` on that node; section refs are found by walking `parent_cite`.
- **Events and runs.** A live run emits `section.added` for a new section in an already-stored
  title and `section.changed` when a section's text hash changes; backfills, `--since`
  filtered reads, and first runs emit none. `--backfill`/`--since`/`--dry-run` behave as on
  the Register; a complete unfiltered run records `walk_complete`.

### Schedule

Crontab lines are added commented out until the first backfills run by hand, like K-938: the
Register at 14:07 UTC Monday-Friday (09:07 EST / 10:07 EDT, after publication) and the CFR
weekly Saturday at 10:23 UTC, each under its own lock. One request per second per host via
`PoliteClient`.

### Backfill estimates (measured 2026-12-22)

**Federal Register since the 118th Congress (2023-01-03 to 2026-12-22):** 18,728 RULE and
PRORULE documents (11,582 rules, 7,146 proposed rules) plus about 14 rule-related NOTICE
documents estimated from a 4-month sample (1 of 6,142 notices, one in the 2026 window), about
18,740 kept documents. Listings cover about 106,900
documents including skipped notices: about 167 MB of JSON (1.55 KB/document average) and
about 150-200 list requests (pages plus the ~60 extra probes while splitting windows below
10,000). Full-text XML is fetched once per kept document: 9 recorded texts average 90.8 KB
(median 38.6 KB, range 4.6 KB to 464 KB), so about 1.7 GB stored raw, about 1.9 GB raw in R2
including listings. Full-text plus listing requests are about 18,900 at 1 request/second:
about 5.25 hours of paced waiting, plus parsing and writes, so allow about 6 hours on one
runner. The database rows (18,700 filings, ~80,000 authority rows, ~56,000 CFR-reference
rows, rulemakings, agencies) add roughly 150 MB.

**Full CFR:** 49 title XML files, 824,084,344 bytes (824 MB) in all; 99 requests (1 root, 49
folder JSON, 49 XML), about 1.7 minutes of 1 request/second pacing plus download time.
Parsing all 49 titles took 14 s and peaked at 235 MB RSS on the archbox; they contain 227,308
unique sections (227,315 DIV8 elements, 7 duplicate cites skipped), 42,923 structural nodes
(49 titles and 42,874 chapter/part/etc.), 59,459 authority references (56,906 U.S.C., 2,553
Public Law), and 592 MB of text (572.6 MB body, 10.5 MB history, 8.8 MB titles). Title 11 (587
sections, 1.67 MB XML) loaded in 2.0 s and grew the database by 3.3 MB; scaled to 227,308
sections that is about 1.3 GB stored in Postgres and about 13 minutes of parsing/writes, so a
full backfill is roughly 15-20 minutes and 824 MB raw in R2 plus ~1.3 GB in the database.

## Consequences

- Federal rulemakings and filings are stored with agencies, parents, RIN/docket grouping,
  next dates, CFR references, and authority/Public Law links; no web page or alert reads them
  yet.
- CFR authority is part-level, not repeated per section; Public Laws cited in a CFR part are
  stored as statute-cite strings but cannot link to a bill because `rule_statute_refs` has no
  bill column — a later task can add that if a page needs it.
- Postgres growth for the full CFR (~1.3 GB) is mostly `rule_texts` and its full-text index;
  the raw XML remains in R2 for re-parsing without a crawl.
- A Register document's full text is treated as immutable (the API exposes no per-document
  modification stamp); corrections arrive as new Register documents. `--force` rereads stored
  full texts when parser or link code changes.
