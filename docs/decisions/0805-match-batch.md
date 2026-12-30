# 0805 Match a batch of alert events on one connection

K-902, 2026-12-19. Spec sections 10 and 12. Builds on 0018, 0340, 0366 and 0803.

## Context

In 24 hours of production match jobs grouped into ten-second windows, one bill
accounted for 85% of the average 20–59 job burst and 41% of the average 8–19
job burst. Matching one event at a time takes about six round trips with rules.
At 66 ms per round trip, 60 events on one bill take about 24 seconds even
with four connections partitioned by bill. Opening extra connections costs
about 0.8 seconds per batch. A thread crash could strand up to 49 other claims
until the 30-minute lease expired.

All 10 live rules had a nonempty people scope. In the last 24 hours, minutes
with at least 20 jobs included these events, grouped by type.

| Event | Count |
| --- | ---: |
| action.added | 257 |
| stage.changed | 129 |
| sponsor.changed | 99 |
| bill.enacted | 78 |
| bill.vetoed | 48 |
| version.added | 15 |
| bill.introduced | 8 |
| vote.recorded | 6 |

## Decision

Claim up to 50 jobs together and commit the claim. On the same connection,
load events, applicable rules and watchlist items once. Match in event ID order,
keeping rule order for cadence ties. Evaluate topics once per bill and jurisdiction.
Load people for relevant events in one query. Load follow start times once
and compare them with each event's detection time, including equality. Check
sponsor additions for introduction folding together only for events with a
qualifying follow. Check holds together only for matched votes. Insert deliveries
together and use only returned rows to insert matching rules. Commit both writes
with one job update guarded by running status and attempt number.

Expire match leases once per pass. A two-minute lease leaves ample time for an
ordinary batch expected to commit in about a second. Check the deadline before
claiming and finish each claimed batch. Keep the 100-job pass limit.

## Consequences

Expect about 8–10 round trips per ordinary batch, including queue work and
commits. People, follows, introduction folding and vote holds each add at
most one query per batch, independent of the number of rules and events.
Lease sweeps and distinct topic searches can add work. These are estimates. No extra connections are opened.

Roll back on a lost attempt or error. Fail missing events permanently and retry
the remainder together once. Otherwise process jobs individually so one failure
cannot block the others. Release unstarted jobs on interruption when possible.
After a disconnect, the next pass can reclaim jobs once the two-minute lease expires.

When a batch fails and falls back to one job at a time, the fallback checks the loop's deadline before each job and hands the unstarted jobs back (pending, attempt refunded). The slow path can therefore never run past `--for 55` and make the next minute's start give up on its lock.
