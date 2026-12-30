# 0418 Read Alabama cosponsors from ALISON

## Context

The district map lists Alabama's chambers under "The source lists only each bill's prime
sponsor" (K-347, 2026-12-01). The ALISON adapter (K-120, decision 0236) asked each `Instrument`
for `sponsor` only, a printed family name ("Boyd"), and stored one primary sponsor per bill.
ALISON's `Instrument` type also serves `sponsorId` (a number) and `cosponsorIds` (a comma list of
member ids, in the source's order) to any reader: 2026RS HB 1 has sponsor 100513 and 14
cosponsors. The public site's own JavaScript asks for neither field. Its `legislativeMembers`
query reads members by id, with `id`, `body` and `fullName`. Its `linxId` field answers "Not
authorized". It filters on `active: true`, but a filter by id also returns members who have left
(Barbara Boyd, Phillip Ensler).

Decisions 0102 and 0111 say how a sponsor is matched to a person and what a missing one means.
Rule 5 says a reload of history writes no events.

## Decision

1. **Fields.** `alBills` asks each instrument for `sponsorId` and `cosponsorIds` too. A new
   `alMembers` query reads `legislativeMembers(where: { id: { in: $ids } })` with `id`, `body`
   and `fullName`: the fields the public site reads, filtered by id rather than `active`, so a
   member who has left still has a name. Each `alBills` batch reads, in one request, the member
   ids the run has not read yet. The response is stored raw before it is parsed (rule 3).
2. **Sponsors.** The prime sponsor keeps ALISON's printed name (`sponsor`), the name stored
   before K-347. A different name would remove the stored row and add a new one. Each cosponsor
   id gives one `cosponsor` row in the source's order (ordinal 1, 2, ...) under the member's full
   name, with the member's chamber. An id repeated, or the prime sponsor's own id, is listed
   once. Every row carries the ALISON member id as `source_member_id`. The committer then
   matches a person by name in that chamber (decision 0102), because no `al-alison` member ids
   are in `core.person_source_ids`.
3. **An unknown id.** A cosponsor id `alMembers` does not return, or returns with an empty name
   (ALISON keeps empty rows for vacant seats), has no name to store. It is counted in the run's
   `cosponsors_unknown` instead of being dropped unseen. A cosponsor with a name but no matched
   person is stored by name with no person, as before (decision 0111).
4. **Shape.** A `sponsorId` that is not a whole number, or a `cosponsorIds` entry that is not a
   member id, stops the run with `ShapeChanged` (decision 0149, section 1, rule 9). The two
   fields are checked only when a response has them. The responses recorded before K-347 asked
   for neither, and a bill without them keeps its one prime sponsor.
5. **Reading a session again.** `python -m kestrel_ingest.adapters.al_alison.live --backfill
   <session>` (an ALISON abbreviation, such as `2026RS`) records the session in the cursor's
   `reload` and starts a `backfill` run whether or not one is due. The run lists the session's
   bills, reads each again and commits it with no events and no deliveries (rule 5). A watched
   session's change digests move with it, so the next live poll sees no change for those bills.
   A session the adapter does not watch is looked up in ALISON's session list. A session ALISON
   does not list is logged as an error and dropped. While `reload` is open, every start is a
   backfill run, so a run stopped for time goes on where it stopped. Bills that still fail after
   three runs go to the live poll's retry list when the session is watched.

## Consequence

- After this merges, the owner runs, on the worker:
  `python -m kestrel_ingest.adapters.al_alison.live --backfill 2026RS`
  (and `2026SS1` the same way). Stored Alabama bills then gain their cosponsors with no alerts.
  Bills read live from then on carry them as well.
- A change ALISON made to a bill since the last live poll is written silently by such a reload.
  Run it out of session, or when the session is quiet. The 2026 sessions have ended.
- One more request per batch of 50 bills (`alMembers`), and only for ids the run has not read.
- The fields are ones the public site does not read. If ALISON stops serving them, the response
  carries a GraphQL error and the run stops with `ShapeChanged`, as for any field.
