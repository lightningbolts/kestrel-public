# 0079: Text workers on the archbox, with per-host pacing shared through the database

## Context

On 2026-11-23 the text backlog held about 43,000 `fetch_text` jobs, and the worker server moved
about 1,000 an hour. A job took about 7 seconds, though GovInfo answers in 0.15 seconds and
parsing a 175-page PDF takes 0.4: the 2-vCPU server was also running the bill load (K-03) and
the staging database, so the text workers waited on CPU, not on the sites.

The owner has a 24-core machine (the archbox) and approved it as a production worker for the
text fetch and, if useful, the bill load. This is an exception to AGENTS.md's rule that
production backfills run only through CI. Other production actions from the archbox, such as a
migration or a delete, still need their own approval.

Rule 12 limits Kestrel to 1 request per second per host. `PoliteClient` kept that limit across
the processes of one machine with a lock file (decision 0046), which cannot see a second machine.

## Decision

- A new table, `ingest.host_pacing (host, next_at)`, holds each host's next free request slot.
  With `KESTREL_SHARED_PACING=1`, a fetch reserves the slot in one statement (an upsert that
  moves `next_at` one interval past the later of itself and now) and sleeps until the slot. Every
  process on every machine takes turns through the same row. Each slot is padded by 0.25
  seconds, because a worker sleeps from when the database's reply reaches it: without the pad, a
  slow reply for one slot and a fast one for the next could bring two requests closer than a
  second. The reserve runs on its own
  autocommit connection, so it never holds a lock inside a job's transaction.
- `infra/worker/run.sh` sets `KESTREL_SHARED_PACING=1`, so every worker command on both machines
  uses it. Tests and local runs leave it unset and keep the lock file.
- If the database cannot be reached for pacing while shared pacing is on, the client falls back
  to the lock file at twice the interval, since the other machine may be fetching from the same
  host. The pacing connection is opened again on the next request.
- `infra/archbox/text-workers.sh start N` runs N `--fetch-only` text workers in loops on the
  archbox, from a clean checkout of `main`, each in batches of 25 jobs (`--limit`), so
  `text-workers.sh stop` takes effect within one batch. The owner places the worker env file at
  `~/.config/kestrel/worker.env` with mode 600. Agents never read, copy, or print it.

## Consequence

The text backlog moves as fast as the sites allow, not as fast as the worker server's CPU. The
per-host limit still holds across both machines; GovInfo's 28,000 jobs need at least eight hours
at one request a second. The archbox is now part of production for these jobs: stop its workers
(`text-workers.sh stop`) before any maintenance that needs the queue quiet.

## Illinois host

Open States stores the 4,196 Illinois version URLs under `beta.ilga.gov`, which no longer
resolves, so every Illinois text job failed. The same paths answer with the PDF on
`www.ilga.gov`, whose `robots.txt` allows `/documents/`. The text fetch sends a URL on a retired
host to its new host (`MOVED_HOSTS` in `text/fetch.py`); the stored version URL and the raw
payload's URL stay as the source gave them, so a later Open States fix changes nothing here.
