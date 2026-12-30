# 0014 Open States scraper runner and source precedence

- Date: 2026-11-20
- Task: K-06

## Context

K-06 runs the Open States scrapers on our own server, one state at a time, so the `os` schema stays current after the K-03 backfill. The normalizer then has to write the changes to `core` as a live run, with events.

Several things the spec leaves open:

- How the GPL scrapers run without Kestrel code importing them (rule 22).
- How a scrape gets a raw payload (rule 3) and a cursor.
- Spec section 5 says the Washington fast adapter is primary and Open States "only fills fields that the fast adapter lacks". Decision 0008 left that rule open for the bill row.
- Decision 0007 expected `deploy.sh` to gain a `docker compose up -d --build` line.

## Decision

1. **Image.** `infra/openstates/Dockerfile` builds openstates-scrapers at one pinned commit (`OPENSTATES_SCRAPERS_SHA`, fetched with `ADD` from git, without `.git`). It installs the scrapers from upstream's own `uv.lock` (openstates-core 7.0.0, MIT, with the GPL-3.0 scrapers) and runs as a non-root user.
   - GPL code exists only in this image.
   - `scripts/checks/licenses.py` now also fails on any `import openstates`, `scrapers`, or `spatula` in a `.py` file outside `infra/openstates/`.
   - The normalizer reads `os` only through SQL and stores the scrape output as bytes. It never parses that output.
2. **Crawl rules in the image.** `kestrel_os_update.py` wraps `os-update`. Before the scraper loads, it replaces `requests.Session.request`, which scrapelib and the scrapers' own HTTP clients both go through, so that every request:
   - sends `Kestrel/<version> (+https://<KESTREL_BOT_DOMAIN>/bot; <SCRAPER_CONTACT_EMAIL>)`, and the run refuses to start without both values;
   - obeys robots.txt for each host, except hosts in `KESTREL_ROBOTS_EXCEPTIONS`. The list is empty by default, and each entry would need an owner decision. The fast adapter's own exception for `wslwebservices.leg.wa.gov` (decision 0003) is in `kestrel_ingest.http` and does not apply to the image;
   - waits so each host gets at most one request per second.

   A disallowed URL raises an error that is not a requests error, so scrapelib does not retry it. Scrapelib's own limit of 60 requests per minute stays in place as well.
3. **Writing `os`.** The entrypoint runs `os-initdb`, which needs no network, then `os-update <abbr> <scrapers> --scrape --import`, as `kestrel_scraper`. The scrapers default to `bills`; Oregon runs `bills votes`.
   - `PGOPTIONS=-c search_path=os` puts openstates-core's unqualified tables in `os`. openstates-core replaces the options in the URL, so `currentSchema` in the URL is lost.
   - `kestrel_scraper` owns the `os` tables it creates (spec section 4: `os` holds "tables that openstates-core creates"). The schema's `alter default privileges` covers only tables the migration owner creates, so the entrypoint grants `select` on `os` to `kestrel_normalizer` after each import.
   - Rule 15's ban on login roles owning tables concerns the `app` policy helpers. `os` has no row-level security.
4. **Normalizer pickup.** `python -m kestrel_ingest.openstates.live run --state or --scrape-dir DIR`:
   - Stores the scrape's JSON files as one deterministic gzipped tar: sorted names, zeroed times, and one `ingest.raw_objects` row (source `openstates`, URL `openstates-scrape://or/bills`). It does this before reading any row (rule 3).
   - Reads the bills and vote events whose `updated_at` is past the cursor in `ingest.cursors` (adapter `openstates`, the jurisdiction). openstates-core moves a bill's `updated_at` when its actions change.
   - Rebuilds those bills with the K-03 SQL reader and sends each one to the shared committer as a `live` run, so events are recorded (rule 26).
   - A bill that fails to commit holds the cursor. A row the reader cannot parse is logged once, when it changes, and does not hold the cursor.
5. **Schedule.** Cron calls `infra/openstates/scheduled-run.sh or bills votes` hourly. `live due` decides whether to run: every 6 hours while a `core.sessions` row of the state is current, daily otherwise, with 30 minutes of slack (spec section 2).
   - `flock` keeps one run per state.
   - A full state scrape at one request per second per host can take hours, so in session it can run longer than the cadence. The next run then starts at the next hourly check.
