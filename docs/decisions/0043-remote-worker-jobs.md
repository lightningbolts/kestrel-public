# 0043 Remote worker jobs: the K-03 load from GitHub Actions, and Open States for every state

- Date: 2026-11-22
- Task: K-36 (finishes the open parts of K-03 and K-06)

## Context

The owner asked on 2026-11-22 for the K-03 Open States backfill to run on the production worker
server, started from a local session but run remotely, and for the Open States scrapers to be
scheduled for every state. Decision 0004 lists the K-03 steps (restore, backfill, size report)
and decision 0034 adds the staging Postgres and `--since 2024`, but nothing ran them: AGENTS.md
section 7 says production changes go through CI only, and the deploy workflow can only deploy.
Cron ran Open States for Oregon alone (decision 0014).

Open points:

1. The restore and backfill take hours, longer than any SSH session or Actions job should stay
   open.
2. A live Open States run for a state with no history in core would write its first run as new
   bills, with events, so the history would turn into alerts (rule 5).
3. Oregon is already live from Open States. Its bills in core are newer than the dump.
4. Which states the pinned scrapers support without breaking a hard rule.
5. Whether the worker server has room.
6. Open States ids are not stable across databases. openstates-core gives every object it
   imports for the first time a random UUID id (`ocd-bill/<uuid>`, `ocd-vote/<uuid>`); a later
   import into the same database finds the object by its natural keys and keeps the id. The
   dump comes from the upstream Open States database and the live runs import into our own
   `os`, so the same bill and the same roll call have different ids in the two. The reader uses
   the os id as the source key of bills (`core.bill_source_ids`), votes, and committees.

## Decision

1. **A dispatch-only workflow.** `.github/workflows/worker-job.yml` runs by `workflow_dispatch`
   only, from `main`, with the `production` environment, the deploy workflow's SSH secrets, and
   `BatchMode`. Its one input is a fixed choice: `k03-start`, `k03-status`, or `scrapers-status`.
   It runs `cd /srv/kestrel && infra/worker/job.sh <job>` at the commit the worker has deployed,
   writes the output to the step summary, and stops after 10 minutes. It checks out nothing.
   Production changes still go through CI: a person starts the workflow, never a shell on the
   server.
2. **An allowlist on the server.** `infra/worker/job.sh` takes exactly one name from its list
   and no arguments. Anything else exits 2. `k03-start` launches the job with `setsid nohup`,
   with every descriptor off the SSH session, and prints its PID; a second start while one runs
   does nothing.
3. **The K-03 job** (`infra/worker/jobs/k03-backfill.sh`), one run at a time under `flock`:
   1. preflight: the worker.env values it needs, a staging URL on `127.0.0.1:5433` only, the
      client tools, and free disk (60 GiB, plus 11 GiB when the dump is not on disk yet);
   2. starts the staging Postgres (decision 0034);
   3. `scripts/openstates/restore-dump.sh`, for the newest month with a manifest on disk, else
      the newest month Open States has published (this month or last). Skipped when the
      manifest exists. A dump already downloaded in full is passed with `--file`;
   4. `python -m kestrel_ingest.openstates.backfill --manifest <manifest> --since 2024`, with
      `OS_DATABASE_URL` set to the staging URL and core written as `kestrel_normalizer`. It
      sets these for its own process only and hands `run.sh` an empty env file, so worker.env
      cannot override them and the live runners' settings stay as they are;
   5. the size report, `/var/lib/kestrel/reports/k03-size-report-<date>.md`;
   6. touches `/var/lib/kestrel/openstates/k03-done`, then stops the staging container (its
      data stays on disk).

   It logs to `/var/log/kestrel/k03-backfill.log` and keeps
   `/var/lib/kestrel/openstates/k03.status` (`running <step> <time>`, `done <time>`, or
   `failed <step> <time>`). A rerun skips a finished restore and a finished backfill for the
   same month, and does nothing once `k03-done` exists, unless `--force` (not offered by the
   workflow). The script body is one function, so a deploy during the run cannot change the
   steps under it.
4. **Backfill silence.** The backfill passes `run_kind="backfill"` to the shared committer,
   which calls `core.record_event()` only when the run kind is not `backfill`. Deliveries come
   only from the `match_event` jobs that call queues, so no event means no delivery.
   `test_backfill_writes_no_events_or_deliveries` checks it.
