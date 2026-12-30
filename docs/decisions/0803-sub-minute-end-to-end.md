# 0803 Sub-minute end to end

K-900, 2026-12-19. Spec sections 5, 10 and 17. Builds on decisions 0018, 0036, 0366, 0726,
0772 and 0783.

## Context

Measured in production on 2026-12-19: match_event due-to-done p50 24 s, p90 125 s, p99 155 s;
index_text p50 156 s. One dispatcher pass ran matching, hold releases, email, Slack and the cache
purge in turn, so a slow outbound request held up the next match, and it slept a second after
every pass even with work waiting. The search index ran every five minutes. New York's update
feed stored a raw object on every run because the page's window timestamps change each time.

## Decision

1. **Three alert loops.** `python -m kestrel_ingest.alerts --only match|send|purge`, each under its
   own lock, started every minute with `--for 55` (decision 0366: an alert fix reaches production
   within a minute of a deploy). The lock is `flock -w 15`, not `-n`: a start whose predecessor is
   still finishing a pass waits for it instead of skipping, which would leave the loop down for a
   whole minute. The handlers, claims, retry rules and delivery uniqueness are unchanged. Without
   `--only` the process runs all three in turn, as before.
2. **Drain, then sleep.** `jobs.poll` runs a pass again at once while the last pass did work, and
   sleeps one second only after an idle pass.
3. **The search index polls.** `text.search_index --jobs --for 3595` starts every minute under the
   same `flock -w 15` and polls the same way, so index_text waits about a second, not up to five minutes. It is
   not the alert path, so an hourly restart for new code is acceptable (decision 0366, item 3). It
   joins `KC_FREE_RE` as `text.search_index --jobs` (slot.sh keys the module on its first argument,
   as for `congress.live`), so a manual `--backfill` still takes a slot.
4. **New York stores only a changed feed page.** The comparison hash leaves out the page's
   `fromDateTime` and `toDateTime`, and an empty page (no items, total 0) is not stored. A changed
   page is still stored intact before it is parsed (AGENTS.md rules 3 and 4).

Texas, Arizona and Montana already have change probes (decision 0772); nothing changes there.
Massachusetts bills join the slot-free pollers (`bills_live --hours 1 --every 30`). The probe hashes
the House calendar with only the `__RequestVerificationToken` values removed: two fetches three
seconds apart on 2026-12-19 differed in those values and nothing else (recorded as
`tests/fixtures/ma_malegislature_bills/k900/`). A probe waits 30 seconds after a run ends, so with
runs of up to 90 seconds there are one to three probes per two-minute cycle, at most about 2,160 a
day. The probe sends no validators, so the polite client asks for gzip and the page travels as
about 92 KB: about 0.2 GB a day on the wire (about 1.1 GB decompressed), under the 1 GB cap,
which is measured on the wire. A run never starts sooner than `every` seconds after the last one
ended, so a slow site gets a rest as the `*/2` line's skipped start gave it. The run's full cycle (both calendars,
agendas, and a rotation of every active bill) still runs every two minutes start to start
(`sweep_from_start`), as the `*/2` cron line ran it, so nothing is read less often than before.
Only a House calendar change is seen within a minute; the rest waits for the sweep as before.

The other sources the brief listed as left on cron keep their decision 0726 reasons. New Mexico
(`nm_nmlegis.live`) answers its changes only to a POST, and its 1.8 MB answer would cost about
2.6 GB a day polled each minute, so it stays on its line too. Idaho's
legislature page carries a WordPress nonce that a token-blind hash could ignore, but at 3.58 MB a
fetch, a minute probe would cost about 5 GB a day, so it stays on its line.

The match loop takes at most 100 jobs a pass (`MATCH_PASS`), so a pass is short during a burst and
the loop ends on time for the next minute's start; the next pass begins at once.

## Consequence

Four processes now hold a pooler connection outside `slot.sh`: the match and purge loops beside
the send loop, each for a minute at a time, and the search-index poller and the Massachusetts
bills poller, each for an hour. All use the transaction pooler.

The search index now runs all the time instead of at 5-minute starts, which supersedes decision
0687 item 5 (keeping the heavy hourly jobs off those starts): an index pass is one small batch
and never overlaps itself.

Measure event-to-match p99 and index due-to-done after deployment; the target is under ten
seconds. The coordinating session set `CACHE_PURGE_SECRET` in the worker's environment and as a
secret of the web app on 2026-12-19, with the owner's approval. With it set, the purge loop sends
within about a second of an event (`purge.run` each pass); before that every purge job expired.
Source publication, network and backlog still bound end-to-end time.
