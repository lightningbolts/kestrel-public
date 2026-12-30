# Kestrel — v2 Technical Spec

Nov 19, 2026 · @Kairui Cheng

## 1. Goals and non-goals

The v2 platform tracks all 50 states and Congress from data we collect and store ourselves, and it sells team workspaces, dashboards, and predictions to professionals.

**Goals**

- Cover all 50 states, DC, and Congress with bills, actions, versions, sponsors, committees, votes, and hearings.
- Detect every change to a bill and record it as an event within one ingestion cycle.
- Give each team a workspace: shared watchlists, notes, positions, client tags, and reports.
- Show public dashboards, workspace dashboards, representative profiles, and civic tools, all built only from our own stored data.
- Offer predictions (passage odds, timing, vote outcomes) as paid features, each with a published accuracy score.

**Non-goals for v1**

- Community posts, comments, and public social features.
- Election data such as candidates, ballot measures, and polling places. The civic pages link to each state's official election office instead.
- Local (city and county) legislation.
- Mobile apps.

**The free-data rule**

The product never pays for data, and never stops working because one source is gone. Every source is one of four kinds:

1. **Bulk files** that anyone can download.
2. **Open-source scrapers** that we run on our own servers.
3. **Official public feeds** published by a legislature or another government body.
4. **Free APIs**, with or without a key. A key may come from a legislature or a third party, when it costs nothing, our volume needs no paid tier, and the terms allow our use, including showing the data on a public site.

A key lives only as a deployment secret. A source whose key is missing or refused is skipped, not failed, and every payload is stored raw first, so losing a source costs freshness and nothing else. New York and Virginia use a legislature-issued key; DC and Indiana have keys too but stay unscheduled while their robots.txt blocks the scraper (`docs/decisions/0045-legislature-issued-keys.md`). Any free source is approved in advance when its terms, its robots.txt, and the law allow our use (`docs/decisions/0369-free-sources-and-keys-preapproved.md`).

When a source goes down or changes terms, we lose freshness, but we keep all stored history and the product keeps working. The old StatePulse broke this rule: it called the Open States v3 API and the Congress.gov API on every ingestion run, stored nothing raw, and stopped when either failed.

## 2. Data sources

Every source below is free, as section 1 requires, and any key it needs is one section 1 allows, and each one feeds a raw schema that only the ingestion workers write.

