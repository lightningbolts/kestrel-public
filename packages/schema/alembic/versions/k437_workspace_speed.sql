-- K-437 (decision 0495): the Followed legislators feed (lib/data/follows.ts) walks the newest
-- events of its three types, newest first, and its new count reads only those detected after the
-- reader's earliest floor. On a partitioned table the index is built on every partition and on
-- each one partman makes later. A build blocks writes to core.bill_events (the normalizer's
-- record_event) while it runs, and no read; the index holds a small share of the rows.
create index bill_events_people on core.bill_events (detected_at)
  where type in ('bill.introduced', 'sponsor.changed', 'vote.recorded');

-- A web read is a short query. When a plan's estimate crosses jit_above_cost, compiling it took
-- longer than running it (0.8 s against 20 ms for the feed's exact new count on the K-437 sample).
-- The setting applies to each new kestrel_web session, so to Hyperdrive's pooled connections too.
alter role kestrel_web set jit = off;
