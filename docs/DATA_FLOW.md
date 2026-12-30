# Kestrel: Data Flow by Use Case

This document shows how data moves through Kestrel for each main use case, in four standard notations:

| View | Notation | Answers |
| --- | --- | --- |
| §1 System context | C4 model, Level 1 | Who and what interacts with Kestrel |
| §2 Containers | C4 model, Level 2 | Which deployable parts exchange data |
| §3 Data flow | DFD (Yourdon/DeMarco), Levels 0 and 1 | Which processes transform data, and which stores they read and write |
| §4 Use cases | Use-case catalog plus UML sequence diagrams | The step-by-step data flow for each use case |

Sources: `docs/spec/technical-spec.md` sections 2–8, 10, 15–17; `docs/spec/design-spec.md` sections 7 and 9; decisions 0157, 0681, 0713, 0718, 0722, and 0728 for the AI assistant; decisions 0065, 0381, 0612, and 0787 for bill relationships;
the code paths each diagram cites.

**DFD legend:** external entities are rectangles. Processes are rounded boxes numbered `P1`, `P2`, and so on.
Data stores are cylinders numbered `D1`, `D2`, and so on. Each arrow is a labelled data flow.

---

## 1. System context (C4 Level 1)

```mermaid
%%{init: {"flowchart": {"padding": 18, "wrappingWidth": 220, "nodeSpacing": 40, "rankSpacing": 60}}}%%
flowchart LR
  pub["Public reader<br/>[Person]<br/>Citizen, journalist, advocate; no account"]
  mem["Workspace member<br/>[Person]<br/>Lobbyist or advocacy staff; role per workspace"]
  k["Kestrel<br/>[Software system]<br/>Tracks bills in 50 states, DC, and Congress.<br/>Public site plus paid team workspaces"]
  leg["Legislature sources<br/>[External system]<br/>Open States, state feeds, govinfo,<br/>House/Senate, CSI, OFM, PDC, RCW"]
  geo["Census Geocoder<br/>[External system]"]
  auth["Click Supabase Auth<br/>[External system]"]
  stripe["Stripe<br/>[External system]"]
  notify["Resend and Slack<br/>[External system]"]
  llm["Model providers<br/>[External system]<br/>Anthropic, OpenAI, Gemini,<br/>OpenRouter"]
  oai["Outside AI assistant<br/>[External system]<br/>Any MCP client, such as<br/>Claude or ChatGPT"]

  pub -->|"Reads bills, votes, legislators, dashboards<br/>[HTTPS]"| k
  mem -->|"Tracks bills, sets positions, drafts, reports;<br/>asks Ask Kestrel [HTTPS]"| k
  leg -->|"Bills, actions, votes, hearings, text<br/>[bulk, scrape, feed]"| k
  k -->|"Address lookup [HTTPS]"| geo
  k -->|"Verifies session [HTTPS]"| auth
  stripe -->|"Plan changes [signed webhook]"| k
  k -->|"Alerts [HTTPS]"| notify
  notify -->|"Email, Slack message"| mem
  k -->|"Summaries: Kestrel key [HTTPS batch]<br/>Ask Kestrel: reader's own key"| llm
  oai -->|"Read-only tools<br/>[MCP over HTTPS, OAuth 2.1]"| k

  classDef person fill:#08427b,color:#fff,stroke:#052e56
  classDef system fill:#1168bd,color:#fff,stroke:#0b4884
  classDef ext fill:#999,color:#fff,stroke:#6b6b6b
  class pub,mem person
  class k system
  class leg,geo,auth,stripe,notify,llm,oai ext
```

## 2. Containers (C4 Level 2)

