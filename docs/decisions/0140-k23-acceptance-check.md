# 0140. The K-23 live Washington acceptance check

## Context

Spec section 13 asks, before the first pilot call, that "for 7 days, 100% of 350 sampled Washington events match the Legislature's website on bill, action, chamber, and date", with zero duplicate alerts and zero alerts for bills with no real change. Week 1 of the build plan samples "50 random Washington events per day". K-23 runs this live from January 11 to 18, 2027. The spec does not say how events are drawn, what "match" means for each event type, what counts as a duplicate when the database already makes `(bill, type, dedupe_key)` and `(user, event, channel)` unique, or how a "real change" is proven.

## Decision

**Command.** `python -m kestrel_ingest.acceptance.wa --report <path> [--date YYYY-MM-DD] [--sample 50] [--seed N] [--raw-dir DIR]` (`services/ingest/src/kestrel_ingest/acceptance/wa.py`). It checks one Pacific day, by default yesterday, and writes a Markdown report. Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | every check passed on a full sample |
| 1 | a check failed, or the day had no checkable event (an empty day shows nothing, so it cannot pass) |
| 3 | every check passed, but the day had fewer checkable events than `--sample`; the report and stdout print the shortfall against 350 over 7 days |
| 2 | usage or setup error |

**Read-only, with one write.** It connects with `KESTREL_ACCEPTANCE_DATABASE_URL`, else `KESTREL_INGEST_DATABASE_URL` (the dispatcher role, which reads core, ingest, and `app.deliveries`), and sets the session to read-only transactions, so the server refuses any write. Its one write is the shared request pacing: it refuses to start unless `KESTREL_SHARED_PACING=1` (set by `infra/worker/run.sh`), so the `PoliteClient` reserves its request slots in `ingest.host_pacing` through its own connection, as every fetcher does (decision 0079), and the check, the live runner, and the archbox together stay at 1 request per second to `wslwebservices.leg.wa.gov`. Without shared pacing the check's file-lock spacing would not see a fetcher on another machine. That table holds no data. The official payloads it reads are saved as files under `--raw-dir` (default `<report>.raw/`), not in R2 and `ingest.raw_objects`: the check is not ingestion, and rule 3's purpose (re-examine without re-crawling) is kept by the files. It reads the runs' archived payloads from R2 when `R2_ACCOUNT_ID` is set (read credentials), else from `KESTREL_RAW_DIR`, as the live runner stores them.

**Sampling.**
- Population: Washington events detected on the day (`core.bill_events.detected_at` within the Pacific day, midnight to midnight `America/Los_Angeles`) by `live` runs, of the types the WSLWS bill record covers. `fiscal_note.added` (OFM) and `amendment.changed` are counted in the report but not sampled.
- Size: 50 per day by default, so 7 days give the spec's 350. A day with fewer exits 3 and prints the shortfall; it is added to a later day's `--sample`. A day with none exits 1.
- Seed: the day as `YYYYMMDD` unless `--seed` is given. Python's `random.Random(seed).sample` over the sorted event ids, so the same day, seed, and database give the same sample. The report prints the seed and the command to draw it again.

**Matching.** Each sampled bill is read again through `WashingtonAdapter.fetch` and `parse` (the adapter's own code, six requests per bill) and normalized. The event matches when the bill identifier matches and:

| Event | The official record has |
| --- | --- |
| `action.added` | an action with the same action hash (rule 8) at the occurrence in the dedupe key, and the stored date, chamber, and description equal it |
| `action.removed` | no such action |
| `bill.introduced` | the same introduced date |
| `stage.changed` | the alert's from and to stages equal the event key, and the stage machine over the official actions makes that transition on the stored date |
| `bill.enacted`, `bill.vetoed` | the stage machine reaches that stage on the stored date |
| `vote.recorded` | the roll call (source key) on the stored date and chamber, with the same motion and equal reported counts |
| `version.added` | the version URL, with the stored version date |
| `sponsor.changed` | the sponsor name listed (add) or not listed (remove) |
| `hearing.scheduled`, `hearing.changed` | the agenda, held on the stored Pacific date, with the stored status, start time, and room |
| `bill.removed` | no listing for the bill |

**An independent reader.** The adapter's parser made the events, so a check through it alone would grade itself. `read_raw` reads the raw `history` and `rollcalls` XML with no adapter code, and `action.added` and `vote.recorded` events must match it too:
- an action: a history line with the stored description (whitespace and case aside) whose `ActionDate` is the stored Pacific date, printed at least as many times on that day as the event's occurrence (counted within one version label's copy of the history, which the source repeats per label);
- a roll call: the `Agency`, `SequenceNumber`, and `VoteDate` of the key, with `Agency` (House, Senate) as the chamber, the same motion, and the four counts (`YeaVotes`, `NayVotes`, `AbsentVotes`, `ExcusedVotes`) equal to the stored counts. The stored count keys must all be cast positions the schema allows (`aye`, `nay`, `absent`, `excused`, ...), never `yea`, `yes`, or `Y` (rule 9).

A WSLWS history line has no chamber (only `BillId`, `HistoryLine`, and `ActionDate`). An action's chamber is inferred by the adapter (`history.annotate` follows the bill between chambers), so it is checked against the adapter's reading only. This is a limit of the source, not of the check; the spec's "chamber" is checked independently for roll calls only.

