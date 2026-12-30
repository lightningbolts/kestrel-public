# 0753 The on-device assistant can read lobbying filings and recent events

Task: K-811. Amends decision 0718's on-device tool list.

## Context

Decision 0718 lets the on-device loop call `find_bills`, `count_bills`, `compare_votes`, the `get_*` tools and `query`. `find_lobbying` and `recent_events` were left out. On 2026-12-12 "Who is lobbying on Washington HB 1960?" had no tool to answer it, and the built-in model searched people for "lobbying", and "What changed on my bills this week?" had no tool at all.

## Decision

`find_lobbying` and `recent_events` join `ON_DEVICE_TOOLS`. Both are read-only, with the same caps and rate as the other tools.

- `find_lobbying` is free, like `find_bills`. The browser already fills a bill the question names into its `bill_id`, and the server resolves a bill number to an id (K-803, K-805).
- `recent_events` reads the events on the reader's own lists, like `get_list`, which was already on the list. The owner approved adding it on 2026-12-12. The server fills in the reader's workspace, or offers their workspaces to choose from (K-806), so the model needs no `list_workspaces` call. The workspace plan and row-level security checks are unchanged.

The other workspace insight tools (`list_workspaces`, `get_workspace_insights`, `get_workspace_trends`) stay off the on-device list, as decision 0718 and `test/k736-tool-start.test.ts` set.

## Consequence

The on-device tool list grows by two definitions, about 250 tokens of the model's context. On device, a lobbying question reads filings and a "what changed" question reads events, instead of guessing.