```mermaid
%%{init: {"flowchart": {"padding": 18, "wrappingWidth": 220, "nodeSpacing": 40, "rankSpacing": 60}}}%%
flowchart LR
  pub["Public reader<br/>[Person]"]
  mem["Workspace member<br/>[Person]"]
  src["Legislature sources<br/>[External systems]"]
  ext["Resend / Slack / Stripe / Geocoder<br/>[External systems]"]
  llm["Model providers<br/>[External systems]"]
  oai["Outside AI assistant<br/>[MCP client]"]

  subgraph BR["Reader's browser"]
    ask["Ask Kestrel drawer<br/>[React]<br/>model key in localStorage"]
    dev["On-device model<br/>[Chrome Prompt API]"]
    qjs["run_code sandbox<br/>[QuickJS WASM in a Web Worker]"]
  end

  subgraph K["Kestrel"]
    cdn["Edge cache<br/>[Cloudflare cache]<br/>Public pages, 60 s TTL"]
    web["Web app<br/>[Next.js on Cloudflare Workers]<br/>Public site and workspace UI/API"]
    osr["Open States runner<br/>[Docker, GPL-isolated]"]
    ing["Ingestion workers<br/>[Python: adapters + normalizer]"]
    wrk["Job workers<br/>[Python: text, reports, rollups, tiles]"]
    dsp["Alert dispatcher<br/>[Python: match, send, purge]"]
    db[("Postgres 17<br/>[Supabase]<br/>os, ingest, core, ml, app")]
    r2[("Object store<br/>[Cloudflare R2]<br/>raw payloads, text, reports, tiles")]
    kv[("Workers KV<br/>OAuth grants, MCP usage,<br/>assistant turn checkpoints")]
  end

  pub -->|HTTPS| cdn --> web
  mem -->|HTTPS| web
  src -->|scrape| osr -->|writes os| db
  src -->|fetch feeds| ing
  ing -->|raw payloads| r2
  ing -->|writes ingest, core; reads os| db
  wrk <-->|claims jobs; writes core, ml, app.report_runs| db
  wrk <-->|text, report files, tiles| r2
  dsp <-->|reads events and rules; writes deliveries| db
  dsp -->|email, Slack| ext
  dsp -->|signed purge| web
  web <-->|Hyperdrive SQL: reads core, ml; writes app with RLS| db
  web -->|reads tiles and report files| r2
  web <-->|geocode, webhooks| ext
  mem -->|asks| ask
  ask <-->|"turn as SSE, X-AI-Key header; tool calls"| web
  ask <--> dev
  ask <--> qjs
  web -->|"reader's key, tool use"| llm
  wrk -->|"summaries, Kestrel key"| llm
  oai -->|"MCP JSON-RPC, bearer token"| web
  web <--> kv
```

**Write ownership:** each schema has one writer (AGENTS.md rule 2).

| Schema | Writer |
| --- | --- |
| `os` | Open States runner |
| `ingest` | Ingestion workers |
| `core` | Normalizer |
| `ml` | ML and rollup jobs |
| `app` | Web app |

The dispatcher's role may also write `app.deliveries`.
The web app may insert into `ingest.jobs`, but only to queue work such as `render_report`.
The assistant's own data also lives in `app`: chats in `app.ai_threads` and `app.ai_messages`,
answers in `app.ai_outputs`, and the daily-limit log in `app.ai_generations`.

---

## 3. Data flow diagrams

### 3.1 DFD Level 0 (context)

```mermaid
%%{init: {"flowchart": {"padding": 18, "wrappingWidth": 220, "nodeSpacing": 40, "rankSpacing": 60}}}%%
flowchart LR
  E1["E1 Legislature sources"]
  E2["E2 Public reader"]
  E3["E3 Workspace member"]
  E4["E4 Email / Slack"]
  E5["E5 Stripe"]
  E6["E6 Model providers"]
  E7["E7 Outside AI assistant"]
  P0(["P0 Kestrel"])

  E1 -->|raw bill payloads| P0
  E2 -->|search, address| P0
  P0 -->|bill pages, dashboards, districts| E2
  E3 -->|lists, positions, notes, drafts, alert rules| P0
  P0 -->|workspace views, reports| E3
  P0 -->|alert messages| E4
  E4 -->|alerts| E3
  E5 -->|subscription events| P0
  E3 -->|questions, own model key| P0
  P0 -->|prompts + fenced tool results| E6
  E6 -->|tool calls, answer text| P0
  E7 -->|MCP tool calls| P0
  P0 -->|read-only results| E7
```