5. **Live bills win over the dump.** In a state that has Open States live runs (Oregon), the
   backfill keeps every bill core holds as the live runner last wrote it and loads only the
   others (`kept_live` in the run's counts). Otherwise it would roll those bills back to the dump
   and mark their newer actions removed. The live copy is found by bill identity (rule 6:
   jurisdiction, two-year session, bill type, and base number), the way the committer finds a
   bill, never by Open States id (point 6 above). A bill counts as live when its
   `raw_object_id` is a live scrape payload (`openstates-scrape://<abbr>/bills`). The check
   locks the bill row (`for update`) until the backfill's own commit, so a concurrent Oregon run
   cannot write it in between. In the size report, Oregon's "match" column can read "no" for
   this reason.
6. **No alerts for history after the dump** (rule 5), in two layers:
   1. *The first live run of a state is a baseline.* `live run` treats a run as a baseline when
      the state has no live cursor in `ingest.cursors` yet and has a finished Open States
      backfill run. The baseline writes every bill through the committer with
      `run_kind="backfill"`: rows, no events, no deliveries. It is logged as a `backfill` run
      with `baseline: 1` in its counts, and it saves the cursor, so the next run is live and
      reads only what changed. This covers everything that can differ between the upstream
      dump and our first import, not only ids: an action reworded by a newer scraper would
      otherwise read as a new action. The cursor, not a marker file, records that the live
      database was imported, because the cursor and the rows it covers are written by the same
      runner in the same database; a file on the worker could disagree with the database after
      a restore. Oregon already has a cursor, so it stays live. A state with no backfill (none
      today) still gets a live first run, as before.
   2. *A re-keyed roll call is the same roll call.* In the committer, a vote whose source key
      is not stored takes over the same source's stored vote on that bill that says the same
      thing (chamber, date, motion in lower case with spaces collapsed, ayes, and nays) and is
      no longer published under its old key. The stored row gets the new key, keeps its id and
      its count check (decision 0025), and records no `vote.recorded`. Loose votes (no bill) are
      matched the same way within their session. This covers an `os` database that is rebuilt
      later, after the baseline. Bills already match by identity, and actions by
      `action_hash` (rule 8), so neither depends on os ids.

   The cost: the baseline also stays silent about real changes between the dump's month and
   the state's first live run (up to about five weeks). Those bills are still current in core;
   only their alerts are skipped. Committees are keyed by os organization id, so a re-imported
   committee gets a second `core.committees` row with the same name; that writes no events.
   `test_a_re_keyed_roll_call_is_not_news_and_a_new_one_is` (a second import with new ids for
   the bill and a roll call, plus one new roll call: exactly one `vote.recorded`) and
   `test_the_first_run_after_the_dump_backfill_is_a_silent_baseline` check it.
7. **Every state.** `infra/openstates/scheduled-all.sh` runs hourly from one `flock -n -o` cron
   line, in place of Oregon's line. It calls `scheduled-run.sh <abbr> <scrapers>` for each state,
   which keeps each state's own lock and its `live due` pace (every 6 hours in session, daily
   out of session).
   - Oregon runs at every pass, before the gate and outside the cap, as it did on its own line.
   - Every other state waits for `k03-done`.
   - At most `OPENSTATES_MAX_PARALLEL` (default 2) of the others run at once. Each run holds a
     slot lock file for its whole length, across passes, and a crashed run frees its slot. When
     no slot frees within `OPENSTATES_SLOT_WAIT` seconds (default 120), the pass stops and the
     next one starts at that state, so one long scrape never blocks the hourly pass or Oregon.
   - It deletes scrapelib cache files older than `OPENSTATES_CACHE_DAYS` (default 2) days: the
     scrapers write the cache on every run and never read it, so it would grow without end.
   - Scrapers come from the pinned commit's own lists: `bills votes` for Connecticut, Iowa,
     Kansas, Maryland, Massachusetts, New Mexico, Texas, Puerto Rico, and Oregon, which have a
     separate votes scraper; `bills`, whose bills carry their votes, for the rest.
8. **Run-time programs in the scraper image.** Some pinned scrapers call programs, not
   libraries: New Mexico's bills scraper reads the Legislature's Access database with
   `mdb-export` (mdbtools), and the PDF bills and roll calls of Florida, Iowa, Illinois,
   Kentucky, Louisiana, Massachusetts, Maryland, Missouri, Mississippi, Nevada, South Carolina,
   and West Virginia go through `pdftotext` or `pdftohtml` (poppler-utils). The apt packages
   `mdbtools` and `poppler-utils` are added to the isolated scraper image
   (`infra/openstates/Dockerfile`), inside the GPL boundary (rule 22); its build fails when one
   of the three programs is missing. A search of the pinned scrapers for other programs found
   only `curl` in Oklahoma's `curl_lxmlize`, which no scraper calls, so curl is not added.
