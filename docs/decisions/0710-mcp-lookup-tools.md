# 0710 Four precise MCP lookup tools

Date: 2026-12-10

Task: K-734. Builds on decisions 0157, 0262, 0687, 0703, and 0705.

## Context

The MCP server has eighteen read-only tools. Seven cover bills and votes; nine cover people,
committees, hearings, dashboards, trends, districts, and saved answers; two cover Team and Firm
workspace insights. An assistant can find and read a record, but it cannot ask the database a
precise question: "which housing bills in WA and OR passed one chamber and have not moved since
March", "how many died in committee by party", "where did these two members disagree", or "which
lobbying filings name this bill". Answering those from the existing tools means paging records in
the model and counting them there, which is slow and wrong.

The approved assistant plan (2026-12-10, section 5, task 0) adds four tools before the chat ships:
`find_bills`, `count_bills`, `compare_votes`, and `find_lobbying`. MCP clients get them too.

## Decision

1. **Four free tools, appended.** `find_bills`, `count_bills`, `compare_votes`, and
   `find_lobbying` are public-data tools, so every free account gets them under the existing free
   caps. They are appended after the existing tools in `TOOLS`, so main's `tools/list` entries stay
   byte-identical and in order. `LOOKUP_TOOLS` names the four and `BILL_TOOLS` includes them, so
   free users list them. They are not appended to `PUBLIC_TOOLS`: K-730's test treats that list as
   the nine K-730 tools and pins each one's cap description; adding names there would break a pin
   this task is required to leave unchanged. The four are still free and public.

2. **`find_bills` filters in SQL, pages by keyset, and bounds its total.**
   - Filters: `sponsor` (a `person_id` with a live sponsorship), `stage`, `committee`,
     `introduced_from`/`introduced_to`, `last_action_from`/`last_action_to`, `type` (a dashboard
     bill type or a source bill type such as `HB`), up to ten `states`, and an optional word or bill
     number `query`. Dates are legislative dates (`YYYY-MM-DD`, rule 7).
   - `stage` accepts the stored stages and the plan's wider names. `passed_one_chamber` means
     `passed_origin` or `in_second_chamber`; `passed_both` means `passed_both` or `to_executive`.
     `in_committee` means the stored `in_committee` stage only; `passed_committee` is its own
     stored stage and is accepted by that name. No column is invented.
   - A committee match means the committee acted on the bill, held a roll call on it, or sponsored
     it. Those are the three stored links; there is no bill-committee table.
   - Results are up to 50 bills in latest-action order (`last_action_on` nulls last, identifier,
     id). The cursor is those three values, encoded. A row added above the cursor never repeats or
     skips a page row.
   - The reads use `billListWhere` and the `listBills` count-then-sort plan: matches are counted
     first, up to 2,001, and a selective filter sorts only its own matches instead of walking the
     latest-action order index. Appointments stay out unless a search or the appointment type asks
     for them, as on `/bills` (decision 0624).
   - `total` counts matching bills through the same filters but reads at most 10,001 rows. Above
     10,000 it returns 10,000 with `total_capped: true`; it never reads a whole table to make an
     unbounded count exact.

3. **`count_bills` groups the same filters exactly, with a bound where needed.**
   - Groups: `stage` (the ten stored stage values), `state`, `committee`, `sponsor_party`, or
     `month`.
   - A committee grouping counts a bill once for each committee that acted on, voted on, or
     sponsored it, so its groups may add to more than `total_bills`; a bill with no stored
     committee is in "No committee". A sponsor-party grouping uses the first-listed primary
     sponsor's party (lowest ordinal) in the bill's own legislature at introduction, else
     `Unknown`; it never falls back to the sponsor's latest role. A month grouping uses the
     introduction month; a bill with no introduction date is `unknown`.
   - Committee and sponsor-party groups require a bounding filter (states, or an introduced or
     last-action range), because they do a per-bill lookup or role sort. A call without one is a
     tool error that asks for a narrower filter.
   - Stage and state groups whose filters are all facets (states, stages, classifications) read
     `ml.bill_facet_counts`, plus a live count only for legislatures the dashboards job has not
     counted, as `facetCountedBills` does (rule 25). The groups and the total come from one
     statement.
   - Up to 200 groups are returned, with `groups_capped` when more exist. The counts shown are
     exact; the cap is on how many group rows one call sends.

