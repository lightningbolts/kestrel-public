# 0933 Follow executive orders and the code itself

- Date: 2026-12-25
- Task: K-1069. Builds on decisions 0071 (executive orders) and 0845 (following rules and organizations).

## Context

The owner asked whether alerts cover everything Kestrel covers. Two things did not alert: executive
orders sent nothing, and a section of a code changed silently unless the reader tracked the bill.

## Decision

1. Two more kinds can be followed, through the same page, limits, channels, and history as an agency:
   `orders`, by who issues them (`wa`, `us`), and `law`, any part of a code (`jurisdiction|cite`).
2. The order normalizer writes `order.signed` when it first stores an order signed in the last 45 days,
   and `order.status` when a stored order's status changes. An older order is history (rule 5).
3. The code loader writes `law.changed` when a load changes the words of a stored section. One event
   covers the changed sections of one part, so a yearly update of a chapter is one alert. New spacing,
   notes, or history alone is not news, and neither is a first load. A follow of a title or chapter
   matches a change in any section under it.
4. All go through `core.record_follow_event()`, which skips repeats and backfills.

## Consequence

- Following is offered on the pages of executive orders and of every part of a code.
- A code Kestrel does not store sends nothing, and neither do state lobbying reports outside Washington
  (decision 0861).
- An alert on the law comes when Kestrel next reads the code, not on the day an act takes effect. The
  bill's own "takes effect" alert covers that day.