### 3.2 DFD Level 1

```mermaid
%%{init: {"flowchart": {"padding": 18, "wrappingWidth": 220, "nodeSpacing": 40, "rankSpacing": 60}}}%%
flowchart TB
  E1["E1 Legislature sources"]
  E2["E2 Public reader"]
  E3["E3 Workspace member"]
  E4["E4 Email / Slack"]
  E5["E5 Stripe"]
  E6["E6 Model providers"]
  E7["E7 Outside AI assistant"]

  P1(["P1 Collect: adapters, OS runner"])
  P2(["P2 Normalize and detect change"])
  P3(["P3 Enrich: text, summaries, rollups"])
  P4(["P4 Serve public data"])
  P5(["P5 Manage workspace"])
  P6(["P6 Dispatch alerts"])
  P7(["P7 Render reports"])
  P8(["P8 Answer with AI: Ask Kestrel, AI panels, MCP"])

  D1[("D1 R2: raw payloads, text, reports, tiles")]
  D2[("D2 ingest: runs, raw_objects, cursors, jobs")]
  D3[("D3 os: Open States tables")]
  D4[("D4 core: bills, actions, votes, people, bill_events, bill links")]
  D5[("D5 ml: precomputed figures")]
  D6[("D6 app: workspaces, lists, positions, rules, deliveries, AI chats and outputs")]

  E1 -->|payloads| P1
  P1 -->|raw payload + sha256| D1
  P1 -->|raw_objects row, run log, cursor| D2
  P1 -->|scraped rows| D3
  P1 -->|BillSnapshot| P2
  D3 -->|SQL rows| P2
  D4 -->|stored bill + content_hash| P2
  P2 -->|changed bill rows + events, source-named bill links| D4
  P2 -->|match_event, purge_cache, fetch_text jobs| D2
  D2 -->|claimed jobs| P3
  P3 -->|text, summaries, text matches, policy direction| D4
  P3 -->|text files, tiles| D1
  P3 -->|dashboard figures| D5

  E2 -->|request, address| P4
  D4 -->|bills, votes, people| P4
  D5 -->|figures| P4
  P4 -->|pages| E2

  E3 -->|edits| P5
  P5 -->|RLS-checked writes| D6
  D6 -->|workspace rows| P5
  D4 -->|bill data| P5
  P5 -->|views| E3
  E5 -->|webhook| P5

  D4 -->|new events| P6
  D6 -->|alert rules| P6
  P6 -->|deliveries| D6
  P6 -->|messages| E4

  P5 -->|render_report job| D2
  D2 -->|job| P7
  D4 & D6 -->|report data| P7
  P7 -->|report file| D1
  P7 -->|run status| D6

  E3 -->|question, own key| P8
  P8 -->|prompt + fenced tool results| E6
  E6 -->|tool calls, answer| P8
  D4 & D5 -->|tool reads| P8
  D6 -->|workspace rows via RLS| P8
  P8 -->|chats, answers, usage log| D6
  P8 -->|answer with checked links| E3
  P8 -->|confirmed action card| P5
  E7 -->|MCP tool calls| P8
  P8 -->|read-only results| E7
  P3 -->|summary prompts, Kestrel key| E6
```

---

## 4. Use cases

### 4.1 Catalog

