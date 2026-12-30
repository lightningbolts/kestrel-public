# 0786 Health triage, dashboards and public page polish

## Context

Operators need to find late adapters quickly. Readers need to see gaps in coverage and navigate long dashboards without losing the connection to the underlying records.

## Decision

Filter the public health snapshot by URL. Never run means no recorded start and can overlap a status. Keep the failure history independent.

Use existing dashboard figures and freshness metadata. Fewer than 50 introductions on the unfiltered table warrants a qualified warning, not a claim of missing bills. A late source has its own wording. Link only to rendered sections. Show the latest session with published cutoffs under its own name, including child sessions.

Use stored roll-call totals for profile participation. Normalize room labels only for display deduplication, and space bill prose only after resolving paragraph offsets. Keep official text, version comparisons and source records intact. The mobile Menu disclosure participates in the keyboard cycle and replaces the second close control.

## Consequence

No new route, schema change or dashboard aggregation is needed. A small or early session can trigger the coverage warning even when all published bills have arrived.
