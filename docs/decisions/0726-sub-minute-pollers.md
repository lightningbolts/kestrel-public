# 0726 Sub-minute pollers for the first batch of fast adapters

- Date: 2026-12-11
- Task: K-762
- Builds on: decisions 0149 (the fast adapter framework), 0303 (the health check), 0310 (leased
  connections), 0340 (the transaction pooler and the slot lanes), 0366 (K-288's continuous
  pollers), 0388 (the worker job set and the slot limiter) and 0461 (the idle pace between
  sessions)

## Context

Every fast adapter is a cron start: `python -m kestrel_ingest.adapters.<state>.live`, under
`flock -n` and `infra/worker/slot.sh`. Each start opens an `ingest.runs` row and takes a database
slot, even when the source has not changed, and a quiet start still loads `uv` and
`schema_guard`. The four runners in this batch started every 30 seconds to 1 hour:

| Runner | Cron before |
| --- | --- |
| `us_house_floor` | every minute, twice (one at the minute, one after `sleep 30`) |
| `us_senate_floor` | every 15 minutes |
| `us_schedules` | every 5 minutes |
| `nj_njleg.bills_live` | hourly, at 9 past |

K-288 (decision 0366) showed the pattern for `text.requests` and the text fleet: stay up for an
hour, ask one cheap question every few seconds, and open a run only when the answer is yes. Those
runners take no `kc-slot` slot (`KC_FREE_RE`). This decision applies the same pattern, with a
probe per source and a safety sweep, to the first batch of fast adapters.

## Decision

### 1. Poll mode in `fast.live`

`fast.main` gains `--hours H [--every S]`. With no arguments it is exactly one cron start, as
before. A runner opts in by passing `probe` (and its `jurisdiction_id` and `timezone`) to
`fast.main`; New Jersey's runner has its own `main`, so it calls the new `fast.serve` directly.
`fast.serve` is the loop:

- **Start run.** The first thing it does is the runner's `run`, exactly as a cron start does
  today: same cursor, same `run_cycle`, same events, same backfill rule (rule 5). A backfill
  that stops for time is caught and the poller goes on; the next cycle resumes it.
- **Probes.** In session, every `--every` seconds (default 15, never under 10) it calls
  `probe(client)`. `False` opens no run, writes nothing to R2 or `ingest.raw_objects` (rule 4),
  and writes no row of its own. `True` runs one cycle and counts a change. Under
  `KESTREL_SHARED_PACING` a probe's request still reserves the host's slot in
  `ingest.host_pacing`, as every polite request does (decision 0079).
- **Safety sweep.** If no run happened for `sweep` seconds (5 minutes in session), it runs a full
  cycle anyway. The parts a probe does not watch therefore refresh at least as often as today.
- **Session pace.** It reads `in_session(conn, jurisdiction_id, local_today(now, timezone))` at
  start and every 10 minutes. Out of session it neither probes nor sweeps faster than the
  source's `registry.idle_every` (decision 0461); it calls the runner at that pace and the
  runner's own `is_due` decides. A session that begins is seen at the next 10-minute check, with
  no restart.
- **Connection.** `fast.main` and New Jersey's `main` give it a `LeasedConnection`. After every
  cycle, and after the session check, `serve` calls `release()`, so an idle poller holds no
  server connection. A probe's request uses no such connection; under
  `KESTREL_SHARED_PACING` the shared pacing connection reserves its slot in
  `ingest.host_pacing`, as every request does (decision 0079).
- **Backoff.** A probe that raises (including a 429 or 503, which `SourceProbe` raises as
  `FetchFailed`) waits 30, 60, 120, then 300 seconds, and sweeps are skipped while it backs off.
  At the 5-minute cap it opens one failed `ingest.runs` row carrying the error, so the health
  check (decision 0303) still sees a source that is failing rather than one that polls quietly.
  A run that raises (a 429, a 503, a dropped network) is caught in the same loop: its failed run
  row is already written, the failure is logged, and the next sweep and probe wait on the same
  ladder, so a bad minute at the source does not end the poller. The wait and the carried errors
  both reset on the first success.
- **Exit.** After `--hours`, or on SIGTERM, it finishes the current cycle and exits 0. It prints
  one line per run, as `main` does now, and one summary line at exit: probes, changes, runs.
- **One client.** Probes and runs share the same `PoliteClient`, so rule 12's 1 request a second
  per host, `robots.txt`, and the rule 13 User-Agent apply to both.

`probe_args` turns `--hours H [--every S]` into numbers and every other argument list, including
an unknown one, into the old usage error; the usage line advertises `--hours` only for a runner
that passes a probe.

