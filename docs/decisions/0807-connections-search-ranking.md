# 0807 Connections search ranking

## Context

On December 20, 2026, HR 195 matched Congress and 14 states. The six bill results could omit Congress entirely. The explorer hid jurisdiction and session, gave bills the first eight slots and looked idle during slow searches.

## Decision

Rank exact bill numbers by home state, then Congress, then current session and newest action. Apply the jurisdiction priority before limiting candidates. A state name, postal abbreviation, US or Congress before or after a number qualifies it only with a recognized bill prefix, including Washington version labels. A qualified exact match restricts public results to bills in that jurisdiction.

In Connections, put exact bill numbers and legislator names first and alternate the remaining kinds. Show the record context and announce slow, empty and failed searches. On focus, an empty destination offers up to six direct neighbors from the current map. Both fields offer the last five distinct picks in this browser. Store only kind, id, label and context in local storage.

## Consequences

The ranking also affects global search. Readers can narrow ambiguous numbers without changing their home state. When a qualified bill has no exact match, search continues with the full query across all categories. Suggestions need no additional request. Recent labels may become stale and are visible to others using the same browser profile. Search still works when storage is unavailable.
