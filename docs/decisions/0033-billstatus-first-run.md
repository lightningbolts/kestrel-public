# 0033 The first BILLSTATUS run is a backfill unless a backfill has run

## Context

Decision 0015 made the first BILLSTATUS live run, with no cursor, read every batch in the feed
(about 17 days) as a live run. It assumed the K-04 BILLSTATUS backfill had already loaded the
Congress, so only real differences would write events.

Production started the cron runners before any K-04 backfill. The first live run found every bill
in the feed new and recorded its whole history as events: about 10,000 on the first day
(bill.introduced, sponsor.changed, action.added, and so on). No deliveries went out only because
there were no users yet. Rule 5 says alerts never fire on history.

## Decision

- With no cursor, a run is live only when a BILLSTATUS backfill run (adapter
  `govinfo-billstatus`, kind `backfill`, status succeeded or partial) has finished. Otherwise
  the run itself is a backfill: it loads every bill in the feed and records no events.
- A bill that fails in a backfill run goes on the retry list with a `quiet` mark in the cursor,
  so a later live run that stores it records no events, as the votes runner does (decision 0015,
  point 8).
- With a cursor, nothing changes.

## Consequence

- Starting the runners before the K-04 backfill is safe. The feed's bills load silently, and live
  events start from the second run.
- The K-04 backfill is still needed for bills the feed no longer holds. It writes no events
  either, so running it later is safe.
- The events the first production run wrote before this change stay in `core.bill_events`.
  What to do with them is a separate production decision. Removing them must go through CI, like
  every production change.