### 2. The probes

Each probe is a small object the runner builds. It keeps its own conditional-GET validators and
the SHA-256 of each URL's last body in memory, so an unchanged source costs a 304, and a host
whose ETag moves on every answer but whose bytes do not is not a change. The first sight of a URL
is its baseline (the start run just read it); a file that was missing and is now served is a
change.

- **`us_house_floor`:** a conditional GET of `floor_url(today)`. A new day's file is a change
  even before it exists, so the poller does not wait for the bytes to differ. After local
  midnight it also watches yesterday's file while the run's cursor still calls that day
  unfinished, so a sitting that runs past midnight is seen within one probe interval.
- **`us_senate_floor`:** a conditional GET of the newest file the run reads (`today - 1`). The
  run reads the last four days oldest first, but the newest file is the one LIS posts and edits;
  the safety sweep catches an edit to an older file. A file not posted yet (404, or senate.gov's
  "file not found" page served with 200) is the missing state, not a change from its
  per-request bytes, and becomes one when LIS publishes it.
- **`us_schedules`:** conditional GETs of the two Bills This Week files (`mondays(today)`) and
  the Senate hearings list. A week not posted yet is docs.house.gov's 200 "File Not Found" page,
  also treated as missing. The 23 House committee feeds keep their own 15-minute gate
  (`HOUSE_EVERY`) inside the safety sweep's full cycle.
- **`nj_njleg.bills_live`:** a conditional GET of each open Legislature's text database
  (`DB<year>_TEXT.zip`, about 1.5 MB zipped; the much larger `DB<year>.zip` Access file is not
  read). The site answers a conditional GET with 304 and gives a stable `Last-Modified`, so a
  probe costs headers and one download only on a real change. The alternative in the brief,
  leaving New Jersey on cron, was not needed.

One extra request per real change is accepted: the probe's 200, then the run's own fetch.

### 3. Cron and slots

Each converted runner has one crontab line, as decision 0366 did for the text requests:

```
* * * * * flock -n /tmp/kestrel-<name>.lock /srv/kestrel/infra/worker/run.sh \
  python -m <module> --hours 1 >> /var/log/kestrel/<name>.log 2>&1
```

The House floor's two lines (the minute and the `sleep 30`) become one. None of the four goes
through `slot.sh`. Their module keys are added to `KC_FREE_RE` in `infra/worker/slot.sh`, so a
manual start that does go through the script is also slot-free. Their own `flock` keeps one copy
of each at a time, and the one-minute schedule restarts the poller within a minute of an exit, so
a deploy reaches it within a minute. `test_k315_crontab.py` and the New Jersey test's crontab
assertion list the new lines.

### 4. Freshness targets

Alembic revision `k762_poll_targets` sets `ingest.freshness_targets.target` to `15 minutes` for
`us-house-floor`, `us-senate-floor`, `us-schedules` and `nj-njleg-bills`, inserting a row where
one is missing and leaving `in_session_only` as it is. `packages/schema/schema.sql` carries the
same four rows. The registry entries gain the same targets, because the K-105 test requires the
registry and the stored row to agree; nothing else in the registry changes, and the out-of-session
idle paces stay 5 minutes, 15 minutes, 5 minutes and 1 hour.

The 15-second probes give the speed. The target is only the health check's staleness bound, so it
must not be shorter than the interval between the checks that refresh it: on a quiet source a probe
returns False and writes no run, so the last success is the 5-minute safety sweep. A 2-minute
target would make the health check (which opens an incident after two stale checks) open and close
incidents all session. Fifteen minutes is three times the sweep, the same margin decision 0366
gave Idaho.

### 5. After the fetch

Every event of these four runners reaches `core.bill_events` inside the run itself:

- the House and Senate floor runners call `pipeline.commit.record_events` after
  `pipeline.early.record_hint`;
- `us_schedules` writes hearings through `pipeline.commit.commit_meeting`, which calls
  `record_events`;
- New Jersey writes bills through `pipeline.commit.commit_snapshot`, which calls `record_events`.

No later cron step is on the path. `pipeline.restage` (daily, at 11:07) rebuilds a bill's stage
from its actions and is not a prerequisite for an event; the normalizer does not touch these
sources' in-run writes; `insights` only reads. So no step is run at the end of a cycle. This also
means a cycle's event is alertable as soon as the cycle commits, as it is today.

## Consequence

- In session each converted source is seen within one probe interval (15 seconds by default). Its
  15-minute freshness target leaves the health check three 5-minute sweeps of slack.
