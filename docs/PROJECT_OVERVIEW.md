# Kestrel: Project Overview for Newcomers

A high-level guide to what Kestrel does and how it fits together. For details, the sources of truth are
`docs/spec/technical-spec.md`, `packages/schema/schema.sql`, `docs/spec/design-spec.md`, and
`docs/decisions/` (in that order). `AGENTS.md` holds the working rules.

---

## 1. What Kestrel does

Kestrel is a **legislative tracking platform** for all 50 state legislatures, DC, and the U.S. Congress.
Click Platforms LLC owns it, and it replaces an older product called **StatePulse**.

It does two things:

1. **Free public site.** Anyone can look up bills, actions, text versions, sponsors, committees, roll-call
   votes, hearings, legislators, and "who represents me" (address to district lookup). These pages are
   open to search engines and bring in users.
2. **Paid team workspaces** for lobby firms, advocacy groups, and campaigns:
   - Shared watchlists, notes, and **positions** on bills (support, oppose, oppose unless amended, and so on), per client
   - **Alerts** by email, Slack, and in-app when a tracked bill changes
   - Dashboards (pipeline, this week, stale bills, position scoreboard)
   - Client management, client guest access, and client reports (PDF and DOCX)
   - **Amendment drafting** (redline the bill text and generate strike-and-insert language)
   - Insight features such as cutoff warnings, testimony records, fiscal notes, current law beside a bill's changes,
     lobbying next to bills, and meeting briefs
   - Predictions such as passage odds and vote models (**planned; deferred until after the pilot**)

### Plans (spec section 11)

| Tier | Price being tested | Main additions |
| --- | --- | --- |
| Public | $0 | All bill data, 1 watchlist of 25 bills, daily digest |
| Advocate | $25 per month | Unlimited lists, instant email alerts, version diff, notes, CSV |
| Team | $100 per month | Shared workspace, roles, Slack, dashboards, reports |
| Firm | $300 per month | Clients, guest access, amendment drafting, predictions, audit log |
| Enterprise | Custom | Firm with more seats |

### Core principles (lessons from StatePulse)

- **Free data only.** Kestrel uses bulk files, self-run open-source scrapers, official feeds, and free APIs. It never pays for data.
  A source that goes down costs freshness, not stored history.
- **Store the raw payload first.** Every fetch goes to object storage before parsing, so a parser bug never forces a new crawl.
- **No false alerts.** `changed_at` moves only when the content hash changes, and backfills never fire alerts.
- **No mock data** on live pages.

---

## 2. High-level architecture

The system has two halves: **Python workers write the data**, and a **Next.js app on Cloudflare reads it**
and writes only workspace data.

```mermaid
%%{init: {"flowchart": {"padding": 18, "wrappingWidth": 220, "nodeSpacing": 40, "rankSpacing": 60}}}%%
flowchart LR
  subgraph Sources["Free data sources"]
    OSD["Open States bulk dump"]
    OSS["openstates-scrapers<br/>(GPL, own container)"]
    FAST["State fast feeds<br/>WA, OR, NY, MI, TX, ..."]
    FED["govinfo BILLSTATUS,<br/>House and Senate votes"]
    MISC["People YAML, TIGER districts,<br/>CSI, OFM, PDC, RCW"]
  end

  subgraph Worker["Worker server (Azure VM, Docker Compose + cron)"]
    ADP["Adapters<br/>fetch, then parse"]
    NORM["Normalizer<br/>diff, then events"]
    JOBS["Job runner<br/>ingest.jobs, SKIP LOCKED"]
    DISP["Alert dispatcher<br/>and sender"]
    TXT["Text, summaries,<br/>reports, map tiles"]
  end

  R2[("Cloudflare R2<br/>raw payloads, text,<br/>tiles, backups")]

  subgraph PG["Postgres 17 on Supabase"]
    OS[("os")]
    ING[("ingest")]
    CORE[("core")]
    APP[("app")]
    ML[("ml")]
  end

  subgraph Edge["Cloudflare Workers"]
    WEB["Next.js web app<br/>public site + workspaces"]
  end

  USERS(("Public users<br/>and firms"))

  OSS --> OS
  OSD --> OS
  FAST & FED & MISC --> ADP
  ADP -- raw first --> R2
  ADP --> ING
  OS -- SQL only --> NORM
  ADP --> NORM
  NORM --> CORE
  NORM -- enqueue --> JOBS
  JOBS --> TXT
  TXT --> R2
  TXT --> CORE
  JOBS --> DISP
  DISP -- deliveries --> APP
  DISP -- email / Slack --> USERS
  WEB -- Hyperdrive --> PG
  WEB -- read only --> CORE
  WEB -- read only --> ML
  WEB -- read/write with RLS --> APP
  USERS --> WEB
  EXT["Supabase Auth via Click,<br/>Stripe, Resend, Census Geocoder"] --- WEB
```

