# 0221 Bill text on view, a scheduled backlog, and public comparisons

## Context

On 2026-11-27 production held 877,692 live bill versions, and 73,766 of them (8.4%) had text. The
`fetch_text` queue had 74,058 jobs done, 198,519 pending, 11,107 dead, and finished about 1,400 an
hour. A reader who opened most bills saw no text, and the owner called this unacceptable after
several attempts to fix it. Read-only queries found four causes.

1. **Claims starved most sites.** `claim(..., spread_hosts=True)` (decision 0093) chose among the
   hosts listed in `ingest.host_pacing`. A host with no pacing row (one never fetched) was picked
   only when no paced host had a due job, which never happened. New York (59,353 jobs), Illinois
   (35,447), North Carolina (11,230), Minnesota (4,088) and Hawaii (2,959) sat at attempt 0 from
   2026-11-24 while only Massachusetts, New Jersey and California were fetched.
2. **About 600,000 versions had no job.** A backfill run queues no text (decision 0008), and
   `kestrel_ingest.text.backfill`, which fills that gap, was a manual command that never ran on
   a schedule. About 40 sites (Puerto Rico, Montana, Louisiana, Oklahoma, Minnesota, Texas, South
   Carolina, Virginia, Mississippi and more) had versions with no job at all.
3. **California answers with a bot challenge.** 10,760 of the dead jobs were California's:
   `leginfo.legislature.ca.gov` answers every automated request, `robots.txt` included, with a
   Cloudflare managed challenge (HTTP 403). Kestrel never passes a bot challenge. Each pending
   California job retried six times before it died.
4. **Some PDFs failed to parse.** Massachusetts PDFs encrypted with AES needed the `cryptography`
   package, some pages had no `/Contents` (KeyError), and one text held a NUL byte, which Postgres
   refuses in `text`.

## Decision

**Claims.** The free-host claim lists hosts from the pending jobs themselves (a skip scan of the
`jobs_host_claim` index) and left-joins `host_pacing`. A host with no pacing row is free. `claim`
and `run_pending` take `max_priority`, so a runner can claim only jobs at or above a priority.

**Scheduled backlog.** `python -m kestrel_ingest.text.backfill --backlog` runs every hour from
cron. It queues `fetch_text` for every live version with a URL and no text that has no pending,
running or dead job, skipping sites that answer with a bot challenge. Priority comes from the bill:

| Priority | Bills |
| --- | --- |
| 6 | Current session, an action in the last 90 days |
| 7 | Current session, the rest |
| 8 | Older sessions |

Within a priority the bills with the latest action go first. A site gets at most `--per-host`
(5,000) open jobs, so one site's 60,000 versions never sit ahead of another's 500, and the next run
tops it up. Each run also raises pending jobs to their tier when the tier is higher, so a job
queued at 8 before the bill turned current moves up. Live runs keep priority 5, ahead of the
backlog. A dead job is not queued again; `--retry-dead` stays a manual command.

**Reader requests.** When the text page shows a version with no text, the browser asks
`POST /api/text-request` (a public route, rate limited per IP like every public route). The web app
inserts one `text_request` job at priority 1, deduplicated per version while it is open. It does
not write `core` (rule 2). The web role already inserts `diff_versions` and report jobs into
`ingest.jobs`, so this needs no new grant. A table in `app` was considered and rejected: the job
row already gives deduplication, a status, and a place the worker looks. The id is keyed in lower
case, so one version holds one request however its id was written.

A version whose `fetch_text` job died (and has no open one) is unavailable to a reader, not fetched
again: the page links to the official text, and `--retry-dead` stays the way to try it again. The
only schema change is a partial index on dead jobs by key (`jobs_dead_dedupe`, revision
`k165_jobs_dead_dedupe`), so this check reads one index entry instead of every job of the kind.

`python -m kestrel_ingest.text.requests --for 55` runs every minute from cron, as the normalizer.
Each pass promotes at most 60 requests (raising the version's pending `fetch_text` job to priority 1,
or queuing one), then runs the priority-1 `fetch_text` and `diff_versions` jobs, and only those, with
the usual host spread and pacing. A request becomes a fetch within a minute, and the text follows
within seconds unless the site is slow. The cap of 60 per pass keeps a crawler that opens every
bill from filling the workers with priority-1 jobs. The ask runs from the browser after the page
loads, not from the server render, so link prefetches and crawlers without JavaScript queue nothing.

The page says the text is being fetched, asks again every 20 seconds for up to 10 minutes, and
reloads its data when the text is stored; after that it says the fetch is slow and offers a button
to check again. Every message links to the official text. When the route finds the text stored
while the page's cached copy (the shared cache, fresh for 5 minutes) still says it has
none, it drops the bill's cache tag, so the reload shows the text at once.

**Bot challenges.** `fetch_text` fails a job for good, with no request, when its URL is on a site
in `UNREACHABLE_HOSTS` (California for now), and fails it for good when a response is a Cloudflare
challenge (HTTP 403, 429 or 503 with the challenge script). The page then says Kestrel cannot load
the text and links to the official text. California text should come from the Legislature's free
daily bulk files instead (a follow-up task).

**PDF fixes.** An AES-encrypted PDF that `pypdf` cannot open is read with `pypdfium2`, already a
dependency for OCR, without layout (so no line numbers). A page without content reads as empty.
NUL bytes are dropped from extracted text, with or without a line table, with the line offsets
shifted to match.

**Public comparisons.** This amends decision 0056. The public text page offers "Compare with" any
other version with text, and its What changed section has the From and To menus. A pair with no
stored diff is asked for through the same route, which queues one `diff_versions` job at priority 1
(deduplicated with the workspace's requests, decision 0050). When a workspace queued the pair first,
at its lower priority, the web role cannot change that job, so it queues a `text_request` for the
pair and the request runner raises the job to priority 1. The worker computes the diff (rule 24);
the page waits and shows it as it does for text. A version read by OCR is never compared (decision
0103). The diff job holds both version rows (`for share`, in id order) until the diff is stored,
so a new document under either version, which clears its text and deletes its diffs, waits for it,
and a diff of the old text never outlives that change.

## Consequence

Every site with a pending job is fetched, each at one request a second (rule 12). With about 45 sites
in parallel and the current four text workers, the queue drains at roughly 3 jobs a second (about
10,000 an hour), so the 800,000 versions without text take three to four days, the current session
first. More workers shorten that, up to the connection pool's limit (decision 0093). A reader who
opens a bill whose text is not stored sees it within a minute or two, except on a site that blocks
automated requests, where the page links to the official text.
