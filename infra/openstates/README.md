# Open States scraper image and runners

The scraper image (openstates-scrapers at a pinned commit, GPL-3.0) scrapes one state and imports
it into the `os` schema as `kestrel_scraper`. Nothing outside this folder imports its code
(AGENTS.md rule 22). The normalizer reads `os` with SQL and writes `core`
(`services/ingest/src/kestrel_ingest/openstates/live.py`).

| File | Does |
| --- | --- |
| `Dockerfile`, `patches/` | Builds the image at `OPENSTATES_SCRAPERS_SHA` and applies Kestrel's patches (decision 0045) |
| `entrypoint.sh` | `entrypoint.sh <state> [scraper [key=value ...] ...]`: one state's scrape and import into `os` |
| `kestrel_os_update.py`, `kestrel_robots.py` | Run `os-update` under the crawl rules (rules 12 and 13) |
| `scheduled-run.sh` | One state's scheduled run, or a past session by hand (below) |
| `scheduled-all.sh` | The hourly cron entry point for every scheduled state (decision 0043) |

## Scheduled runs

Cron runs `scheduled-all.sh`, which starts `scheduled-run.sh <state> [scraper ...]` for each
scheduled state. The run checks `live due`, scrapes the state's current session, and writes the
bills that changed since the state's cursor to `core` as a live run, with events (decision 0014).

## A past session, by hand (decision 0380)

When a scraper fix lands (for example decision 0376, Michigan's Senate roll calls), the rows a
past session already holds stay wrong: scheduled runs scrape only the current session. Rescrape
the past session on the worker server with:

```
infra/openstates/scheduled-run.sh mi --session 2023-2024
infra/openstates/scheduled-run.sh ct --session 2023 bills votes
```

The arguments after the session are the state's scrapers, as in `scheduled-all.sh` (default
`bills`). The session is the Open States session identifier.

1. `live check-session` refuses a session that has not ended in the state's own time zone
   (exit 2), before anything is scraped.
2. The run waits for the state's lock (`.lock-<state>`), so it never overlaps the state's
   scheduled run. It does not take one of `scheduled-all.sh`'s slots.
3. The scraper image scrapes that session only (`bills session=2023-2024`, each scraper) and
   imports it into `os`.
4. `live run --session 2023-2024 --backfill` stores the scrape output first (rule 3), then
   writes every bill of the session through the shared committer as a backfill run: no events
   and no deliveries (rule 5), `changed_at` moving only with `content_hash` (rule 4). A
   corrected roll call with other counts is a new vote and the stored one gets `removed_at`;
   one with the same counts keeps its row and gets the new casts. A version the session gains
   queues its text job behind live work; a stored version gets none.
5. Before it writes any bill, it records in the state's cursor (`backfilled`) the newest
   `updated_at` of the session's rows, and the next live run skips those rows.

Exit codes: 0 done, 4 some bills failed (logged in the run's errors; repeat the command), 2 not a
past session. From the scrape until step 4 exits 0 or 4, the file `.past-session-<state>` in the
scrape folder holds the state's scheduled runs back, because a live run would read the
rescraped rows as news. If the scrape or the write fails, repeat the same command; it clears the
file when it gets through.

It is never scheduled: there is no cron line for it.