- An idle poller opens one run per safety sweep (11 an hour with the defaults) plus the start
  run, not 60 or 120. It writes no raw object, and it holds no database connection between
  cycles. K-288's measurements of process starts and idle round trips apply in kind.
- Out of session the load is the same as the old cron at the source's idle pace. The hourly New
  Jersey rebuild is still read hourly out of session; in session its probe is a conditional GET
  every 15 seconds, which is headers only until the file is rebuilt.
- The House and Senate floor runners no longer make two starts a minute or four an hour; their
  probes are one conditional GET each, and a new day or a posted file is a run.
- The `us_schedules` probe adds conditional GETs of two small House files and the Senate list
  every 15 seconds in session. The committee feeds still cost their 23 requests but only when
  their own `HOUSE_EVERY` gate is due, about every 15 minutes, as before. If a host objects, the
  probe interval can be raised with `--every` on that one crontab line; the minimum is 10
  seconds.
- Left out, with reasons:
  - a probe for the committee feeds: their own run already reads them at most every 15 minutes,
    and the safety sweep runs the full cycle every 5 so the gate is reached on time;
  - a HEAD-only probe for New Jersey: the site answers the conditional GET with 304, so a HEAD
    would save nothing on an unchanged file and would lose the ETag comparison;
  - a per-source probe interval: one `--every` for the batch keeps the crontab simple; a source
    that needs a slower probe passes its own `--every`;
  - restarting a poller on deploy before its hour is up: the one-minute schedule starts a new one
    after the current one exits, as decision 0366 accepted.
- Decision numbering: K-760 was using 0722 at the same time. This file keeps 0726.

## 2026-12-11: second batch