For step-by-step diagrams of ingestion, public reads, and workspaces, see [DATA_FLOW.md](DATA_FLOW.md).
For the inner workings of each component (database, worker server, scheduling, queue, ingestion), see [TECHNICAL_DEEP_DIVE.md](TECHNICAL_DEEP_DIVE.md). To present it with clickable diagrams and simulators, build the [architecture explorer](architecture-explorer/README.md).

### Hosting (spec sections 3 and 14)

| Piece | Runs on |
| --- | --- |
| Web app | Cloudflare Workers through OpenNext, with Hyperdrive pooling Postgres and an edge cache for public pages |
| Workers | One Azure VM (2 vCPU, 8 GB RAM) running Docker Compose and cron jobs (`infra/cron/crontab`) |
| Database | Postgres 17 on Supabase with PostGIS, pgvector, pg_trgm, btree_gist, citext, and pg_partman |
| Object storage | Cloudflare R2 |
| Auth | Click's shared Supabase Auth project (decision 0028) |
| Billing and email | Stripe webhooks and Resend |

The infrastructure budget is about $50 per month plus the existing Azure server.

---

### AI assistant

- **Ask Kestrel** is a chat drawer that answers from Kestrel's own data. It uses the reader's own model key (Anthropic, OpenAI, Gemini, or OpenRouter), which stays in the browser and is never stored, or Chrome's on-device model. The server runs the tool loop (`apps/web/lib/assistant`) and checks every link and number against the tool results. A proposed change becomes an action card that the user must confirm.
- **Ask AI panels** on bill and other pages store shared answers in `app.ai_outputs`.
- **MCP server** (`/mcp`, OAuth 2.1) lets outside assistants such as Claude or ChatGPT call read-only tools.
- Machine summaries in `core.summaries` are written by worker jobs using Kestrel's own key.

See [DATA_FLOW.md](DATA_FLOW.md), UC-8 to UC-10.

## 3. Database: five schemas, one writer each

This is the most important rule to learn. Each schema has exactly **one writer**, so every alert and dashboard
traces back to one code path.

| Schema | Holds | Only writer |
| --- | --- | --- |
| `os` | Raw Open States tables (`opencivicdata_*`) | Open States scraper runner |
| `ingest` | Run logs, raw-object index, cursors, job queue | Ingestion workers |
| `core` | Normalized bills, actions, versions, people, votes, hearings, and `bill_events` | **Normalizer only** |
| `app` | Workspaces, memberships, watchlists, positions, notes, alert rules, deliveries, drafts, and the audit log | **Web app only** |
| `ml` | Features, models, predictions, and precomputed dashboard tables | ML and rollup jobs |

Security: every `app` table that holds workspace data uses **row-level security** keyed on `workspace_id`
and `app.memberships`. App code also filters through the shared helper in `apps/web/lib/db`.

---

## 4. The ingestion pipeline (spec section 5)

Every source follows the same five steps:

