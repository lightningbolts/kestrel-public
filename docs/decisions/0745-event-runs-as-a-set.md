# 0745 Find live runs with events in one set

## Context

Checking events separately for each live run caused repeated partition scans. The production run list averaged 53.8 seconds.

## Decision

Materialize eligible runs and look up event run IDs once with an array of the candidate live IDs. Keep every non-live candidate and each live candidate with a match.

## Consequence

Membership preserves the existence check even for multiple events. Run timing still defines the window because an event can predate the window and commit within it.
