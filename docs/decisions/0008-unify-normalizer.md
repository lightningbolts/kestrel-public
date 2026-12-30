# 0008 One normalizer for every bill source

- Date: 2026-11-20
- Task: K-03, K-04 (follow-up to K-05)

## Context
AGENTS.md rule 2 says only the normalizer writes `core`. After K-03, K-04, and K-05 there were three bill write paths, each with its own snapshot model, stage machine, and SQL:

- K-05: `snapshot.py` plus `pipeline/` (`commit.commit_snapshot`), used by the Washington fast adapter.
- K-04: `congress/billstatus.py` (its own dataclasses) plus `congress/store.py` (its own `core.bills` upsert) and a top-level `stage.py`.
- K-03 (branch `k-03-openstates-backfill`): its own `snapshot.py`, `stage.py`, and `openstates/normalize.py`.

Three writers meant three readings of rules 4 to 8 and three places to fix a bug. Decision 0005 (point 9) already said K-04 would move onto the K-05 path when the branches met.

## Decision

1. **One snapshot model.** Every source returns `kestrel_ingest.snapshot.BillSnapshot`. The fields the three paths needed and K-05 lacked were added to it, each with a default, so the Washington adapter is unchanged:
   - `ActionClass` is the full Open Civic Data list, plus `concurrence` and `reconsideration`.
   - `ActionSnap.committee_source_key`, `VoteSnap.committee_source_key`, `VoteSnap.voted_at`.
   - `SponsorSnap.added_on` and `removed_on` (BILLSTATUS sponsorship and withdrawal dates).
   - `CastSnap.ocd_person_id`, matched to `core.people` by the committer when `person_id` is empty.
   - `CommitteeSnap` and `BillSnapshot.committees`: the committees the actions and votes point at.
   - `BillSnapshot.other_source_keys`: more keys from the same source for one bill (Open States lists a Washington bill once per yearly session; rule 6 makes them one bill).
   - Stage machine inputs: `unicameral`, `simple_resolution`, and `session_ended`.
2. **One stage machine**, `pipeline/stage.py`. The top-level `stage.py` and K-03's machine are gone. It merges the three rule sets:
   - Forward only, except a veto override or a reconsideration (K-05).
   - The second chamber, and its passage, count only after the origin passed (K-03, K-04).
   - A veto stands until the override passes both houses, or the one house of a one-house body, or the record says the bill became law (K-03, K-04).
   - A simple resolution stops at passed_origin (K-04).
   - When the numbering session is over, a bill short of final passage is dead (decision 0005).
   - `bill_state()` also derives `executive_action`, `enacted_on`, and `last_action_on` from the actions, for every source. The committer, not the adapter, sets them.
3. **One writer**, `pipeline/commit.py`. It is the only module with SQL that writes `core.bills`, `bill_source_ids`, `bill_actions`, `bill_sponsors`, `bill_versions`, `votes`, `vote_casts`, `committees`, `hearings`, or `hearing_items`, and the only caller of `core.record_event()`. `tests/test_single_writer.py` checks this, and the Open States and BILLSTATUS DB tests check at run time that every bill passes through it.
   - `commit_snapshot` commits per bill (Washington runner, Open States backfill). `write_snapshot` writes inside the caller's transaction, for the BILLSTATUS importer's per-bill savepoints.
   - `write_committees` upserts the snapshot's committees, parents first (K-04's upsert, which skips an unchanged row).
   - `write_loose_votes` writes Open States votes that name no bill (confirmations) once, with no events.
   - Child rows (actions, versions, votes) are "owned" by the `ingest.raw_objects.source` that wrote them, so a second source for the same bill never removes the first source's rows. `core.bill_sponsors` records no source, so a snapshot with no sponsors (the Open States backfill loads none, decision 0004) leaves the stored sponsors alone.
   - An action two sources share (same `action_hash` and occurrence; Washington's fast adapter and Open States publish the same dated actions) is one row, owned by the source that wrote it first, because `(bill_id, action_hash, occurrence)` is unique across sources. The second source reuses that row and offers no event for it. If the owner drops the action, the row gets `removed_at`; a source that still publishes it takes it over on its next changed commit and clears `removed_at`. A source never removes a row it does not own.
   - Vote casts whose legislator was not in `core.people` when the vote was written are linked by OCD id on every later commit of that bill, changed or not, and on every `write_loose_votes` call for a stored vote. So rerunning the backfill after the people load links them without a new source payload, and `changed_at` does not move (rule 4).
   - A backfill run (`run_kind="backfill"`) writes no events and no `fetch_text` jobs (rule 5). Every other run records events through `core.record_event()` (rule 26).
   - Actions and vote casts are inserted in one batched statement per bill, so a full Open States backfill stays fast.
4. **The sources only parse.**
   - `openstates/source.py` builds `BillSnapshot`s from the `os` schema. `openstates/backfill.py` sends each one to `commit_snapshot`. K-03's `normalize.py` and `snapshot.py` are deleted. Open States classifications outside the OCD list are left off the action (display only); the action is kept.
   - `congress/billstatus.py` `parse_bill(xml, today, people)` returns a `BillSnapshot`. `people` maps bioguide ids to `core.people` ids, so a sponsor matched later changes the hash and the bill is rewritten (spec section 5, step 3). `congress/store.py` builds that map and calls `write_snapshot` per bill. People, terms, districts, and TIGER importers are unchanged.
5. **Vote sums.** `counts_match` is computed by the committer for every source. It is null when a vote has no reported counts or no casts, and reported labels (yes, yea, no, not voting, abstain) are mapped to positions first (rule 9).

## Consequence

- **Hashes change once.** The new snapshot fields are in the canonical JSON, so every stored Washington, Open States, and Congress bill has a different `content_hash` on its next run. That run rewrites each bill once and moves `changed_at` once. A Washington live run then sees no new actions, so it writes no events; the Open States and BILLSTATUS imports are backfills and write none anyway. The Washington golden snapshots in `tests/fixtures/wa_wslws/expected/` gained only the new keys with their default values.
- **Small behavior changes in the Congress import:**
  - A bill that BILLSTATUS records as law with no signing action is now `without_signature` (the shared rule). K-04 left it null unless the text said "without signature".
  - Sponsors are diffed, not deleted and reinserted. A sponsor who left the record keeps the row with `removed_on` set. Unmatched sponsors are de-duplicated by name, the same "later entry stands" rule K-04 used for matched ones.
  - The run log counts `bills_inserted`, `bills_updated`, and `bills_unchanged`; per-action and per-committee counts are gone.
- **Still open: source precedence.** Spec section 5 ("Two sources for one state") says the fast adapter is primary and an Open States run only fills fields the fast adapter lacks. Neither K-03, K-05, nor this change does that for the bill row itself: the last source to write a changed bill sets its title, stage, and other fields. Child rows are already kept per source. This needs a rule for each bill field and belongs with K-06, when Open States first runs live for Washington. Resolved in decision 0014 (K-06).
- A new bill source is a parser that returns a `BillSnapshot`. It must not write `core` itself; the static test fails if it does.
- Decision 0004 points 6 and 9 and decision 0005 point 9 now point here.