1. **Fetch.** The adapter downloads the payload, stores it in R2, and writes an `ingest.raw_objects` row (URL, time, SHA-256).
2. **Parse.** The adapter turns the payload into a `BillSnapshot` (Pydantic).
3. **Normalize.** The normalizer trims and sorts fields, maps people to IDs, and computes `content_hash`.
4. **Diff and commit.** The normalizer compares the snapshot with the stored bill, writes `core`, and emits events through `core.record_event()`.
5. **Enqueue follow-up jobs.** These include text fetch, summary, embedding, alert matching, and cache purge.

Adapters implement a small protocol:

```python
class SourceAdapter(Protocol):
    name: str
    jurisdictions: list[str]
    def changed_since(self, cursor) -> Iterator[RawRef]: ...
    def fetch(self, ref) -> RawObject: ...
    def parse(self, raw) -> list[BillSnapshot]: ...
```

- **Baseline:** Open States scrapers for every state.
- **Fast adapters:** official feeds for some states, such as Washington (2-minute polling), Oregon, New York,
  Michigan, Texas, and others. These have freshness targets of 5 minutes to 1 hour.
- **Congress:** govinfo BILLSTATUS and House and Senate roll calls.
- **Event types:** `bill.introduced`, `action.added`, `stage.changed`, `version.added`, `vote.recorded`,
  `hearing.scheduled`, `bill.enacted`, and others.
- **Bill identity:** a bill is identified by jurisdiction, two-year session, chamber, and base number.
  For example, Washington's ESSB 5001 and SB 5001 are the same bill.

### Alerts (spec section 10)

```
event committed -> match_event job -> dispatcher finds matching alert_rules
  -> insert app.deliveries (unique per user, event, and channel) -> sender batches by cadence -> email, Slack, or in-app
```

---

## 5. Repo map

| Path | Language | What is in it |
| --- | --- | --- |
| `apps/web` | TypeScript, Next.js | Public site (`app/(public)`: bills, people, votes, hearings, reps, dashboards, and more), workspace app (`app/w/[ws]`), API routes (`app/api`), shared logic (`lib/`), and UI components |
| `apps/e2e` | TypeScript, Playwright | End-to-end user journeys against a production build |
| `services/ingest` | Python 3.12, uv | `kestrel_ingest`: `adapters/`, `fast/`, `congress/`, `openstates/`, `pipeline/`, `alerts/`, `notify/`, `text/`, `reports/`, `insights/`, `lobbying/`, `testimony/`, `fiscal/`, `statutes/`, `maptiles/`, `jobs.py`, and more |
| `services/ml` | Python | Prediction models (deferred) |
| `packages/schema` | SQL and TypeScript | Alembic migrations (`core`, `ingest`, `ml`), Drizzle migrations (`app`), the canonical `schema.sql`, and schema tests |
| `infra` | YAML and shell | Docker Compose, the Open States scraper image (the only place GPL code may appear), worker deploy scripts, and cron |
| `docs` | Markdown | Specs, about 840 decision records, about 830 task files, legal notes, and reviews |

---

## 6. Getting started

Requires Docker, Node 22 or later, and `uv`.

```bash
make setup     # install Node and Python dependencies
make db-up     # local Postgres 17 with the required extensions
make migrate   # apply Alembic and Drizzle migrations
make check     # lint, types, license scan, and schema and migration checks
make test      # unit, integration, and schema tests, then the Playwright journeys
make tasks     # list open tasks
```

### Workflow in brief

Pick one task from `docs/tasks/K-<n>.md`, then create a branch named `k-<n>-<name>`. Read the spec sections the task
names, write tests first, and run `make check` and `make test`. Open a PR using the template in `AGENTS.md`.
If you make a decision the spec does not cover, record it in `docs/decisions/` using the number from
`make decision-number`.

### Suggested reading order

1. `AGENTS.md` for the hard rules, especially section 5
2. `docs/spec/technical-spec.md`, sections 1 to 5 and 10
3. `packages/schema/schema.sql`
4. `docs/spec/design-spec.md`, before you touch any UI
5. One adapter end to end, such as the Washington fast adapter under `services/ingest/src/kestrel_ingest/`
