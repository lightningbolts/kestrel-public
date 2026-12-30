# 0757 Recover interrupted answers and keep every source

## Context

A deployment can close the answer stream after some tools have finished. A provider can also interrupt one model step. Both looked like refusals. The initial generation row stayed marked interrupted even for a rejected key. Longer answers also exposed the cost of truncating citations on screen and when saving a chat.

## Decision

Allow two automatic reconnects per keyed turn, after one and two seconds. Replay the exact current POST body with the same checkpoint ID. The reconnect header requires a stored checkpoint so a lost checkpoint cannot start a second generation. A complete code and resume pair still runs the sandbox once. A stopped request never reconnects.

Retry transient HTTP and stream failures within the current model step with the existing one and three second delays. Give a malformed call one correction with a schema reminder. Clear partial text before retrying. Only completed model steps enter the journal. Keep all turn and tool budgets.

Use the existing generation error kinds. Rate limits use `provider_limited`, bad keys use `key_rejected`, empty candidates use `no_text` and lost connections use `interrupted`. Safety refusals and overloads use `provider_error` with more specific SSE messages. A disconnected worker leaves the initial interrupted row available for replay.

Render drafts with the answer renderer and enable citation links only after checks. Collapse the steps when writing starts. Keep all selected citations in the closed Sources disclosure and in the saved JSON array. The database has no source count constraint. The answer body and step limits still apply.

## Consequence

Retries may spend additional provider tokens. An expired checkpoint requires Try again. Usage records cannot distinguish safety blocks from overloads without a schema change. Large citation sets increase message size. Harness thresholds score completed turns only. Hard action cards are always cancelled.
