# 0102 Sponsors matched to members (Washington, California, Illinois)

## Context

A sponsor links to a member's page only when `core.bill_sponsors.person_id` is set. In production on 2026-11-24 none of Washington's 28,165 sponsor rows had a person, and California and Illinois had no sponsor rows at all.

- The WSLWS sponsor list gives each sponsor an `Id`, the same id every roll call carries as `MemberId` and the roster stores in `core.person_source_ids`. The parser kept only the short name ("Gildon", "C. Wilson"), and nothing matched a name to a person.
- WSLWS lists some sponsors twice. Each copy became a row: 572 Washington bills have one.
- The Open States reader never read `os.opencivicdata_billsponsorship` (decision 0004, item 12), so Open States states had no sponsors. The dump has them, most with an Open States person id.

## Decision

- `SponsorSnap` gains `source_member_id`, `ocd_person_id`, and `chamber_id`. The WSLWS parser fills the member Id and the chamber (from `Agency`). The Open States reader reads the sponsorships: the `primary` flag makes a primary sponsor, and every other classification (California's coauthor and principal coauthor, an Illinois chief sponsor in the second chamber) is a cosponsor. The dump has no sponsor order, so primaries come first, then by name.
- The committer finds each sponsor's person in this order: the snapshot's own person id; the source's member id through `core.person_source_ids`; the Open States person id through `core.people.ocd_person_id`; or, failing those, a name only one member has. A name matches a member's full name, family name, or initial and family name ("C. Wilson"), among members seated in the sponsor's chamber (or any chamber of the state when the chamber is unknown) during the bill's session. A name two members share matches nobody.
- A stored row with no person that names the same sponsor and kind is linked in place, with no event. A sponsor listed twice is stored once, and stored copies are deleted, quietly.
- A bill that already existed with no sponsors gets its first sponsor list with no events. That list is the source starting to publish sponsors, not news. A new bill still announces its sponsors, as before.
- On an unchanged fetch, a stored sponsor with no person is linked when its person can now be found (a member the people import added later), as casts already are. This does not move `changed_at`.
- `python -m kestrel_ingest.pipeline.sponsors <state> ...` links stored rows by name and deletes copies, for rows stored before this change. It writes no events.
- A live run does not read a bill that has not changed upstream, so two passes reach stored bills without a fetch, both with no events and no move of `changed_at`:
  - After the Washington daily roster import, and at the end of every Open States live run, stored sponsors with no person are linked: Open States rows by the sponsorship's person id in the live `os` tables first, then both sources by a unique name (`link_sponsors`). A Washington sponsor whose name two members share waits for its bill's next fetch, which links it by member Id, because the member Id is not stored.
  - Once per Open States state, like the version seed of decision 0057, a backfill run gives stored bills that have no sponsor the sponsors the live `os` tables list (`seed_live_sponsors`, cursor key `sponsors_seeded`). This covers bills a live run wrote before this change, which the dump backfill skips.

## Consequence

- The new snapshot fields change the content hash once for every Washington and Open States bill. The next fetch of each bill rewrites it (`changed_at` moves), and sponsor writes along the way are quiet, as above.
- Production needs three steps after the merge, run on the worker, never from a laptop:
  1. `python -m kestrel_ingest.pipeline.sponsors wa`. A read-only dry run on 2026-11-24 matched 27,030 of 28,165 rows. The ambiguous rest are linked by member Id when each bill is next fetched.
  2. An Open States backfill re-run for California and Illinois (`openstates/backfill.py --state ca` and `--state il`), which loads their sponsors as backfill runs (no events). Bills a live run wrote, which the backfill skips, get theirs from the sponsor seed on each state's next live run; other Open States states get theirs the same way.
  3. A check that `core.bill_sponsors` rows for the three states have `person_id` set.
- An Open States sponsor whose name the scraper could not match, and that no member's name matches uniquely, stays unlinked and shows as plain text, as before.