| ID | Use case | Primary actor | Trigger | Main stores (R = read, W = write) | Outcome and key guarantee |
| --- | --- | --- | --- | --- | --- |
| UC-1 | Ingest a bill change | Scheduler (system) | Cron or cursor poll | R2 W; `ingest` W; `core` R and W | A new event within the freshness target. Only a content-hash change writes anything |
| UC-2 | Read a public bill page | Public reader | Opens `/bills/...` | Edge cache; `core`, `ml` R | Page with as-of time and source. No workspace data shown |
| UC-3 | Find my legislators | Public reader | Enters address at `/find` | `core.districts`, `core.people` R | Districts and members. Address never stored |
| UC-4 | Track a bill and set a position | Workspace editor | Adds a bill to a list or edits a position | `app` W under RLS; `core` R; `app.audit_log` W | Saved position with audit row. Isolated per workspace and client |
| UC-5 | Receive an alert | Workspace member | Event matches a rule | `core.bill_events` R; `app.alert_rules` R; `app.deliveries` W | At most one delivery per user, event, and channel, within 60 s |
| UC-6 | Generate a client report | Workspace editor | "Run now" or a schedule | `app.report_runs` W; `ingest.jobs` W; R2 W | PDF, DOCX, or CSV rendered on the worker server, never in the web request |
| UC-7 | Change plan via billing | Stripe | Subscription webhook | `app.workspaces.plan` W | Idempotent. Stripe webhooks are the only writer of the plan |
| UC-8 | Ask Kestrel (chat assistant) | Signed-in reader or member | Asks a question in the drawer | `core`, `ml`, `app` R (as the user); `app.ai_threads`, `ai_messages`, `ai_generations` W | Answer built only from tool results, with links and numbers checked. Reader's key is never stored. Changes only through a confirmed action card |
| UC-9 | AI answer on a page | Reader | Opens an Ask AI panel on a bill, person, or dashboard | `app.ai_outputs` R and W; `core` R | A finished answer is reused with no model call. On-device answers stay private |
| UC-10 | Outside assistant reads Kestrel | MCP client acting for a user | `tools/call` on `/mcp` | Workers KV; `core`, `ml`, `app` R | Read-only. OAuth token acts as that one user. Tier caps apply |
| UC-11 | Explore bill relationships | Public reader or member | Opens a bill's Connections panel, `/connections`, or `/compare` | `core.bill_relations`, `core.related_bills`, `core.policy_directions` R; `app.positions` R (overlay, conflicts) | Companions, earlier sessions, replacements, and similar bills from precomputed, indexed reads only. A workspace overlay is read-only and never cached |

### 4.2 UC-1 Ingest a bill change

Code: `services/ingest/src/kestrel_ingest/pipeline/` (`adapter.py`, `raw_store.py`, `normalize.py`, `commit.py`).

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  participant Cron as Cron<br/>(worker server)
  participant AD as Source adapter
  participant SRC as Legislature<br/>source
  participant R2 as R2
  participant ING as ingest<br/>schema
  participant NO as Normalizer
  participant CORE as core<br/>schema

  Cron->>AD: run(jurisdiction)
  AD->>ING: read cursor
  AD->>SRC: changed_since(cursor) and fetch (robots.txt, 1 req/s, Kestrel UA)
  SRC-->>AD: payload (XML, JSON, or HTML)
  AD->>R2: put raw payload
  AD->>ING: insert raw_objects (url, fetched_at, sha256)
  AD->>AD: parse into BillSnapshot
  AD->>NO: snapshot
  NO->>NO: normalize, compute content_hash
  NO->>CORE: load stored bill + hash
  alt hash unchanged
    NO->>ING: run log only
  else hash changed
    Note over NO,CORE: one transaction per bill
    NO->>CORE: upsert bill, actions, versions, votes (changed_at = now)
    NO->>CORE: core.record_event() per change (dedupe key first)
    NO->>ING: enqueue match_event, purge_cache, fetch_text jobs
  end
  AD->>ING: advance cursor, close run
  Note over ING,CORE: Backfill runs write core rows but no events and no jobs
