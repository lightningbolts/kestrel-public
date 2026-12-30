# 0691 Relink only the casts a people import can newly match

- Date: 2026-12-09
- Task: K-710
- Builds on: decision 0306 (one legislator matcher, relink after a people import), decision 0334
  (a role whose start is not known), decision 0687 (read-efficiency rules, PR #771), decision 0688
  (normalizer caches, PR #769)

## Context

On 2026-12-09 kestrel.joinclick.co was down for about 9 hours: the production Postgres (Supabase,
Small compute) ran out of disk read budget, and the same reads used 247 of the 250 GB monthly
egress. pg_stat_statements since 2026-11-28 shows the cast-name reads in `pipeline/cast_names.py`
at 71,359 + about 86,000 calls, sending about 180 million rows, mostly from
`legislators.relink_chambers`. K-707 (#769, decision 0688) cut the rows per call, but not the
calls.

A people import (Open States people, retired people, congress-legislators) that added or changed
anyone called `relink_chambers` for all of its chambers, on every live vote dated on or after the
earliest start among the changed people's roles. Every vote there with an unlinked cast was read
and matched again, both chambers, every later date, so a name that never matches was read on
every such import.

## Decision

A cast's match reads only:

1. the members seated in its vote's chamber on its date (`cast_names._MEMBERS`: their names,
   other names, party, seat, district, and the role's `voting` flag for the presiding rule),
   where a role whose start is not known reaches back to the end of the member's earlier role
   (decision 0334); and
2. the vote's own casts (repeats, splits, the people already on it, the vote's counts).

Every stored cast was matched when it was written (`commit.write_vote`) and again whenever an
earlier people import relinked its vote. An import changes input 1 only on the days its changed
people sat, in the import's chambers, as their roles were before the write or are after it. It
does not change input 2. So a vote outside those days gives the same result it gave last time,
which was no link.

- `backfill.roles.replace_roles` takes an optional `seats` list. It receives (chamber, start, end,
  start known) for each of the person's roles in the import's chambers before the write (any
  source), then for each role written. The rows it already reads supply these, at no extra
  statement.
- `legislators.role_spans` turns those roles into `Span`s: start to end, with no lower bound when
  the start is not known and no upper bound for a role still held. This is conservative: it
  covers the whole reach of a role whose start is not known, not only the part that changed.
- Each importer collects the spans of each person it counts as added or changed (where it already
  moved `since`): new roles, changed roles, a changed name, or changed other names. The Open
  States import also adds a span from the import day on, in every chamber, when
  `close_departed` ended a role.
- `relink_chambers(..., spans=...)` relinks casts only on the live votes in those spans, joined
  per chamber and cut at `since`. No span means nothing changed, so no statement is sent. One
  statement reads the votes of every span through `votes_chamber_date`, and the casts are read
  as before.

These cases keep the old full relink:

- **Sponsors.** `link_bill_sponsors` also links a sponsor named as a body to the jurisdiction's
  committee. No other job does this for a stored bill: the committees import relinks actions
  and committee votes, not sponsors. So the people import's relink is how a sponsor finds a
  committee added after its bill was written. Narrowing it to the changed people's sessions
  would leave some of those unlinked, and that would not give the same links. Sponsors are
  relinked from `since` across the jurisdiction as before.
- **The Washington roster** (`wa_wslws.roster.load_roster`). Its writes do not report what they
  change, and `link_casts` links casts by member id on any vote of the biennium, which changes
  who else those votes can take. It relinks the biennium as before.
- **The catch-up** `python -m kestrel_ingest.pipeline.legislators` relinks everything from
  `since` (none), as before.

## Consequence

- An import's cast relink reads only the votes in the chambers and on the days its changed
  members sat, from `since` on. An import that changed no one reads nothing, as before. A new
  member in one chamber no longer reads the other chamber's votes. A changed member's dates no
  longer pull in every later vote.
- `services/ingest/tests/test_k710_relink_spans.py` holds the narrow relink to the old full one on
  a seeded database for seven kinds of change: a new member; a role cut short, which only the old
  role shows; a rename; a new other name; a start the source did not give; an earlier role
  dropped, so a role whose start is not known reaches back; and a member who left. For each kind,
  it checks the same links and counts, and that no vote is read that the full relink did not
  read. It also counts the statements and rows for one new member in one chamber.
- What the old relink also did by accident, it no longer does for casts outside the spans:
  - catching up casts that a newer matcher (a deploy that adds a rule) would now link;
  - catching up a relink batch that failed in an earlier run;
  - catching up a cast that a people merge unlinked (`commit.merge_people`, when the kept person
    is already on the vote, so the matcher would block it anyway).

  The old relink caught these only when an import happened to change someone, and only from that
  person's earliest role, so nothing relied on it. After a matcher change, run
  `python -m kestrel_ingest.pipeline.legislators` (or `pipeline.cast_names`) for the states it
  affects, as K-225 did.
- The spans start where `since` does, so a role that the import moved later still gets no relink
  before `since`, as before. That gap is older than this change and is left as it was, so the
  links stay identical.
