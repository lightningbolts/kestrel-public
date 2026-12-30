# 0444 Store Maine citizen-initiated bills

- Date: 2026-12-02
- Task: K-374

## Context

The Maine fast adapter (decisions 0171 and 0353) takes a bill's origin chamber from its paper
type: `HP` is a House paper, `SP` a Senate paper. Any other type raised
`ValueError: LD <n>: paper type ... names no chamber`, and the bill failed alone. A citizen-
initiated bill (Maine Constitution Art. IV pt. 3 s. 18) has paper type `IB`. It is presented by
petition, not filed in a chamber. Two of them failed every run: LD 1149 (item 280097656) in
every live run, and LD 2239 (item 280102063) in the 2026-11-29 backfill. Neither is stored.

The recorded items (`services/ingest/tests/fixtures/k374_me_initiated/initiated.json.gz`) name
no chamber in their own fields (`Introducer` is null, both committee codes are set). Their stamps
do. For both bills the earliest stamp is a House stamp: "Transmitted to the Clerk of the 132nd
Maine Legislature by the Secretary of State ... the Bill was REFERRED to the Committee on ...
Sent for concurrence." The next is a Senate stamp: "REFERRED to the Committee on ... in
concurrence." The House acts first and the Senate concurs, as with a House paper.

## Decision

1. **An `IB` item is a bill.** Its key is the legislature and `LD <n>` (`bill_type` 'LD'), as
   for any LD. Its stamps, governor's action, sponsors and roll calls parse as for any LD.
2. **Its origin is the chamber of its earliest stamp** (stamps ordered by date, then ID, as
   for actions). Both recorded bills get `me-lower`. An `IB` item with no stamp that names a
   chamber yet gets no origin (`origin_chamber_id` null, which `core.bills` allows), and takes
   the chamber once a stamp names one. We chose the stamp over a null origin because the stage
   machine needs an origin to tell the second chamber's passage (`passed_both`) from the
   first's, and the record itself names the chamber that acted first.
3. **Any other unknown paper type still fails that bill** with the same error. Unknown types are
   never mapped to no chamber.
4. **A reread command** (`python -m kestrel_ingest.adapters.me_legislature.reread [--dry-run]
   <item id> ...`) reads bills by item id as a backfill run: rows, no events, no deliveries
   (rule 5). The live runner would otherwise store a bill it could never parse as live, and
   its whole history would alert. It does not read or save the runner's cursor. `--dry-run`
   fetches and parses only and writes nothing.

## Consequence

LD 1149 and LD 2239 are stored once the reread command runs after deploy, and Maine live runs
stop ending `partial` on LD 1149. If a live run reads one of them before the reread command runs
(its retry queue or the out-of-session sweep), that bill is stored as live and its past actions
record events; running the reread right after deploy, under the runner's lock, avoids that.