```

### 4.3 UC-2 Read a public bill page

Code: `apps/web/app/(public)/bills/`, `apps/web/worker.ts` (edge cache), `apps/web/lib/db` (`readPublic`).

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  actor R as Public reader
  participant CDN as Edge cache
  participant WEB as Web app<br/>(Workers)
  participant HD as Hyperdrive
  participant PG as Postgres<br/>(core, ml)

  R->>CDN: GET /bills/wa/2025-2026/hb-1234
  alt cached (less than 60 s old, same deploy)
    CDN-->>R: cached HTML
  else miss
    CDN->>WEB: forward
    WEB->>HD: readPublic(sql) as anonymous (app.user_id unset)
    HD->>PG: select from core.bills, actions, versions, votes, summaries
    PG-->>WEB: rows
    WEB-->>CDN: HTML with as-of time and source
    CDN-->>R: HTML (stored for 60 s)
  end
  Note over CDN,PG: On a new event, the dispatcher POSTs a signed /api/cache/purge for the affected URLs
```

### 4.4 UC-3 Find my legislators

Code: `apps/web/app/(public)/find/`, `apps/web/app/(public)/reps/`.

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  actor R as Public reader
  participant WEB as Web app
  participant GEO as Census<br/>Geocoder
  participant PG as Postgres<br/>(core)

  R->>WEB: submit address
  WEB->>GEO: geocode(address)
  alt geocoder up
    GEO-->>WEB: lat/lng + district codes
  else geocoder down
    WEB->>WEB: use PostGIS only
  end
  WEB->>PG: point-in-polygon on core.districts (TIGER)
  PG-->>WEB: congressional, state senate, state house districts
  WEB->>PG: members for those districts (core.people, person_roles)
  WEB-->>R: legislators page + Set-Cookie with district codes only
  Note over WEB,PG: The address is never stored or logged
```

### 4.5 UC-4 Track a bill and set a position

Code: `apps/web/app/w/[ws]/`, `apps/web/lib/db/index.ts` (`asUser`), `apps/web/lib/actions/`.

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  actor E as Editor
  participant WEB as Web app<br/>/w/[ws]
  participant AUTH as Click<br/>Supabase Auth
  participant DB as lib/db<br/>asUser()
  participant PG as Postgres<br/>(app, RLS)

  E->>WEB: Edit position (grade, reason, client)
  WEB->>AUTH: verify session cookie
  AUTH-->>WEB: user id
  WEB->>WEB: rate limit check
  WEB->>DB: asUser(userId, tx)
  DB->>PG: BEGIN, then set_config('app.user_id', id, true)
  DB->>PG: upsert app.positions where workspace_id = session workspace
  PG->>PG: RLS checks app.memberships (role is editor or higher, client_id matches)
  DB->>PG: insert app.audit_log (position.changed, before and after)
  DB->>PG: COMMIT (setting ends with the transaction)
  PG-->>WEB: ok
  WEB-->>E: toast "Position set to Oppose"
  Note over DB,PG: Two checks: the app-code workspace_id filter and Postgres RLS
```

### 4.6 UC-5 Receive an alert

Code: `services/ingest/src/kestrel_ingest/alerts/` (`match.py`, `send.py`, `slack_send.py`, `purge.py`), `notify/`.

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  participant NO as Normalizer
  participant ING as ingest.jobs
  participant M as Dispatcher<br/>(match)
  participant APP as app schema
  participant S as Dispatcher<br/>(send)
  participant OUT as Resend /<br/>Slack
  actor U as Member

  NO->>ING: event committed + match_event job (same transaction)
  M->>ING: claim job<br/>(FOR UPDATE SKIP LOCKED)
  M->>APP: load alert_rules whose scope covers the bill and event type
  loop each matching user and channel
    M->>APP: insert app.deliveries ON CONFLICT DO NOTHING
  end
  S->>APP: pending deliveries grouped by user, channel, cadence
  S->>S: merge events on one bill (merge window)
  S->>OUT: send email or Slack post
  alt success
    S->>APP: mark sent
  else failure
    S->>APP: retry with backoff, up to 6 times, then mark failed
  end
  OUT-->>U: "HB 1234 passed the Senate, 29 to 20. Your position: Oppose"
  Note over M,S: Backfill events never reach this path. Unique (user, event, channel) prevents duplicates
