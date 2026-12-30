# Kestrel technical deep dive

A component-by-component guide to how Kestrel works inside, written to prepare for a
system-design style interview about this project. Read [PROJECT_OVERVIEW.md](PROJECT_OVERVIEW.md)
first for the product, and [DATA_FLOW.md](DATA_FLOW.md) for the diagrams by use case. The
[architecture explorer](architecture-explorer/README.md) presents the same material as an
interactive page.

Every number below was counted from the repository (the command is given), so it can be
re-checked. Numbers drift as the project grows; recount before quoting them.

Contents:

1. [The system in one page](#1-the-system-in-one-page)
2. [Databases and tables](#2-databases-and-tables)
3. [The worker server](#3-the-worker-server)
4. [Scheduling: cron, lanes, and slots](#4-scheduling-cron-lanes-and-slots)
5. [Ingestion](#5-ingestion)
6. [The job queue](#6-the-job-queue)
7. [Downstream workers: alerts, text, ML, reports](#7-downstream-workers)
8. [The web app](#8-the-web-app)
9. [Cross-cutting design choices](#9-cross-cutting-design-choices)
10. [Interview questions and answers](#10-interview-questions-and-answers)

---

## 1. The system in one page

Kestrel is a **write-heavy pipeline behind a read-heavy website**.

- **Write side (Python, one Azure VM):** about 145 cron entries start Python processes that poll
  50+ legislatures, Congress, and related sources; store every raw payload; turn each bill into a
  normalized snapshot; diff it against the stored bill; and record events. Events and new text
  become jobs in a Postgres-backed queue that other workers drain: alerts, text fetching, AI
  summaries, similarity, reports.
- **Read side (TypeScript, Cloudflare Workers):** a Next.js app serves the public site and paid
  workspaces. It reads precomputed tables through Hyperdrive and writes only the `app` schema,
  under row-level security.
- **One database:** Postgres 17 on Supabase, split into six schemas, each with exactly one writer.
- **Object storage:** Cloudflare R2 for raw payloads, bill text, rendered reports, and map tiles.

```mermaid
%%{init: {"flowchart": {"padding": 18, "wrappingWidth": 220, "nodeSpacing": 40, "rankSpacing": 60}}}%%
flowchart LR
  src["Legislature sites, feeds,<br/>APIs, bulk files"]
  subgraph VM["Worker server (Azure VM, cron + Docker)"]
    cron["cron<br/>~145 entries"]
    slot["slot.sh<br/>lanes + DB slots"]
    ad["Live adapters<br/>one per source"]
    osr["Open States runner<br/>container, per state"]
    norm["Normalizer<br/>diff + events"]
    q[("ingest.jobs<br/>Postgres queue")]
    w["Job workers<br/>alerts, text, reports, ML"]
  end
  r2[("Cloudflare R2")]
  pg[("Postgres 17<br/>os, ingest, core, ml, app")]
  web["Next.js on<br/>Cloudflare Workers"]
  u["Readers and<br/>workspace members"]

  cron --> slot --> ad & osr
  src --> ad & osr
  ad -->|raw first| r2
  osr -->|os schema| pg
  ad --> norm
  pg -->|os rows via SQL| norm
  norm -->|core rows, events| pg
  norm -->|enqueue| q
  q --> w
  w --> pg & r2
  w -->|email, Slack| u
  u --> web
  web -->|Hyperdrive| pg
  web --> r2
```

---

## 2. Databases and tables

### 2.1 How many databases?

**One Postgres database** (Postgres 17 on Supabase, with PostGIS, `pgvector`, `pg_trgm`,
`btree_gin`, `btree_gist`, `citext`, `pg_partman`). It is split into **six schemas**. Treat a
schema as a logical database with its own owner and writer.

Besides Postgres, the system keeps state in:

| Store | What it holds | Written by |
| --- | --- | --- |
| Cloudflare R2 | Raw payloads (rule 3), extracted bill text, rendered reports (`kestrel-reports`), map tiles, backups | Workers; the web app reads |
| Workers KV `OAUTH_KV`, `MCP_USAGE` | OAuth grants for MCP; MCP daily usage; assistant turn checkpoints | Web app |
| Cloudflare D1 `NEXT_TAG_CACHE_D1` | Next.js cache tags, so a purge reaches every colo | Web app (OpenNext) |
| Cloudflare R2 `NEXT_INC_CACHE_R2_BUCKET` | Next.js incremental (data) cache | Web app (OpenNext) |
| Browser localStorage | The reader's own AI model key | Browser only |

### 2.2 Tables per schema

Counted from `packages/schema/schema.sql` (the single source of truth for every table):

```bash
grep -oE "^create (unlogged )?table (if not exists )?[a-z_]+\.[a-z_0-9]+" packages/schema/schema.sql \
  | sed -E 's/.* ([a-z_]+)\.[a-z_0-9]+$/\1/' | sort | uniq -c
```

| Schema | Tables | Writer (one per schema, rule 2) | What it is |
| --- | ---: | --- | --- |
| `os` | ~13 read (not in `schema.sql`) | Open States scraper container | Open States' own Django tables (`opencivicdata_bill`, `..._billaction`, `..._voteevent`, `..._personvote`, ...). Kestrel reads them with SQL only (GPL boundary, rule 22) |
| `ingest` | 19 | Ingestion workers | Pipeline bookkeeping: `runs`, `raw_objects`, `cursors`, `jobs`, `host_pacing`, `freshness_targets`, `adapter_health`, `coverage`, latency probes |
| `core` | 100 | Normalizer and text jobs | The legislative truth: jurisdictions, sessions, people, committees, bills and their children, votes, hearings, text and summaries, statutes, rules, fiscal notes, lobbying, events |
| `ml` | 33 | ML and rollup jobs | Precomputed dashboards, counts, member voting stats, district maps; a few tables reserved for deferred prediction work |
| `app` | 46 | Web app (plus the dispatcher for `deliveries`) | Users, workspaces, memberships, lists, positions, notes, drafts, alert rules, deliveries, reports, billing, audit log, AI chats |
| `partman` | extension | `pg_partman` | Partition maintenance for time-partitioned tables such as `core.bill_events` |
| **Total in schema.sql** | **198** | | Plus 8 views and 38 functions |

The `core` schema groups like this:

| Domain | Main tables |
| --- | --- |
| Places and sessions | `jurisdictions`, `chambers`, `sessions`, `session_cutoffs`, `districts`, `district_tiles` |
| People | `people`, `person_source_ids`, `person_other_names`, `person_roles`, `committees`, `committee_members` |
| Bills | `bills`, `bill_source_ids`, `bill_relations`, `bill_sponsors`, `bill_actions`, `early_actions`, `bill_versions`, `bill_documents`, `amendments`, `enactments`, `vetoed_sections` |
| Votes and hearings | `votes`, `vote_casts`, `hearings`, `hearing_items`, `testimony`, `testimony_counts` |
| Text and AI output | `bill_version_sections`, `bill_version_diffs`, `summaries`, `detailed_summaries`, `policy_directions`, `bill_minhash`, `related_bills`, `bill_text_search`, `bill_comparisons` |
| Events | `event_keys` (dedupe), `bill_events` (partitioned), `rule_events`, `follow_events` |
| Law and rules | `statutes`, `statute_nodes`, `statute_bill_links`, `rule_codes`, `rulemakings`, `rule_filings`, ... |
| Money and influence | `fiscal_notes`, `fiscal_rollups`, `lobby_reports`, `lda_*` (federal lobbying), `pacs`, `pac_contributions`, `orgs` |

### 2.3 How many tables are actually used?

A table counts as "used" when non-test source code names it as `schema.table`. Run from the
repo root; the script scans `apps/web` (TypeScript) and `services` (Python and SQL), skipping tests:

| Schema | Read/written by both | Web only | Workers only | Not referenced | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ingest` | 5 | 0 | 14 | 0 | 19 |
| `core` | 76 | 3 | 19 | 2 | 100 |
| `ml` | 21 | 2 | 6 | 4 | 33 |
| `app` | 27 | 17 | 1 | 1 | 46 |
| **Total** | **129** | **22** | **40** | **7** | **198** |

So **191 of 198 tables (96%) are live**. The seven unreferenced ones are `core.topics`,
`core.subject_topic_map`, `ml.version_embeddings`, `ml.bill_features`, `ml.bill_similarity`,
`ml.topic_trends`, and `app.channel_identities`: mostly placeholders for the prediction work
that spec section 9 defers.

Tables touched by the main use cases in [DATA_FLOW.md](DATA_FLOW.md):

| Use case | Core tables touched |
| --- | --- |
| UC-1 ingest a bill change | `ingest.runs`, `ingest.raw_objects`, `ingest.cursors`, `core.bills` and children, `core.bill_source_ids`, `core.event_keys`, `core.bill_events`, `ingest.jobs` |
| UC-2 public bill page | `core.bills`, `bill_actions`, `bill_versions`, `votes`, `summaries`, `bill_relations`, `related_bills`, `ml.*` figures |
| UC-3 find my legislators | `core.districts`, `core.people`, `core.person_roles` |
| UC-4 track and position | `app.watchlists`, `watchlist_items`, `positions`, `notes`, `audit_log` |
| UC-5 alert | `core.bill_events`, `app.alert_rules`, `app.deliveries`, `ingest.jobs` |
| UC-6 report | `app.reports`, `app.report_runs`, `ingest.jobs`, R2 |
| UC-7 billing | `app.billing`, `app.stripe_events`, `app.workspaces` |
| UC-8 to UC-10 AI | `app.ai_threads`, `ai_messages`, `ai_outputs`, `ai_generations`, plus read tools over `core`/`ml` |
| UC-11 bill links | `core.bill_relations`, `related_bills`, `bill_minhash`, `policy_directions`, `bill_comparisons` |

### 2.4 Migrations

- `core`, `ingest`, `ml`: **Alembic**, 211 revision files in `packages/schema/alembic/versions`.
  New ids are `k<task>_<slug>`, `down_revision` is main's head, and CI requires one head.
- `app`: **Drizzle**, 46 SQL migrations in `packages/schema/drizzle`.
- Every migration also updates `schema.sql`; CI builds a fresh database from the migrations and
  checks it matches.

---

## 3. The worker server

### 3.1 What it is

One Azure VM. **It has no long-running daemon or orchestrator.** Everything is a cron entry that
starts a short- or medium-lived Python process. The pieces:

| Piece | File | Role |
| --- | --- | --- |
| crontab | `infra/cron/crontab` | 145 schedule entries plus `PATH` |
| `update.sh` | `infra/worker/update.sh` | Every 10 minutes and at boot: pull `main`, sync deps. Jobs wait for the boot update (`boot-pending` marker) so no stale code runs |
| `slot.sh` | `infra/worker/slot.sh` | Admission control: a job runs only while it holds a database slot in its lane |
| `run.sh` | `infra/worker/run.sh` | Loads `/etc/kestrel/worker.env` secrets, sets shared pacing and the pooler mode, runs `python -m kestrel_ingest.<module>` with `uv` |
| `flock -n /tmp/<name>.lock` | in each cron line | At most one copy of each job; a new start exits if the last one is still running |
| Docker Compose | `infra/docker-compose.worker.yml` | Only the GPL Open States scraper image (and a staging Postgres for the one-off K-03 restore) |
| archbox | `infra/archbox/` | An optional second machine that runs extra fetch-only text workers. A `worker.disabled` file makes a host skip every job, so only one host runs the schedule |

### 3.2 How many processes run?

There is no fixed process count, because cron starts and stops them. The counts:

```bash
grep -vE '^\s*#|^\s*$' infra/cron/crontab | grep -cE '^(@reboot|[0-9*])'   # 145 entries
grep -cE '^\* \* \* \* \*' infra/cron/crontab                              # 57 start every minute
grep -E '^\* \* \* \* \*' infra/cron/crontab | grep -c -- '--hours'         # 49 are hour-long pollers
```

- **About 50 to 60 processes at steady state.** Most of these are hour-long pollers. A cron line
  `* * * * * flock -n lock ... live --hours 1` starts a poller that stays up for an hour and
  checks its source every few seconds. Starts in the other 59 minutes find the lock held and exit
  at once, so one process per source is always alive, and a crash is replaced within a minute.
- **The long-running roles** are:
  - one live poller per fast source (about 50)
  - the three alert roles (`match`, `send`, `purge`, each `--for 55` seconds)
  - the report worker
  - the text fleet, text requests, and the search indexer
  - the Congress BILLSTATUS and vote pollers
  - the benchmark probe
- **Bursts on top:**
  - the hourly Open States pass, at most 2 states at once
  - the text worker every 5 minutes
  - similarity every 10 minutes
  - ML rollups hourly
  - nightly lobbying, fiscal, statute, rule, people, and backup jobs

### 3.3 Why cron instead of Kubernetes or a daemon

- **Simplicity and cost.** One VM, and no orchestrator to run.
- **Self-healing by schedule.** A crashed poller restarts at the next minute.
- **Isolation.** One source's crash never affects another.
- **Deploy is `git pull`.** `update.sh` runs every 10 minutes, and each new process picks up the
  new code.

The trade-off is weak observability and no global view. `ingest.runs`, `kestrel_ingest.health`
(every 5 minutes), `coverage`, and `stale_runs` (which closes runs left open longer than 4 hours)
fill that gap.

---

## 4. Scheduling: cron, lanes, and slots

### 4.1 What is scheduled (145 entries)

| Group | Entries | Schedule | Examples |
| --- | ---: | --- | --- |
| Fast state and Congress adapters (bills, votes, hearings) | ~59 | Mostly every minute as 1-hour pollers; some every 2, 5, 10, or 15 minutes; a few hourly or daily | `wa_wslws.live`, `tx_tlo.live`, `ny_nysenate.live`, `congress.live billstatus`, `congress.live votes`, `us_house_floor.live` |
| Open States, all other states | 1 | Hourly (`scheduled-all.sh`) | Starts `scheduled-run.sh` for each of about 47 states. At most 2 run at once. Each state's own pace is every 6 h in session and daily out of session |
| State lobbying | ~19 | Daily or weekly per state, serialized by one shared lock | `lobbying.states.live co`, `... tx`, `... ny` |
| Fiscal notes | ~6 | Daily | `fiscal.states_live --source tx-lbb`, `fiscal.cbo` |
| Rules and statutes | ~7 | Daily or weekly | `rules wsr`, `rules fr`, `statutes rcw`, `statutes us-code` |
| People, committees, districts | ~6 | Daily or weekly | `backfill legislators`, `people-all`, `committees`, `districts.tiles` |
| Alerts | 3 | Every minute, 55 s loops | `alerts --only match`, `--only send`, `--only purge` |
| Text | ~10 | 1 to 10 minutes | `text.worker`, `text.fleet`, `text.requests`, `text.related_runner`, `text.search_index`, `text.embeddings`, state text loaders |
| ML rollups | 2 (+ insights) | Hourly | `kestrel_ml.dashboards`, `kestrel_ml.members` |
| Reports | 1 | Every minute, ~1 h loop | `kestrel_ingest.reports --for 3540` |
| Operations | ~10 | Various | `health`, `coverage`, `maintenance`, `backup`, `warm`, `benchmark`, `pipeline.stale_runs`, `pipeline.restage`, `update.sh` |

### 4.2 Does each state have its own scheduled job?

**Yes for live state data, in two tiers:**

1. **Fast adapters** (`services/ingest/src/kestrel_ingest/adapters/`, 57 packages): Kestrel's own
   code for a legislature's official feed. Each has its own cron line. The registry
   (`fast/registry.py`) makes it the *primary source* for its state, with its own freshness target
   and idle pace. Examples:
   - `wa_wslws`: Washington's SOAP service
   - `tx_tlo`: Texas FTP
   - `ny_nysenate`: NY Open Legislation API
   - `us_house_floor`, `us_senate_floor`: Congress floor feeds
2. **Open States** covers every state, sometimes in addition to a fast adapter. A single hourly
   cron line loops over states, and each state keeps its own lock, pace, and log
   (`/var/log/kestrel/openstates-<abbr>.log`). Three states are deliberately not scheduled:
   - `wa`: `robots.txt` disallows it, and the fast adapter is the live source
   - `dc`: `robots.txt` disallows every path
   - `ca`: needs a MySQL copy the image lacks

When both tiers cover a state, **source precedence** (`pipeline/precedence.py`) decides:

- The fast adapter is primary.
- Open States only fills empty bill fields, and adds actions and roll calls the primary lacks.
- Duplicates are removed by `action_hash`.

### 4.3 Session-aware pacing

Each fast adapter checks `in_session` against dated `core.sessions` rows in its own time zone
(rule 7):

- **In session:** every cron start runs.
- **Out of session:** it runs at `idle_every`, usually every 5 minutes. Other starts print
  "not due" and write nothing.

### 4.4 Lanes and slots (`infra/worker/slot.sh`)

So that ~60 processes cannot exhaust database connections or let a backfill starve live updates:

- **Two lanes:**
  - catch-up, 2 slots by default: backfills, the Open States load, lobbying, statutes, ML,
    maintenance
  - live, 20 slots by default: everything else
- **How a slot works:** a slot is a `flock` on a file, so it is freed the instant the process
  exits, and a reboot frees all of them.
- **No free slot:** the job waits, then skips this start with exit code 75 ("not now").
- **Free jobs:** idle hour-long pollers take no slot (`KC_FREE_RE`), because they hold no
  connection between cycles.
- **Pooling:** the database is reached through Supabase's **transaction pooler**, so an idle
  connection holds no server connection. `lease.LeasedConnection` also closes a connection while
  a slow HTTP request is in flight.

### 4.5 Politeness (rules 12 and 13)

`kestrel_ingest/http.py`:

- **One request per second per host across every process and both machines.** Each request
  reserves its slot in `ingest.host_pacing` with one SQL statement, and falls back to a per-host
  file lock.
- **`robots.txt`** is obeyed per RFC 9309, except for documented exceptions.
- **User-Agent:** every request sends `Kestrel/<version> (+https://<domain>/bot; <email>)`.
- **Conditional GETs** (ETag, Last-Modified) make an unchanged poll a cheap 304.

---

## 5. Ingestion

### 5.1 Does each ingestion handle all data types?

**No. It is split by data type:**

| Data type | Pipeline | Writes |
| --- | --- | --- |
| **Bills** with actions, versions, sponsors, roll-call votes, hearings, related bills | Each bill adapter's `parse()` returns one `BillSnapshot` per bill, holding all of these together. Committed by `pipeline/commit.py` | `core.bills` and children, `core.votes`, `vote_casts`, `hearings`, `bill_relations`, events |
| Separately published roll calls | Vote feeds (`congress.live votes`, `pa_palegis.votes`) via `commit_bill_votes` | `core.votes`, `vote_casts` |
| **Legislators and committees** | `backfill legislators`, `people-all`, `committees`, `retired-people` (Open States people YAML, Congress); per-state rosters such as WA's `roster` | `core.people`, `person_roles`, `committees`, `committee_members` |
| **Districts and maps** | `backfill tiger-sld/tiger-cd` (Census TIGER), `districts.tiles`, `maptiles` | `core.districts`, `district_tiles`, R2 tiles |
| **Bill text** | Text jobs (`fetch_text`), fleet, state text loaders | R2 text, `bill_versions.text_*`, sections, diffs |
| **Fiscal notes** | `fiscal.live`, `fiscal.states_live`, `fiscal.cbo` | `core.fiscal_note_packages`, `fiscal_notes` |
| **Lobbying** | `lobby_poll pdc/lda`, `lobbying.states.live <st>`, `lobbying.lda` | `core.lobby_*`, `lda_*` |
| **Testimony** (organizations by name, individuals as counts only, rule 11) | Witness-list sources such as `tx_witness` and `az_legservice.testimony`, written by `testimony/store.py` | `core.hearings`, `hearing_items`, `testimony`, `testimony_counts` |
| **Statutes and rules** | `statutes rcw/us-code/links`, `rules wsr/wac/fr/cfr` | `core.statute_*`, `rule_*` |
| **Executive orders** | `orders all` | `core.executive_orders` |
| **Early signals** | `early_feeds`, `early_captions` (hint sources) | `core.early_actions` only |

### 5.2 The adapter contract

`services/ingest/src/kestrel_ingest/pipeline/adapter.py`:

```python
class SourceAdapter(Protocol):
    name: str                      # 'wa-wslws', 'openstates', 'govinfo-billstatus'
    jurisdictions: list[str]
    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]: ...  # what changed?
    def fetch(self, ref: RawRef) -> RawObject: ...                     # bytes, as received
    def parse(self, raw: RawObject) -> list[BillSnapshot]: ...         # pure function
```

Three properties make the pipeline robust:

- **`parse` is pure.** It runs on stored bytes, so a parser bug is fixed by re-parsing from R2
  (`pipeline/restage.py`, run daily) and never needs a new crawl. Fixtures are real recorded
  payloads (rule 14).
- **The cursor** lives in `ingest.cursors` as JSON, and only the adapter understands its shape.
  It is saved only when a run has no errors, so a failed bill is retried next run.
- **Errors are per bill.** One bad bill is logged and rolled back, and the run goes on as
  `partial`.

### 5.3 The five steps (`pipeline/runner.py` → `pipeline/commit.py`)

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  participant A as Adapter
  participant S as Source
  participant R2 as R2
  participant N as Normalizer<br/>(commit.py)
  participant PG as Postgres

  A->>PG: start_run (ingest.runs), load cursor
  A->>S: changed_since(cursor): cheap change list
  loop each changed bill (RawRef)
    A->>S: fetch (paced, conditional GET)
    A->>R2: store raw bytes
    A->>PG: ingest.raw_objects (url, fetched_at, sha256)
    A->>A: parse to BillSnapshot
    A->>N: commit_snapshot (own transaction)
    N->>N: content_hash = sha256(canonical JSON)
    alt hash equals bill_source_ids.content_hash
      N->>PG: rollback, nothing written
    else changed
      N->>PG: upsert bill and children, removed_at for dropped rows
      N->>PG: core.record_event() per new fact (skipped on backfill)
      N->>PG: enqueue match_event, purge_cache, fetch_text
      N->>PG: commit
    end
  end
  A->>PG: save cursor only if no errors, finish_run
```

### 5.4 The normalizer in detail (`pipeline/commit.py`)

It is the **only** writer of `core.bills` and its children, whatever the source.

- **Change detection.** `content_hash` is the SHA-256 of the snapshot's canonical JSON. Fetch
  metadata is not in the snapshot, so an unchanged bill hashes the same. Each source keeps its
  own last hash in `core.bill_source_ids`. `changed_at` moves only when the hash changes (rule 4).
- **Bill identity (rule 6).** A bill is keyed by jurisdiction, two-year session, chamber, and
  base number. Washington's `ESSB 5001` and `SB 5001` are one bill; prefixes are version labels.
- **Action identity (rule 8).** An action is keyed by SHA-256 of the date, chamber, and lowercased
  description, plus an occurrence number for true duplicates on one day. The source's ordinal is
  stored but is not part of identity.
- **Soft deletes.** Child rows a source stops publishing get `removed_at`; nothing is hard-deleted.
  A source only removes rows it owns.
- **Dates (rule 7).** Legislative dates are `date` in the jurisdiction's own time zone
  (`dates.legislative_date`). Only fetch and detection times are `timestamptz`.
- **Votes (rule 9).** Yea, yes, and Y become `aye`. Committee report signatures are stored as
  signatures.
- **Stage machine.** Classified actions move a bill through `introduced` → `in_committee` →
  `passed_committee` → `passed_origin` → `in_second_chamber` → `passed_both` → `to_executive` →
  `enacted`, `vetoed`, or `dead`. Each transition records `stage.changed`.
- **Events.** Event types are:
  - `bill.introduced`, `stage.changed`, `version.added`
  - `vote.recorded`, `sponsor.changed`
  - `hearing.scheduled`, `hearing.changed`
  - `testimony.added`, `lobbying.reported`
- **Backfill silence (rule 5).** A run of kind `backfill` writes rows but no events, so history
  never fires alerts. The first run of any new source is always a silent baseline.

### 5.5 Event deduplication (`core.record_event`)

```sql
insert into core.event_keys (bill_id, type, dedupe_key) values (...)
on conflict do nothing returning id into v_id;
if v_id is null then return null; end if;          -- a repeat: no event
insert into core.bill_events (event_id, ...) values (v_id, ...);
```

- **Why two tables?** `core.bill_events` is **range-partitioned by `detected_at`** (managed by
  `pg_partman`). A unique constraint on a partitioned table must include the partition key, so
  uniqueness lives in the small, unpartitioned `event_keys`.
- **Why the function?** Writing the key first makes reprocessing the same payload idempotent,
  which the idempotency test checks.

### 5.6 Open States path (the GPL boundary)

```mermaid
%%{init: {"flowchart": {"padding": 18, "wrappingWidth": 220, "nodeSpacing": 40, "rankSpacing": 60}}}%%
flowchart LR
  cron["cron hourly<br/>scheduled-all.sh"] --> run["scheduled-run.sh &lt;st&gt;<br/>lock + pace per state"]
  run --> ctr["Docker: openstates-scrapers<br/>(GPL-3.0, pinned SHA)"]
  ctr -->|"bills, votes"| os[("os schema<br/>opencivicdata_*")]
  os -->|"SQL only, no Python import"| src["openstates/source.py<br/>reads one numbering session"]
  src --> snap["BillSnapshot"] --> commit(["commit.py"])
```

No Kestrel package imports Open States code, and the license scan fails on a GPL package
outside `infra/openstates/`. The two sides talk only through SQL tables, which keeps
Kestrel's code free of the GPL.

---

## 6. The job queue

### 6.1 Why Postgres as the queue

`ingest.jobs` is a plain table. Choosing Postgres instead of Redis, SQS, or Kafka gives three
things:

- **One system to run.** There is no extra infrastructure.
- **Transactional enqueue.** The normalizer commits the bill change *and* its `match_event` job in
  one transaction, so an event can never exist without its alert job, or the reverse. This is the
  transactional-outbox pattern for free.
- **SQL visibility.** You can query the backlog directly.

### 6.2 Table design

Columns:

- `kind`, `payload jsonb`
- `dedupe_key` (one open job per key)
- `status` (`pending`, `running`, `done`, `failed`, `dead`)
- `priority` (1 is first, default 5)
- `run_after`, `attempts`, `max_attempts` (6)
- `locked_by`, `locked_at`
- `last_error`, `finished_at`
- `host` (for per-site fetch spreading)

Partial indexes cover only what is hot:

| Index | Purpose |
| --- | --- |
| `jobs_kind_claim (kind, priority, run_after, id) where status='pending'` | The normal claim |
| `jobs_running_lease (locked_at) where status='running'` | Finding expired leases |
| `jobs_host_claim (host, ...) where pending and host is not null` | Spreading fetches across sites |
| `jobs_open_dedupe unique (kind, dedupe_key) where status in ('pending','running')` | At most one open job per key |

### 6.3 Claim, lease, retry (`kestrel_ingest/jobs.py`)

```sql
with pick as (
  select id from ingest.jobs
  where kind = any($kinds) and status = 'pending' and run_after <= now()
  order by priority, run_after, id
  for update skip locked limit $n
)
update ingest.jobs j set status='running', locked_by=$me, locked_at=now(), attempts=attempts+1
from pick where j.id = pick.id returning ...
```

- **`FOR UPDATE SKIP LOCKED`.** Many workers can claim at once without blocking each other or
  taking the same row.
- **Lease of 30 minutes.** If a worker dies, `expire_leases` (run before every claim) puts the job
  back to pending, or marks it `dead` when it is out of attempts.
- **Fencing.** `complete` and `fail` update only `where status='running' and attempts = <my
  attempt>`, so a worker whose lease expired cannot overwrite the job's new owner.
- **Backoff.** On failure, `run_after = now() + 2^(attempts-1)` minutes (1, 2, 4, 8, 16), then
  `dead`. `PermanentJobError` marks the job dead at once, for example when no extractor exists
  for a media type.
- **Host spreading.** For `fetch_text`, the worker picks the next job whose host has a free pacing
  slot, so one slow site never blocks the rest. A host-free job of higher priority is never jumped.

### 6.4 Job kinds

| Kind | Enqueued by | Consumed by |
| --- | --- | --- |
| `match_event` | Normalizer, per event | `alerts --only match` |
| `purge_cache` | Normalizer | `alerts --only purge` (HMAC POST to the web app) |
| `fetch_text` | Normalizer (new version URL), backfill (lower priority 6 to 8) | `text.fleet`, `text.worker`, archbox workers |
| `diff_versions`, `summarize`, `summarize_detail`, `policy_direction`, `parse_enactment` | After text is fetched | `text.worker` |
| `related_bills`, `prior_session` | After text and summary | `text.related_runner` |
| `index_text` | Schema triggers on text change | `text.search_index` |
| `embed_bill` | Text pipeline | `text.embeddings` |
| `compare_bills`, `text_request` | Web app (reader request, daily limit) | `text.worker`, `text.requests` |
| `render_report` | Web app (`queueRun`), `reports.schedule` | `kestrel_ingest.reports` |
| `build_shape_tiles`, `build_basemap` | Map jobs | `maptiles` |

**Priority tiers:** live text is 5, backlog is 6 to 8, and the similarity rebuild is 9. Live work
always overtakes catch-up.

---

## 7. Downstream workers

### 7.1 Alerts (`kestrel_ingest/alerts/`)

Three separate processes, each restarted every minute and looping for 55 seconds, so one slow
role never blocks the others:

1. **match.**
   - Claims up to 100 `match_event` jobs per pass.
   - Loads the event and checks every applicable rule: rule scope, event types, the member's role
     and plan, and channel eligibility.
   - Inserts `app.deliveries ... on conflict (user_id, event_id, channel) do nothing`, so one
     event matched by three rules gives one delivery per channel.
   - Uses the dispatcher database role, the one non-web role allowed to write `app.deliveries`.
2. **send.**
   - Groups pending deliveries for the same user, rule, and bill over 5 seconds.
   - Sends email through Resend, plus Slack. In-app needs no send.
   - Retries at 1, 2, 4, 8, and 16 minutes, then `failed`. Votes under review are held.
   - Target: under 60 seconds from detection to send.
3. **purge.** Batches changed bill, vote, and person ids, then POSTs `{APP_URL}/api/cache/purge`
   signed with HMAC-SHA256 (`CACHE_PURGE_SECRET`, 5-minute skew). The web app turns them into
   `revalidateTag('bill:<id>')`.

### 7.2 Text pipeline (`kestrel_ingest/text/`)

```mermaid
%%{init: {"flowchart": {"padding": 18, "wrappingWidth": 220, "nodeSpacing": 40, "rankSpacing": 60}}}%%
flowchart LR
  v["New bill_versions URL"] --> f["fetch_text<br/>fleet, paced per host"]
  f -->|"bytes"| r2[("R2")]
  f --> d["diff_versions"]
  f --> s["summarize<br/>Gemini Flash-Lite, Kestrel key"]
  s --> sd["summarize_detail"]
  s --> pd["policy_direction"]
  f --> rb["related_bills<br/>MinHash, 5-word shingles"]
  rb --> ps["prior_session links"]
  f --> ix["index_text<br/>tsvector chunks"]
  f --> em["embed_bill<br/>pgvector"]
```

- **fetch.** Downloads the PDF, HTML, or DOCX, stores it raw, then extracts text. Extraction uses
  PDFium (serialized by `pdfium_lock`).
- **summarize.**
  - Gemini Flash-Lite through Kestrel's own key, with input capped at 32,000 characters.
  - Writes `core.summaries`, and `summary_sentences` for sentence-level links.
  - Runs only for current sessions, to bound cost.
- **related_bills** (similarity at scale without embeddings):
  - A MinHash signature per bill's newest text goes in `core.bill_minhash`, split into bands
    (locality-sensitive hashing).
  - Bills that share a band are candidates, and equal signature values estimate Jaccard overlap.
  - Top 10 matches in the same state and 10 in other states go in `core.related_bills`.
  - Only changed rows are written. Matched bills are rechecked so links are symmetric.
- **search_index.**
  - Splits each version's text into chunks of up to 4,000 words with a 40-word overlap, stored as
    `tsvector` in `core.bill_text_search`.
  - The size stays under the tsvector position limit, so quoted phrases still match across chunk
    cuts.

### 7.3 ML and rollups (`services/ml`, `kestrel_ml`)

Spec section 9 defers *prediction*. What runs is **precomputation** (rule 25):

- `kestrel_ml.dashboards` runs hourly and writes `ml.dashboard_*`, `bill_counts`,
  `bill_facet_counts`, `law_counts`, and district maps.
- `kestrel_ml.members` runs hourly and writes `ml.member_activity`, party unity, party breaks,
  and vote pairs.

Pages only read these tables, so no page runs an aggregate over millions of rows when someone
opens it.

### 7.4 Reports (`kestrel_ingest/reports/`)

The web app inserts an `app.report_runs` row and a `render_report` job in **one transaction**. The
report worker then:

1. Claims the job.
2. Sets the run to `running`.
3. Builds the document from the workspace's lists and positions.
4. Renders it as PDF, DOCX, or CSV.
5. Uploads it to R2 `kestrel-reports`.
6. Records the object key and status.

Rendering is never done in a web request, because of the Workers CPU limit (rule 24).

### 7.5 Operations modules

- **health:** checks freshness against `ingest.freshness_targets` every 5 minutes.
- **coverage:** daily audit that every jurisdiction is being read.
- **stale_runs:** closes runs left open more than 4 hours.
- **maintenance:** nightly database upkeep.
- **backup:** nightly `pg_dump`, uploaded to S3-compatible storage with a SHA-256, old dumps pruned (restore is manual).
- **warm:** twice an hour, opens the main public pages of every legislature (1 request per second) so no shared-cache entry gets old enough that a reader waits on the database.
- **benchmark:** measures how fast Kestrel sees an action after the source posts it.
- **restage:** re-parses stored raw payloads after parser fixes.

---

## 8. The web app

### 8.1 Request lifecycle

1. **Worker entry.** Cloudflare runs `apps/web/worker.ts`. It handles live WebSocket upgrades
   (the `WORKSPACE_LIVE` Durable Object), then checks the **edge cache**:
   - anonymous public HTML only
   - TTL 60 s (decision 0473)
   - keyed by URL plus deploy version, so a deploy never serves old HTML
2. **Next.js.** On a miss, the request goes to OpenNext's generated handler, which runs Next.js.
3. **Middleware** verifies or refreshes the Click Supabase session, then calls `gate`:
   - Public paths pass.
   - Private paths need a session, or get a 401.
   - Rate limits use Cloudflare Rate Limiting bindings: 300 per minute per user, 120 per minute
     per IP on public paths.
4. **Handlers** read through `lib/db` over **Hyperdrive**, which pools connections to Supabase.
   Two Hyperdrive configs carry two roles: `kestrel_web` and `kestrel_billing`.

Route counts:

- **80 pages** (`find apps/web/app -name page.tsx | wc -l`)
- **53 API handlers** (`find apps/web/app -name route.ts | wc -l`)
- **74 public routes** in `PUBLIC_ROUTES` (`lib/route.ts`). The auth-sweep test checks that every
  other route answers 401 without a session.

### 8.2 The database helper and row-level security

`apps/web/lib/db/index.ts` is the only way to query:

```ts
asUser(userId, fn, { readOnly, timeout })   // BEGIN; set_config('app.user_id', $1, true);
                                            // SET LOCAL statement_timeout (5 s default); fn(); COMMIT
inWorkspace(userId, ws, fn)                 // asUser + workspace binding + tx.audit()
readPublic(fn)                              // asUser(null, readOnly)
```

- **Transaction-local `set_config(..., true)`.** Hyperdrive reuses connections across users. A
  session-level setting would leak user A's id into user B's request, so CI fails on a
  session-level `set_config`, and the pooled-RLS test checks this.
- **Two checks, not one** (rules 15 and 16):
  - Postgres RLS policies on every `app` table compare `workspace_id` against `app.memberships`
    for `current_setting('app.user_id')`.
  - The app code also filters by workspace id.
- **No login role owns a table**, because the policy helper functions run as their owner and a
  superuser skips RLS. Schema tests run both as superuser and as a non-superuser owner.
- **Hyperdrive query caching is off**, because results depend on `app.user_id`.

### 8.3 Caching layers

| Layer | Where | TTL | Invalidation |
| --- | --- | --- | --- |
| Edge HTML cache | Workers Cache API | 60 s | Deploy version in the key |
| Shared data cache (`sharedRead`) | Next data cache (R2 + D1 tags) | 300 s fresh; stale-while-revalidate 1 h untagged, 24 h tagged | `revalidateTag('bill:<id>')` from the signed purge |
| Public API responses | `cache-control` | e.g. 60 s for `/api/bills/[id]/graph` | TTL |
| Workspace data | never cached | | |

### 8.4 Workspaces

- **Model.**
  - `workspaces` have `memberships` with roles `owner`, `admin`, `editor`, and `guest`.
  - A client guest sees only their own client's shared records.
  - Workspace data includes `watchlists` and `watchlist_items`, `positions` (graded support and
    oppose per client), `notes`, `amendment_drafts` with revisions and comments, `alert_rules`,
    `reports`, and `saved_views`.
- **Audit.** Every change writes `app.audit_log` through `tx.audit`. The web role can insert there
  but not update or delete (rule 19).
- **Billing.** The Stripe webhook inserts the event id into `app.stripe_events` in the same
  transaction as its effect, so a replay is a no-op. It is the only writer of a workspace's plan
  (rule 20).
- **Client conflicts.** These are computed on read: opposite positions on the same bill, its
  companion, or a close text match (`lib/data/conflicts.ts`).

### 8.5 Search

- **Bill search** uses `websearch_to_tsquery` over title and search vectors.
- **Full-text search** over bill text uses `core.bill_text_search` chunks with `ts_headline`.
- **Fuzzy names** use `pg_trgm`.
- **Address lookup** suggests addresses through Photon while typing, then geocodes through the
  Census Geocoder, then finds districts with PostGIS point-in-polygon. The address is never
  stored.

### 8.6 Tests

| Suite | Runner | Count |
| --- | --- | --- |
| Web unit and integration | Vitest | 850 test files in `apps/web/test` |
| Ingestion | pytest, using recorded fixtures (never live sources) | 343 entries in `services/ingest/tests` |
| Schema | SQL tests on a fresh database, as superuser and as owner | `packages/schema/tests/schema_test.sql` |
| User journeys | Playwright in Chrome, against a production build | 10 journeys in `apps/e2e/journeys` |

---

## 9. Cross-cutting design choices

| Choice | Problem it solves | Trade-off |
| --- | --- | --- |
| Store raw payloads first (rule 3) | A parser bug never needs a new crawl; restage re-parses | Storage cost in R2, which is cheap and has no egress fees |
| Content hash change detection (rule 4) | No false alerts, the StatePulse bug; cheap idempotency | Canonical JSON must be stable; fetch metadata kept out |
| One writer per schema (rule 2) | Clear ownership; easy reasoning about who changed what | Cross-schema features need a job hand-off, not a direct write |
| Postgres queue with `SKIP LOCKED` | Transactional enqueue; no extra infra | Less throughput than Kafka, which is plenty here |
| Event dedupe via `event_keys` | Idempotent reprocessing; partitioned events | Two writes per event |
| Backfill writes no events (rule 5) | Never alert on history | A source's first run must be marked as a backfill |
| Cron and flock, not an orchestrator | Simple, self-healing, cheap | Observability is home-grown (`ingest.runs`, `health`) |
| Two lanes of DB slots | Live updates never wait behind backfills | Slot counts need tuning |
| Shared per-host pacing in the database | Polite crawling across processes and machines | One SQL round trip per request |
| Precomputed `ml` tables (rule 25) | Fast pages; predictable DB load | Figures are up to an hour old |
| RLS plus app filter, `set_config` per transaction | Safe multi-tenancy on pooled connections | Every query runs in a transaction |
| Edge cache keyed by deploy | No stale HTML after deploy | Cache is cold after each deploy |
| GPL isolation via SQL only | Kestrel code stays non-GPL | Open States data reaches Kestrel only via the `os` schema |
| Free data only (rule 1) | No vendor lock-in; no data bill | Many adapters to maintain, one per legislature |

---

## 10. Interview questions and answers

**Q: Walk me through what happens when a Washington committee passes a bill.**

1. The WA poller (`wa_wslws.live`, hour-long, started by cron) asks
   `GetLegislativeStatusChangesByDateRange` since its cursor and sees a new status line.
2. It fetches the bill's six payloads (paced at 1 request per second), stores each in R2 with an
   `ingest.raw_objects` row, and parses them into a `BillSnapshot`.
3. `commit_snapshot` computes the content hash. It differs, so the normalizer writes the new
   action, moves the stage to `passed_committee`, and calls `core.record_event('stage.changed')`.
4. In the same transaction it enqueues `match_event` and `purge_cache`.
5. Within seconds the `match` process writes deliveries for users whose rules match, `send` emails
   them through Resend, and `purge` tells the web app to revalidate `bill:<id>`. The next reader
   gets fresh data.

**Q: How do you avoid duplicate alerts?**

Duplicates are stopped at three layers:

- An unchanged hash writes nothing.
- `core.event_keys` makes each event unique by (bill, type, dedupe key).
- `app.deliveries` is unique on (user, event, channel).

Plus, backfill runs write no events.

**Q: Why not Kafka or SQS?**

- **Volume:** thousands of jobs an hour, not millions a second.
- **Atomicity:** Postgres gives transactional enqueue with the data change.
- **Simplicity:** one system, with `SKIP LOCKED` for concurrent consumers, leases for crash
  recovery, and attempt fencing for correctness.

If throughput grew 100 times, I would partition the queue by kind, archive `done` rows, or move
the hot kinds to a log.

**Q: What happens if a worker crashes mid-job?**

- The job stays `running` until its 30-minute lease expires.
- The next claim's `expire_leases` returns it to pending (or `dead` after 6 attempts).
- The old worker, if it wakes up, cannot complete the job, because updates match on the attempt
  number.

**Q: How do you handle two sources for the same bill?**

- Each source has its own hash in `bill_source_ids`, and the registry names a primary per state.
- The secondary only fills empty fields and adds actions and votes the primary lacks.
- Actions are matched by `action_hash` so they are not duplicated.
- A source never removes rows another source owns.

**Q: How is multi-tenancy secured?**

- Postgres RLS on every `app` table, keyed by `app.user_id`, set *per transaction*.
- A second app-level workspace filter in the one shared helper.
- No table is owned by a login role.
- Tests for pooled-connection leakage, workspace isolation, the client guest boundary, and the
  auth sweep.

**Q: How do you stay polite to legislature servers?**

- 1 request per second per host, coordinated across processes and machines through
  `ingest.host_pacing`.
- `robots.txt` obeyed.
- An identifying User-Agent.
- Conditional GETs (a 304 on no change).
- Out of session, adapters slow to their idle pace.

**Q: How does the site stay fast on Cloudflare Workers with their CPU limits?**

- Heavy work (PDF, summaries, aggregates) runs on the VM as jobs.
- Pages read precomputed `ml` tables with indexed queries.
- A 5 s statement timeout.
- An edge HTML cache plus a tag-invalidated data cache.
- Hyperdrive pools database connections near the database.

**Q: How do you find similar bills across 50 states cheaply?**

- MinHash signatures on 5-word shingles, banded for locality-sensitive hashing.
- Candidates come from shared bands, and the score estimates Jaccard similarity.
- The top 10 per group are precomputed, and only changed rows are written.
- No embeddings and no network calls are needed. Embeddings exist as a separate, optional path.

**Q: What would you improve?**

- **Observability:** structured logs and metrics instead of log files, and alerting on
  `ingest.runs` failures.
- **Queue hygiene:** a retention job for `done` rows; a dead-letter view.
- **Scheduler:** generate the crontab from the fast-adapter registry so a new source cannot be
  forgotten.
- **Single VM risk:** the archbox and `worker.disabled` already allow a failover host; automate
  the switch.
