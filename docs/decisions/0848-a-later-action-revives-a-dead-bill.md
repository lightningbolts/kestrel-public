# 0848 A later action revives a dead bill

## Context

Measured in production on 2026-12-22: `walk` treats `dead` as final, so nothing after it
counts. 472 bills in 21 jurisdictions carry an `executive-signature` or `became-law` action and
still say dead (New York 140, Indiana 124, Utah 71, Arizona 53, Arkansas 21, Congress H.R.
5371), and about 1,380 more passed a chamber after the action we read as their death. New York
S 5998 of 2025-2026 passed the Senate in 2025, then recorded "DIED IN ASSEMBLY" and "RETURNED
TO SENATE" in January 2026 (New York does this to every carried-over bill), passed both
chambers on June 5, was delivered to the governor on December 8, and was signed on December 17
("SIGNED CHAP.480", then "APPROVAL MEMO.27"). The site showed it dead.

Decision 0108 made `dead` terminal except for `reconsideration`; decision 0273 bounded the
restage pass that recomputes stored bills (it only moved bills to dead, never back).

## Decision

1. **Revival rules in `walk` (decision 0108's stage machine).**
   - A later `executive-signature`, `became-law`, `executive-veto` or `executive-receipt`
     always ends `dead`: a governor only gets a bill that passed. It reaches `enacted`,
     `vetoed` or `to_executive` as the machine already gives it.
   - A later `passage` ends `dead`, whether later the same day in source order or on a later
     date. Its new stage is worked out from the stage held just before the death; when that
     gives none it is worked out as if the bill had started again (`introduced`). So a New
     York bill that passed the Senate, died in the Assembly and passed the Senate again is
     `passed_origin`, and a Utah bill that failed in the second chamber, was reconsidered and
     passed is `passed_both`.
   - A later `introduction`, referral (`referral-committee`) or committee report
     (`committee-passage`, `committee-passage-favorable`, `committee-passage-unfavorable`) ends
     `dead` only on a date after the death. The same day, in source order, leaves it dead.
   - `enacted` and `vetoed` stay final as before, and `reconsideration` keeps working as before.
     An action that fits none of these leaves a dead bill dead, and so does a session that has
     ended (`bill_state`'s `session_ended` rule).

2. **What reads transitions.**
   - **Events.** `commit` still writes `stage.changed` only for a transition caused by an action
     that is new in this snapshot. A live fetch that adds a reviving action writes
     `stage.changed` `dead><new stage>` (and `bill.enacted` or `bill.vetoed` when the revival
     reaches one); a repeated transition with the same `from>to` key is skipped by
     `core.record_event()`. Backfill runs and restage write no events or deliveries (rules 4
     and 5).
   - **Alerts.** There is no separate revival event type. A live revival alert uses the existing
     `stage.changed` sentence, `<new stage> (was dead)`, for example "Passed origin chamber (was
     dead)" or "Enacted (was dead)".
   - **Cutoffs.** `insights/cutoffs` treats only `enacted`, `vetoed` and `dead` as closed, so a
     revived bill is bound by its session's cutoffs again.
   - **Insights.** `moved_forward` reads only transitions whose from and to stages are forward
     stages; `dead` is not one, so a revival alone is not reported as forward motion. A later
     forward transition from the revived stage is reported as usual.
   - **Web and dashboards.** The bills queries read `core.bills.stage`, so a revived bill no
     longer renders as dead or asks the event log for the stage it died in. A restage pass that
     changes any bill logs the existing `replay` run for its jurisdiction, so the hourly
     dashboard recount sees the new stage (decision 0146).

3. **Quiet correction in `restage_bills`.** One pass now also finds stored `dead` bills whose
   stored actions walk to another stage. The new `state_from_actions` in `stage.py` is the
   committer's own walk and `executive_action`/`enacted_on` derivation; restage applies it with
   `session_ended` taken from the bill's stored `core.sessions.end_date` against the
   jurisdiction's local `today`. A dead bill that walks elsewhere is updated to the committer's
   `stage`, `enacted_on` and `executive_action`, leaving `changed_at`, `content_hash`,
   `action_hash`, and all other columns alone. It records no event and writes no delivery, and
   a second run changes nothing.

   The revival walk needs no migration: it uses the existing `bills_jur_stage`,
   `bill_actions_died` and `bill_actions_bill_date` indexes. It processes the jurisdiction's
   dead bills in chunks of `RESTAGE_CHUNK` (2,000) and loads full action lists in chunks of
   2,000 only for dead bills whose last real died action (the same `failure` or "Died..." rule
   as `stage.died`) has a reviving action after it. A cron repeat with nothing to revive reads
   one `bills` row per dead bill in the chunk probes, one death-action row per dead bill with a
   died action, and one action row per action stored after that death; it reads no full action
   set for walking unless such a later action exists, and writes no row.

4. **Dry run.** `python -m kestrel_ingest.pipeline.restage --dry-run` still rolls back and writes
   nothing. It now prints, per jurisdiction, its counts by old>new stage and up to 5 example
   bill identifiers per changed pair.

## Consequence

- After the merge, production needs `python -m kestrel_ingest.pipeline.restage --dry-run --all`
  to inspect the counts and examples, then `python -m kestrel_ingest.pipeline.restage --all`
  once on the worker. Cron keeps it current after that.
- A bill that died and later passed or reached the governor is no longer displayed as dead.
  Bills with later housekeeping, same-day introduction/referral/committee arrivals, or a death
  in an ended session stay dead.
- Existing tests of parser fixtures, stages, restage, cutoffs and insights continue to pass;
  `services/ingest/tests/test_stage.py` and `test_restage.py` add the New York, Utah, Indiana,
  same-day, veto-override, ended-session, dry-run, chunking, no-event and no-delivery cases.