```

### 4.7 UC-6 Generate a client report

Code: `apps/web/lib/data/reports.ts` (`queueRun`), `services/ingest/src/kestrel_ingest/reports/job.py`.

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  actor E as Editor
  participant WEB as Web app
  participant PG as Postgres
  participant W as Report<br/>worker
  participant R2 as R2

  E->>WEB: Run now (report, format = PDF)
  WEB->>PG: asUser tx: insert ingest.jobs (render_report)<br/>+ app.report_runs (queued)
  WEB-->>E: "Queued"
  W->>PG: claim render_report job
  W->>PG: query core + app data for the report
  W->>W: render PDF, DOCX, or CSV
  W->>R2: put file (object_key)
  W->>PG: update app.report_runs (done, object_key, render_ms)
  E->>WEB: open run
  WEB->>PG: RLS check on report_runs
  WEB->>R2: stream file
  WEB-->>E: download
  Note over WEB,W: Heavy rendering never runs in a web request (rule 24)
```

### 4.8 UC-7 Change plan via billing

Code: `apps/web/app/api/stripe/webhook/`, `apps/web/lib/billing/webhook.ts`.

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  participant ST as Stripe
  participant WEB as Web app<br/>/api/stripe
  participant PG as Postgres<br/>(app)

  ST->>WEB: POST webhook (signed)
  WEB->>WEB: verify signature
  WEB->>PG: BEGIN, insert event id into app.stripe_events (unique)
  alt already processed
    WEB-->>ST: 200 (no change)
  else new
    WEB->>PG: update app.workspaces.plan, then COMMIT (rollback on any error)
    WEB-->>ST: 200
  end
```

---

### 4.9 UC-8 Ask Kestrel (chat assistant)

Code: `apps/web/app/api/assistant/` (`turn`, `tool`, `proposal`, `threads`), `apps/web/lib/assistant/`
(`turn.ts`, `tools.ts`, `query/`, `sandbox/`, `onDevice/`, `checks.ts`), `apps/web/lib/ai/providers/`.
Decisions 0713, 0718, 0722, 0728.

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  actor U as Reader
  participant BR as Browser<br/>(drawer)
  participant WEB as Web app<br/>/api/assistant/turn
  participant LLM as Model provider<br/>(reader's key)
  participant T as Read tools<br/>(MCP tools, query)
  participant PG as Postgres<br/>(core, ml, app)
  participant QJS as QuickJS sandbox<br/>(browser)

  U->>BR: question
  BR->>WEB: POST turn (session, X-AI-Key)
  WEB->>PG: daily limit check, log app.ai_generations
  loop up to 500 steps or 180 s
    WEB->>LLM: messages + tool schemas
    LLM-->>WEB: tool call
    WEB->>T: run tool (tier rules, caps)
    T->>PG: read as user under RLS, or shared public cache
    PG-->>T: rows
    T-->>WEB: result (over 4 KB becomes a handle)
    WEB->>WEB: fence result as untrusted
  end
  opt model calls run_code
    WEB-->>BR: SSE code, handle rows, resume token
    BR->>QJS: run code (no network, no page access)
    QJS-->>BR: JSON result
    BR->>WEB: POST resume with result
  end
  LLM-->>WEB: final answer
  WEB->>WEB: check links and numbers against tool results
  WEB-->>BR: SSE text, done
  BR->>WEB: save question + answer (/api/assistant/threads)
  opt answer proposes a change (paid plan, not a client guest)
    BR-->>U: action card
    U->>BR: Confirm
    BR->>WEB: POST /api/assistant/proposal
    WEB->>PG: same server action: role check, RLS, audit row
  end
  Note over BR,LLM: With no key, Chrome's on-device model runs the same loop in the browser and calls /api/assistant/tool for each read
  Note over WEB,LLM: The key is used only for provider calls. It is never logged or stored
```

### 4.10 UC-9 AI answer on a page

