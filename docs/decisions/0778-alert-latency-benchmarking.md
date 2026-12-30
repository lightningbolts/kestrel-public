# 0778 Measure alert latency from independent observations

K-870, 2026-12-17

## Context

A legislature may publish hours after a vote. A changed file may contain many
old actions. A legislative date supplies no time of day. The existing change
checks (0725) identify inexpensive official endpoints, and the raw object index
stores fetch times and storage keys without historical response headers.

## Decision

Run the sentinel separately with the ingest role, the shared polite client and
the raw store. Archive each response before parsing. Retain the first observation
per jurisdiction, adapter, feed template and item. A first successful poll forms
a baseline, including an empty feed. Later discoveries use response completion
time. This measures first visibility to our poller. Publication could have
happened any time since the previous successful check. Keep source-reported
times separately, including Last-Modified. Only explicit publication fields
can supply a missing posting time during collection.

Match Washington history by numbering session, normalized bill, legislative
day and history line. Match other items by source reference or event key within
the jurisdiction and adapter. House Clerk actions carry Eastern wall times.
Senate vote keys include Congress and session. A file digest or GovInfo batch
alone cannot identify which event changed. Leave unmatched clocks absent.
Use a configured public, key-free feed URL for legislatures without a cheap
registry check. Its item IDs must match the source reference or deduplication key.

Collect by detection time, including early actions without an announcement.
An early announcement shares the hint's sample. A correction has its own event.
Accept raw references from the same run only. Preserve the first linked raw
object and explicit ground truth on subsequent passes. Use the first successful
non-suppressed delivery and its own queue time, or the earliest queue if none
succeeded. Copy no recipient, rule or workspace details.

Report linear percentiles over available pairs per hop. Keep signed differences
so clocks out of order remain visible. Compare nonnegative posted-to-detected
times to the matching adapter target, respecting session dates. Calendar lag
uses the jurisdiction's local detection day. Save the summary with its inclusive
start, exclusive end and optional event type. Only the aggregate is readable
by the web role.

## Consequence

Run from the repository root with the ingest database URL and normal raw store
settings. Use overlapping collection windows for late deliveries and probes.
Archive reads are opt-in because historical R2 payloads can be large.

```sh
python -m kestrel_ingest.benchmark probe --jurisdiction WA --dry-run
python -m kestrel_ingest.benchmark probe --jurisdiction US --source us-house-floor --every 15
python -m kestrel_ingest.benchmark collect --since 2026-11-18T00:00:00Z --read-raw
python -m kestrel_ingest.benchmark record-ground-truth --file times.jsonl
python -m kestrel_ingest.benchmark report --event-type action.added --format markdown
python -m kestrel_ingest.benchmark report --format json --save
```

Each JSONL line supplies an event_id or sample_key and an offset-aware
occurred_at. Collect first. For replay, repeat --fixture in observation order
with --jurisdiction and --source. Use --dry-run for an offline diff. Persist
fixtures only in a scratch database, with --at per invocation for recorded
observation times. Otherwise replay uses the file modification time.
