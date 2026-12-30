# 0771 Keep committee roll calls off the floor

- Date: 2026-12-14
- Task: K-861

## Context

Section 15 reserves a null vote committee for floor business. The floor list and its index
use that distinction (0399). The December 14 audit found about 55,000 possible exceptions.
Even 8,712 votes already marked as committee motions had no committee link.

Open States often assigns the chamber as the vote organization. Decision 0118 recovered
committees from related entities for actions only. Hawaii kept the voting code in the vote
key, South Dakota printed the committee in the motion, and California used the location to
set the threshold. None of those three writers passed that information to the committee
matcher. The shared writer tried only an earlier linked referral for committee motions on a
bill (0308). That missed votes without a referral, including those on amendments.

## Decision

- Resolve the body in the normalizer for both bill and loose votes. Keep a direct organization
  link. Open States can also identify a committee through the vote's reporting action in the
  same chamber. Ignore a referral destination. In Illinois a committee vote file identifies
  the body type even when the motion is just the committee name.
- Use one SQL predicate at write time, during repair and in the coverage audit. A committee
  majority identifies committee business, including amendments and reconsiderations. For
  chamber records, check the motion kind and wording. Exclude floor votes on conference
  committee reports, Committee of the Whole business, discharge, withdrawal and referral.
  A committee's own recommendation can include a subsequent referral. Respect explicit
  floor locations and the South Dakota full body's own “Do Pass” votes.
- Resolve a printed code or name within the voting chamber. Use the session preference in
  0308. Hawaii supplies the code of each tally, South Dakota the acting body, California
  the pubinfo location, Colorado the heading and Wisconsin the committee record. These
  lookup hints stay outside the bill hash. For an unnamed body try one same-day reporting
  committee, then the latest linked referral strictly before the vote in the same chamber.
- Section 15 gives no representation for a known committee vote with an unknown body.
  Use one inactive row named **Unresolved committee** per chamber, keyed by
  `unresolved-vote:<chamber_id>`. Use it also when an explicit name is ambiguous or
  unmatched. Never substitute an unrelated referral for a named body. Keep the roll call,
  its source, counts and casts. Exclude the marker from name matching and retry it when
  committees load. Signed reports retain their own writer and signature positions (0012).

- Review against production on 2026-12-14 compared each matched group's tally with its
  chamber's seats. Four groups had the whole chamber voting and stay floor votes:
  - Montana's Open States "Do Pass" (2,714, the floor's second reading);
  - Maine's accepted reports ("Acc Maj OTP as Amended Rep", "ACCEPT REPORT 'A' ...");
  - "Shall the ...?" questions;
  - North Dakota's and Indiana's floor "Committee Report".

  Maine's roll call service publishes floor roll calls only, so its `rollcall/` keys are
  never committee votes. The 0308 link had put 836 of them under the bill's last referral.
  The relink clears the committee from those (`floor_votes_unlinked`). The audit counts
  them as `floor_in_committee`. Colorado committees' own "Refer ... to the Committee of the
  Whole" votes keep the committee their source gives.

## Consequence

Run the existing normalizer catch-up on the worker after deployment. It uses the original
motion, kind, threshold, source key, stored actions and California's pubinfo code mirror.
It needs neither a surviving Open States vote row nor a new fetch. The command links
actions first, then votes, committing 500 at a time. A restart skips resolved votes and
retries unresolved ones. The repair changes no casts, bill hashes, timestamps on bills,
events or deliveries. The dry run rolls back each batch, so its vote matches cannot see
new action links from an earlier batch.

```sh
python -m kestrel_ingest.pipeline.committee_links --dry-run all
python -m kestrel_ingest.pipeline.committee_links all
python -m kestrel_ingest.coverage --audit
```

Use `python -m kestrel_ingest.coverage --vote-audit-sql` to print the read-only query alone.
Across all sessions, every jurisdiction and writer should show zero in `committee_on_floor`.
Review `unresolved` separately for missing roster matches. The audit detects the source
signals above. A vote whose surviving fields give no indication of the voting body can
require review of the original payload.