Code: `apps/web/app/api/ai/` (`outputs`, `generate`, `private`), `apps/web/lib/ai/server/generate.ts`;
machine-written summaries come from `services/ingest/src/kestrel_ingest/text/summarize.py`. Decisions 0681, 0702.

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  actor R as Reader
  participant WEB as Web app<br/>/api/ai
  participant PG as Postgres<br/>(app, core)
  participant LLM as Model provider

  R->>WEB: GET /api/ai/outputs (version or subject, preset)
  WEB->>PG: one indexed read of app.ai_outputs
  alt finished shared answer exists
    WEB-->>R: answer (shared cache 60 s when signed out)
  else signed in with own key
    R->>WEB: POST /api/ai/generate (X-AI-Key)
    WEB->>PG: daily limit, claim the cache key
    WEB->>PG: read stored text or facts
    WEB->>LLM: prompt
    LLM-->>WEB: stream
    WEB-->>R: SSE stream
    WEB->>PG: check output, store shared answer, log generation
  else no key: Chrome on-device model
    R->>R: on-device model writes the answer
    R->>WEB: POST /api/ai/private
    WEB->>PG: store as private to this reader only
  end
  Note over WEB,LLM: Separately, the worker's summarize jobs write core.summaries with Kestrel's own key (batch, current session only)
```

### 4.11 UC-10 Outside assistant reads Kestrel via MCP

Code: `apps/web/app/mcp/route.ts`, `apps/web/lib/mcp/` (`oauth.ts`, `server.ts`, `tools.ts`, `tiers.ts`, `usage.ts`).
Decision 0157.

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  participant AI as Outside assistant<br/>(MCP client)
  actor U as User
  participant WEB as Web app<br/>/oauth and /mcp
  participant KV as Workers KV
  participant PG as Postgres<br/>(core, ml, app)

  AI->>WEB: register client, start OAuth 2.1 with PKCE
  WEB-->>U: Click sign-in, then /oauth/authorize
  U->>WEB: approve
  WEB->>KV: store grant (app.users id)
  WEB-->>AI: access token
  AI->>WEB: POST /mcp tools/call (bearer token)
  WEB->>KV: verify token, count daily usage per tier
  WEB->>PG: read through lib/db (public cache on free, asUser on paid)
  PG-->>WEB: rows
  WEB-->>AI: JSON result with source and as_of
  Note over AI,PG: Read-only. Version 1 has no write tools
```

### 4.12 UC-11 Explore bill relationships

A bill links to other bills in two ways, and both are computed ahead of time so a page only does indexed reads (rule 25).

| Link | Table | Written by | How it is found |
| --- | --- | --- | --- |
| Companion, replaces, replaced by, other | `core.bill_relations` (source = the feed) | Normalizer (`pipeline/commit.py`) | The source names the related bill (Open States `related_bills`, state feeds; decision 0381). A link to a bill not stored yet keeps `related_identifier` and is filled in when that bill arrives |
| Earlier session | `core.bill_relations` (`prior_session`, source `related_bills`) | Text worker (`text/prior_session.py`) | Derived from text matches in the same jurisdiction, at most one per earlier session |
| Similar text, same state and other states | `core.related_bills` (rank, similarity) | Text worker `related_bills` job (`text/related.py`) | MinHash of 5-word shingles in `core.bill_minhash`: up to 10 matches in the state and 10 in others (decisions 0065, 0763) |
| Same or opposite policy direction | `core.policy_directions` | Text worker (`text/direction.py`) | Classifies each summarized version; shown on matched pairs (decision 0787) |
| Side-by-side synthesis | `core.bill_comparisons` | Text worker `compare_bills` job (`text/compare.py`) | Queued by a signed-in reader on `/compare`, under a daily limit (decision 0069) |

#### How links are built (write path)

