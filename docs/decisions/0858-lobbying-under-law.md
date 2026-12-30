# 0858 Lobbying sits under Law

- Date: 2026-12-22
- Task: K-956. Changes the navigation part of decision 0840.

## Context

Decision 0840 put Lobbying in the Explore group, beside Dashboards and Connections. The owner asked on 2026-12-22 for it to be in Law: it is a public record tied to bills, like votes, hearings and rules, and Explore holds tools for looking across records.

## Decision

- Lobbying is the last page of the Law group, after Rules, in the header popover and the phone menu. Explore holds Dashboards, Connections and Civic tools. In the footer it follows Rules.
- `/law` describes Rules and Lobbying beside the other kinds. Their figures come from tables the loaders already keep, `core.rule_codes` (one row per code) and `core.lobby_jurisdiction_periods` (one row per period). A kind with nothing loaded shows its link and description without a zero. Lobbying shows only the number of jurisdictions loaded: federal and state reports measure different things and are never added together (decision 0840), and a federal count would need the LDA.gov notice on this page.
- The hub's cache key moves to `hub-v3` for the new shape.
- The footer's source statement names government agencies too, since rules and lobbying reports come from them.
- The workspace's own Lobbying log is a different page and does not move.

## Consequence

No address changes, so no redirect is needed.