6. **Deployment.** `infra/docker-compose.worker.yml` defines `openstates-scraper`. It receives only the database URL, the bot identity, and the robots exceptions, not all of `worker.env`.
   - `deploy.sh` runs `docker compose ... build --pull openstates-scraper`. It does not run `up -d`, because the scraper is a cron job, not a service, and `up` would start a scrape on every deploy.
7. **Source precedence** in `pipeline/commit.py` (`pipeline/precedence.py` names the primary source: `wa-wslws` for Washington; other states have none). The rules:
   - **Per-source hashes.** `core.bill_source_ids.content_hash` is new (migration `k06_source_hashes`). Each source compares a snapshot with its own last hash. `core.bills.content_hash` combines the sources' hashes, so `changed_at` moves only when some source's snapshot changed (rule 4), and two sources never make each other rewrite the bill.
   - **A secondary source, when the primary holds the bill:**
     - It fills only empty bill fields: origin chamber, title, short title, description, classification, subjects, and the date and law fields.
     - It adds actions whose hash and occurrence no other source stored.
     - It skips a roll call that matches another source's live roll call by chamber, date, ayes, and nays.
     - It skips a version whose URL another source lists.
     - It writes no stage events, sponsors, or hearings, because `bill_sponsors` records no source.
   - **The primary, when another source wrote the bill first:**
     - It takes over the other source's matching action rows, with no new event.
     - It retires the other source's matching roll call and records no second `vote.recorded`.
     - Its bill fields win, but a field it leaves empty keeps the stored value.
     - On its first write it replaces the sponsor list without events: the other source announced the sponsors already, and the names differ only in form.
   - With one source, nothing changes.
   - A shared action is owned by the primary whichever source wrote it first, so a later drop by Open States cannot remove an action the fast adapter still publishes. `tests/wa_wslws/test_commit_sources.py` (K-15) expected the first writer to keep it; it now expects the primary in both orders.
8. **Test scope.** The tests use the K-03 `os` fixtures and hand-built snapshots only. No test runs the scraper or calls a live source (rule 14).

## Consequence

- **Washington is excluded from Open States live runs (owner decision, 2026-11-20).** `app.leg.wa.gov` and `apps.leg.wa.gov` serve `User-agent: *` / `Disallow: /`. The Washington Open States scraper needs `app.leg.wa.gov/billsummary` for every bill's actions. Rule 12 stays as written, with no exception for these hosts, so:
  - The fast adapter (`wa-wslws`) is the only live Washington source.
  - The Open States backfill still covers Washington history from bulk files (K-03). The precedence rules above apply when the fast adapter meets those rows.
  - `scheduled-run.sh wa` and `python -m kestrel_ingest.openstates.live ... --state wa` refuse to run (`NOT_RUN` in `live.py`, with tests).
- **Oregon is the proving state.** The Oregon `bills` and `votes` scrapers fetch only `api.oregonlegislature.gov`, the Legislature's public OData service with no key, which also serves the session list. Their `olis` URLs are stored as source links and not fetched. robots.txt was checked on 2026-11-20 with the Kestrel User-Agent:

  | Host | robots.txt | Fetched by the scraper |
  | --- | --- | --- |
  | `api.oregonlegislature.gov` | 404, so all allowed | Yes |
  | `olis.oregonlegislature.gov` | 404, so all allowed | No (source links) |
  | `www.oregonlegislature.gov` | Disallows only `/_layouts/`, `/_vti_bin/`, `/_catalogs/` | No |
  | `olis.leg.state.or.us` | No answer (old host) | No (source links in votes) |

  K-06's "Done when" is met by a scheduled Oregon run. That needs `KESTREL_BOT_DOMAIN` and `SCRAPER_CONTACT_EMAIL` on the worker server, so K-06 stays open until then.
- A live run also needs `KESTREL_BOT_DOMAIN` and `SCRAPER_CONTACT_EMAIL` on the worker server.
- Other states can be added with one cron line each, after their scrapers' hosts are checked against robots.txt. Bills in states without a fast adapter have no primary source, so Open States writes them in full.
- The image is rebuilt on every deploy, with `--pull`. The scraper commit changes only when `OPENSTATES_SCRAPERS_SHA` is bumped in a pull request.
- Redirects are followed without a second robots check on the target host. The Oregon API does not redirect off-site. Review this when a new state is added.
