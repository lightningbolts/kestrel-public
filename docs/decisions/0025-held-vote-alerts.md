# 0025 Held alerts for votes whose counts do not add up

- Date: 2026-11-20
- Tasks: K-08 (alerts), K-15 (votes)

## Context

Spec section 15 says a vote whose casts do not add up to the reported counts "is flagged and holds its alerts until a person checks it". The schema has the flag, `core.votes.counts_match` ("false holds the vote's alerts until a person checks it"), plus `checked_by` and `checked_at`. The normalizer sets `counts_match`. Nothing in `alerts/` read it, so a flagged vote's `vote.recorded` alerts went out at once. This was found while drafting the K-20 data accuracy statement.

The spec does not say:

- where the hold sits;
- how a person records a check;
- what happens when a later fetch fixes the counts.

## Decision

1. **The hold is a condition, not a status.** An event is held while it is a `vote.recorded` event, the vote with `source_key` equal to the event's dedupe key has `counts_match = false`, and its `checked_at` is null (`alerts/holds.py`, `held()`). No new delivery status was added, so `app` needs no migration.
2. **Deliveries are still written.** The matcher writes them as usual, so a released hold loses nothing:
   - The email sender (`send.py`) and the Slack sender (`slack_send.py`) skip held deliveries, which stay `pending`.
   - An in-app delivery for a held event is written as `pending` instead of `sent`. The dispatcher marks it sent once the hold lifts (`release_in_app`, run on every pass).
3. **The hold lifts in one of two ways:**
   - A person checks the vote with `python -m kestrel_ingest.alerts.holds check <vote id> --by <name>`. This runs as `kestrel_normalizer`, the only writer of `core`, and sets `checked_by` and `checked_at`.
   - A later fetch stores counts that add up, so `counts_match` becomes true.
4. **Listing held votes:** `python -m kestrel_ingest.alerts.holds list` prints the held votes with their bill, date, motion and reported counts.
5. **Other events on the bill are not held.** Only the vote's own alert waits. A stage change from the same floor action still goes out.

## Consequence

- **Someone has to watch the list.** Until there is an admin screen, an operator runs `holds list` during session. A held vote has no time limit, so an unchecked vote never alerts.
- A hold delays the vote alert past the 60-second target in spec section 10. This is what section 15 asks for.
- The ingest health check does not count held votes yet. A good later addition is a health notice when a vote has been held for more than an hour in session.
- Test: `test_a_vote_whose_counts_do_not_add_up_holds_its_alerts` in `tests/wa_wslws/test_k08_alerts.py`.

## Follow-up: corrected totals and source takeover

- **Corrected totals.** A held alert can wait for a source to correct its reported totals.
  `write_vote` updates the vote but the event payload keeps the first totals, so email and Slack
  now read a vote.recorded event's counts from `core.votes` at send time
  (`holds.current_payload`). The event row itself is never rewritten.
- **Source takeover.** When the primary source replaces a secondary's held copy of a roll call
  (decision 0014), it writes no new event, so the announced event stays tied to the retired
  copy. If the primary's casts add up, the committer records the check on the retired copy
  (`checked_by = '<source> roll call'`) and the alert is released. If they also miss, the hold
  stays, and `holds list` shows the retired copy marked as replaced so a person can check it.
- `holds list` shows only votes that hold an alert (ones that announced an event).
- The check's write lives in `pipeline/commit.py` (`check_vote`), the only writer of
  `core.votes` (decision 0008).
