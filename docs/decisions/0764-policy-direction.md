# 0764 Policy direction from detailed summaries

- Date: 2026-12-14
- Task: K-856

## Context

Two bills can share language while moving the same policy in opposite directions.
Readers need to see the difference across legislatures.

## Decision

The normalizer queues `policy_direction` with the newest version's detailed summary.
The text worker uses the existing Gemini configuration (0010, 0065). It sends the
overview and up to 1,000 characters of changes from the stored summary. The cost is
one small Flash-Lite call per bill for each new source summary or prompt version.
The worker takes up to 25 jobs per pass and waits when the key is absent.

`core.policy_directions` keeps the bill's latest reading for each prompt version
(initially `k856-v1`). It references the exact summary by version and summary prompt.
The model supplies a topic, object, direction, confidence and a sentence quoting the
summary. The bill page hides neutral and low-confidence readings. Same direction or
Opposite direction shows only on a pair that is already matched (shared text, similar
policy, or a Connections link), when both readings are expansions or restrictions. The
topics are not compared: the match already says the two bills address one subject, and
the model's free-text topics rarely agree word for word. Mixed changes have no single
opposite.

**Off until the paid summaries run.** The owner chose on 2026-12-14 to merge this now and
have it switch on by itself once the worker has a paid summary key. With no
`SUMMARY_MODEL_API_KEY` on the worker, no detailed summary is written, so no direction job
is queued, the backfill finds nothing, the worker skips the pass, and the pages show no
label. Production has no detailed summaries today. Setting the key turns it on; nothing else
needs to change.

## Consequence

The web and get_bill read stored results. Missing or superseded readings add no
label. No bill
text is fetched and no events or deliveries are written by this job.

From the repository root, queue missing readings at priority 9 in batches of 1,000
with `uv run python -m kestrel_ingest.text.backfill --direction`. Use
`--jurisdiction wa --limit 100` to restrict the run, or `--dry-run` to count only.