9. **Not scheduled:**

   | State | Reason |
   | --- | --- |
   | Washington | robots.txt disallows the scraper's hosts; the fast adapter is the live source (decision 0014) |
   | California | The scraper reads a MySQL copy of the Legislature's downloads, which the image does not have |
   | District of Columbia | The scraper needs `DC_API_KEY` (rule 1) |
   | Indiana | The scraper needs `INDIANA_API_KEY` (rule 1) |
   | New York | The scraper needs `NEW_YORK_API_KEY` (rule 1) |
   | Virginia | Before any scraper runs, Open States calls `get_session_list`, which asks the LIS session-list API with a `WebAPIKey` header, so even `csv_bills` depends on a key (rule 1). The `bills` scraper also reads `VA_API_KEY` |

   Later: decision 0045 amends rule 1 and schedules DC, Indiana, New York, and Virginia once
   their keys are on the worker. It also found that the session-list `WebAPIKey` above is a
   constant in the scraper source, not an issued key.

   A search of the pinned commit for keys (`getenv`, `os.environ`, `api_key`, `WebAPIKey`,
   `Authorization`, `key=`) in every other scheduled state's `__init__.py` and bills and votes
   scrapers found none read from the environment and no other session list that sends a key.
   One case for the owner to know: Georgia's bills scraper sends a bearer token it gets from
   `legis.ga.gov/api/authentication/token`, with a key computed from constants in the site's
   own public JavaScript. Nothing is issued to anyone or stored, so it is not a keyed API under
   rule 1, but it breaks when the site changes that script.

   That leaves 44 states and Puerto Rico in the dispatcher, plus Oregon. The history of every
   state, scheduled or not, is still loaded by K-03 from the dump.
10. **Georgia over plain HTTP.** Georgia's scraper fetches its SOAP service definitions from
    `http://webservices.legis.ga.gov/GGAServices/<service>/Service.svc?wsdl`, a URL fixed in
    the pinned scraper's `ga/util.py` with no setting to change it. An https URL would need a
    change to the GPL scraper code, which Kestrel does not patch, so Georgia stays scheduled
    with this risk: someone on the network path could alter the service definition and so the
    bill and vote data Georgia's runs import. The source is the Legislature's own site, every
    scrape's output is stored as the raw payload before it is read (rule 3), so a bad import
    can be found and replayed, and no credential crosses that connection. Bumping
    `OPENSTATES_SCRAPERS_SHA` to a commit that uses https closes it.

## Consequence

- **How to run it.** After this merges and the deploy workflow has run on the worker, dispatch
  `worker-job` with `k03-start`. Check progress by dispatching `k03-status`: it prints the status
  file, whether the process is alive, the last 80 log lines, free disk, and the size report once
  done. `scrapers-status` prints the last lines of every `openstates-*.log`. The size report
  then goes into `docs/decisions/0004-k03-openstates-backfill-size-report.md` by pull request,
  which closes K-03.
- **Worker disk** (2 vCPU, 8 GB RAM, 128 GiB, decision 0033). The dump is 10.8 GB. The restored
  `opencivicdata` tables are not measured yet; decision 0004 expects several times the dump, so
  the estimate is 30 to 50 GB. With the OS, the Docker images, and the scrape directories, the
  load needs about 50 to 70 GiB at its peak. The preflight refuses to start the restore with
  less than 60 GiB free, plus 11 GiB when the dump still has to be downloaded. If it refuses,
  attach a data disk first. Once the report is saved, the staging data
  (`/var/lib/kestrel/staging-pg`) and the dump file can go, since the dump is in R2 (spec section
  14). That is a manual step for the owner, not part of the job.
- **Worker CPU and memory.** The restore uses 4 `pg_restore` jobs and the staging Postgres, and
  shares the 2 vCPUs with the live runners for some hours. The scrapers then run at most three
  at a time (two slots plus Oregon).
- **Database.** Core is on Supabase Micro (1 GB RAM). The backfill writes every state's sessions
  from 2024 on, one bill per transaction, which will take many hours over the network and adds
  several GB to core. The all-state scrapers also fill `os` in the same database. Check the
  Supabase disk size and its autoscaling before `k03-start`.
- **Robots.** The image's wrapper checks robots.txt for every request (decision 0014), so a state
  whose hosts disallow the scraper fails its runs and shows it in its log. Decision 0014 found
  that redirects are not checked again on the target host; each new state's runs should be read
  in `scrapers-status` after the first day.
- **systemd.** `k03-start` relies on logind leaving processes alone when the SSH session ends,
  which is Ubuntu's default (`KillUserProcesses=no`).
