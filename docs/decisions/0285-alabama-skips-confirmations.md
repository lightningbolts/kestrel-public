# 0285 The Alabama adapter skips instruments that are not bills

## Context

ALISON lists more than bills and resolutions among a session's instruments. On 2026-11-27 every
run of the Alabama adapter (decision 0236) failed on `SCF13` of the 2026 Regular Session. Its
recorded `alBills` response (`tests/fixtures/al_alison`) gives instrument type `CF`, no sponsor, a
person's name as the subject, and a referral to the Senate Committee on Confirmations: it is the
Senate's confirmation of a governor's appointee. The bill number pattern knew only HB, SB, HJR,
SJR, HR and SR, so the parser raised `ShapeChanged` and the whole run stopped, and no Alabama
bill updated. The spec's bill identity rule (section 1, rule 6) covers bills and resolutions and
says nothing about confirmations.

## Decision

- The adapter tracks instrument types `B` (bill) and `R` (resolution) only. Any other type,
  `CF` among them, is skipped before parsing and counted as `skipped_non_bill` in the run's
  counts. It writes no bill, no event and no vote.
- A skipped instrument still keeps its history digests in the cursor, so the change list does
  not name it again until its history moves, and it leaves the backfill's pending list.
- A `B` or `R` instrument whose number does not match the known types still raises
  `ShapeChanged`: that is a real change in the source.

## Consequence

Confirmations are not in Kestrel. If a workspace later wants appointment confirmations, they are
a new record type of their own, not bills. A new non-bill type in ALISON no longer stops the run.