Thirty-one more runners are converted, in thirty jurisdictions (Minnesota and Pennsylvania have
two each). Each now has one crontab line, `* * * * * flock -n <lock> ... run.sh python -m <module>
--hours 1`, without `slot.sh`; its module joins `KC_FREE_RE`; it probes every 15 seconds in
session and keeps its target unchanged. The target is only the health check's staleness bound,
and a poller's 5-minute sweep keeps every one of them fresh, so no migration is needed. Four
targets stay above 15 minutes on purpose: `il-ilga` (2 hours), and `la-legis`, `mn-revisor` and
`pa-palegis` (1 hour), because each run also rotates through every bill page and the target is the
time a full turn takes (`test_k134_la_legis_db.py` checks Louisiana's budget against it).

Converted: `adapters.ak_basis.live`, `adapters.ar_arkleg.bills_live`, `adapters.co_leg.live`,
`adapters.dc_lims.live`, `adapters.de_legis.live`, `adapters.ia_legis.live`,
`adapters.il_ilga.live`, `adapters.ks_kslegislature.live`, `adapters.ky_lrc.live`,
`adapters.la_legis.live`, `adapters.md_mgaleg.live`, `adapters.me_legislature.live`,
`adapters.mi_legislature.live`, `adapters.mn_legislature.live`,
`adapters.mn_legislature.actions`, `adapters.mo_legislature.live`,
`adapters.ms_billstatus.live`, `adapters.nc_ncleg.live`, `adapters.ne_legislature.live`,
`adapters.ny_nysenate.live`, `adapters.ok_okhouse.live`, `adapters.or_olis.live`,
`adapters.pa_palegis.live`, `adapters.pa_palegis.votes`, `adapters.pr_sutra.live`,
`adapters.ri_rilegislature.live`, `adapters.wa_wslws.live`, `adapters.wi_legis.live`,
`adapters.wv_wvlegis.live`, `adapters.wy_wyoleg.live`, `adapters.us_senate_press.live`.

Left on cron, with the reasons beside each runner's `main`:

- `ar_arkleg.live`: it has no change list. Its first request is the bill page of the first bill
  core calls recent, and whether a roll call appeared is only known by reading each such page, so
  a probe would watch one arbitrary bill and call the source quiet.
- `mt_legmt.live`: the first request that tells whether anything changed is the change list's
  POST search, and `SourceProbe` sends only a conditional GET. The GET search the lag check names
  has no status filter, so it shows only the lowest bill ids and misses most changes.
- `sc_statehouse.live`: the first request is the same `statusact.php` status activity report the
  run reads, one to two megabytes of HTML with no ETag or Last-Modified, so a 15-second probe
  would download it again every time. Its own 5-minute start is the cheap check.
- `ut_legislature.live`: `billlist.jsp` only lists new bills and new versions and a live run reads
  it at most once an hour (`LIST_EVERY`); a run the probe opened would skip the listing, so the
  change it saw would wait for the hourly read. The listing is 261 KB with no validators and the
  host asks for a 10-second Crawl-delay.
- `va_lis.live`: in session a run serves the hub for `LIFETIME` (55 minutes), so under
  `fast.serve` every run a start or probe opens blocks for 55 minutes and the probe never runs in
  the window that matters. The runner is already push-based and does its own 5-minute CSV gap
  fill (`CSV_EVERY`).
- `vt_legislature.live`: it has no change list, feed or index: its first request is roll call
  number n, the next unread one, and a number not taken yet answers 404. The reason to stay is
  the site's 30-second Crawl-delay: a probe every 15 seconds would take every other slot from the
  sequential read.
- `vt_legislature.milestones`: the two Bills Passed lists cost at least 60 seconds at the site's
  30-second Crawl-delay, and `fast.serve` sets the next probe 15 seconds after the last one
  started, so back-to-back probes would take every slot on legislature.vermont.gov and starve the
  roll call runner on the same host.
- `mo_legislature.journal`: it has a probe, but its run has no `is_due` gate, so a 5-minute sweep
  would re-read its pending PDFs 12 times an hour. Its daily cron line is unchanged.

New Hampshire stays on its archbox units: `gc.nh.gov` closes every connection from Kestrel-1's
address, so `nh_gencourt.live` is not on the worker server at all (decision 0502).

## 2026-12-11: third batch

Three more runners are converted: `congress.live billstatus` (every 10 minutes), `congress.live
votes` (every 5 minutes) and `adapters.nj_njleg.live` (New Jersey votes, every 2 hours). Each now
has one crontab line, `* * * * * flock -n <lock> ... run.sh python -m <module> [<subcommand>]
--hours 1`, without `slot.sh`. `KC_FREE_RE` keys `congress.live` on its subcommand, so
`billstatus` and `votes` are slot-free while `votes-backfill` keeps its slot. Their freshness
targets are unchanged: `govinfo-billstatus` stays 30 minutes, `us-votes` stays 15 minutes, and
New Jersey's vote runner had none. No migration is needed, and the 5-minute safety sweep keeps
all three at least as fresh as the old cron.

The probes:

- **`congress.live billstatus`:** a conditional GET of the govinfo BILLSTATUS batch RSS feed, the
  first request the run makes, fingerprinted by its batch guids. A new `lastBuildDate` over the
  same batches is not a change. The feed is public, so no key can reach an error message. The
  run's own retry loop still handles a transient 403 or 503 when the probe opens it.
- **`congress.live votes`:** the House half reads the floor runner's cursor (`named_rolls`), the
  same `rolls` map the run stops at, and the Senate half is a conditional GET of the Senate's vote
  menu, fingerprinted by its roll call numbers. A menu that repeats the same numbers under a new
  stamp is not a change; a new roll call in either chamber is, once the floor runner's cursor has
  it. The probe watches the cursor rather than the Clerk's floor summary so it never wakes the run
  ahead of the floor runner that commits that number: the run stops at `named_rolls`, so a roll
  call the summary names but the cursor lacks would otherwise be skipped until the 5-minute sweep.
  When the floor runner is stale (`named_rolls` returns None), the probe falls back to the floor
  summary. A new House day or Senate session is a change too, so the probe does not wait for the
  first roll call of the day. This makes an alert for a House roll call follow the floor runner's
  committed cursor by one probe.
- **`adapters.nj_njleg.live`:** a conditional GET of each floor vote zip the run reads (`A<year>.zip`
  and `S<year>.zip` for the open Legislatures), with the run telling the probe which files those
  are. The zip is small, rebuilt each morning, and answers with a stable `Last-Modified` or ETag,
  so a quiet poll costs headers only.

Left out: none of the three. `votes-backfill` is not a poller: it remains the manual command of
decision 0415, and slot.sh's subcommand key keeps it on a slot.

Between sessions the three keep their old cron paces (`billstatus` 10 minutes, `votes` 5
minutes, New Jersey votes 2 hours) rather than the registry's once-a-day default, by passing the
pace to `fast.serve`; Congress's dated session covers its full two years, so in practice it
probes all year.

## 2026-12-12: fourth batch

Five more runners are converted. Each now has one crontab line, `* * * * * flock -n <lock> ...
run.sh python -m <module> --hours 1`, without `slot.sh`; its module joins `KC_FREE_RE`; it
probes every 15 seconds in session and keeps its freshness target unchanged. The 5-minute
safety sweep keeps every one at least as fresh as before, so no migration is needed.

Converted:

- **`adapters.al_alison.live`:** the run's own change list, trimmed and sent as a GET with the
  run's `since` and `afterId` (the run tells the probe both through `note`), compared by its
  changed count, each changed bill's id and history digest, and its new-bill count rather than
  the response's bytes (the site sends no ETag, the answer may carry a per-request field, and
  bills tied on today's action date may come back in another order), plus conditional GETs of
  REST's `/meetings` and `/agendas`, compared by the ids and dates of their rows. The run tells
  the probe its watched sessions, so the probe watches exactly what the run reads.
- **`adapters.ma_malegislature.live`:** each court's Senate roll call list, compared by its roll
  call numbers, and a HEAD of the next House roll call PDF the run will read (the number after
  the newest stored). The 404 is the missing state; the first sight of a number is the baseline,
  and a number that appears is a change. Between sessions it keeps the old hourly pace.
- **`adapters.nd_legis.live`:** conditional GETs (If-Modified-Since) of `assemblies.json` and the
  current assembly's `bills.json` and `roll_call.json`. A 304 is unchanged; a 200 is compared by
  its SHA-256, so an mtime bump with the same bytes is not a change. This is the cheapest 304 of
  the batch.
- **`adapters.ct_cga.live`:** a listing of the two vote folders (`/2026/vote/{h,s}/pdf/`) through
  the same anonymous FTP access the run uses. `SourceProbe` is HTTP-only, so the adapter has a
  small FTP probe that compares the LIST lines (each file's time, size and name). The run tells
  the probe the session year whose folders it reads. Between sessions it keeps the old hourly
  pace.
- **`adapters.ga_legis.live`:** each watched session's two vote lists, compared by roll call id.
  The runner already derives the site's bearer token in code, so the probe reuses one
  `api.GeorgiaClient` across probes: the token is cached until a call answers 401, exactly as a
  run keeps it. Only the vote lists are read (cheap GETs); a status change still waits for the
  search sweep, as it does today. No token or key can reach an error.

Left on cron, with the reasons beside each runner's `main`:

- `ca_leginfo.live`: the nightly `pubinfo_<Day>.zip` is cheap to check, but the data is written
  nightly (about 05:20 UTC), so a 15-second probe adds nothing between builds. It keeps its
  hourly line.
- `sd_legislature.live`: the run's trigger is a 3.7 MB (about 505 KB gzipped) `BillStatus`
  body with no validators; hashing it after decompression every 15 seconds is about 3 GB a day.
  A 5-minute start is the cheaper check.
- `oh_solar.live`: the legislation list is 6.2 MB raw (about 460 KB gzipped) with no validators
  and no page-size option, so a probe is the whole list every time. The calendar list is small
  but covers only calendars and agendas, not bill actions.
- `hi_capitol.live`: the six status reports are about 9 MB, and the House report alone is 3.2
  MB; six big reads per probe is too heavy.
- `id_legislature.live`: the status table is 3.58 MB with no validators, and the page carries a
  WordPress nonce, so the raw SHA differs anyway. A probe would download the table every time.
- `nm_nmlegis.live`: the vote and final PDF folders a probe could watch would miss ordinary
  action changes; the action list is the 1.8 MB POST the run already makes. Its 15-minute cron
  line stays.
- `fl_flhouse.live`: the citator is rebuilt about once a day, and the real signal is each
  calendared bill's `billsdetail.aspx` page, which has no cheap change check. It keeps its
  10-minute line.
- `tx_tlo.live`: the FTP MDTM of `history_periodic.xml` is the run's list, but `SourceProbe` is
  HTTP-only and the file is rewritten hourly, so a custom FTP probe would only move a change
  from within 10 minutes to within 15 seconds of that rewrite. It keeps its 10-minute line.
- `tx_witness.live`: the witness lists are a multi-level folder listing, not one cheap check,
  and the run is hourly. It keeps its hourly line.
- `nv_nelis.live`: NELIS has no change list and no conditional GET; the bill trees list bills
  only, and actions live in each bill's Overview tab. It keeps its 5-minute line.
- `in_iga.live`: the IGA API is keyed and has no change list (decision 0163), so there is
  nothing cheap to probe. It keeps its 5-minute line.
- `az_legservice.live`: the change list is a keyed SOAP POST, not a GET, and
  `az_legservice.testimony` has no sign-in change list (decision 0548). They keep their
  schedules.
- `ma_malegislature.bills_live`: the House calendar carries a per-request
  `__RequestVerificationToken`, so a byte SHA differs on every fetch and there is no ETag; the
  hearings list is 312 KB. It keeps its 2-minute line. The roll call runner above is separate.

`ma_malegislature.live` is not in the registry, so it passes `idle=3600.0` to `fast.serve` to
keep its old hourly pace between sessions; `ca_leginfo` and the other states above keep their
cron lines untouched.

