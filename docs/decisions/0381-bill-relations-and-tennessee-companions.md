# 0381 Related bills from Open States, and Tennessee sponsors settled through the companion

- Date: 2026-11-30
- Task: K-308. Extends decisions 0004, 0008 and 0379; keeps decisions 0374 and 0377.

## Context

`core.bill_relations (id, bill_id, related_bill_id, related_identifier, kind, source)` had no
rows: nothing wrote it, though the client conflict check (K-62, decision 0158) reads its
`companion` rows. Open States keeps each bill's related bills in `opencivicdata_relatedbill
(identifier, legislative_session, relation_type, bill_id, related_bill_id)`, and neither the
K-03 dump reader nor the live reader (both `openstates/source.read_session`) read it.

Decision 0379 left Tennessee primaries unlinked where the bill and its companion both list a
family name each chamber has, and asked for the companion relation in `core` so a later task
could use the companion's sponsor.

What the sources give (2026-11-30):

- **The stored K-03 dump** (2026-11-public.pgdump, SHA-256 `17a77a9d...2d2c`, public and
  keyless, read again from data.openstates.org because this box holds no R2 credentials) has
  385,152 `opencivicdata_relatedbill` rows: 280,301 `companion`, 88,232 `prior-session`, 16,575
  `replaces` (Massachusetts bills that replace a House or Senate docket, "HD 1129"), and 44
  `related` (Texas, 89th Legislature, 2nd Called Session). No row is `replaced-by`.
- **Tennessee in the dump:** 46,929 bills in 18 sessions (106th to 114th) and 22,826 relations,
  all `companion`, 18,983 with Open States' own `related_bill_id`. Each bill of a pair is its
  own Open States bill, and each lists the other. The sponsors split by General Assembly:
  - 110th to 112th, and the special sessions 111S2, 112S2, 112S3 and 113S1: both bills of a
    pair list the same two primaries (5,336, 5,706 and 5,623 two-primary bills in the 110th to
    112th): the bill's own prime sponsor and the companion's (`lblCompPrimeSponsor`, decision
    0379). Nothing in the rows says which is which.
  - 113th and 114th: every bill lists one primary, its own. Of the 5,814 and 5,196 resolved
    pairs, all but 10 and 18 list different people; those 28 share only a family name (HB 401
    "White" is Mark White, SB 679 "White" is Dawn White).
  So the case decision 0379 feared, a single sponsor on a folded bill that is the companion
  page's, does not occur in the dump: a lone primary is the bill's own, and the origin chamber
  (decision 0374) places it right.
- **A newer Open States bulk file:** the per-session JSON and CSV files at
  open.pluralpolicy.com/data now need an account login. Not needed: the dump settles it.
- **The Tennessee General Assembly** (`wapp.capitol.tn.gov`, `www.capitol.tn.gov`):
  `robots.txt` allows only named search engines and archivers and ends `User-agent: *
  Disallow: /`. Its bill pages are not read (rule 12). Not needed either.
- **Fast adapters:** only Alabama's ALISON adapter (decision 0236) asks its source for a
  related bill: `companionInstrumentNbr` in the `alBills` query, which the parser checks for
  type and then drops. Every recorded ALISON fixture has it null, so its form (spaces, padding)
  is unknown. No other adapter under `adapters/` reads a companion, cross-file, or related-bill
  field; Minnesota's revisor parser reads a companion's number only to skip it inside a bill
  heading ("H.F. No. 4276 4074"). So no fast adapter writes relations yet.

## Decision

- **The snapshot carries related bills.** `BillSnapshot.related_bills` is a tuple of
  `RelatedBillSnap (identifier, kind, session_identifier, bill_type, base_number)`. It is left
  out of the snapshot's JSON when empty, so a source that gives none hashes every bill as before
  and rewrites nothing (rule 4). An Open States bill that has related bills hashes differently
  once, so its next read rewrites it: as a backfill, with no events (rule 5); on a live read,
  with no events either, because nothing else changed and a relation writes none.
- **The Open States reader** (`source.read_session`, so the dump and the live runner alike) reads
  `opencivicdata_relatedbill` for the session's bills. `relation_type` maps to the schema's
  closed set (rule 27): `companion` to `companion`, `replaces` to `replaces`, `replaced-by` to
  `replaced_by`, `prior-session` to `prior_session`, anything else (`related`) to `other`. No
  value is missing from the `CHECK`, so there is no migration. The related bill's
  `legislative_session` gives its numbering session through the state's numbering rule (none
  given: the bill's own), and the identifier is parsed as the reader parses its own bills; an
  identifier it cannot parse, or a session the dump does not hold, keeps only the identifier,
  never a guessed key. A relation two Open States copies of one bill list, or one bill lists
  twice (New York lists each companion twice), is kept once. A relation to another copy of the
  same bill (rule 6) is dropped.
- **The committer writes them** (`commit.write_relations`, rule 2). Each related bill is one
  row with the source's identifier and `source` = the snapshot's source ('openstates'). The
  related bill is linked by identity (rule 6: jurisdiction, numbering session, bill type, base
  number) when it is stored, else `related_bill_id` stays null. A row is the source's own when
  its `source` is the snapshot's; a relation the source stops listing is deleted (the table has
  no `removed_at`, and nothing keeps history of a relation). One link per bill, related bill and
  kind (the table's unique key): a link another source's row holds is not written again.
  - A new bill links the rows of its session that name it and were written before it was
    stored (`link_waiting_relations`, by the identifier without spaces, upper case), so one
    pass of the dump links both bills of a pair.
  - An unchanged bill whose related bill was stored since (another session, or a row that lost
    its link) is linked on its next read: the bill's lookup counts the snapshot's related bills
    that are stored but not linked (decision 0364's one round trip), and only then does the
    committer write.
  - **No event.** The spec's event table has none for a relation, so none is written, live or
    backfill.
- **The companion rule for sponsors** (`legislators.match_sponsors`, `companion_sponsor`,
  `companion_primaries`). On a bill with two or more current primary sponsors (stored linked or
  not), a primary with no chamber of its own (none given, no title) whose name several members
  fit, exactly one of them the own prime sponsor of a companion stored in the other chamber of
  the same session, is the companion's: it links to that member, and counts as known to sit in
  the companion's chamber, so decision 0379 lets the origin chamber decide the other primary.
  The companion's own prime sponsor is a current primary of the companion, linked or linked now
  by the matcher without this rule, who sits in the companion's origin chamber. When the
  companion's sponsors fit two of the bill's primaries, the rule takes neither. Every rule of
  decisions 0374, 0377 and 0379 still holds: a name two people fit links neither unless the
  companion settles it, and no cross-chamber link is stored except the companion's own sponsor.
  A bill with one primary is not touched: the dump shows a lone primary is the bill's own.
- **Where it runs.** The relink (`link_bill_sponsors`, so `python -m
  kestrel_ingest.pipeline.legislators tn`) applies the companion rule, with one companion read per
  session in each batch. The writer (`commit.sponsor_people`) does not: its rows are settled at
  the next relink. Tennessee has no live runner today, and a bill the scraper reads since
  2026-02-18 lists one primary, so the rule only ever settles stored history.
- **Production order, from the Mac session after the deploy:** rerun the K-03 backfill for
  Tennessee from the stored dump (`python -m kestrel_ingest.openstates.backfill --manifest ...
  --state tn`): every Tennessee bill with a companion is rewritten once as a backfill with its
  relations, no events. Then the relink (`python -m kestrel_ingest.pipeline.legislators tn`).
  Other states get their relations as each is next read (their live runs, or a dump rerun).
  No migration, no event, and `changed_at` moves only for bills whose hash changed.

## Consequence

- `core.bill_relations` fills for every state Open States serves, and the conflict check sees
  companions.
- With the fixtures: New York A 2627 writes two rows (companion S 1123, linked; prior-session
  A 8656 of 2021-2022, identifier only), S 1123 three; a second read writes none and keeps the
  row ids. Tennessee HB 7004 and SB 7081 (113S1, both listing "Lamberth" and "Stevens"):
  before, SB 7081 links "Stevens" to John Stevens (decision 0379: Lamberth sits in the House)
  and HB 7004 leaves "Stevens" unlinked; after the relink, HB 7004's "Stevens" is SB 7081's
  sponsor, John Stevens. Sponsor links on the two bills go from 3 of 4 to 4 of 4.
- **Still unlinked in Tennessee:** a pair whose two bills both leave the shared name unlinked
  ("Johnson" and "Powers" on both copies): neither companion has its own sponsor linked, so
  nothing settles either. 2,502 two-primary Tennessee bills in the dump name one or two of the
  six family names decision 0379 lists; how many the rule settles is known only after the
  production relink.
- Alabama's companion waits for a recorded non-null `companionInstrumentNbr`.