```mermaid
%%{init: {"flowchart": {"padding": 18, "wrappingWidth": 220, "nodeSpacing": 40, "rankSpacing": 60}}}%%
flowchart LR
  src["Source feed<br/>names a related bill"] --> norm(["Normalizer<br/>pipeline/commit.py"])
  norm -->|"companion, replaces,<br/>replaced_by, other"| rel[("core.bill_relations")]
  norm -->|"new text: fetch_text job"| txt(["Text worker<br/>fetch, summarize"])
  txt -->|"queue related_bills job"| mh(["related_bills job<br/>MinHash signature + bands"])
  mh <-->|signature| sig[("core.bill_minhash")]
  mh -->|"top 10 in state,<br/>top 10 other states"| rb[("core.related_bills")]
  mh -->|"recheck matched bills<br/>so they link back"| mh
  rb --> prior(["prior_session.py"])
  prior -->|"prior_session"| rel
  txt -->|"policy_direction job"| pd[("core.policy_directions")]
  cmp(["compare_bills job"]) --> bc[("core.bill_comparisons")]

  classDef store fill:#eef3fb,stroke:#1f3b73,color:#0b1d3a
  class rel,sig,rb,pd,bc store
```

#### How readers see them (read path)

Code: `apps/web/lib/data/billGraph.ts`, `components/BillConnections.tsx` and `BillGraph.tsx`,
`app/api/bills/[id]/graph/route.ts`, `lib/data/connections.ts` and `connectionsShared.ts`,
`app/(public)/connections/page.tsx`, `lib/data/compare.ts`, `lib/data/conflicts.ts`.
Decisions 0612, 0787, 0795, 0877, 0158.

```mermaid
%%{init: {"sequence": {"wrap": true, "width": 190, "actorMargin": 40, "noteMargin": 12, "boxMargin": 10}}}%%
sequenceDiagram
  autonumber
  actor R as Reader
  participant BR as Browser<br/>(Graph / List)
  participant WEB as Web app<br/>(Worker)
  participant C as Shared cache
  participant PG as Postgres<br/>(core, app)

  R->>WEB: open bill page
  WEB->>PG: loadBillGraph: bill_relations + related_bills, both directions, indexed
  PG-->>WEB: one ring of links (similar at 50% or more, top 5)
  WEB-->>BR: Connections panel (List renders before scripts load)
  BR->>BR: draw Web or Tree on canvas, center bill marked
  R->>BR: click a bill node
  BR->>WEB: GET /api/bills/[id]/graph (public, rate-limited)
  WEB->>PG: same indexed read for that bill
  WEB-->>BR: next ring (cached 60 s), merged, capped at 150 nodes
  opt signed in, My positions on
    BR->>WEB: ?mine=1
    WEB->>PG: inWorkspace read of app.positions (RLS)
    WEB-->>BR: nodes colored navy support, amber oppose (never cached)
  end
  R->>WEB: open /connections (bills, people, committees, statutes, lobbying)
  WEB->>C: sharedRead graph (stale after 6 h)
  alt cache miss
    WEB->>PG: indexed reads, 3 s timeout, savepoint per group
    WEB->>C: store graph
  end
  WEB-->>R: Web, Tree, or Table, plus 2-hop path finder
  Note over WEB,PG: Workspace conflicts (/w/[ws]/conflicts) use the same links: two client positions on opposite sides of a bill, its companion, or a close match. Computed on read under RLS. An admin acknowledgment writes app.audit_log
```

---

## 5. Cross-cutting rules visible in these flows

| Rule | Where it shows |
| --- | --- |
| Raw payload stored before parsing | UC-1 steps 5–6 |
| `changed_at` and events move only on a hash change | UC-1 `alt` branch |
| Backfill writes no events and no deliveries | UC-1 note, UC-5 note |
| One writer per schema | §2 table, DFD Level 1 |
| RLS plus app-code workspace filter; transaction-local `set_config` | UC-4 |
| Dashboards read precomputed `ml` tables | DFD P3 to D5 to P4 |
| Bill links are precomputed; pages read them by index only | UC-11 |
| Heavy work runs as jobs | UC-6 |
| Delivery uniqueness and retry | UC-5 |
| Idempotent webhooks | UC-7 |
| Model routes need sign-in and a per-user daily limit | UC-8, UC-9 |
| Tool results are fenced as untrusted; answers cite only what tools returned | UC-8 |
| AI and MCP reads use the same RLS and workspace helper as pages | UC-8, UC-10 |
