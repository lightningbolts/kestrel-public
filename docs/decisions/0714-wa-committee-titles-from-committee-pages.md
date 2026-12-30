# 0714 Washington committee titles come from each committee's leg.wa.gov page

## Context

A production check on 2026-12-10 (K-742, decision 0713) found that Washington's 835 committee seats
in `core.committee_members` (34 committees, sessions 2025-2026 and 2027-2028) were all `member`. Every
other jurisdiction records chairs. So "which committee chairs block the most bills" could not be
answered for Washington.

The cause is the sources. WSLWS's `GetActiveCommitteeMembers`, which the roster reads, has no title
field. The roster left titles to committee reports (`wa_wslws.reports`), whose signature lines print
"Goodman, Chair; Simmons, Vice Chair". But the daily run reads a bill's reports only in the 3 days
after a committee report action. Production began on 2026-11-21, after the 2026 session ended, so it
read no report: no `committee_report` vote and no title was ever stored for Washington. The stored raw
payloads hold no title either, so re-normalizing them cannot recover one.

The Legislature publishes each committee's page at
`leg.wa.gov/about-the-legislature/committees/{house-of-representatives|senate}/<acronym>`, with no key.
Its officer table names the Chair, Vice Chair (one per budget on Ways & Means: "Vice Chair,
Operating"), Ranking Minority Member, and Assistant Ranking Minority Member. leg.wa.gov has no
`robots.txt` (404). `app.leg.wa.gov`, which openstates/people scrapes, disallows every path, so we do
not use it.

The same audit over the other jurisdictions compared each openstates/people committee file's titled
seats with production's latest session. They agree, apart from a few people not yet matched (OH 12,
NC 10, CT 6 of 150 to 330 titled seats). The one title we dropped is Illinois's "Republican
Spokesperson" (70 committees), the Illinois name for the ranking minority member, which `seat_role`
mapped to `member`. Minnesota prints one "DFL party lead" the same way.

## Decision

- The daily Washington roster also reads each active committee's leg.wa.gov page (34 requests, 1 per
  second), stores it raw with the roster (rule 3), and parses its officer table with the shared
  `seat_role`. A title's "Last, First" is matched to the committee's seated WSLWS members by last and
  first name, else by a last name only one seated member has. An unmatched title is skipped. The one
  today is the chair of Senate Rules, the Lieutenant Governor, who is not a member of the Legislature
  and has no person row from the members list.
- The matched titles replace the committee's titled rows (`role <> 'member'`) for the roster's
  biennium. The `member` rows stay as WSLWS lists them. A page that cannot be read, or that lists no
  title (a layout change), changes nothing.
- `seat_role` maps a party's spokesperson and a party's lead to `ranking`.
- `python -m kestrel_ingest.adapters.wa_wslws.reports --biennium 2025-26` reads every committee report
  of the biennium once, as a backfill run with no events. It stores the 2025-26 committee report
  votes and the titles printed with their signatures, which the daily run never read.

## Consequence

Washington committees show their chair, vice chairs, and ranking members, refreshed daily, and the
query tool can rank chairs for Washington. The daily roster takes about 34 more seconds. A chair who
leaves mid-biennium loses the title row for the current biennium when the page changes; the committee
reports keep the signature with the title as printed. The 2025-26 report backfill is about 1,900 bills
and a few thousand requests.
