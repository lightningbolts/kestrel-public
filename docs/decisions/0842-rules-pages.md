# 0842 Rules pages: the WAC, the Register, and open comment periods

- Date: 2026-12-22
- Task: K-941. Builds on decisions 0839 (the rules schema and Washington's sources) and 0836 (the
  bill page's first visit).

## Context

K-938 loaded the Washington Administrative Code and the Washington State Register into
`core.rule_*` and `core.agencies`, but no page read them. Lobbyists need one place to see open
comment periods soonest first, upcoming rule hearings, new filings, and the code text with the
statutes and bills a rule connects to. The statute and bill pages should link to the same records
without adding a cache lookup to either page's first visit.

## Decision

- **Routes.** `/rules` chooses a jurisdiction and shows its open comment periods (deadline on or
  after today in the jurisdiction's zone, soonest first), upcoming rule hearings, and new filings,
  with `state`, `agency`, `stage`, `title`, and `date` filters in the address (plus `bill` for the
  link from a bill page). `/rules/[state]` lists the code's titles, and `/rules/[state]/[cite]`
  shows a title, chapter, part, or section. A cite slug separates words with hyphens
  (`WAC 16-104-150` is `/rules/wa/WAC-16-104-150`, `3 CFR part 100` is
  `/rules/us/3-CFR-part-100`); a malformed slug is a 404 with no read.
  `/rules/filings/[id]` and `/rules/agencies/[id]` take UUIDs and 404 a junk id with no read.
- **A filing page.** The stage line lists every filing in the rulemaking in date order with the
  source's own dates and Washington kind codes (CR-101 preproposal, CR-102 proposed, CR-103
  final, CR-105 expedited, CR-103E emergency, and so on) with a plain definition. It shows the
  summary, whether comments are open or closed, the link to the agency's own notice for
  commenting, every hearing with its time, place, link, and calendar file, the sections changed,
  authority, and linked bills. Notices and other filings without a rulemaking show their own
  single step.
- **The Pacific date boundary.** Comment and hearing dates are legislative dates. `localDay`
  computes today in the jurisdiction's zone (`America/Los_Angeles` for Washington,
  `America/New_York` for federal filings), and `commentState` treats the deadline day itself as
  open and the next local day as closed. Date-dependent shared-read keys include the
  jurisdiction-local day (`rulesDayKey`), so a cached page cannot cross local midnight; a filing
  page computes its open/closed status at render time from cached date fields. The database's UTC
  date never decides whether a comment period is open.
- **Operative comment periods.** A filing's own deadline counts only when it is the rulemaking's
  operative period: a later filing in the same rulemaking with a deadline supersedes it, a
  withdrawal closes it, and a withdrawn rulemaking has no open period. Listings, filing details,
  and ICS downloads resolve the same rule (`commentOperativeSql` and `resolveCommentPeriods`).
- **Federal rules.** Pages resolve code and register readers by jurisdiction (`wa-wac`/`wa-wsr`,
  `us-cfr`/`us-fr`) and name the right register. Federal kinds use the document's own action text
  instead of Washington's CR codes, and a joint filing appears under every agency in
  `core.rule_filing_agencies` while still counting once. Cite slugs cover CFR titles, structural
  chains, ranges, and sections reversibly, and sections inherit authority and part-level filings
  from their ancestor chain; structural nodes walk `parent_cite`.
- **Calendar files.** `/rules/filings/[id]/ics?kind=comments` writes an all-day deadline event;
  `?kind=hearing&n=1` writes the hearing, timed in UTC when the source posted a time, otherwise
  all-day. The route is public, rate-limited, and 404s a junk or missing id.
- **Lookups.** Every rules page uses one `sharedRead` entry naming the checked inputs, never a
  raw junk value. The statute page reads its Rules section inside its existing `["law", ...]`
  entry, and Washington and the U.S. Code cites resolve before any `law-cite` entry (K-652's
  state-cite lookup stays), leaving the statute page at three lookups. The bill page adds no read
  on first visit: `RulesForBill` renders nothing until it finds a rulemaking, last on the page, and fetches `/rules/api/bill/[id]` after it
  mounts, so the bill page keeps decision 0836's three lookups.
- **Links both ways.** Statute pages show the rule sections and filings that name the statute as
  authority or implementation; bill pages list the filings that name the bill. Global search adds
  two kinds: `rules` (filings and code nodes) and `agencies`. The public navigation's Law group,
  the footer, and the sitemap link `/rules`.
- **Sources.** `wa-wac`, `wa-wsr`, `us-cfr`, and `us-fr` are named in `lib/sources.ts`; every
  panel renders a `SourceLine` with the newest finished read from `ingest.runs`, even when it has
  no rows. A jurisdiction with no `core.rule_codes` row says Kestrel has not loaded its rules yet.
- **Indexes.** Rule-node search uses the indexed `lower(cite)` prefix and the existing simple
  heading tsvector (`rule_nodes_cite`, `rule_nodes_heading`). The filing title filter uses the
  generated `search` vector (`rule_filings_search`), and the new-filings order matches the new
  `rule_filings_filed_order` index on
  `(jurisdiction_id, filed_on DESC NULLS LAST, published_on DESC NULLS LAST, document_number DESC)`,
  added in migration `k941_rules_search` after `k942_federal_rules` with `schema.sql` in step.

## Consequences

- One migration, `k941_rules_search`: it adds `rule_filings_filed_order` so the filing list can
  use an index scan instead of sorting. K-938 and K-942's tables serve every other page. Another
  jurisdiction's code appears once its `rule_codes` row and adapter exist; it uses the federal
  labels until it has its own kind map.
- Rule events still have no alerts or page: rules pages read the current rows, not `rule_events`.
- The bill page's rules section loads after the page; with scripts off it links to `/rules`.
