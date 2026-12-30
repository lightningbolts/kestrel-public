# Proposal for multi-step Ask Kestrel conversations

Status — proposed for later work. K-837 carries one subject and supports one explicit list follow-up. The broader changes below are recommendations.

Paths under `lib/`, `components/` and `app/` are relative to `apps/web`.

## Conversation state

`lib/assistant/client/run.ts` sends prior messages and a page subject. `lib/assistant/onDevice/loop.ts` keeps six messages of up to 2,000 characters each. K-837 also saves one resolved subject in the assistant message's checks. This handles “she” after a profile. It cannot reliably resolve “her other bill” after a committee detour.

Keep a short stack of resolved people, bills, committees and ordered list selections. Record the source turn, jurisdiction, session or workspace, ID and display name. Use history for wording. A newly named record takes priority. Ask which record the reader meant when two are equally plausible. Rebuild the stack on edit or rewind and recheck workspace access on every read.

**Cost.** More metadata per message, a migration path for older chats and tests for stale permissions, retries and branches. Keep raw tool payloads out of saved messages.

## Planning

The JSON protocol in `lib/assistant/onDevice/protocol.ts` gives Nano one tool or one answer per step. `lib/assistant/votes.ts` already picks relevant roll calls after a bill read. Use similarly small plans for common intents. Resolve a person once, read votes for a policy question, then ask for examples with motions. Resolve the bill and list before building a card. Let the model choose among allowed reads for open questions and ask for clarification if a required selection is ambiguous.

**Cost.** Each intent needs examples, maintenance when schemas change and a fallback for questions that combine intents. A wrong intent can waste the first read.

## Step and call budgets

**Not to be implemented (owner, 2026-12-13).** Tighter step and call limits were tried before and made answers worse. Keep the current budgets: 500 steps in `lib/assistant/client/limits.ts`, the device loop's repeat and context guards, and two queries a turn in `lib/assistant/tools.ts`.

## Summaries with evidence

`lib/assistant/onDevice/digest.ts` summarizes the current result. A page of votes can omit most of a session. Precompute per-legislator, session and topic counts during ingest. Separate final passage from amendments and procedural motions. Keep sponsorship separate. Include coverage dates, missing records and a few linked examples of each Aye and Nay. Say what the member voted on. A Nay on a motion to table does not establish opposition to a bill.

**Cost.** Topic assignments need review. Ingest needs storage, invalidation after corrections and reconciliation tests against vote casts. Sparse or uncategorized bills should be visible as gaps.

## Handoff to a reader's key

The device loop can stop for context and `lib/assistant/client/run.ts` can already run a keyed turn through `lib/assistant/client/turn.ts`. Offer a narrower question first. Offer a keyed retry for long comparisons, large excerpts or computations requiring the sandbox. Preview what will leave the browser and require a deliberate choice. Re-resolve permitted records and keep the key out of history and checkpoints.

**Cost.** Another user decision, possible provider charges, external data exposure and repeated reads. Readers without keys still need a useful partial answer.

## Workspace changes

`lib/assistant/proposals.ts` validates a card without writing. `components/assistant/ActionCard.tsx` and `lib/assistant/client/proposalActions.ts` run checked rows on Confirm. List Undo uses `lib/actions/track.ts`. Extend this pattern with a preview grouped by workspace, exact targets and a per-row result. Revalidate membership, plan, role and current state on Confirm. Give each action an idempotency key and record the actor, proposal and outcome in the append-only audit log. Offer Undo only for a change that this action actually made. Audit the reversal too. Require a new review after edits or stale selections.

**Cost.** Additional reads and idempotency storage, more UI for partial failures, and a separate reversal design for each action. Some effects cannot be undone.

## Evaluation

Extend `scripts/ask-harness/` and the stubbed tests in `apps/web/test/k837-*.test.ts`. Replay subject switches, same-number bills across states, ambiguous names, removed access, a refused tool and a reload between turns. Assert exact tool arguments, cited records, saved turns and accurate vote wording. Test duplicate Confirm, preexisting membership and a failed Undo in an isolated workspace. Run repeated Chrome trials and track per-turn pass rate, complete conversations, calls, latency and incorrect targets separately. Treat an unintended write or cross-workspace read as a release blocker.

**Cost.** Browser runs are slower and model versions vary. Stable fixtures need upkeep. Live write checks require an isolated account and verified cleanup.