| Source | Covers | Cadence we run | Kind | License or terms |
| --- | --- | --- | --- | --- |
| [Open States PostgreSQL dump](https://open.pluralpolicy.com/data/) | Historical bills, actions, votes, people for all states | Once at setup, then monthly as a check | Bulk file | Open data |
| [openstates-scrapers](https://github.com/openstates/openstates-scrapers) | Current state bills, actions, versions, votes, events | Every 6 h per state in session, daily out of session | Self-run scraper | GPL-3.0 (server use only, no distribution) |
| [WA Legislative Web Services](https://wslwebservices.leg.wa.gov/) | Washington bills, committee actions, meetings, amendments, sponsors | Every 2 min in session | Official public feed | Free to all parties |
| [govinfo BILLSTATUS bulk XML](https://github.com/usgpo/bill-status) | Congress bill status, actions, cosponsors, committees | On each batch in the RSS feed (GPO runs every 4 h) | Bulk file | Public domain |
| [unitedstates/congress](https://github.com/unitedstates/congress) | BILLSTATUS import, House and Senate roll call votes, bill text | Hourly for votes in session | Self-run scraper | CC0 |
| unitedstates/congress-legislators YAML | Members of Congress, terms, IDs | Daily | Bulk file | CC0 |
| openstates/people YAML | State legislators, roles, contact data | Daily | Bulk file | Open data |
| govinfo BILLS and Federal Register bulk | Bill text for Congress, federal executive orders | Daily | Bulk file | Public domain |
| Census TIGER files | District boundaries | Once per redistricting | Bulk file | Public domain |
| WA Committee Sign-In (CSI) | Organizations and counts of people who signed in to testify (section 18) | Hourly in session | Official public pages | Public record (RCW 42.56) |
| WA OFM fiscal note system | Fiscal notes per bill version (section 18) | Daily in session | Official public pages | Public record |
| RCW text from the Code Reviser | Current statute text (section 18) | Weekly, and after each session's laws take effect | Bulk file | Public record |
| WA PDC open data | Lobbyist reports and PAC contributions (section 18) | Daily | Official public feed (no key) | Public record |

**Rules for every source**

- Store the raw payload (XML, JSON, or HTML) in object storage with its fetch time and a hash. Then a parser bug never forces a new crawl.
- Respect each site's robots.txt and set a per-host rate limit (default: 1 request per second).
- Send a User-Agent string with a contact email.
- Record each run in `ingest.runs` with its start, end, counts, and errors.

**Fast-source adapters**

Washington gets a dedicated fast adapter in v1, because it is the demo state. The adapter interface (section 5) lets us add a fast adapter for another state later without changes to the core. The Open States scrapers stay the baseline for every state.

## 3. System architecture

The system has two halves: Python workers on one server collect and write all data, and a Next.js app on Cloudflare Workers reads that data and writes only workspace objects.

&#91;embedded content: v2 architecture · 4 sources, 5 workers, 2 stores\]

The normalizer is the only writer of `core` and the event log, so every alert and dashboard traces back to one code path.

**Repo layout** (one monorepo, pnpm workspaces plus a Python `uv` workspace)

| Path | Language | Contents |
| --- | --- | --- |
| `apps/web` | TypeScript | Next.js app, Click sign-in (Supabase Auth, decision 0028), Drizzle schema for `app` |
| `services/ingest` | Python | Adapters, normalizer, job runner, dispatcher |
| `services/ml` | Python | Feature builder, model training, prediction jobs |
| `packages/schema` | SQL and generated types | Alembic migrations for `core`, `ingest`, `ml`, and TypeScript types generated from them |
| `infra` | YAML | Docker Compose for the worker server, scraper image, cron schedule |

**Hosting**

- Web app: Cloudflare Workers, on the same Next.js adapter that Click's web app uses, with Hyperdrive pooling the Postgres connections and public bill pages cached at the edge. Every dashboard reads precomputed tables, so no request comes near the Workers CPU limit.
- Workers: the existing Azure server (2 vCPU, 8 GB RAM, 128 GiB disk) running Docker Compose. The Open States scrapers run from their own container image. This server also builds the map tiles (section 7).
- Database: Postgres 17 on Supabase, with PostGIS, `pgvector`, `pg_trgm`, `btree_gin`, `btree_gist`, `citext`, and `pg_partman`. The project runs on the Micro compute size (1 GB RAM, shared 2-core ARM). Section 14 says when to move up a size, and when to move Postgres onto the Azure server instead.
- Object storage: Cloudflare R2 (no egress fees) holds raw payloads, bill text, backups, and the map tiles.

## 4. Database schema

One Postgres 16 database holds five schemas, and each schema has exactly one writer.

| Schema | Holds | Only writer |
| --- | --- | --- |
| `os` | Tables that openstates-core creates (`opencivicdata_*`) | The Open States scraper runner |
| `ingest` | Run logs, raw-payload index, source cursors | All ingestion workers |
| `core` | Normalized bills, actions, versions, people, votes, hearings, events | The normalizer |
| `app` | Workspaces, watchlists, notes, alert rules, deliveries | The web app |
| `ml` | Features, model registry, predictions, scores | The ML jobs |

The web app reads `core` and `ml` but never writes to them. Extensions: `pg_trgm`, `pgvector`, `pg_partman` (for monthly partitions of `core.bill_events`).

**Core tables**

```sql
create type core.stage as enum ('introduced','in_committee','passed_committee','passed_origin','in_second_chamber','passed_both','to_executive','enacted','vetoed','dead');

create table core.bills (
  id uuid primary key default gen_random_uuid(),
  source_key text unique not null,        -- ocd-bill/... or us-119-hr-3427
  jurisdiction_id text not null references core.jurisdictions,
  session_id uuid not null references core.sessions,
  identifier text not null,               -- 'HB 1234'
  title text not null,
  classification text[] not null default '{}',
  subjects text[] not null default '{}',
  origin_chamber text,
  stage core.stage not null,
  introduced_at date, last_action_at date, enacted_at date,
  content_hash bytea not null,            -- hash of normalized fields, section 5
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null,        -- set ONLY when content_hash changes
  search tsvector generated always as (to_tsvector('english', identifier || ' ' || title)) stored
);

create table core.bill_actions (
  id uuid primary key default gen_random_uuid(),
  bill_id uuid not null references core.bills on delete cascade,
  ordinal int not null,
  acted_at date not null,
  chamber text,                           -- 'upper' | 'lower' | 'executive' | null
  description text not null,
  classification text[] not null default '{}',
  action_hash bytea not null,
  unique (bill_id, action_hash)
);

create table core.bill_versions (
  id uuid primary key default gen_random_uuid(),
  bill_id uuid not null references core.bills on delete cascade,
  note text, version_date date, url text not null, media_type text,
  text_sha256 bytea,                      -- null until the text is fetched
  text_object_key text,                   -- object storage key of extracted text
  embedding vector(768),
  unique (bill_id, url)
);

create table core.bill_events (
  id bigint generated always as identity,
  bill_id uuid not null references core.bills,
  type text not null,                     -- section 5 lists the types
  occurred_at date,                       -- when the legislature acted
  detected_at timestamptz not null default now(),
  dedupe_key text not null,
  payload jsonb not null,
  run_id bigint not null references ingest.runs,
  primary key (id, detected_at),
  unique (bill_id, type, dedupe_key, detected_at)
) partition by range (detected_at);
```

The other `core` tables follow the same pattern: `jurisdictions`, `sessions`, `people` (with `ocd_person_id` and `bioguide_id`), `committees`, `bill_sponsors`, `votes`, `vote_casts`, `hearings`, `hearing_bills`, and `summaries` (keyed by `bill_version_id`, `style`, `language`, `prompt_version`), with a cited summary's sentences and their line ranges in `summary_sentences` (B11).

**App tables**

| Table | Key columns |
| --- | --- |
| `app.workspaces` | `id`, `slug`, `name`, `plan` |
| app.memberships | user\_id, workspace\_id, role (owner, admin, editor, viewer, guest), client\_id (guests only), joined\_at; primary key (user\_id, workspace\_id) |
| app.invitations | id, workspace\_id, email, role, client\_id, note, token\_hash, invited\_by, expires\_at, accepted\_at; unique on (workspace\_id, lower(email)) while open |
| app.workspace\_domains | workspace\_id, domain, join\_role (viewer), verified\_at |
| `app.clients` | `id`, `workspace_id`, `name` (a lobby firm's clients) |
| `app.watchlists` | `id`, `workspace_id`, `name`, `saved_filter jsonb` (null = manual list) |
| `app.watchlist_items` | `watchlist_id`, `bill_id`, `priority`, `client_id`, `assignee_id`; `position` is deprecated and unused (positions live in `app.positions`, decision 0143) until K-88b drops it |
| app.positions | id, workspace\_id, bill\_id, client\_id (null for the workspace's own position), grade (strong\_support, support, support\_if\_amended, neutral, concerns, oppose\_unless\_amended, oppose, strong\_oppose, monitor), reason, condition and draft\_id (the two conditional grades only), tags text[], notes, bill\_version\_id (the version it was set against), set\_by, set\_at; unique on (workspace\_id, bill\_id, client\_id) with nulls not distinct, so one position per bill and client in a workspace whichever lists track it (decisions 0141 and 0143) |
| `app.notes` | `id`, `workspace_id`, `bill_id`, `author_id`, `body`, `visibility` |
| app.amendment\_drafts | id, workspace\_id, bill\_version\_id (the base text), client\_id, title, status (drafting, review, client, sent), sections jsonb (edited text per section), effect, author\_id, updated\_at |
| app.draft\_comments | id, draft\_id, author\_id, body, created\_at |
| `app.alert_rules` | `id`, `workspace_id`, `user_id`, `scope jsonb`, `event_types text[]`, `channel`, `cadence` |
| `app.deliveries` | `rule_id`, `user_id`, `bill_event_id`, `channel`, `sent_at`, unique on (`user_id`, `bill_event_id`, `channel`) |
| `app.reports` | `id`, `workspace_id`, `kind`, `params jsonb`, `object_key`, `created_by` |
| `app.audit_log` | `workspace_id`, `actor_id`, `action`, `target`, `at` |
| app.lobby\_activity | id, workspace\_id, lobbyist\_id, client\_id (null for own funds, personal expenses only), activity\_on, contact, bill\_id, subject, expense\_kind (compensation, subcontractor, personal, entertainment, election, direct, grassroots), amount\_cents, description, place, attendees, created\_by; the lobbying log behind the L-2 report helper (section 18 B2, decision 0247) |

**ML tables**

| Table | Key columns |
| --- | --- |
| `ml.bill_features` | `bill_id`, `as_of date`, `features jsonb`, `feature_version` |
| `ml.models` | `id`, `name`, `version`, `trained_at`, `train_window`, `metrics jsonb`, `artifact_key` |
| `ml.predictions` | `bill_id`, `model_id`, `as_of`, `target`, `value`, `low`, `high`, `top_factors jsonb` |
| `ml.legislator_scores` | `person_id`, `session_id`, `model_id`, `ideal_point`, `std_error` |
| `ml.topic_trends` | `topic`, `jurisdiction_id`, `week`, `bill_count`, `z_score` |

## 5. Ingestion and change detection

Every source goes through the same five steps, and only step 4 writes `core` tables and events, inside one transaction per bill. One exception: the Open States backfill of bulk files (K-03), which writes no events, may commit up to 25 bills in one transaction, and replays a failed batch one bill per transaction (decision 0105).

1. **Fetch.** The adapter downloads a payload, stores it in object storage, and writes a row in `ingest.raw_objects` with the URL, fetch time, and SHA-256.
2. **Parse.** The adapter turns the payload into a `BillSnapshot` (a Pydantic model): bill fields, actions, versions, sponsors, votes, and hearings.
3. **Normalize.** The normalizer trims whitespace, sorts lists, maps names to `core.people` IDs, and computes `content_hash` as SHA-256 of the snapshot's canonical JSON. Fetch metadata stays out of the hash.
4. **Diff and commit.** The normalizer loads the stored bill, compares it with the snapshot, and writes the bill, its children, and one `core.bill_events` row per change.
5. **Enqueue follow-up jobs.** A new version queues a text fetch, then a summary, an embedding, and a feature refresh.

**Adapter interface**

```python
class SourceAdapter(Protocol):
    name: str                      # 'wa-wslws', 'openstates', 'govinfo-billstatus'
    jurisdictions: list[str]
    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]: ...
    def fetch(self, ref: RawRef) -> RawObject: ...
    def parse(self, raw: RawObject) -> list[BillSnapshot]: ...
```

Each adapter stores its own cursor in `ingest.cursors`, for example the last `GetLegislationInfoIntroducedSince` date for Washington or the last RSS item for govinfo.

**Diff rules**

- **Action identity:** `action_hash` = SHA-256 of `acted_at`, `chamber`, and the description in lower case with spaces collapsed. The source's ordinal stays out of the hash, because sources renumber actions.
- **Change time:** `changed_at` moves only when `content_hash` changes. A fetch that finds no change writes nothing except the run log. This rule removes the old `updatedAt` bug.
- **Two sources for one state:** `core.bill_source_ids` maps each source's key to one bill. The fast adapter is primary for its state. The Open States run for that state only fills fields that the fast adapter lacks, and the action hash removes duplicates.
- **Stage:** a state machine reads the Open Civic Data action classifications (`introduction`, `referral-committee`, `committee-passage`, `passage`, `executive-signature`, `became-law`, `executive-veto`, `failure`) together with the chamber. A stage moves forward only, except for a veto override or a reconsideration action.

**Event types**

| Type | Fires when | `dedupe_key` |
| --- | --- | --- |
| `bill.introduced` | A bill appears for the first time | `source_key` |
| `action.added` | A new action hash appears | `action_hash` |
| `stage.changed` | The stage machine moves the bill | `from>to` |
| `version.added` | A new text version URL appears | version URL |
| `sponsor.changed` | A sponsor is added or removed | person ID + `add` or `remove` |
| `vote.recorded` | A roll call vote appears | vote source ID |
| `hearing.scheduled` | A hearing lists the bill | hearing ID |
| `hearing.changed` | A hearing time, room, or status changes | hearing ID + new hash |
| `bill.enacted` | The stage reaches `enacted` | `source_key` |
| `bill.vetoed` | The stage reaches `vetoed` | `source_key` |
| `law.effective` | A date the session law says the act or some sections take effect arrives (B7, decision 0256) | `enactment:` + date |
| `law.expires` | A date the session law says some sections expire arrives (B7, decision 0256) | `enactment:` + date |

**First load**

The first load of the Open States dump and BILLSTATUS writes bills and actions with `run_id` marked as a backfill run, and it writes no events. Alerts never fire on history.

**Job queue**

Jobs live in `ingest.jobs` and workers claim them with `SELECT … FOR UPDATE SKIP LOCKED`. No separate queue service is needed in v1.

**Freshness targets**

| Source | Target from source change to stored event |
| --- | --- |
| Washington fast adapter | 5 min |
| Oregon fast adapter (OLIS OData API; decision 0235) | 5 min in session |
| Utah fast adapter (per-bill JSON watch set; glen billlist with the Legislature's key; decision 0167) | 5 min in session for the watch set (at most 25 bills), 1 h for other bills |
| Louisiana fast adapter (bill pages in rotation and the daily action PDFs; decision 0191) | 1 h in session |
| Wyoming fast adapter (wyoleg OData API; decision 0172) | 5 min in session |
| Hawaii fast adapter (status reports and measure pages; decision 0173) | 10 min in session |
| Idaho fast adapter (status list and bill pages; decision 0245) | 15 min after the day's journal posts, in session |
| New Mexico fast adapter (Legislation Listing action strings, measure pages and roll call PDFs; decision 0382) | 30 min in session |
| Congress (BILLSTATUS) | 30 min after a GPO batch |
| House floor votes (House Clerk floor summary; decision 0153) | 2 min in session |
| Congress roll call votes (House roll calls named by the floor summary; Senate vote menu) | 15 min in session |
| Senate floor hints (Periodical Press Gallery log, not the official record; decision 0152) | 5 min in session |
| New York fast adapter (Open Legislation update feed and the Assembly's votes; decision 0207) | 5 min in session |
| Pennsylvania roll call votes and House floor results (palegis.us votes RSS and Daily Session Update; decision 0225) | 5 min in session |
| Pennsylvania actions (palegis.us Bill History XML, hourly on weekdays; decision 0225) | 1 h in session |
| California daily adapter (pubinfo nightly incremental zip; decision 0160) | 1 day in session |
| Texas fast adapter (TLO FTP change lists; decision 0230) | 1 h in session |
| Michigan fast adapter (billupdate.xml feed and LITWebServices; decision 0161) | 5 min in session |
| North Carolina fast adapter (ncleg.gov chamber action feeds; decision 0159) | 5 min in session |
| House floor schedule (Bills This Week) and House and Senate committee meetings (decision 0253) | 15 min in session for the floor schedule, 30 min for committee meetings |
| Ohio fast adapter (SOLAR API; decisions 0231 and 0361) | 5 min in session for new versions and for actions on bills on that day's calendars and committee agendas; 45 min for other actions on bills with an action in the last 30 days; 1 day for other bills |
| New Jersey bills and actions (the legislature's hourly text database; decision 0234) | 1 h in session |
| Maryland fast adapter (floor proceedings and the master list; decision 0254) | 5 min in session for floor actions, 1 h for other actions |
| Alabama fast adapter (ALISON GraphQL; decision 0236) | 5 min in session |
| Massachusetts bill actions (malegislature.gov API; decision 0237) | 5 min for bills on the day's calendars and hearing agendas, 1 h for other active bills, in session |
| Colorado fast adapter (bill search sorted by last action; decision 0257) | 5 min in session |
| Kansas fast adapter (Kansas Legislature REST API, actions and roll calls; decision 0166) | 5 min in session |
| Mississippi fast adapter (bill status change list; decision 0165) | 5 min in session |
| Kentucky fast adapter (Legislative Record proceedings pages; decision 0238) | 15 min after the Record posts, in session |
| Missouri fast adapter (Senate daily actions; House XML for House bills; decision 0255) | 5 min Senate, 1 h House, in session |
| Indiana fast adapter (IGA API, every bill re-read hourly, agenda bills every 15 min; decision 0163) | 1 h in session |
| Arizona fast adapter (the Legislature's legservice service with its written grant, BillsUpdated every 5 min, every bill re-read daily; decision 0540) | 15 min in session |
| Florida fast adapter (House bill pages and the citators; decision 0168) | 30 min in session for bills on that day's calendars and agendas, 1 h for other bills |
| Wisconsin fast adapter (vote lists, floor calendars, committee schedule, proposal pages; decision 0164) | 5 min in session for new roll calls and for actions on bills on that day's floor calendars and committee meetings; 1 h for other actions |
| Minnesota bill actions (journal-driven Revisor Bill Status API; decision 0239) | 1 h after the journal, in session |
| Iowa fast adapter (Session Daily, then each bill it names; roll calls from the journals; decision 0162) | 5 min in session (roll calls 1 day) |
| South Carolina fast adapter (scstatehouse.gov status activity reports; decision 0170) | 10 min in session |
| Nevada fast adapter (NELIS bill overviews, walked in turn; decision 0184) | 1 h in session |
| Alaska fast adapter (BASIS API; decision 0240) | 5 min in session |
| New Hampshire fast adapter (General Court dynamic data dump: actions and roll call totals; member positions follow, the Senate's the next morning; decision 0189) | 5 min in session |
| Maine fast adapter (Bill Tracker backend, Stamp and Rollcall since their IDs; decision 0171) | 5 min in session |
| Arkansas bill actions (arkleg.state.ar.us Recent Activities and bill pages; decision 0258) | 15 min in session |
| Montana fast adapter (api.legmt.gov; decision 0241) | 15 min in session |
| South Dakota fast adapter (Legislature BillStatus API; decision 0149) | 5 min in session |
| Delaware fast adapter (legis.delaware.gov; decision 0186) | 5 min in session |
| North Dakota fast adapter (Legislative Council JSON API; decision 0242) | 5 min in session after the files regenerate |
| Connecticut fast adapter (the General Assembly's hourly FTP files; decision 0259) | 1 h in session |
| Nebraska fast adapter (agenda-driven bill pages; decision 0261) | 15 min in session |
| Puerto Rico (SUTRA event-date list and measure pages; K-150) | 15 min in session, for an event SUTRA posts with that day's date |
| Senate floor actions (LIS daily floor activity file, posted the next morning; decision 0244) | 1 day in session; 30 min after the file is posted |
| Oklahoma House floor votes (former.okhouse.gov vote list; decision 0178) | 5 min in session |
| Rhode Island roll calls and new text versions (`votes.` and `webserver.rilegislature.gov`; decision 0187) | 15 min in session |
| Illinois (Status of Bills report, bill status pages, nightly BillStatus XML; decision 0188) | 2 h in session |
| Vermont milestones (Bills Passed lists, House and Senate passage; decision 0246) | 30 min in session |
| Virginia fast adapter (LIS hub, then the public history API; decision 0233) | 5 min in session |
| Georgia fast adapter (legislature site API: vote lists every 2 min, the search sweep every 6; decision 0309) | 10 min in session |
| Other states (Open States scrapers) | 6 h in session |

## 6. Workspaces

A workspace is the home screen of the product, and every list, note, draft, alert, and report belongs to exactly one workspace. One account can belong to any number of workspaces with a different role in each, so a lobbyist can sit in their firm's workspace as an admin and in a client's own workspace as a viewer. Click accounts handle sign-in only (Supabase Auth, decision 0028); membership and roles live in our own `app.memberships` table.

**Roles**

| Role | Can do |
| --- | --- |
| Owner | Everything, plus billing and member removal |
| Admin | Invite and remove members, change roles, manage clients, alert rules, and domain joining |
| Editor | Add bills, set positions, write notes and amendment drafts, comment, build reports |
| Viewer | Read everything in the workspace, change nothing (positions and lists render as plain text) |
| Client guest | Read one client's folder, its bills, and its reports, nothing else. The client is fixed on the membership row and enforced by row-level security |

**Workspace switcher**

The top of the folder tree is a menu of every workspace the user belongs to, with their role and bill count in each, plus pending invitations and "Create a workspace". Switching reloads the tree, the feed, and the toolbar for that workspace; nothing is shared between workspaces except the public data in `core`.

**Invitations by email**

1. An admin enters one or more addresses, a role, an optional client folder (client guests only), and an optional note. The server rejects malformed addresses and people who already have access, and returns which ones failed.
2. Each address gets an `app.invitations` row: a random 32-byte token (only its SHA-256 hash is stored), the role, the inviter, and an expiry 14 days out. The email goes out through Resend with a link to `/invite/[token]`.
3. The invite page shows the workspace, the inviter, the role and what it allows, the note, and the bill count. Accepting signs the user in (or creates an account for that email) and writes one `app.memberships` row in a single transaction that also marks the invitation used.
4. Admins see pending invitations with Resend and Revoke. Revoking deletes the row, so the link stops working at once.
5. Optional domain joining: an admin can let anyone with a verified address at the workspace's domain join as a viewer without an invitation.

**Enforcement**

Every `app` table carries `workspace_id`, and Postgres row-level security allows a row only when `app.memberships` has a row for the current user and that workspace. Role checks for writes live in the same policies, and client-guest rows also require `client_id` to match the membership. The web app sets the user id per request with `set_config('app.user_id', …)` over Hyperdrive, so a missing filter in app code cannot leak another workspace's data.

**Objects**

- **Watchlist:** a manual list of bills, or a saved filter (for example: WA, subject "labor", stage at or past `in_committee`). A saved filter adds new matches as they appear.
- **Watchlist item:** a bill plus a priority (1 to 3), an assignee, an optional client, and the position held for that client.
- **Position:** a grade from one fixed scale (strong support, support, support if amended, neutral, concerns, oppose unless amended, oppose, strong oppose, monitor), held per client on a bill, or once for the workspace when the item has no client (decision 0141). It carries a short reason, who set it and when, tags and notes, and for the two conditional grades the condition in words and an optional link to an amendment draft. A workspace may add tags but may not rename the steps. An item with no position reads as monitor. A position names the bill version it was set against; when a newer version is adopted the position shows "Review position" until an editor marks it reviewed, and its grade never changes on its own (decision 0143). A client guest sees only the positions held for their client. Positions never appear on public pages.
- **Client:** a lobby firm's client. Each item can carry one client, so a firm can filter every view by client.
- **Note:** a short Markdown note on a bill. Visibility is either the workspace or the author only.
- **Report:** a saved query plus a template. The app renders it to PDF, DOCX, or CSV on demand or on a schedule.

**Pages**

| Route | Purpose |
| --- | --- |
| `/w/[ws]` | Activity feed of events on the workspace's bills, newest first, with filters by client and list |
| `/w/[ws]/lists/[id]` | One list as a table (sort, filter, bulk edit) or as a board with one column per stage |
| `/w/[ws]/bills/[id]` | Bill page: two-chamber timeline, version diff, votes, hearings, notes, prediction panel |
| `/w/[ws]/clients/[id]` | All bills for one client, with positions and the latest events |
| `/w/[ws]/insights` | Dashboards (section 7) |
| `/w/[ws]/reports` | Saved reports and the schedule |
| `/w/[ws]/settings` | Members, roles, pending invitations, domain joining, clients, alert rules, billing |
| /w/\[ws\]/drafts/\[id\] | Amendment draft: edit text, live redline, generated amendment language, comments (section 16) |
| /w/\[ws\]/timeline | Session timeline (Gantt): committee, floor, and second-chamber phases per bill, hearings, recorded votes, cutoff dates |
| /invite/\[token\] | Invitation page the email links to: accept or decline |
| /w/\[ws\]/conflicts | Client conflicts waiting for an admin to acknowledge (section 18, B1) |
| /w/\[ws\]/lobbying | Lobbying activity log and the period-end report fields (section 18, B2) |
| /w/\[ws\]/coalitions | Coalition map for the workspace's positions (section 18, B3) |

**Bill page details**

- **Timeline:** two lanes (origin chamber and second chamber) plus an executive lane. Each action is a dot on its date, and each stage change is a labeled marker.
- **Version diff:** a side-by-side text diff between any two versions, with added and removed text marked. Lobbyists read amendments, so this view matters more than the summary.
- **Hearings:** upcoming hearings with committee, time, room, and agenda link.

**Bulk input**

A user can paste a list such as `HB 1234, SB 5678, ESSB 5001` and pick a state. The app resolves each identifier to a bill and adds them all to a list in one step. Unresolved identifiers stay on screen for a manual fix.

**Audit log**

Every change to positions, list items, members, and alert rules writes a row to `app.audit_log`. Firms need to show a client who changed a position and when. A position change writes `position.changed` with the grade, reason, condition, draft, tags, and notes before and after; marking a flagged position reviewed writes `position.reviewed` (decision 0143).

## 7. Dashboards and insights

Every dashboard reads precomputed tables in the `ml` schema, so no page runs a heavy query when a user opens it. A nightly job (and an hourly job in session) refreshes those tables.

**Workspace dashboards** (built from the workspace's own lists)

| Panel | What it shows | Source table |
| --- | --- | --- |
| Pipeline | Count of watched bills at each stage, per client, as a funnel | `ml.ws_pipeline` |
| This week | Hearings, votes, and deadlines for watched bills in the next 7 days | `core.hearings`, `core.session_cutoffs` |
| Biggest movers | Watched bills with the largest change in passage odds over 7 days | `ml.predictions` |
| Position scoreboard | For each position, how many bills moved forward this week (good news versus bad news) | `ml.ws_pipeline` |
| Stale bills | Watched bills with no action in 21 days during session | `core.bills` |

**Market insights** (built from all bills)

| Insight | Definition | Refresh |
| --- | --- | --- |
| Topic trends | Weekly count of new bills per topic and state, with a z-score against the same weeks of the prior 3 sessions | Nightly |
| Policy spread | Groups of similar bills across states (cosine similarity of version embeddings at or above 0.85, confirmed by text overlap), drawn as an adoption timeline | Nightly |
| Legislator profile | Share of sponsored bills that pass committee and that pass the chamber, bipartisan cosponsor rate, ideal point (section 9) | Nightly |
| Committee throughput | Share of referred bills that get a hearing, and median days from referral to hearing, per committee | Nightly |
| Session pace | Bills passed to date versus the same day of the prior 3 sessions | Hourly in session |

**Public dashboards** (free, no sign-in, cached at the edge)

| Dashboard | What it shows | Data |
| --- | --- | --- |
| National map | Every state, with the nine state modes in the Maps section below | `ml` precomputed tables, from `core` |
| State dashboard | Chamber makeup by party, trifecta status, session pace, top topics, most active sponsors and committees | `core.people` roles, `core.bills`, `ml.topic_trends` |
| Congress dashboard | The same panels for the House and the Senate, plus party unity on roll call votes | `core.votes`, `core.vote_casts` |
| District map | Every congressional, state senate, and state house district in the country, with the overlays in the Maps section below | Census TIGER shapes, `core.people`, `ml.legislator_scores` |
| Representation | Residents per legislator in each chamber of each state | Census population files |
| District shape | Compactness score of each district (formula below) | Census TIGER shapes |

The compactness score is the Polsby–Popper score, with district area A and perimeter P:

```latex
\mathrm{PP} = \frac{4 \pi A}{P^{2}}
```

A circle scores 1, and a long or twisted district scores near 0. The page labels it a shape measure only, because a fairness measure such as the efficiency gap also needs election results. Election results can come later from bulk files, such as those of the MIT Election Data and Science Lab.

**Maps**

The national map and the district map are one interactive map drawn with [MapLibre GL JS](https://maplibre.org/). They match what the old StatePulse dashboard map offered, under Kestrel's data and design rules.

*State modes* (one color or bubble per state; a picker switches modes):

| Mode | Each state shows | Data |
| --- | --- | --- |
| Bill activity | Bills introduced this session, as a bubble sized by count | `core.bills` |
| Recent activity | Actions in the last 7 days | `core.bill_actions` |
| Legislative pace | Actions per week over the last 28 days | `core.bill_actions` |
| Enactment rate | Share of this session's bills that were enacted | `core.bills` |
| Time to passage | Median days from introduction to passing the origin chamber, for bills that passed it this session | `core.bills`, `core.bill_actions` |
| Bipartisan sponsorship | Share of this session's bills with two or more sponsors that have sponsors from both major parties | `core.bill_sponsors`, `core.people` |
| Topic trends | The topic with the highest z-score this week (Topic trends, above), and that z-score | `ml.topic_trends` |
| Legislators | Seats by party in each chamber. Selecting a state opens its chamber makeup | `core.person_roles` |
| Representation | Residents per legislator in the chosen chamber, as a multiple of the national median (1.0×) | `core.districts.population`, `core.person_roles` |

*District layers* (one at a time): congressional, state senate, state house. Each layer has these overlays:

| Overlay | Colors each district by | Data |
| --- | --- | --- |
| Party | The member's party. A district split between parties uses a hatch, and a vacant seat uses `--sunk` | `core.person_roles` |
| Bills sponsored | Bills the member sponsored this session | `core.bill_sponsors` |
| Legislator score | One of party unity, missed-vote rate, or bipartisan cosponsor rate (section 8), picked from a menu | `ml.legislator_scores` |
| District shape | The Polsby–Popper score above | `core.districts.geom` |

*Interaction:* pan and zoom; selecting a state or district opens a panel with its figures, its member or members, and links to the bills behind each number; an address search or a dropped pin (section 8) zooms to the district and marks the point; a light and a dark basemap follow the site theme.

*Rules:*

- Colors follow the design spec: party colors only in the Party overlay, and the ordered `--s1` to `--s4` scale for every count, rate, and score, including party unity. No mode uses red or blue for anything but party.
- Every figure comes from `ml.dashboard_figures`, so each number on the map and in its panel links to its bills (or members, for seat counts). A state or district with fewer than 20 bills behind its figure stays unshaded and shows its count in the table.
- A table below the map lists every shaded state or district with its figure. The table is the keyboard and screen-reader path through the map, and it is the whole view when WebGL is not available.
- Each state shows its as-of time and source in its panel. A state whose newest successful run is older than its freshness target (section 5) is marked "Not current" with that time, and the national map counts only states with a live source in the mode totals.
- The map loads only tiles and precomputed figures. No request runs an aggregate query (rule 25).

*Tiles* (no tile service and no third-party host at run time):

- Basemap: a United States extract of the [Protomaps](https://protomaps.com/) OpenStreetMap basemap, zoom 0 to 12, stored in R2 as one PMTiles file, with its glyphs and sprites in R2 beside it. The map shows "© OpenStreetMap contributors" as the ODbL requires.
- District and state shapes: built from the TIGER shapes in `core.districts` by a worker job (`tippecanoe`), one PMTiles file per layer, in R2. Features carry only their district id. Party, scores, and counts come from the precomputed figures and are joined in the browser, so the tiles change only when a district plan changes.
- The browser reads PMTiles from R2 with HTTP range requests through the Cloudflare cache.

**Deadlines table**

`core.session_cutoffs` holds each session's cutoff dates (for example, Washington's house-of-origin cutoff). We enter them by hand from each legislature's published calendar at the start of a session, because no structured feed exists. Washington comes first. A missing deadline shows as "not entered", never as a guess.

**Display rules**

- Every panel shows its as-of time and its source.
- Every number links to the list of bills behind it.
- A chart with fewer than 20 bills behind it shows the bills as a table instead.

## 8. Representatives and civic tools

Representative profiles, the district finder, and the civic tools are free for everyone, and they use only bulk data, official keyless services, and our own tables.

**Representative data**

| Field group | Source |
| --- | --- |
| Name, party, district, chamber, term dates, offices, phone, email, website, official photo URL | openstates/people YAML (states), unitedstates/congress-legislators YAML (Congress) |
| Committee roles | The same YAML files, checked against committee data from the scrapers |
| District shape | Census TIGER files: congressional (CD), state senate (SLDU), state house (SLDL) |
| Bills sponsored and their stages | `core.bill_sponsors`, `core.bills` |
| Votes, missed-vote rate, party unity | `core.votes`, `core.vote_casts` |
| Ideal point and bipartisan cosponsor rate | `ml.legislator_scores` (section 9) |

**Representative profile page** (`/reps/[id]`)

- Header: photo, party, district map, term, contact links.
- Activity: bills sponsored with their stages, recent votes, committee roles.
- Scores: missed-vote rate, party unity, bipartisan cosponsor rate, and position on the ideal-point scale for that chamber.
- Workspace users also see their own notes on the legislator and the watched bills that this legislator sponsors.

**District finder** (`/find`)

1. The user types an address, or drops a pin on the map.
2. The server sends the address to the Census Geocoder, an official service with no key, and gets a latitude and longitude. The address is never stored.
3. A PostGIS point-in-polygon query against the TIGER shapes returns the congressional, state senate, and state house districts.
4. The page lists every member for those districts, with links to their profiles.

The old site used Nominatim for geocoding. Nominatim's usage policy limits heavy use, so v2 uses it only as a fallback.

**Civic tools** (`/civic`)

| Tool | What it does | Data |
| --- | --- | --- |
| Contact your legislator | Drafts a message about a bill to the user's own members. The user sends it from their own email or copies the text. The app never sends it for them. | Language model, with sign-in and a daily limit (section 12) |
| Upcoming hearings | Hearings in the next 14 days for the user's state, with committee, time, room, agenda, and the bills on the agenda | `core.hearings` |
| Testify or comment | A link to the legislature's official testimony or public comment page, where one exists | `core.civic_links`, entered by hand per state |
| Voting information | Links to the state's official election office, voter registration page, and ballot lookup | `core.civic_links`, checked by hand before each election cycle |
| How a bill becomes law | A short guide per state, with that state's chambers, cutoffs, and the stages from section 5 | Static content plus `core.session_cutoffs` |

**No placeholder data**

The old site's `ballot-info`, `voting-info`, and `public-hearings` routes return hardcoded mock data: invented candidates, invented election dates, and fake meeting links. The v2 civic pages show only stored real data or an official link. A page with no data says so. CI fails on any route or component that returns data marked `source: 'mock'` outside tests.

## 9. ML and prediction

Status: deferred until after the pilot. v1 ships the data pipeline, workspaces, dashboards, and civic pages, but no predictions. This section stays as the plan for later: four models power the paid insights, and every one trains only on our stored history, with a time-based split and a published accuracy score.

| Model | Answers | Method | Output table |
| --- | --- | --- | --- |
| M1 Stage hazard | Will this bill advance, and when? | Discrete-time hazard with gradient-boosted trees | `ml.predictions` |
| M2 Vote model | How will each legislator vote on the floor? | Bayesian item response model (ideal points) | `ml.legislator_scores`, `ml.predictions` |
| M3 Shared text | Which bills in other states share this bill's language? | Embeddings plus MinHash on word shingles | `ml.bill_similarity` |
| M4 Topic spikes | Which topics rise faster than normal this week? | Seasonal z-score | `ml.topic_trends` |

### M1 Stage hazard model

For bill i at stage s on session day t, the model estimates the chance that the bill moves to the next stage on that day:

```latex
h_{i,s}(t) = \Pr\left(S_{i,t+1} = s+1 \mid S_{i,t} = s,\ x_{i,t}\right) = \sigma\left(g_s(x_{i,t})\right)
```

Here σ is the logistic function and g is a LightGBM model trained with log loss on bill-day rows. The chance that the bill leaves stage s before the session ends on day T is:

```latex
P_{i,s} = 1 - \prod_{t = t_0}^{T} \left(1 - h_{i,s}(t)\right)
```

The chance of enactment comes from 2,000 simulated paths through the remaining stages, day by day, until day T. The same paths give the expected date of each next stage and an 80% interval.

**Features** (each one computed only from data dated on or before day t)

- Sponsor: majority party, leadership role, committee chair of the referral committee, and success rate in prior sessions only.
- Support: cosponsor count, bipartisan share of cosponsors, companion bill in the other chamber.
- Process: days in the current stage, days to the next cutoff deadline, days to session end, hearing scheduled, count of versions and amendments.
- Context: trifecta (governor and both chambers in one party), committee throughput rate, similar bill passed in another state (from M3), topic, state.

**Labels**

Stage changes come from `core.bill_actions` through the stage machine in section 5. A bill-day row has label 1 when the bill reaches the next stage on that day, and 0 otherwise.

**Split and leakage rules**

- Train on sessions through 2023, validate on 2024, test on 2025. Never split rows at random, because rows of one bill share information.
- Build features from a point-in-time view: an action enters a row only when its `acted_at` is on or before the row's day.
- Sponsor success rates use prior sessions only.

### M2 Vote model

Each legislator j has an ideal point θ, and each roll call k has a difficulty α and a discrimination β:

```latex
\Pr(y_{jk} = \text{yes}) = \sigma\left(\alpha_k + \beta_k \theta_j\right), \qquad \theta_j \sim \mathcal{N}(\mu_{j,\text{prev}}, \tau^2)
```

The prior centers each legislator on the prior session's estimate, so the scale stays stable over time. We fit one model per chamber and session with variational inference (NumPyro).

For an upcoming floor vote, a small regression predicts α and β from the bill's features and its sponsors' ideal points. The output is the predicted yes count, an 80% interval, and a list of swing legislators, whose predicted yes chance lies between 0.35 and 0.65. The baseline to beat is a party-line vote.

### M3 Shared text

M3 compares bills in two passes. First, version embeddings with cosine similarity at or above 0.85 give candidate pairs. Second, MinHash on 5-word shingles estimates the Jaccard overlap A and B of the two texts:

```latex
J(A, B) = \frac{|A \cap B|}{|A \cup B|}
```

A pair with J at or above 0.30 counts as shared language. The bill page then lists those bills, their states, and their outcomes, which is how users spot model legislation.

### M4 Topic spikes

For topic c in state r and week w, with count n, the score compares the count with the same week of the prior 3 sessions:

```latex
z_{c,r,w} = \frac{n_{c,r,w} - \bar{n}_{c,r,w}}{\max(s_{c,r,w},\ 1)}
```

A topic counts as a spike when z is at or above 3 and the count is at least 5 bills.

### Accuracy and display rules

| Model | Main metric | Also report | Must beat |
| --- | --- | --- | --- |
| M1 | Brier score on 2025 test | Log loss, calibration curve, expected calibration error (ECE) | Base rate per state and stage |
| M2 | Accuracy per legislator vote | Mean absolute error of the yes count | Party-line vote |
| M3 | Precision on 200 hand-labeled pairs | Recall on the same pairs | Title similarity alone |

- A state gets M1 predictions only when its test ECE is at or below 0.05 and it has at least 2,000 training bills. Other states show "not enough history".
- Every prediction shows its interval, its top 3 factors (from SHAP values), and the model's test score for that state.
- The weekly retrain in session writes a new row in `ml.models`. A new model runs in shadow for 7 days and replaces the live model only when its Brier score is better on that week.

### Text summaries

Summaries and "what changed" notes between two versions come from a language model. They are cached per version, language, and prompt version, so a model provider outage only delays new summaries. A local model is the fallback. The plain summary is cited (B11): each stored sentence keeps the lines it comes from, and a Spanish version keeps the same citations.

## 10. Alerts

Alerts come only from `core.bill_events`, and `app.deliveries` makes sure that each user gets each event at most once per channel.

**Flow**

1. The normalizer commits an event and queues a `match_event` job in the same transaction.
2. The dispatcher loads every alert rule whose scope covers the bill and whose `event_types` include the event type.
3. For each matching user and channel, the dispatcher inserts a `app.deliveries` row. A unique-key conflict means the user already has the event, so the dispatcher skips it.
4. The sender groups pending deliveries by user, channel, and cadence, then sends.

**Rule scope**

A rule can cover any of these: one bill, one or more watchlists, one client, a saved filter, or whole jurisdictions. A rule can also set a minimum priority, so a firm can send only priority-1 bills to Slack.

A topic alert is a rule whose saved filter is written as a sentence (K-634, decision 0653), such as "Tell me when a bill about short-term rentals gets a hearing in Washington or Oregon". The web app reads the sentence with fixed rules, not a language model, into the filter's fields, and the member checks and edits them before saving: the topic as a web-search query (`q`: every word required, quoted phrases, `or`, and `-word` to exclude), whether to also search the bill's newest text (`text`), the jurisdictions (`jurisdictions`, empty for all), the event types, and the channels. The stored scope is `{"filter": {"key", "said", "q", "text", "jurisdictions"}}`, one row per channel, with `key` grouping one alert's rows and `said` keeping the member's own words. The dispatcher matches a bill when it is in one of the jurisdictions and `q` matches `core.bills.search` (title, summary, number, subjects), or its newest text in `core.bill_text_search` when `text` is set; every topic rule for one event is tested in one query by the bill's id. Before saving, the member sees how many bills with the chosen activity in the last 7 days the alert would have sent, with up to 5 of them. A member may keep 25 topic alerts per workspace. Email is on paid plans only, as for every bill alert.

**Channels and cadence**

| Channel | Cadences | Notes |
| --- | --- | --- |
| Email | Instant, hourly, daily digest at 7:00 local time | Sent through a transactional email service |
| Slack | Instant, daily digest | Incoming webhook that a workspace admin connects |
| In-app | Instant | Bell icon and the activity feed |

**Message content**

Each alert names the bill identifier and title, the event in plain words ("Passed the Senate, 29 to 20"), the chamber, the date the legislature acted, the time we detected it, the user's position and client ("Your position: Oppose unless amended for Washington Nurses"; a client guest sees only their own client's position, decision 0143), and a link to the bill page.

**Rules for correctness**

- Backfill runs never create deliveries (section 5).
- Events on one bill within 2 minutes merge into one instant message.
- A failed send retries with exponential backoff, at most 6 times. After that, the delivery is marked failed and shows on the settings page.
- Instant alerts reach the sender within 60 seconds of the event commit.
- An unsubscribe link in each email turns off that rule only, not the whole account.

## 11. Free and paid tiers

The free tier gives the public full bill data, and the paid tiers sell team workflow, speed, and predictions. The prices are starting guesses to test in the pilot calls, not decisions.

| Tier | Price to test (decision 0856) | Seats | Adds |
| --- | --- | --- | --- |
| Public | $0 | 1 | All bill pages, timelines, versions, votes, summaries, public dashboards, representative profiles and finder, civic tools, law as amended (B4), how to weigh in (B8), my legislators' record (B10), cited summaries (B11), 1 watchlist of 25 bills, daily email digest |
| Advocate | $25 per month or $250 per year | 1 | Unlimited lists, instant email alerts, version diff, notes, CSV export, after-enactment dates (B7) |
| Team | $100 per month or $1,000 per year | Up to 10 | Shared workspace, roles, Slack alerts, dashboards, scheduled reports, M3 shared text, M4 topic spikes, coalition map (B3), fiscal roll-up (B5), money-next-to-votes detail (B6), pre-session requests (B9) |
| Firm | $300 per month or $3,000 per year | Up to 50 | Clients, client guest access, client reports, amendment drafting, client conflict check (B1), lobbying report helper (B2), M1 passage odds and timing, M2 vote predictions, audit log |
| Enterprise | Agreed with the customer | 51 or more | Everything in Firm |

**Why this split**

- Public bill pages stay free and open to search engines, because they bring in users at almost no cost.
- Predictions sit in the Firm tier, because firms advise clients on odds and timing.
- A year costs ten months. Plural lists a Basic plan at $3,500 per year for small policy teams, and the Firm price sits below that point. The pilot calls should confirm what the firm pays for its current tool.
- An Enterprise workspace is on the Firm plan with a larger seat count on its Stripe subscription, so a very large firm pays for its size and the code keeps four plans.

## 12. Engineering rules

These rules are the guard against new technical debt, and continuous integration (CI) enforces each one that a machine can check.

**Code rules**

1. Each schema has one writer (section 4). The web app has no database role with write access to `core` or `ml`.
2. Every API route requires auth and a rate limit by default. A public route opts out with an explicit `public()` wrapper, and CI lists every public route in the pull request.
3. Every route that calls a language model requires a signed-in user and a per-user daily limit.
4. Schema changes go through Drizzle migrations for `app`, and through Alembic migrations for `core`, `ingest`, and `ml`. Nobody edits the database by hand.
5. No data files, checkpoints, or `.env` files in the repo. CI fails on any file over 1 MB.
6. Secrets live in the host's secret store. The repo holds only `.env.example`.
7. Each adapter and parser ships with recorded fixtures from the real source and a test that parses them.

**Tests that CI runs**

| Test | Checks |
| --- | --- |
| Parser fixtures | Each adapter parses its stored fixtures into the expected snapshots |
| Idempotency | The same raw payload processed twice writes zero new events the second time |
| Change detection | A fixture pair (before and after) writes exactly the expected events |
| Backfill silence | A backfill run writes zero deliveries |
| Delivery uniqueness | One event matched by three rules for one user gives one delivery per channel |
| Point-in-time features | No feature row for day t reads an action dated after t |
| Auth sweep | Every non-public route returns 401 without a session |

**Security**

- Row-level security in Postgres (section 6), plus a second check in app code: every `app` query filters by `workspace_id` from the session, through one shared helper.
- Client guests can read only the lists and reports shared with their client, and a test covers that boundary.
- The audit log is append-only: the web app's role has insert rights but no update or delete rights on it.

**Operations**

- A health page shows each adapter's last successful run, lag behind its freshness target, and error count.
- An alert goes to the team's Discord when an adapter misses its freshness target twice in a row.
- Nightly database backups, kept for 30 days, with one restore test per month.

## 13. Build plan and acceptance tests

The weekend of November 21 to 22 builds the full system for all 50 states and Congress, and the next two weeks prove that the data and alerts are correct before any pilot call.

**Weekend build, in order** (each step lands as its own pull request with green CI)

1. Monorepo, CI, Postgres with the five schemas, migrations, and the health page.
2. Load the Open States dump into `os`, then normalize it into `core` as a backfill run.
3. Import BILLSTATUS, the legislator YAML files, and the Census TIGER shapes as backfill runs.
4. The Washington fast adapter, with recorded fixtures and the change-detection tests.
5. The Open States scraper runner on a schedule for every state in session.
6. The govinfo RSS watcher and the Congress roll call vote runner.
7. Events, the dispatcher, and instant email alerts.
8. Web app: sign-in, workspaces, watchlists (table and board), and the bill page with the timeline.
9. Representative profiles, the district finder, and the civic pages.
10. Public dashboards: national map, state and Congress dashboards, district map.
11. Version text fetch, summaries, and the version diff view.

**After the weekend**

- Week 1 (November 23 to 29): run every adapter live, and compare 50 random Washington events per day against the Legislature's website. Fix every mismatch at its root.
- Week 2 (November 30 to December 6): dashboards, Slack alerts, and reports. ML work starts only after the pilot.
- From December 7: pilot calls with Liberty McAteer and the Washington lobby firm. The 2027 Washington session starts on January 11.

**Acceptance tests before the first pilot call**

- [ ] Every state in session and Congress shows a successful adapter run within its freshness target for 7 days in a row.
- [ ] For 7 days, 100% of 350 sampled Washington events match the Legislature's website on bill, action, chamber, and date.
- [ ] Zero duplicate alerts across 7 days of live traffic.
- [ ] Zero alerts for bills with no real change in that period.
- [ ] A Washington status change reaches a test inbox within 5 minutes.
- [ ] Every non-public route returns 401 without a session.
- [ ] Every adapter's fixture tests and the change-detection tests pass in CI on the main branch.
- [ ] A pasted list of 20 Washington bill identifiers resolves with no manual fix.
- [ ] The district finder returns the correct three districts for 50 test addresses in 10 states.
- [ ] Every representative profile in Washington and Congress shows current party, district, and contact links that match the official roster.
- [ ] No civic page or route returns mock or placeholder data.
- [ ] For every stored roll call, the sum of casts by position equals the reported counts, and the vote page's needed number matches the threshold rule.
- [ ] Party breaks and changed sides for HB 1427 (2027) match a hand count from the House journal.
- [ ] The seat chart and district map render every Washington seat, and each seat is reachable by keyboard.
- [ ] A user in two workspaces sees no row from one in the other, tested with direct SQL as that user under row-level security.
- [ ] A client guest cannot read another client's bill, note, or draft through any route or query.
- [ ] An invitation link works once, expires after 14 days, and stops working the moment it is revoked.
- [ ] Generated amendment lines for a test draft match the page and line numbers in the printed bill.

**Open questions**

- What is the product's new name and domain?
- Which tool does the Washington lobby firm use now, and what does it cost?
- Which host runs the workers: the existing Azure server or a new one?

## 14. Hosting and budget

The v1 stack costs about $50 per month on top of the existing Azure server, and one paid Firm pilot at $3,000 per year covers about five years of it.

| Item | Choice | Cost per month | Notes |
| --- | --- | --- | --- |
| Web app | [Cloudflare Workers Paid](https://developers.cloudflare.com/workers/platform/pricing/), already on the Click account | $0 new | The $5 plan covers every Worker on the account, with 10 million requests and 30 million CPU ms included. Hyperdrive pools the Postgres connections at no extra charge. |
| Database | A project in the existing Supabase Pro organization, on the Micro compute size | About $10 compute + $12 disk | The $25 Pro fee is per organization and is already paid. Compute is billed per project: Micro (1 GB RAM, shared 2-core ARM) is about $10, and the Pro plan's $10 monthly compute credit covers it only if no other project in the organization uses the credit. Disk past 8 GB costs $0.125 per GB, and 100 GB is the planning size. |
| Worker server | The existing Azure server: 2 vCPU, 8 GB RAM, 128 GiB disk | Already paid | Enough for the adapters, the nightly jobs, and the tile builds. Resize only if the freshness targets fail. |
| Object storage | [Cloudflare R2](https://developers.cloudflare.com/r2/pricing) on the same Cloudflare account | About $1 | $0.015 per GB-month, free egress, first 10 GB free. The map tiles (section 7) add a few GB; confirm the size after the first build. |
| Summaries | Gemini 3.5 Flash-Lite, batch mode | About $26 | Estimate below |
| Email | A transactional email service on its free tier | $0 at pilot volume | Confirm the free limit before launch |
| **Total** |  | **About $50** | Plus the Azure server |

**Database size**

The old StatePulse used about 30 GB in MongoDB for 400,000 bills plus map data, which is about 75 KB per bill. v2 keeps bill text in object storage instead of the database, so each bill takes less room. After \`core\` is built, the \`os\` tables can be dropped and restored from the dump file when needed, which roughly halves the disk. Plan for 100 GB at first, and confirm the real size after the first restore.

**Compute size**

The database starts on Micro. Move up one size at a time within Supabase (Small is about $15 a month, Medium about $60, Large about $110) when the dashboard load test or a freshness target fails and the database is the cause: CPU above 80% or memory under pressure for most of an in-session week. Record each move in `docs/decisions/`.

**Summary cost estimate**

With N versions per year, input tokens per version t\_in, output tokens t\_out, and batch prices p\_in and p\_out per token:

```latex
C = N \left(t_{\text{in}}\, p_{\text{in}} + t_{\text{out}}\, p_{\text{out}}\right) = 200{,}000 \times \left(8{,}000 \times 0.15 \times 10^{-6} + 300 \times 1.25 \times 10^{-6}\right) \approx \$315 \text{ per year}
```

The 200,000 versions per year is an assumption for all states and Congress. The batch prices are $0.15 per million input tokens and $1.25 per million output tokens. Only current-session versions get summaries, so the historical backfill adds no cost.

**Why not a cheaper server host**

Hetzner was the usual cheap choice, but its June 2026 price change raised the CCX13 server from €15.99 to €42.99 per month, and its cost-optimized servers were often unavailable after that. Reusing the Azure server costs nothing new.

**Moving Postgres to the Azure server later**

Postgres stays on Supabase for the pilot. Running it on the Azure server saves the Supabase compute and disk fees, but it adds backups, upgrades, and restore tests to our own work, and it shares 8 GB of RAM with the workers. Move it only when all of these hold:

1. The database needs Supabase's Medium size or larger (about $60 a month or more).
2. The worker server keeps at least 4 GB of RAM free at its in-session peak. If not, resize the Azure server first.
3. The database fits in half of the server's free disk after the OS, Docker images, scraper caches, and tile builds. If not, attach a data disk first.
4. Point-in-time recovery is in place: the nightly dumps to R2 (decision 0011) plus WAL archiving to R2, and one restore test has passed.
5. Hyperdrive reaches the server through a Cloudflare Tunnel, and no Postgres port is open to the internet.
6. The self-hosted image (`infra/postgres`, the same image as `make db-up`) passes the K-25 role and extension check.

Sign-in does not move with the database. Kestrel signs people in through Click's Supabase Auth project (decision 0028), not its own. Record the move in `docs/decisions/`.

**Money and resources**

1. Bill everything to Click Platforms LLC, not a personal card.
2. Ask the pilot firm for a paid pilot. One Firm subscription covers the infrastructure for about two years.
3. Apply to cloud startup credit programs as Click Platforms LLC, and check student developer offers for credits.
4. Set spend alerts on every service: Supabase, Cloudflare, Azure, and the model provider.

## 15. Votes and chamber views

Every recorded vote is stored member by member, and the vote page, the seat chart, and the district map are all drawn from those rows. The interface says Aye and Nay everywhere; sources that say yea or yes are mapped to `aye` during normalization.

**Storage**

| Table | Key columns |
| --- | --- |
| `core.votes` | `id`, `bill_id`, `chamber`, `committee_id` (null = floor vote), `voted_on`, `motion`, `motion_kind` (passage, amendment, committee, procedural, concurrence, override), `direction` (+1 when an aye moves the bill forward, −1 when it works against it), `threshold` (elected majority, voting majority, committee majority, two-thirds), `voice` boolean, `reported_counts jsonb` |
| `core.vote_casts` | `vote_id`, `person_id`, `position` (aye, nay, excused, absent), `party_at_vote`, `district_at_vote` |
| `core.committees` | adds `kind` (policy, fiscal, rules, other) from a per-state mapping file, and `chair_id` |

A vote whose casts do not add up to the reported counts is flagged and holds its alerts until a person checks it. A voice vote is stored with `voice = true` and no casts, and the page says the chamber recorded no names.

**Derived values** (one SQL view per vote, refreshed when casts change)

| Value | Rule |
| --- | --- |
| Needed | Elected majority: half the seats, rounded down, plus one (50 of 98). Voting majority: half of aye plus nay, plus one. Committee: half the members, plus one. |
| Party majority | The position more of the party's members took, aye or nay. A tie or an independent has none. |
| Broke with party | The member voted aye or nay, and it differs from their party majority. |
| Changed sides | Lean = +1 for aye or −1 for nay, times the vote's `direction`. A member with both +1 and −1 across one bill's roll calls in one chamber changed sides. |
| Split district | A multi-member district whose members voted differently. |
| Party unity | Formula below, per member per session. |

```latex
\text{unity}_m = \frac{\#\{\text{roll calls where } m \text{ voted with the party majority}\}}{\#\{\text{roll calls where } m \text{ voted aye or nay and a party majority exists}\}}
```

**Seat chart** (a semicircle of seats, one dot per member)

- Layout: 1 row up to 12 seats, then 2, 3, 5, 7, or 8 rows as the body grows. Each row gets seats in proportion to its radius, and all seats are sorted by angle from left to right.
- Order: party (Democrats, independents, Republicans), then the active color group, then district, so each group forms a wedge.
- Color modes: party; vote; party and vote (aye in full party color, nay in a pale version); committee type (Rules, then fiscal, then policy only); tenure (first term, 3 to 8 years, 9 years or more); party unity (below 85%, 85% to 92%, 93% or higher).
- Committee highlight: pick a committee and every non-member fades to 18% opacity; the legend then reads "5 of 54". A dark ring marks a party break in vote views and the chair in committee views.
- Rendering: the server draws the SVG; a small client script adds hover text and keyboard focus. Every seat is a focusable element with a label such as "Rep. A. Moreno (D-15): Aye".
- Data it needs beyond votes: `people.first_session` for tenure, `committees.kind`, and the unity score.

**District map** (equal tiles placed roughly where each district is)

- One layout file per state and chamber maps district to a grid cell. A script builds it once from Census TIGER district centroids: it assigns each centroid to a grid cell with the Hungarian algorithm to keep total distance small, then a person checks it.
- A multi-member district splits its tile into one part per seat (Washington's House has 2 per district). States with large multi-member districts, such as New Hampshire, use a small cluster of dots in the tile.
- Modes: party and vote, vote only, party only. Side figures: districts with at least one aye, and split districts.
- The true-shape view is the section 7 district map (MapLibre GL with PMTiles). The vote page links to it.

## 16. Amendment drafting

A firm edits the bill text in its workspace, and Kestrel shows the redline and writes the strike-and-insert language for the amendment desk. Kestrel never files anything with the legislature; a draft is workspace data until a person sends it.

**Base text and line numbers**

- Each bill version is split into sections ("Sec. 1.", "NEW SECTION.") during ingestion, and the clean text of each section is the draft's base.
- Amendment language cites page and line, so ingestion also reads the legislature's printed PDF with pdfplumber and stores `core.bill_version_lines` (`version_id`, `page`, `line`, `char_start`, `char_end`). Washington prints line numbers in the margin, so this is exact for Washington; states without printed line numbers fall back to section and paragraph references.
- A draft records the `bill_version_id` it started from. When a new version comes out, the draft page warns and offers to rebase: the draft's changes are diffed against the old base and replayed onto the new one, and any change that no longer applies is listed for a person to resolve.

**Diff**

1. Split both texts into tokens: words, single punctuation marks, and runs of whitespace.
2. Find the longest common subsequence of tokens. Sections are short, so the O(n·m) table is fine; above 2,000 tokens per side the code switches to the Myers diff in `diff-match-patch`.
3. Merge runs: whitespace that sits between two changes joins them into one change, so "10 employees until 2030" becomes one strike and one insert, not four.
4. Each change is a pair (deleted text, inserted text) at a character offset in the base.

**Amendment language**

| Change | Generated line |
| --- | --- |
| Delete and insert | On page 1, line 11, after "fewer than" strike "10" and insert "25" |
| Delete only | On page 1, line 11, after "fewer than" strike "10" |
| Insert only | On page 1, line 8, after "January 1, 2028." insert "No employer may …" |

The page and line come from the character offset and `core.bill_version_lines`; the anchor is the two words before the change. The draft also stores a plain-language effect statement. Export fills a per-state Word template with the lines and the effect statement (for Washington, the Code Reviser's amendment format).

**Editing and saving**

- Autosave per section, 1 second after the last keystroke, with `updated_at` as an optimistic lock. If two people edit the same section, the second save is refused and the page shows both versions to merge. Live co-editing (Yjs) can come later.
- Status moves through drafting, in review, shared with client, and sent to a member's office. Comments sit beside the draft.
- Editors and admins write; viewers read; a client guest sees a draft only when its status is "shared with client" and its client matches theirs.
- "Who could offer it" lists the prime sponsor, the members who changed sides on the bill (section 15), and the members of the committee that has the bill next.

## 17. Public site

The public site is free, needs no account, and has its own navigation; "Sign in" moves a user into the workspace app. Legislator, vote, and committee pages are shared by both sides, and the public versions hide workspace tools (positions, clients, drafts).

| Route | Purpose |
| --- | --- |
| `/` | Address search ("Find out who represents you, and how they vote"), this week's actions, hearings open to testimony, recent floor votes, the state map |
| `/reps` | The user's district: each legislator with party, tenure, committees, three recent votes, and contact links; a table of how each voted this session |
| `/people` | Every sitting member, by legislature, chamber, and party, with name search, sort, and "Makeup of the legislature". `/legislators` and any path under it redirect here permanently (308), keeping the query string (decision 0055) |
| `/bills` and `/bills/[state]/[session]/[id]` | Plain-language bill page: what it does, where it stands, how your legislators voted, history, full text, comment and testimony links |
| `/hearings` | Upcoming hearings by day, with time, committee, bills, and a testimony link |
| `/votes/[id]`, `/people/[id]`, `/committees/[id]` | Shared pages, including the seat chart and district map |
| `/for-organizations` | What the workspace adds, and the plans |

**Address lookup**

1. The address goes to the Census Geocoder, which is free and needs no key, and returns coordinates and district codes. This is the one outside call the public site makes at request time.
2. Kestrel confirms the districts with a PostGIS point-in-polygon check against TIGER state legislative and congressional boundaries stored in our own database, and uses that result alone if the geocoder is down.
3. Only the district codes are kept, in a cookie. The address is not stored or logged.

**Comments and testimony**

v1 does not submit anything for the user. "Send to my legislators" opens the state's official bill comment form with the bill filled in where the form allows, and "Sign up to testify" links to the state's testimony sign-up for that hearing (Washington's committee sign-in). A per-state table, `core.civic_links`, holds those URL patterns.

**Caching**

Public pages are cached at Cloudflare for 5 minutes, and the dispatcher purges a bill's, vote's, and person's URLs when it writes an event for them, so a new vote shows up within a minute.

## 18. Insight features

Section 4 already holds the tables for these features (`core.session_cutoffs`, `core.testimony`, `core.testimony_counts`, `core.statutes`, `core.fiscal_notes`, `core.lobby_reports`, `core.lobby_bill_links`, `core.pacs`, `core.pac_contributions`). Part A is the K-24 set, Washington first. Part B is the set that no competitor offers (decision 0073). Every feature follows the display rules in section 7: an as-of time and a source on each panel, and every number linked to the bills behind it.

### Part A: K-24 insight features

| Feature | What the user sees | Source and table | Check |
| --- | --- | --- | --- |
| Cutoff warnings | On a bill page and in a workspace: "Must pass the House by Feb 14 (6 days)". A bill past a cutoff it did not meet shows "Likely dead under the Feb 14 cutoff" with the legislature's exemption note | Hand entry from the published calendar, `core.session_cutoffs` | Every Washington 2027 cutoff is entered with its source URL, and a bill exempt under `exempt_note` is never marked dead |
| Testimony record | Per hearing item: organizations that signed in, by position (pro, con, other) and mode, and a count of individuals by position | WA Committee Sign-In (CSI), `core.testimony`, `core.testimony_counts` | Org rows and counts match the CSI page for 20 sampled items, and no table holds an individual's name (rule 11) |
| Fiscal notes | Per bill version: agency, cost by biennium and fund, FTEs, and local impact, with a link to the OFM note | OFM fiscal note system, `core.fiscal_notes` | The parsed amounts match the PDF for 20 sampled notes; a note that does not parse shows as "Not parsed" with its link |
| Current law | For each bill section that amends a statute, the current text of that statute beside the change | RCW bulk text from the Code Reviser, `core.statutes` | Every `amends_cite` in the Washington 2025–26 versions resolves to a stored statute |
| Lobbying next to bills | Organizations that reported lobbying on the bill or testified on it, with the period and the evidence | PDC open data (no key), `core.lobby_reports`, `core.lobby_bill_links` | Each link shows its evidence, and an org match below the review threshold waits in `core.org_match_queue` |
| Meeting briefs | One page per legislator or committee meeting: the member's committees, their votes and sponsorships on the workspace's bills, and PAC money from the PACs of the workspace's clients | `core` tables above plus the workspace's lists; a worker job writes the PDF (rule 24) | A brief for any member renders in under 30 s as a job, and every figure links to its source rows |

### Part B: features no competitor offers

A survey of Quorum (which now includes Capitol Canary and GovPredict), FiscalNote (PolicyNote, CQ, VoterVoice), Plural, BillTrack50, LegiScan, State Affairs Pro, Bloomberg Government, POLITICO Pro, and Muster in November 2026 found none of the features below in their public material (decision 0073). Each one uses only data we already collect or the workspace's own records. None adds a source except B9, which needs the owner's approval first (rule 1).

**For lobby firms and in-house teams**

| ID | Feature | What it does | Data | Tier | Task |
| --- | --- | --- | --- | --- | --- |
| B1 | Client conflict check | Flags a bill, or a companion or a close match (`core.bill_relations`, `core.related_bills`), where two of the firm's clients hold opposite positions (any support grade, including support if amended, against any oppose grade, including oppose unless amended; neutral, concerns, and monitor never conflict, decision 0141), or where one client's position differs across linked bills. A flag shows on the item, the client page, and a settings list. It needs an admin to acknowledge it, and each acknowledgment writes to `app.audit_log`. | `app.positions`, `app.watchlist_items`, `app.clients` | Firm | K-62 |
| B2 | Lobbying report helper | A lobbyist logs contacts and expenses against bills and clients. At period end, the app fills the state's activity report fields: for Washington, the PDC L-2 bill numbers, subjects, and expense lines, as a CSV and a printable form. The user files it with the state; Kestrel never files for them. | New `app.lobby_activity` (workspace data, RLS) | Firm | K-63 |
| B3 | Coalition map | For a bill or a topic, shows which organizations signed in on the same side as the workspace's position and which signed in on the other side, across bills and sessions. Shows how often each pair agrees. Organizations only. | `core.testimony`, `core.orgs`, the workspace's positions; precomputed in `ml.org_alignment` (rule 25) | Team | K-64 |
| B4 | Law as amended | Beside each section that amends a statute: the current statute, the statute as the bill would leave it, and a redline between the two, version by version. | `core.statutes`, `core.bill_version_sections.amends_cite` | Public (Advocate adds export) | K-65 |
| B5 | Fiscal roll-up | Total cost by biennium, fund, and agency for one list, one client, or the whole session, with each figure linked to its notes. A bill whose note has not parsed is counted as "not parsed", never as zero. | `core.fiscal_notes` | Team | K-66 |
| B6 | Money next to votes | On a member's profile and a vote page: PAC contributions to the member from PACs linked to the organizations that testified or lobbied on the bill, with the date and amount, and how the member voted. Only PACs are named, never individual donors. A footnote says the data shows giving, not causation. | `core.pac_contributions`, `core.lobby_bill_links`, `core.vote_casts` | Public (counts), Team (detail and export) | K-67 |
| B7 | After enactment | For each enacted bill: effective dates by section, sections that expire or sunset, sections the governor vetoed (partial vetoes shown struck through on the enrolled text), and an alert on each effective or expiry date. | Enrolled text (parsed effective-date and expiration sections), veto messages already in `core.bill_documents` | Advocate | K-68 |

**For advocacy groups and citizens**

| ID | Feature | What it does | Data | Tier | Task |
| --- | --- | --- | --- | --- | --- |
| B8 | How to weigh in | On every bill page, a box in plain words: the next hearing, when testimony sign-in closes (with a countdown), which of your legislators sit on that committee, and the official sign-in and comment links. A group can embed it on its own site as a link card. | `core.hearings`, `core.hearing_items`, `core.committee_members`, `core.civic_links`, the district cookie | Public | K-69 |
| B9 | Pre-session requests | Agency-request legislation that the state has published before session (Washington OFM's list), matched to the bills it becomes once they are filed. Owner approval needed: this is a new source. | New source, after approval | Team | K-70 |
| B10 | My legislators' record | For a signed-in person: how their own members voted on each bill they follow or took a position on, as a table with Aye and Nay. It is private to that person and never published or shared. | The personal watchlist (`app.watchlist_items`), `core.vote_casts`, the district cookie | Public (signed in) | K-71 |
| B11 | Cited summaries | Every sentence of a summary links to the lines it comes from in the named version. A sentence the checker cannot tie to the text is dropped before the summary is stored. Spanish versions are offered with the same citations. | `core.summaries`, `core.detailed_summaries`, `core.bill_version_line_maps` | Public | K-72 |

**Rules for part B**

- B1, B2, B3, B5, and B10 read workspace or personal data, so their tables carry `workspace_id` or a user id with row-level security (rule 15), and their tests include the pooled-connection and workspace-isolation cases in AGENTS.md section 6.
- B3 and B6 store and show organizations and PACs only (rule 11 and the `core.pacs` comment in section 4).
- B4, B7, and B11 never guess. A cite that does not resolve, an effective date that does not parse, or a sentence with no citation shows as "Not available" with a link to the official text.
- B11 keeps the summary rules in section 9: cached per version and prompt version, labelled "Machine-written".
- Section 9 already requires published accuracy for every prediction. Competitors show passage scores with no track record, so that rule stays a selling point, not a new feature.

Competitor comparison: Competitors

Design rules for every screen: [v2 Design Spec](https://claude.ai/artifact/PyHYbDF198cEWfPjQZramr)
