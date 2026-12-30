# 0267 Casts linked to members by name

## Context

A cast counts toward a member's unity, missed votes, and the legislator score map only when `core.vote_casts.person_id` is set. On 2026-11-27 production had no linked casts at all for Alaska, Alabama, and Arizona since 2025, and only 55% for New Hampshire, 67% for Oregon and Wyoming, 73% for Nevada, and 78% for Congress. The unlinked casts carry plain member names ("Arthur Orr", "Bjorkman", "Stone, Jeff", "WEBB of Durham", "Graham (R-SC)").

Casts were linked only by an id: the Open States voter id (`core.people.ocd_person_id`), or a fast adapter's member id (`core.person_source_ids`). When a scraper gives no voter id, nothing linked the cast. A name fallback existed only for Washington committee signers (`link_signer_names`), and the Congress parsers matched names only when a vote was first parsed.

## Decision

- One name fallback for every source, `kestrel_ingest.pipeline.cast_names`, runs after the id links. It matches each unlinked cast against the members seated in the vote's chamber on the vote date (`core.person_roles` covering the date; for a joint vote, any chamber of the jurisdiction), with accents and case folded, punctuation dropped, and hyphens and apostrophes joined.
- It tries these forms in order and links only when exactly one member fits the first form that fits anyone:
  1. the whole printed name as a family name ("Van Hollen", "Avila Farias");
  2. full name, ignoring middle initials and suffixes (Jr., Sr., II, III): "Bobby D. Singleton";
  3. "Last, First" is read as "First Last";
  4. a family name alone, when one sitting member has it ("Bjorkman"; "WEBB of Durham" drops the town; "Rep Neron" drops the title);
  5. family name and first initial ("C. Wilson", "Jones, M", "Smith G"; "Mike McLane" for Michael McLane);
  6. the Congress form "Last (P-ST)": the member's party initial and seat state must also fit (state from a senator's seat label or a representative's district code).
  A district in parentheses ("Crane(12)", Idaho) narrows the members to that district's. A nickname in quotes or parentheses is ignored.
- A person is never put twice on one vote. A member two casts on the vote match, or one already linked on it, is linked to neither cast. Linked casts take party and district from the role (`fill_cast_roles`, decision 0053).
- It runs in three places, none of which writes an event (rule 5 is not touched: only `person_id`, `party_at_vote`, and `district_at_vote` change on existing casts):
  - `write_vote`, for every vote any source writes;
  - `relink_casts`, so stored Open States votes are retried on each live run and an unchanged bill fetch (a member the people import adds later is found then);
  - `python -m kestrel_ingest.pipeline.cast_names [--dry-run] [state ...]`, the one-time relink of casts already stored. It reads every vote with an unlinked cast, 500 votes per batch, and commits each batch. It connects as `KESTREL_NORMALIZER_DATABASE_URL` (rule 2) and runs on the worker, never from a laptop.
- Titles such as "Mr. Speaker" and "Madam President", and names of members who are not in `core.people`, stay unlinked.

## Consequence

- A read-only dry run of the matcher against production on 2026-11-27 (unlinked names since 2025 by chamber, matched at the first and last vote date of each name) expects, among others: AK 0% to 95%, AL 0% to 97%, AZ 0% to 97%, NH 55% to 97%, OR 67% to 96%, WY 67% to 95%, ME 87% to 99%, Congress 78% to 99.7%. The full table is in the K-172 pull request.
- After the merge, production needs one run on the worker: `python -m kestrel_ingest.pipeline.cast_names` (all states), then the dashboard rebuild that reads per-member vote figures.
- What still stays unlinked is mostly members missing from `core.people` (Nevada, Virginia, New Jersey, Montana, North Dakota members of the 2025 sessions who are not in the people import), Georgia's bare upper-case family names that several members share ("JONES", "SMITH"), and presiding-officer titles. Those need the people import to load former members, not more name rules.
- Roll calls with no casts at all are a source question, not a linking one (K-172 pull request): Missouri (K-177, journals) and Florida committee votes (K-178) need new readers; Wisconsin's fast adapter already reads named roll calls (decision 0164) and fills them once it runs in production; Texas passage votes without a record vote and Hawaii Senate floor lines ("Ayes, 25 ... Noes: none") publish no member names.