**Superseded events.** The record is read a day later, so a fact can be undone before the check. An event whose fact is gone from the record (an action no longer listed, a hearing moved or cancelled), with a later `action.removed` of the same key or a later `hearing.changed` of the same agenda, is checked against the payloads its own run archived (rule 3), through the adapter's parse and the independent reader. It counts as matched, and is listed as superseded, only if those payloads had the fact; if they did not, it is a mismatch. If they cannot be read (no raw store, a missing object), it is unchecked, which fails the check. A present fact with a wrong date, chamber, or wording is never excused by a later event. A bill whose read fails leaves its events unchecked, which fails the check (run again).

**Duplicates.** A duplicate is two event ids with the same fact about one bill key (session and base number, so two stored rows for one bill still collide, rule 6):

| Event | Same fact |
| --- | --- |
| `action.added` | the action hash without the occurrence. Two events of one occurrence repeat each other. Occurrence n repeats occurrence n-1 when n-1 was announced by an earlier run, unless the history archived by the later run prints the line n times on that day (two identical actions on one day are real); with no readable archive it is flagged. Two occurrences from one run are two lines of one history. |
| `vote.recorded` | the date, chamber, ayes, nays, and the normalized motion, from any source. A roll call without both tallies keeps its own key, so unreadable tallies never merge every roll call of a day and chamber. |
| `sponsor.changed` | the normalized sponsor name and the change (add or remove) |
| `version.added` | the version label and date, so one version under a second URL is a repeat |
| `bill.introduced`, `bill.enacted`, `bill.vetoed`, `bill.removed` | the type |
| every other type | the type and dedupe key |

Day events are compared with every event of the same bill key, and day deliveries with every delivery to the same user and channel. The literal cases (one event stored twice, one event delivered twice to one user and channel) are checked too. An alert is a delivery with status `sent`, dated by `sent_at`: a suppressed, failed, or pending delivery reached nobody, and a digest sent after midnight belongs to the day it went out.

**No real change.** Each alert sent on the day fails when its event:
1. comes from a run that is not `live`; or
2. is about the bill's own content (every type but `hearing.changed`, `fiscal_note.added`, and `amendment.changed`) and the bill's `changed_at` is older than the event's `detected_at` (both are the commit's `now()`, so a changed commit makes them equal or `changed_at` later); or
3. comes from a run in which every WSLWS payload of the bill (URLs with `billNumber=N`, `namedLike=N`, or `billId=... N` and the biennium) has the same SHA-256 as the previous fetch of the same URL by a run with status `succeeded` (a failed or partial run is no baseline). For an event with no bill payload in its run, the same test applies to the run's other payloads, leaving out the all-bills feed (`GetLegislativeStatusChangesByDateRange`, whose date range moves every run) and URLs with no previous fetch; with nothing left to compare it fails, because no change can be shown.

Rule 2 passes outright only when `changed_at` equals `detected_at`: the content hash moved in the event's own commit. When the bill changed again later, `changed_at` proves nothing about the event's commit, so the run must have written a row of the fact: the `core.bill_actions` row of the action, the `core.votes` row of the roll call, or the `core.bill_versions` row of the version URL, and for any other type a row of the bill in one of those tables, with `last_run_id` equal to the event's run (the commit sets it only when it inserts or changes the row). Failing that the alert is reported as unproven, which fails the check: it is not a pass, and the report lists it apart from proven failures.

Rule 3 catches an alert caused on our side, such as a parser change that moves the content hash with no new data from the Legislature.

## Runbook (January 11 to 18, 2027)

On the worker server, as the deploy user, after each Pacific day (any time after 1:00 AM Pacific, 09:00 UTC, so the evening floor sessions are in):

```
cd /srv/kestrel
infra/worker/run.sh python -m kestrel_ingest.acceptance.wa \
  --report /var/log/kestrel/k23/$(TZ=America/Los_Angeles date -d yesterday +%F).md
```

`run.sh` loads `/etc/kestrel/worker.env`, which already has `KESTREL_INGEST_DATABASE_URL`, `KESTREL_BOT_DOMAIN`, `SCRAPER_CONTACT_EMAIL`, and the R2 settings, and sets `KESTREL_SHARED_PACING=1`. The run takes about 6 seconds per sampled bill (50 events are usually 30 to 45 bills, so 3 to 5 minutes). A cron line can do the same at `7 9 12-19 1 *` (UTC) for the window; the owner adds it, this change does not. Reports and the official payloads (`<report>.raw/`) stay in `/var/log/kestrel/k23/`; copy the eight reports into the K-23 pull request or the task status when the window ends.

Each day must exit 0, or 3 with its shortfall carried to a later day's `--sample`. Exit 1 on an empty day means no live run wrote Washington events: check the live runner first. On a failure, the report lists each mismatch, unproven alert, or duplicate with the bill and event id; fix the cause at its root (spec section 13), and run the day again with the printed command to confirm. The task is done when 7 consecutive days pass and their samples total at least 350 events.

## Consequence

- The check can be run on any day before January, against any database, with no setup beyond the settings above.
- A mismatch in an Open States event for Washington (the secondary source) counts as a failure, because the spec samples Washington events, not one adapter's. Its roll call key is not a WSLWS key, so the independent reader fails it as well.
- An action's chamber has no independent source in WSLWS; a wrong chamber inference would pass both readers only if the adapter's inference and its parse agreed on it, which the existing parser fixture tests cover.
- An alert on a bill that changed again before the check, for a fact with no action, version, or roll call row written by its run (a sponsor change alone, for example), is unproven and fails. That is the intended strictness: the check shows a real change or says it cannot.
- No new fixture was recorded: the tests replay HB 1710's recorded third reading (2026-02-12), read the recorded final payloads as the official record, and use the live run's archived payloads in the scratch raw store for superseded events.