4. **`compare_votes` compares Aye and Nay only.**
   - Two people (`person_id` and `compare_with`) across one session, or one person against their
     party's majority when `compare_with` is absent. The session is required.
   - Only roll calls count. Agreement and disagreement use Aye and Nay; a position that is neither
     (Excused, Absent, Present, Not voting, paired or report signatures) is counted separately in
     `other_positions`, and committee report signatures in `signatures` (rule 9). Committee report
     votes never enter the Aye/Nay comparison.
   - The response carries the shared, compared, agreed, disagreed, eligible, with-party, broke,
     and no-party-majority counts, and lists the disagreements (or the breaks) newest first, up to
     50, each with its `vote_id`. A cast with no party majority (a tied party, or an independent)
     is counted in `no_party_majority`, so `shared` equals the eligible, no-majority, and other
     casts together. The member's party is returned. Every count is computed from the same stored
     casts the list reads, so lowering `limit` never changes a count.

5. **`find_lobbying` reads the stored public filings.**
   - It reads `core.lobby_reports` (Washington PDC L-2 and the federal LD-2 report row each filing
     writes), `core.lda_filings`, and `core.lobby_bill_links`. It does not read
     `core.lda_registrants` or `core.lda_clients`; the client name comes from the report row.
   - Filters: `client` (published name words of at least three characters, or an organization id),
     `filer` (filer or firm name words of at least three characters), `bill_id`, an LDA `issue`
     code, and a period (`period_from`/`period_to`, matched when the filing period overlaps the
     asked window). Name words are escaped, so `\`, `%`, and `_` are literal and the trigram index
     can serve the search.
   - A `bill_id` filter matches only a `via = 'report'` link whose evidence names that very
     filing: a PDC `source_key`, or an LDA filing behind the report through
     `lda_filings.report_id`. A testimony-only link and the organization's other filings for the
     month do not match.
   - It returns up to 50 filings, amounts as filed (compensation, expenses, sub-lobbyist payments,
     and the LD-2 income when present), the filing period, subjects/issues, and the official filing
     link. It selects no testimony evidence and no individual's name from a testimony record
     (rule 11). The `lobbied` text and testimony evidence are deliberately not returned.

6. **Reads go through indexes, and the schema change is one Alembic revision per table.**
   - Six revisions, chained from main's head, so each table's write lock ends when its revision
     commits: `k734_bills_idx` (source bill type), `k734_bill_actions_idx`, `k734_votes_idx`, and
     `k734_bill_sponsors_idx` (a committee's links), `k734_lobby_reports_idx` (newest periods,
     client and filer trigrams, subjects), and `k734_lda_filings_idx` (the filing behind a
     report). `schema.sql` carries the same indexes. There is no `app` schema change, so no
     Drizzle migration. They use plain `create index` with 15-minute lock and 30-minute statement
     waits (decision 0063 and `k440_web_reads.sql`), not `concurrently`.
   - The stage and introduced-date indexes from the first draft were dropped: a generic plan on
     the seeded database did not use them, and `core.bills` is written all day. The introduced
     range is written on the existing `bills_list_introduced` expression.
   - Each kept index's generic plan was checked with
     `set plan_cache_mode = force_generic_plan; prepare ...; explain (analyze, buffers) execute ...`
     on the seeded database. **Those plans are seed-sized evidence, not production proof**; the
     supervisor re-checks them on production. The plans are in `docs/tasks/K-734.md`.

7. **Errors and copy.** Bad arguments are tool errors, not exceptions. Unknown ids answer
   "No person has that id." or "No session has that id." New tool titles and descriptions are
   placeholders marked `// COPY: Neon`; Neon writes the final prose.

## Consequence

- MCP clients and the assistant can filter, count, compare, and read lobbying in the database
  instead of paging and counting in the model.
- The four names, fields, and cursor are part of the public tool contract: add, never rename.
- The free caps bound the new reads like every other free tool. A total is capped at 10,000 so a
  question cannot turn into a whole-table count; grouped counts are exact but capped at 200 groups
  a call.
- `get_ai_answers`, the prompts, and the existing MCP responses are unchanged. The only existing
  test changed is K-732's tool-list pin, which filtered out only its own insight tools; it now
  leaves out any tool main did not have, which is what its comment already said.
