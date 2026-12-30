# Kestrel Performance & Efficiency Audit

- **Date:** 2026-12-05
- **Commit:** `db8eb9a5` (`main`, immediately after K-577 / decision 0613)
- **Scope:** Exhaustive codebase audit covering `services/ingest/` (core pipeline, all 56 state adapters, `openstates`, `alerts`, `reports`, `text`, `statutes`, `orders`, `people`, `lobbying`, `fiscal`, `testimony`, `insights`, `health`, `coverage`, `districts`, `maptiles`, `backup`), `apps/web/` (public & workspace routes, `lib/data/*`, MCP, APIs, client components, caching & Cloudflare Workers config), `packages/schema/schema.sql`, `infra/` (cron, worker scripts, Dockerfiles, Open States), `.github/workflows/`, and `Makefile`/`scripts/`.

## How to Use This Audit (for Claude / Antigravity)

Each item has a stable ID (`PERF-01` … `PERF-44`), priority tier (`P0`–`P3`), exact file paths + line numbers, concrete fix, and hard-rule guardrails.

When acting on one or more items:
1. Read `AGENTS.md` and follow the one-task-per-branch workflow (`git checkout -b k-<task>-<slug>`).
2. Check the **Guardrails** noted on each item (especially `AGENTS.md` rules 3, 4, 5, 11, 12, 15, 16, 22, 23, 25, 26).
3. Write or update unit/integration tests before or alongside changes; run `make check` and `make test`.
4. Mark completed items `[x]` in the priority table below (or in a `docs/tasks/K-NNN.md` file).

---

## Priority Index

### P0 — Critical / Highest ROI (Hours/day saved, major DB/CPU/CI wins)

| Done | ID | Area | Summary | Est. Impact |
| :---: | --- | --- | --- | --- |
| [x] | `PERF-01` | Ingest (`people`) | Switch `people-all` from ~7,500 individual YAMLs to single `openstates/people` `.tar.gz`, cache `resolve_district`, preload unchanged rows | ~2.5 hrs/day → ~1 min/day; eliminates ~60k–135k DB round-trips/day |
| [x] | `PERF-02` | Ingest (`openstates`) | Filter `read_session()` to changed `bill_ids`, gate `relink_live_*` sweeps on legislator/committee changes, fix `ACTION_COMMITTEE` correlated subquery | Eliminates full-session reads (up to 500k+ rows) & redundant sweeps across ~50 states every 6h |
| [x] | `PERF-03` | Ingest (`orders`) | Replace cold `Fetcher` with shared `PoliteClient`, run 32 state hosts concurrently (4–6 workers), batch-upsert only changed orders | ~4–6× faster daily run; eliminates ~30k savepoints/round-trips/day |
| [x] | `PERF-04` | Ingest (`jobs`, `alerts`) | Stop running `expire_leases()` on every `claim()` in `run_pending()`; batch claim/complete in `alerts/purge.py`; bulk `unnest()` in `alerts/match.py`; release DB tx before Resend/Slack HTTP calls | Eliminates 2,000 SQL + 1,000 commits per purge batch; prevents idle-in-tx lock holds during alerts |
| [x] | `PERF-05` | Infra (`cron`, `slot.sh`) | Stagger `:00`/`:30` crontab thundering herd (47 jobs vs 20 slots), lower `KC_RETRY` from 15s to 2–3s, convert `us_house_floor`/`md_mgaleg` to `--hours 1` daemons | Eliminates 15s live-lane stalls & ~4,300 Python cold starts/day |
| [x] | `PERF-06` | Schema (`indexes`) | Add missing hot-path indexes: `core.testimony (hearing_item_id)`, `core.lda_filings (client_id, period_start)`, `core.summaries (compare_to_version_id)`, `ingest.raw_objects` partial `govinfo-billstatus`, `app.*` `workspace_id` indexes | Eliminates full-table sequential scans on largest/hottest tables |
| [x] | `PERF-07` | Web (`layout`, `bills`, `law`) | Deduplicate workspace layout's 5 `asUser` txs, fix public/workspace bill `await` waterfalls, add `React.cache` for `generateMetadata` (incl. `law/[state]/[cite]` & `dashboards/range/[abbr]`), fix `/api/bills/[id]/graph` bypassing `sharedRead` | Cuts 2–5 DB round-trips per navigation & removes duplicate R2/DB reads on hottest routes |
| [x] | `PERF-08` | Docker & CI (`infra`, `Makefile`) | Fix `KESTREL_VERSION` cache-buster in `infra/openstates/Dockerfile`, clone DBs via `CREATE DATABASE ... TEMPLATE` in `make test`, unpin `worker` job from `archbox-main` in `deploy.yml`, add `shm_size: 1g` to `docker-compose.dev.yml` | 60–75% faster `make test` DB setup; parallel prod deploys; eliminates cold Docker rebuilds |

### P1 — High Impact

| Done | ID | Area | Summary | Est. Impact |
| :---: | --- | --- | --- | --- |
| [-] not done: overlaps K-577 statutes speed branch | `PERF-09` | Ingest (`statutes`) | Incremental cursor for daily `_refresh_us_links` (~224k U.S. bill sections/day) + single-CTE WA `refresh_links` | Avoids transferring & regex-parsing ~224k sections daily |
| [x] | `PERF-10` | Ingest (`adapters`) | Route `AzLegHttp` and `IgaHttp` through `keepalive.POOL` + wire gzip + robots cache | Eliminates per-request TLS handshakes & adds gzip on heavy SOAP/rotation adapters |
| [x] | `PERF-11` | Ingest (`lobbying`) | Batch LDA filing inserts (`unnest()`) + page hash preload; WA PDC preload & skip `link_bills`/`link_rates` on 0-change runs | Cuts 15–40+ round-trips/filing & 5+ round-trips/PDC row |
| [x] | `PERF-12` | Ingest (`fiscal`) | Hoist Maine `_stored_keys` out of per-bill loop (400× → 1×), preload WA OFM biennium keys, batch `set_notes` & `write_sessions` | Eliminates ~8k–16k WA queries/day & 400× session scans in ME |
| [x] | `PERF-13` | Ingest (`health`, `coverage`) | Bound `health/check.py` `SNAPSHOT_SQL` scans; replace `coverage/job.py` 2.5k–4k nightly per-row upserts with single `unnest()` | Cuts minutes of nightly DB round-trips & prevents monotonic degradation |
| [x] | `PERF-14` | Ingest (`insights`) | Dirty-check Team/Firm workspaces before rewriting `app.ws_*` (144×/day) + batch `unnest()` inserts | Skips idle workspace rewrites every 10 min; 30–100+ queries → 2 |
| [x] | `PERF-15` | Web (`bills`, `statutes`, `search`) | Optimize `billRows` correlated subqueries & skip on `activity` view; `COUNT(*) OVER()` in `statuteBills`; parallelize & cache `/api/search` | Major latency & Workers CPU reduction on workspace lists, law pages & search |
| [x] | `PERF-16` | Web (`reps`, `mcp`, `billing`) | Cache & parallelize `/reps` (10 sequential queries + N+1 `myLegislatorsRecord`); parallelize + `waitUntil` MCP `usage.record` & cap JSON-RPC batch size; move Stripe API call outside DB tx | Cuts ~150–400ms per MCP call; prevents Stripe/DB lock pinning; eliminates `/reps` waterfall |
| [x] | `PERF-17` | Web (`client`) | Lazy-load 1,129-line `PageSkeleton.tsx`; `Float64Array` force layout in `StatuteWeb.tsx`; `useDeferredValue` + `React.memo` in `DraftEditor.tsx` | Cuts global root layout JS bundle; eliminates typing & graph main-thread jank |
| [x] | `PERF-18` | Schema (`indexes`) | Drop strict/near-duplicate indexes on `core.bills` (30 indexes) and `core.votes`; add `where person_id is not null` to `vote_casts_person_lookup` | Reduces write amplification & index bloat across largest tables |

### P2 — Medium Impact

| Done | ID | Area | Summary |
| :---: | --- | --- | --- |
| [ ] | `PERF-19` | Ingest (`adapters`) | SHA-256 skip before `sink()` on 8 unconditional-sink adapters + skip reparsing unchanged feeds on 7 adapters |
| [ ] | `PERF-20` | Ingest (`adapters`) | Batch `core.hearings` / `core.votes` existence checks, `ca_leginfo/mirror.py` `unnest()` upserts, `co_leg` session dedup, `fast/live.py` query merge |
| [ ] | `PERF-21` | Ingest (`adapters`) | Daily cache for `vt_legislature` `site_members` (30s Crawl-delay!) & `mt_legmt` `reference()` |
| [ ] | `PERF-22` | Ingest (`adapters`) | Overlap distinct-host fetches in multi-host adapters (`oh_solar`, `fl_flhouse`, `mn_legislature`, `mo_legislature`, `wi_legis`, `il_ilga`, etc.) |
| [x] | `PERF-23` | Ingest (`pipeline`, `text`) | Batch `write_loose_votes` & `commit_meeting` in `pipeline/commit.py`; fix `text/related.py` (`queue_related_many` + R2 outside tx), `text/backfill.py`, `text/bulk.py` streaming flush, `text/summarize.py` `keepalive.Pool` + commit before LLM |
| [ ] | `PERF-24` | Ingest (`testimony`, `runner`, `congress`) | Batch `testimony/store.py` upserts; 1–2 ref lookahead prefetch in `pipeline/runner.py`; concurrent House + Senate votes in `congress/live.py` |
| [ ] | `PERF-25` | Infra (`text.listings`, `openstates`) | Split `text.listings` into 4 per-host locks/threads; batch `openstates.live due --all` in `scheduled-all.sh` & raise `OPENSTATES_MAX_PARALLEL`; skip per-scrape `os-initdb` + grants + unused scrapelib cache |
| [x] | `PERF-26` | Web (`public` & `workspace` routes) | Parallelize & `React.cache` `/hearings`, `/civic`, `/votes`, `/executive-orders`, `/law/[state]`, `(home)`; add coarse UTC bounds to `firmRollup`; early-return `!paid` in `w/[ws]/insights`; cap multi-state sponsor menu on `/bills` |
| [ ] | `PERF-27` | Web (`Workers` & `edgeCache`) | Strip `utm_*`/`fbclid`/`gclid` in `edgeCache.ts`; cache `defaultLimiter()` per isolate in `ratelimit.ts`; stop attaching `"shared"` tag to untagged `sharedRead`; chunk/dedupe `/api/cache/purge` D1 writes |
| [ ] | `PERF-28` | Web (`client`) | Memoize `Change` + `IntersectionObserver` in `DiffView.tsx`; skip no-op mount RAF in `BillGraph.tsx`; memoize `EverySeat`/`FullRollCall` in `VoteViews.tsx`; virtualize pages in `PdfCanvasViewer.tsx` |
| [x] | `PERF-29` | CI & `Makefile` | Remove duplicate `make migrate` in `ci.yml`; split `make check` targets for `make -j` & auto-detect `pnpm`; persist `apps/web/.next/cache` in `deploy.yml`; narrow `make setup` in `deploy.yml` `migrate` job |

### P3 — Incremental / Cleanup

| Done | ID | Area | Summary |
| :---: | --- | --- | --- |
| [ ] | `PERF-30` | Ingest (`districts`, `reports`, `backup`, `stale_runs`) | Single-query `districts/tiles.py`; batch `stale_runs.last_raw_at`; batch `reports/schedule.py`; avoid double SHA-256 in `backup/job.py`; O(N) whitespace merge in `text/diff.py`; `keepalive.Pool` in `backup/s3.py`, `notify/*`, `alerts/purge.py` |
| [ ] | `PERF-31` | Ingest (`adapters`) | Conditional GET (`fast.fetch_if_changed`) on list/feed endpoints that honor 304; fix `az_legservice` double XML parse & `pr_sutra` O(N²) list dedup; forward conditional headers in `ga_legis/api.py` |
| [x] | `PERF-32` | Web (`minor`) | Fix `voteTag(id)` case mismatch in `/votes/[id]/map`; add `prefetch={false}` on dashboard bill links; paginate/pre-reflow large omnibus bills in `drafts/[id]`; batch `auditAssistant` in `lib/mcp/oauth.ts`; skip R2 cache on free-text MCP `search_bills` |
| [x] | `PERF-33` | Infra (`minor`) | Drop `--pull` from routine `infra/worker/deploy.sh` builds; release `Rules._lock` before `time.sleep` in `kestrel_os_update.py`; add `-j$(nproc)` & purge `curl` in `infra/postgres/Dockerfile`; fix `fetch-depth` on `main` pushes in `ci.yml` |

---

## Detailed Findings

### Section A: Ingest Pipeline (`services/ingest`)

#### `PERF-01` — Daily `people-all` fetches ~7,500 individual YAMLs + 8 DB round-trips per unchanged legislator
- **Files:**
  - `services/ingest/src/kestrel_ingest/backfill/__main__.py:49,73,107-125,204-218`
  - `services/ingest/src/kestrel_ingest/backfill/fetch.py:42-86`
  - `services/ingest/src/kestrel_ingest/people/openstates.py:169-184,311-370,408-440`
  - `services/ingest/src/kestrel_ingest/backfill/roles.py:123-188,227-250`
  - `services/ingest/src/kestrel_ingest/congress/legislators.py:171-247`
  - `infra/cron/crontab:711-715`
- **Bottleneck:** `people-all` fetches 52 GitHub Contents API listings (risking the 60 req/hr unauthenticated limit) + ~7,500 individual YAML files at 1 req/s via cold `backfill.fetch.Fetcher` (~2.5 hours/day, holding `/tmp/kestrel-people.lock` and blocking `committees` & `retired-people`). Meanwhile `people/committees.py:53` and `people/retired.py:44` already download the exact same `openstates/people` repo as **1 `.tar.gz` archive** (`https://codeload.github.com/openstates/people/tar.gz/refs/heads/main`) in ~2–5s. In addition, every unchanged legislator executes 8 sequential DB round-trips (`SAVEPOINT`, `adopt_same_seat`, `upsert_person`, `resolve_district` — which reloads every district in the entire chamber per legislator — 2× `person_roles` SELECTs, `person_other_names` SELECT, `RELEASE SAVEPOINT`), totaling ~60k+ queries/day for state legislators + ~75k+ in `congress/legislators.py`.
- **Fix:**
  1. Read `data/<state>/legislature/*.yml` from the single `openstates/people` `.tar.gz` archive via `PoliteClient`.
  2. Cache `resolve_district` per `(chamber_id, today)` once per state/run.
  3. Preload existing `core.people`, `core.person_roles`, and `core.person_other_names` per jurisdiction in 3 bulk queries; skip unchanged legislators in Python with zero savepoints/writes.
- **Guardrails:** Rule 3 (store the `.tar.gz` to R2 + `ingest.raw_objects` before parsing), Rule 4 (unchanged rows write nothing), Rule 5 (no events); keep `close_departed` guarded on a complete, error-free archive parse.

#### `PERF-02` — Open States live runs read entire sessions & run unconditional full-state relink sweeps
- **Files:**
  - `services/ingest/src/kestrel_ingest/openstates/live.py:272-284, 323-325, 622-631, 658-794`
  - `services/ingest/src/kestrel_ingest/openstates/source.py:150-155, 398-632`
  - `services/ingest/src/kestrel_ingest/openstates/backfill.py:379-404, 577`
- **Bottleneck:**
  1. `live_state()` and `_seed_live()` already know the exact changed `bill_id`s from `changed_since()`, yet call `read_session()` which executes 8 full-session queries (up to 15k bills, 200k+ actions, 500k+ personvotes in CA/NY/TX), builds all `BillSnapshot`s, and discards 99% of them at `live.py:282`.
  2. `ACTION_COMMITTEE` (`source.py:150-155`) is a correlated scalar subquery evaluated per `billaction` row.
  3. `relink_live_casts`, `relink_live_sponsors`, and `relink_live_committees` run unconditionally at the end of every 6-hour live scrape across ~50 states, even when 0 bills changed and no legislators/committees changed. `relink_live_committees` selects *every* `core.bill_actions` row with `committee_id is null` and re-queries `os.opencivicdata_billaction` in 500-bill batches every run.
  4. `read_session` re-runs `read_groups(conn, j)` (`source.py:404`), re-queries `os.opencivicdata_bill` for `TERMS` states (`source.py:546-556`), and `written_live()` (`backfill.py:379-404`) runs 1 `SELECT ... FOR UPDATE` per bill.
- **Fix:**
  1. Add `bill_ids: AbstractSet[str] | None = None` to `read_session()` (expanding only to carryover sibling rows sharing `(identifier, numbering_session)`) and filter all 8 child queries with `bill_id = any(%s)`.
  2. Replace `ACTION_COMMITTEE` correlated subquery with a single grouped CTE / `LEFT JOIN`.
  3. Gate `relink_live_*` on a watermark/cursor checking whether `core.people`/`core.person_roles`/`core.committees` changed since last relink (or trigger from legislator/committee imports).
- **Guardrails:** Rule 2 (normalizer reads `os` via SQL only; never imports Open States code — Rule 22).

#### `PERF-03` — Daily `orders all` runs 32 state hosts sequentially on cold `Fetcher` + ~30k savepoints/day
- **Files:**
  - `services/ingest/src/kestrel_ingest/orders/__main__.py:118-162, 965-1003`
  - `services/ingest/src/kestrel_ingest/orders/store.py:53-101`
  - `infra/cron/crontab:734`
- **Bottleneck:** Runs 32 independent hosts strictly sequentially with a fresh `backfill.fetch.Fetcher()` per state (no keep-alive, no gzip, 32 fresh `robots.txt` fetches). `_load_page` wraps every unchanged order (~10,000+/day) in `SAVEPOINT` + `SELECT ... FOR UPDATE` + `RELEASE SAVEPOINT` (~30k round-trips/day).
- **Fix:** Share one `PoliteClient`, run independent state hosts in a bounded `ThreadPoolExecutor` (4–6 workers, each with its own DB connection), add `store.upsert_batch()` that preloads `(number -> content_hash, text_url, full_text)` per jurisdiction to skip unchanged rows in Python, and pipeline `_texts` PDF fetches with parsing (mirroring K-577 `StatuteLoader.iter_prefetched`).
- **Guardrails:** Rule 3 (commit `ingest.raw_objects` before parsing), Rule 4 (preserve `full_text` when `text_url` unchanged), Rule 12 (1 req/s per host).

#### `PERF-04` — `jobs.py` `expire_leases` overhead + `alerts/` batching & locks held over HTTP
- **Files:**
  - `services/ingest/src/kestrel_ingest/jobs.py:113-142, 169`
  - `services/ingest/src/kestrel_ingest/alerts/purge.py:105-109, 131-133`
  - `services/ingest/src/kestrel_ingest/alerts/match.py:108, 311-319, 329-346`
  - `services/ingest/src/kestrel_ingest/alerts/send.py:184-269`
  - `services/ingest/src/kestrel_ingest/alerts/slack_send.py:189-268`
- **Bottleneck:**
  1. `jobs.claim()` runs `expire_leases()` (2 `UPDATE`s) on *every* single job claim (2,000 extra `UPDATE`s per `run_pending(..., limit=1000)`).
  2. `alerts/purge.py` claims and completes up to 500 `purge_cache` jobs one-by-one: **2,000 SQL statements and 1,000 commits** for a single HTTP purge call.
  3. `alerts/match.py` inserts `app.deliveries` one row at a time and scans `items` linearly inside `for rule in rules:` (O(R×I)).
  4. `alerts/send.py` and `alerts/slack_send.py` hold `SELECT ... FOR UPDATE SKIP LOCKED` + open DB transaction across external Resend/Slack HTTP calls, and run 6–7 sequential metadata queries per group.
- **Fix:**
  1. Run `expire_leases()` once per `run_pending()` call (or every 60s), adding `expire: bool = True` to `claim()`.
  2. Add batch claim/complete/fail in `jobs.py` for `alerts/purge.py`.
  3. Bulk-insert `app.deliveries` with `unnest(...) ON CONFLICT (user_id, event_id, channel) DO NOTHING RETURNING id`, and pre-group `items` by `workspace_id`.
  4. Lease/commit delivery group before calling Resend/Slack HTTP APIs, then update `status = 'sent'` in a short follow-up transaction; consolidate `_compose` metadata queries.
- **Guardrails:** Delivery uniqueness test (one delivery per channel per user per event).

#### `PERF-09` — Daily `statutes links` (`_refresh_us_links`) re-reads & regex-parses all ~224k U.S. bill sections
- **Files:** `services/ingest/src/kestrel_ingest/statutes/store.py:614-721`, `services/ingest/src/kestrel_ingest/statutes/__main__.py:573-587`, `infra/cron/crontab:748`
- **Bottleneck:** Streams every live U.S. bill section (~224k rows, ~450 batches, ~1,350 DB round-trips) and runs multi-regex extraction in Python daily even when few versions changed. WA `refresh_links` evaluates `_WANTED` twice (`DELETE` + `INSERT`).
- **Fix:** Persist a cursor in `ingest.cursors` tracking `max(v.text_fetched_at)` so daily runs only process newly fetched/updated versions (keep fast orphan-version `DELETE` and add `--full` for parser upgrades). Combine WA `DELETE` + `INSERT` into a single data-modifying CTE.
- **Guardrails:** Transaction-pooler safe (no temp tables, decision 0340); Rule 4.

#### `PERF-10` — `AzLegHttp` and `IgaHttp` bypass `keepalive.Pool`, wire gzip, and robots cache
- **Files:**
  - `services/ingest/src/kestrel_ingest/adapters/az_legservice/endpoints.py:167-171, 239-251`
  - `services/ingest/src/kestrel_ingest/adapters/in_iga/endpoints.py:133-137, 158-217`
  - `services/ingest/src/kestrel_ingest/backfill/fetch.py:42-86`
- **Bottleneck:** Custom `urllib.request.build_opener` forces a new TCP+TLS handshake per request, omits `Accept-Encoding: gzip`, and skips DNS retry. `IgaHttp.allowed()` bypasses `_robots_cache_read/_write`, and `IgaHttp.get()` drops conditional kwargs.
- **Fix:** Call `http.POOL.request(...)` directly (`keepalive.Pool.request` never follows redirects per `keepalive.py:17`), check `reply.status in http._REDIRECTS` to preserve `RedirectRefused`, decode gzip before returning (decision 0365), wire `IgaHttp.allowed()` into the disk robots cache, and back `backfill.fetch.Fetcher` with `PoliteClient`.
- **Guardrails:** Decisions 0076 & 0540 (never follow redirects on keyed/credentialed requests; preserve credential redaction on errors).

#### `PERF-11` — Federal LDA & WA PDC per-row DB round-trips & unconditional full-table re-linking
- **Files:**
  - `services/ingest/src/kestrel_ingest/lobbying/lda_store.py:37-161, 164-204, 247-269`
  - `services/ingest/src/kestrel_ingest/lobbying/store.py:13-77, 109-149, 155-244`
  - `services/ingest/src/kestrel_ingest/lobbying/live.py:48-83, 121-131, 173-178`
- **Bottleneck:** LDA executes 15–40+ sequential queries per filing (nested loops per lobbyist, activity, activity-lobbyist, bill mention) and runs `_WANT` twice in `sync_links()`. WA PDC executes 5+ round-trips per Socrata row (1k–5k rows/page) and runs `attach_registrations`, `link_bills`, and `link_rates` (8 full-table subqueries) even when 0 rows changed.
- **Fix:** Preload page `content_hash` values in 1 query; skip unchanged filings/rows without savepoints; batch-insert LDA child tables via `unnest()`; combine `DELETE` + `INSERT` in `sync_links()` into one CTE; skip WA PDC post-passes when 0 relevant rows changed.

#### `PERF-12` — Fiscal notes per-row listing queries & Maine per-bill full-session `_stored_keys` reload
- **Files:**
  - `services/ingest/src/kestrel_ingest/fiscal/states_live.py:140-154, 336-356`
  - `services/ingest/src/kestrel_ingest/fiscal/live.py:125-180`
  - `services/ingest/src/kestrel_ingest/fiscal/store.py:39-141, 238-263`
  - `services/ingest/src/kestrel_ingest/fiscal/rollup.py:278-310`
- **Bottleneck:** `_read_me_bill` (`states_live.py:343`) calls `_stored_keys()` (loading the entire session's keys) inside the per-bill loop (up to 400×/run). WA OFM `load_listing` issues 4 queries per unchanged package (~8k–16k/day). `tx_notes` queries `find_state_bill` per file. `set_notes` and `rollup.write_sessions` insert one row at a time.
- **Fix:** Hoist `_stored_keys` out of `_read_me_bill`; preload biennium bills/versions/packages in `fiscal/live.py` and `tx_notes`; batch `core.fiscal_notes` and `core.fiscal_rollups` via `unnest()`.

#### `PERF-13` — `health/check.py` unbounded `ingest.runs` scan & `coverage/job.py` 2.5k–4k nightly upserts
- **Files:**
  - `services/ingest/src/kestrel_ingest/health/check.py:48-104, 269-304, 386-406`
  - `services/ingest/src/kestrel_ingest/coverage/job.py:246-250, 292-310, 349-373, 452-460`
- **Bottleneck:** `SNAPSHOT_SQL` scans all historical `ingest.runs where kind = 'live'` with 3 correlated subqueries per key; `write_snapshot` upserts ~150 rows one by one. `coverage/job.py` runs 2,500–4,000 sequential per-row upserts nightly plus an O(C²) lookup in `_reason()`.
- **Fix:** Rewrite `SNAPSHOT_SQL` with a single `LATERAL` / bounded window; bulk-upsert `ingest.adapter_health`, `ingest.coverage`, and incident updates with `unnest()`; pre-index `cells` by `(jurisdiction_id, measure)` in `evaluate()`.

#### `PERF-14` — `insights.compute` unconditionally rewrites all Team/Firm workspaces 144×/day
- **Files:** `services/ingest/src/kestrel_ingest/insights/compute.py:262-291, 486-577`, `infra/cron/crontab:211`
- **Bottleneck:** Every 10 minutes, deletes and re-inserts `app.ws_pipeline`, `app.ws_panels`, and `app.ws_district_figures` one row at a time (30–100+ queries/workspace) even for idle workspaces.
- **Fix:** Batch inserts with `unnest()` (2 statements/workspace) and add a workspace dirty check (max `changed_at`/`updated_at` + local date rollover vs `computed_at`, mirroring decision 0146).

#### `PERF-19` — State adapters: unconditional `sink()` (8 adapters) & unchanged-feed reparsing (7 adapters)
- **Unconditional `sink()` on every 5–15 min poll:** `ak_basis/live.py:279-282`, `az_legservice/live.py:260-264,322-326`, `de_legis/live.py:197-200,223-237`, `hi_capitol/live.py:198-204`, `ia_legis/live.py:235-236`, `nc_ncleg/live.py:254-264`, `or_olis/live.py:217-220`, `wy_wyoleg/live.py:219-223`.
- **Unchanged payload still reparsed:** `sd_legislature/live.py:346-352`, `sc_statehouse/live.py:252-257`, `wa_wslws/live.py:345-363`, `wi_legis/live.py:402-403`, `ne_legislature/live.py:417-436`, `ar_arkleg/bills_live.py:322-328`, `pr_sutra/live.py:194-200`.
- **Fix:** Store `{url: sha256}` in cursor; when `sha == prev_sha`, skip both `sink()` (bytes already in R2 + `raw_objects`) and parsing.

#### `PERF-20` — State adapters: per-item DB loops (`hearings`, `votes`, `ca_leginfo`, `co_leg`, `fast/live.py`)
- **Per-item `core.hearings` existence check:** `fl_flhouse/hearings.py:493,541`, `ga_legis/hearings.py:314`, `il_ilga/hearings.py:460`, `in_iga/hearings.py:496`, `ny_nysenate/hearings.py:474`, `pa_palegis/hearings.py:396` → batch `WHERE source_key = ANY(%s)`.
- **Per-item `core.votes` existence check:** `al_alison/live.py:430,448`, `ar_arkleg/live.py:227`, `ga_legis/live.py:433`, `ok_okhouse/live.py:263,289`, `vt_legislature/live.py:241-246` → batch `WHERE source_key = ANY(%s)`.
- **Tight upsert/lookup loops:** `ca_leginfo/mirror.py:218-247` (`save_docs`/`save_codes` 5,000+ single-row upserts → `unnest()` chunks of 500); `co_leg/live.py:265-267` (`ensure_session` per bill → dedupe per session); `mt_legmt/live.py:156-163` & `nv_nelis/live.py:148-171` (per-URL `raw_objects` lookup → `WHERE url = ANY(%s)`); `pa_palegis/votes.py:166-195,285`; `us_house_floor/live.py:75`, `us_senate_floor/live.py:76`, `us_senate_press/live.py:66`, `vt_legislature/milestones.py:86`; `wa_wslws/reports.py` & `roster.py`; `fast/live.py:68-98` (merge `in_session` + `prefiling` into 1 query).

#### `PERF-21` — Redundant reference/roster fetches (`vt_legislature` 30s Crawl-delay, `mt_legmt`, `in_iga`, `wy_wyoleg`)
- **Files:** `vt_legislature/live.py:277-283` (burns 30–60s/run on static roster at 30s Crawl-delay), `mt_legmt/live.py:144-154,276`, `in_iga/live.py:345-363`, `wy_wyoleg/live.py:283-286`.
- **Fix:** Cache rosters/reference lists daily in cursor/raw store (as `me_legislature/live.py:286-308` does); use `fast.agenda.DayBills` in `in_iga`; compare payload SHA-256 before `run_refs()` in `wy_wyoleg`.

#### `PERF-22` — Serial fetches across distinct hosts in multi-host state adapters
- **Files:** `oh_solar/live.py:274-280` (saves ~1s/bill), `fl_flhouse/live.py`, `mn_legislature/live.py` & `actions.py`, `mo_legislature/live.py`, `ri_rilegislature/live.py`, `ut_legislature/live.py`, `wi_legis/live.py`, `us_schedules/live.py`, `tx_tlo/journal.py`, `il_ilga/live.py` (overlap `ftp.ilga.gov` with `www.ilga.gov`'s 10s `Crawl-delay`).
- **Fix:** Fetch distinct hosts concurrently via `ThreadPoolExecutor` sharing `PoliteClient` (per-host locks in `http.py:478-488` preserve Rule 12).

#### `PERF-23` — `pipeline/commit.py` (`write_loose_votes`, `commit_meeting`) & `text/` (`related`, `backfill`, `bulk`, `summarize`)
- **Files:**
  - `pipeline/commit.py:2584-2630` (`write_loose_votes`: per-vote SELECT + `write_vote` instead of `ANY(%s)` + `write_votes`)
  - `pipeline/commit.py:4323, 4393-4458` (`commit_meeting`: per-agenda-item lookups/inserts + per-event `record_events`)
  - `text/related.py:120, 186-219` (loops `queue_related()` 50× when `queue_related_many()` already exists at L93; per-row DELETE/INSERT; R2 `store.get()` inside open DB tx)
  - `text/backfill.py:147-157` (per-ID loop in `queue_extras` → batch chunks of 1,000)
  - `text/bulk.py:254-277` (accumulates all raw PDF bytes in RAM before flushing in `BATCH = 25` → flush incrementally)
  - `text/summarize.py:131-150, 206-224, 241-265, 330-340` (`urllib` cold TLS → `keepalive.Pool`; open DB tx during 120s Gemini calls → `conn.commit()` before LLM call; batch `summary_sentences`)

#### `PERF-24` — `testimony/store.py` batching, `pipeline/runner.py` prefetch, `congress/live.py` parallel chambers
- **Files:**
  - `testimony/store.py:107-172`: batch `core.testimony` and `core.testimony_counts` upserts/deletes via `unnest()` (Rule 11: org names only, individuals as counts).
  - `pipeline/runner.py:79-115`: add 1–2 ref lookahead prefetch (HTTP + R2 upload in background thread while main thread commits `raw_objects`, parses, and commits snapshot — preserving Rule 3).
  - `congress/live.py:583-598, 631-648, 694-712`: fetch `clerk.house.gov` and `www.senate.gov` concurrently.

#### `PERF-30` & `PERF-31` — Ingest P3 cleanups
- `districts/tiles.py:266-277`: 1 query + 1 bulk `unnest()` upsert instead of ~300 queries/100 commits daily.
- `pipeline/stale_runs.py:108-124`: batch `last_raw_at` into 1 `WHERE run_id = any(%s) GROUP BY run_id`.
- `reports/schedule.py:137-167`: batch `queue_due` inserts with `unnest()`.
- `backup/job.py:215-216` & `backup/s3.py:105-107, 133`: pass precomputed `sha256` to `put_file`; reuse `keepalive.Pool` in `backup/s3.py`, `notify/email.py:55`, `notify/slack.py:61`, `alerts/purge.py:48`.
- `text/diff.py:360-367`: O(N) list rebuild instead of `del merged[k:k+2]` in loop.
- `adapters/az_legservice/live.py:327-328`: derive `names` from `listed` in 1 XML parse; `adapters/pr_sutra/live.py:201`: use `seen: set[int]`; `adapters/ga_legis/api.py:136`: forward conditional kwargs; verify & adopt `fast.fetch_if_changed` on 304-capable list feeds (`hi_capitol`, `id_legislature`, `ks_kslegislature`, `nc_ncleg`, `ne_legislature`, `nm_nmlegis`, `nv_nelis`, `oh_solar`, `ok_okhouse`, `pa_palegis`, `pr_sutra`, `sc_statehouse`, `sd_legislature`, `us_senate_press`, `wi_legis`).

---

### Section B: Web App & Queries (`apps/web`)

#### `PERF-07` — Hot-path waterfalls, duplicate `asUser` txs, missing `React.cache`, and cache bypasses
1. **Workspace layout (`apps/web/app/w/[ws]/layout.tsx:36-54`, `lib/data/follows.ts:111-120`, `lib/data/lists.ts:9-47`, `lib/data/account.ts:89-120`):** Opens 5 separate `asUser` transactions per navigation, duplicates `app.users` (`savedBillOpen`) and `app.deliveries` (`unreadCount`) already read by `navUser`, awaits `navUser` sequentially after `Promise.all`, and runs a 4-table lateral join (`followedPeople(tx)`) solely for `.length`.
   - *Fix:* Merge `navUser` + `workspaceMenu` into 1 read-only `asUser` tx in parallel with `loadWorkspace`; drop `unreadCount`/`savedBillOpen`; use `COUNT(*)` for followed people; collapse `folderTree`'s 4 sequential queries into 1–2 CTEs.
2. **Public bill page (`apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:125-216`):** 11-way cold-cache `Promise.all` (exceeds Workers' 6-connection limit; 3 separate `asUser` txs for signed-in users) followed by 5 sequential `await`s (`billGraphOverlay`, `loadBillStatutes`, `committeeSeats`, `loadMemberCasts`, `loadVotePage(latestRollCall.id)`).
   - *Fix:* Move `loadVotePage` into the first `Promise.all`; batch dependent reads into one second `Promise.all`; combine signed-in user reads into one `asUser` tx.
3. **Workspace bill page (`apps/web/app/w/[ws]/bills/[id]/page.tsx:68-154`):** 3 sequential `inWorkspace` txs block 5 cached public reads (`loadBillMachineText`, `loadPolicySpread`, `loadBillFiscal`, `loadBillSignIns`, `publicExtras`) that only need `params.id`.
   - *Fix:* Start the 5 public reads in parallel with `loadWorkspace`; merge `markSeen`/`recordView`/`requestDiff` and workspace track targets.
4. **Missing/broken `React.cache` between `generateMetadata` and page components:**
   - `apps/web/app/(public)/law/[state]/[cite]/page.tsx:82-141`: `generateMetadata` runs full recursive `statuteBills` CTE + `statuteText` just to read `node.heading`, then `StatutePage` re-runs it; `currentUserId()`/`lawWorkspace()` also wait sequentially.
   - `apps/web/app/(public)/dashboards/range/[abbr]/page.tsx:34-72`: `React.cache((a: Asked, page) => ...)` never hits because `asked()` returns a fresh object each call (`Object.is` fails); also `from`/`to` dates are unbounded, risking R2 cache pollution.
   - `apps/web/app/w/[ws]/lists/[id]/page.tsx:28-54`, `clients/[id]/page.tsx:29-55`, `drafts/[id]/page.tsx:50-80`, `reports/runs/[id]/page.tsx:15-33`: each runs 2 full `loadWorkspace` RLS transactions per request.
   - *Fix:* Pass primitive args to `React.cache`; use a lightweight cached `statuteNode` for `law/[state]/[cite]` metadata; wrap workspace `[id]` loaders in `React.cache` (matching `w/[ws]/votes/[id]/page.tsx:30`).
5. **Graph API cache bypass (`apps/web/app/api/bills/[id]/graph/route.ts:11,22`):** Calls `withPublic(billGraph)` directly instead of `loadBillGraph(id)` (`sharedRead` R2 cache), and returns only `max-age=60` (no `s-maxage`).
   - *Fix:* Call `loadBillGraph(id)` and return `public, max-age=60, s-maxage=300, stale-while-revalidate=3600`.

#### `PERF-15` — Heavy SQL in `billRows`, `statuteBills`, and `/api/search`
- **`apps/web/lib/data/bills.ts:46-98` & `app/w/[ws]/(home)/page.tsx:41-46`:** `ROW_SELECT` runs 5 correlated scalar subqueries per row (including `core.event_keys ... LIKE '%>dead'` on non-dead bills), loads all workspace bills unpaginated into Workers RAM for JS filtering/sorting, and runs even on the default `activity` view.
  - *Fix:* Replace 4 scalar subqueries with `JOIN core.jurisdictions` / `LEFT JOIN core.chambers`; guard `event_keys` with `CASE WHEN b.stage = 'dead'`; skip full `billRows` on `activity` view; push pagination/filters to SQL on `table` view.
- **`apps/web/lib/data/statutes.ts:329-389`:** `statuteBills` runs the recursive `subtree` CTE twice (`counted` + `listed`) and mixes 4 `OR`/prefix `LIKE` branches against a plain B-tree index.
  - *Fix:* Compute `COUNT(*) OVER()::int AS total` in one query; branch SQL by node level (whole code vs section vs structural node); add `(jurisdiction_id, cite text_pattern_ops)` if prefix `LIKE` remains.
- **`apps/web/lib/data/search.ts:342-371` & `app/api/search/route.ts:13-20`:** 8 sequential SQL round-trips per keystroke with browser-only `max-age=30`.
  - *Fix:* Parallelize independent search branches across 2 connections; wrap normalized queries in `sharedRead` (60s TTL) or edge cache.

#### `PERF-16` — `/reps` uncached waterfall, MCP blocking KV & unbounded batch, Stripe HTTP inside DB tx
- **`/reps` (`apps/web/app/(public)/reps/(index)/page.tsx:69-77`, `lib/data/reps.ts:28-81`, `lib/data/myRecord.ts:71-81`):** `yourLegislators` runs 10 sequential DB queries uncached; `RepsPage` chains 4 sequential waves; `myLegislatorsRecord` has an N+1 workspace loop.
  - *Fix:* Cache `yourLegislators` in `sharedRead`, parallelize independent queries inside it, start `currentUserId()` in parallel, and replace `myLegislatorsRecord`'s loop with `workspace_id = any($1::uuid[])`.
- **MCP (`apps/web/lib/mcp/server.ts:88-112, 194-208`, `lib/mcp/usage.ts:96-103`, `lib/mcp/tools.ts:209-245`):** 4–5 sequential pre-checks + 6–8 sequential blocking KV calls in `usage.record()` awaited before returning HTTP response; no cap on JSON-RPC batch array length (risks Workers subrequest exhaustion); `getBill` runs 6 sequential queries.
  - *Fix:* Parallelize pre-checks & `bump()` calls, move `usage.record()` to `ctx.waitUntil()`, enforce `MAX_BATCH = 20`, parallelize `getBill` queries.
- **Stripe webhook (`apps/web/lib/billing/webhook.ts:121-132, 177-202`):** Calls `stripe.retrieveSubscription` / `cancelSubscription` *inside* `deps.tx(...)` while holding a session-pooler connection and `pg_advisory_xact_lock`.
  - *Fix:* Fetch subscription from Stripe before opening the DB transaction.

#### `PERF-17` — Client-side bundle & main-thread hotspots (`PageSkeleton`, `StatuteWeb`, `DraftEditor`)
- **`PageSkeleton.tsx` (`apps/web/components/PageLoading.tsx:30`, `PageSkeleton.tsx:1-1129`):** Statically bundled into both root layouts on every page load despite only rendering on >100ms client navigations → dynamically import via `next/dynamic` / `React.lazy`.
- **`StatuteWeb.tsx` (`apps/web/components/StatuteWeb.tsx:153-206, 248-346`):** 160 ticks × O(N²) `Map.get()` force layout synchronously in `useEffect` + 45-frame `setPositions` React re-renders of 300+ SVG nodes/500+ edges + repeated `nodes.find(billMatches)` → rewrite force layout with flat `Float64Array`s, memoize bill→node map & `webLabels`, animate via CSS/DOM refs.
- **`DraftEditor.tsx` (`apps/web/components/DraftEditor.tsx:157, 278-337`):** Runs full `amendmentLines()` and per-section word diffs (`changeCount`) + re-renders all `<Redline>` components on every keystroke → use `useDeferredValue(texts)` + `React.memo` on `<Redline>` and section rows.

#### `PERF-26`, `PERF-27`, `PERF-28`, `PERF-32` — Remaining Web P2/P3 improvements
- **Public routes:** Wrap loaders in `React.cache` & parallelize independent queries inside `sharedRead` on `/hearings/page.tsx:57-133,258` (also O(D×H) day filter → `Map`), `/civic/page.tsx:40-79` (reads district cookie 3×), `/votes/page.tsx:37-65`, `/executive-orders/[state]/[number]/page.tsx:28-44`, `/law/[state]/page.tsx:54-123` (split base code cache from view-specific subtree/edges; skip `webTree()`/`<StatuteOutline>` on treemap/icicle), `(home)/page.tsx:51-77` (store only top `HOME_HEARINGS` in R2 instead of all 50 states' 7-day hearings). Cap sponsor dropdown on `/bills/(index)/page.tsx:104-106,180-217` when `jurs.length > 2`.
- **Workspace routes:** Check `!paid` *before* running 6+ queries in `app/w/[ws]/insights/page.tsx:73-93` (and remove dead duplicate branch L154–171). Add coarse UTC bounds (`$2::date - interval '1 day'` .. `$3::date + interval '2 days'`) to `firmRollup` in `lib/data/lobbyFirm.ts:138-159`. Pipeline independent queries in `w/[ws]/lists/[id]`, `clients/[id]`, `drafts/[id]`, `lobbying`, `settings` (and start `verifiedAccount()` in parallel with `loadWorkspace` on `settings`).
- **Workers/Edge caching:** Strip `utm_*`, `fbclid`, `gclid` in `lib/edgeCache.ts:103,121` (and evaluate anonymous RSC edge caching); cache resolved `Limiter` per isolate in `lib/ratelimit.ts:60-72`; stop attaching `"shared"` tag to untagged `sharedRead` in `lib/cache.ts:109-112` (saves D1 tag-cache reads); chunk/dedupe `revalidateTag` in `lib/cache-purge.ts:62-77`.
- **Client components:** `React.memo(Change)` + `IntersectionObserver` in `DiffView.tsx:204-365`; skip mount RAF when `prevPositionsRef.current === targetPositions` + memoize `byId`/`legendKinds` in `BillGraph.tsx:101-193`; `React.memo` on `EverySeat`/`FullRollCall` in `VoteViews.tsx:122-167`; `IntersectionObserver` + debounced `ResizeObserver` in `PdfCanvasViewer.tsx:124-170`.
- **Minor:** `voteTag(key)` case fix in `app/(public)/votes/[id]/map/route.ts:19-21`; `prefetch={false}` on dashboard bill links (`dashboards/range/[abbr]/page.tsx:109`, `dashboards/figures/[id]/page.tsx:189`); skip R2 cache on free-text MCP `search_bills` (`lib/mcp/tools.ts:152`); batch `auditAssistant` (`lib/mcp/oauth.ts:218-224`); paginate/pre-reflow large bills in `lib/data/drafts.ts:164-180`.

---

### Section C: Schema & Indexes (`packages/schema/schema.sql`)

#### `PERF-06` — Missing indexes on hot tables (sequential scan risks)
All schema changes must go through Alembic (`core`, `ingest`, `ml`) or Drizzle (`app`) migrations and update `packages/schema/schema.sql` (Rule 23).
1. **`core.testimony` (L1738–1752) [HIGH]:** `create index testimony_hearing_item on core.testimony (hearing_item_id);` — queried per hearing item in `testimony/store.py:116` and `insights/allies.py:46`.
2. **`core.lda_filings` (L2091–2117) [HIGH]:** `create index lda_filings_client_period on core.lda_filings (client_id, period_start);` — queried in loop in `lobbying/lda_store.py:68, 233-234`.
3. **`ingest.raw_objects` (L116–129) [HIGH]:** `create index raw_objects_billstatus_xml on ingest.raw_objects (id) where source = 'govinfo-billstatus' and http_status = 200;` — eliminates daily full-table scan of largest append-only table in `fiscal/cbo.py:137-149`.
4. **`core.summaries` (L1084–1105) [MEDIUM]:** `create index summaries_compare_to on core.summaries (compare_to_version_id) where compare_to_version_id is not null;` — eliminates full-table scan on `DELETE ... WHERE version_id = $1 OR compare_to_version_id = $1` (`pipeline/commit.py:3084`).
5. **`core.lobby_bill_links` (L2030–2037) [MEDIUM]:** `create index lobby_bill_links_bill on core.lobby_bill_links (bill_id);` (`merge_carryover.py:311-316`).
6. **`core.bill_topics` (L1377–1382) [MEDIUM]:** `create index bill_topics_topic on core.bill_topics (topic_id, bill_id);`.
7. **`app.*` missing RLS / workspace indexes (Drizzle migration):**
   - `app.draft_comments (workspace_id, draft_id, created_at)` (`lib/data/drafts.ts:427`)
   - `app.reports (workspace_id, created_at desc)` (`lib/data/reports.ts:103,327`)
   - `app.report_runs (workspace_id, created_at desc)` (`lib/data/reports.ts:124`)
   - `app.slack_connections (workspace_id)` (`lib/data/slack.ts:66`)
   - `app.alert_rules (workspace_id, user_id)` (`lib/data/billAlerts.ts:183` doesn't filter `paused_at is null`)
   - `app.lobby_activity`: widen `lobby_activity_ws_on` to `(workspace_id, lobbyist_id, activity_on)` (`lib/data/lobbying.ts:66`).

#### `PERF-18` — Redundant / bloated indexes on `core.bills` (30 indexes), `core.votes`, `core.vote_casts`, `core.bill_sponsors`, `core.hearings`
- **`core.bills`:**
  - Drop `bills_origin_chamber` (L858) — 100% strict prefix duplicate of `bills_chamber_session` (L861). *(Update test assertion in `apps/web/test/k317-steady-lists.test.tsx:292`.)*
  - Drop `bills_list_number_session` (L852) — duplicates `UNIQUE (session_id, bill_type, base_number)` (L803). *(Adjust keyset cursor in `apps/web/lib/data/public.ts` and test `apps/web/test/bill-filters.test.ts:1004`.)*
  - Drop `bills_last_action` (L807) — overlaps `bills_list_latest_jur` (L821) once `health/check.py:299-300` and `mn_legislature/actions.py:481` filter `removed_at is null`.
  - Add `where removed_at is null` to unfiltered GIN/secondary indexes (`bills_search`, `bills_title_trgm`, `bills_subjects`, `bills_classification`, `bills_base_number`) and evaluate dropping `bills_title_trgm` (used only once in `public.ts:842`).
- **`core.votes`:** Change `source_key` to `collate "C"` and drop duplicate `votes_source_key_prefix` (L1420); evaluate dropping `votes_chamber_date` (L1417) if its 2 callers filter `removed_at is null and record_kind = 'roll_call'`.
- **`core.vote_casts` (largest table):** Add `where person_id is not null` to `vote_casts_person_lookup` (L1448).
- **`core.bill_sponsors`:** Add `include (bill_id)` to `bill_sponsors_person_bills` (L911); evaluate `bill_sponsors_linked` (L915) overlap with `bill_sponsors_bill` (L913).
- **`core.hearings`:** Add `where removed_at is null` and trailing `, id` to `hearings_upcoming` (L1686).

---

### Section D: Cron, Infra, Docker & CI (`infra/`, `.github/workflows/`, `Makefile`)

#### `PERF-05` — Crontab thundering herd & per-minute Python cold starts
- **Files:** `infra/cron/crontab` (L221–690, 343–344, 432), `infra/worker/slot.sh:43, 84, 115`
- **Bottleneck:** 47 slot-gated jobs fire at `:00`/`:30` against `KC_LIVE_SLOTS=20`; 27+ immediately stall for `KC_RETRY=15`s. `us_house_floor` (every 30s) and `md_mgaleg` (every 60s) spawn ~4,300 Python cold starts/day.
- **Fix:** Stagger `*/5` (`0-59/5`..`4-59/5`) and `*/2` (`*/2`, `1-59/2`) offsets to bring peak fires below 20; lower `KC_RETRY` to 2–3s with jitter; convert `us_house_floor` and `md_mgaleg` to `--hours 1` daemons under `flock`.

#### `PERF-08` — Docker cache busting, `make test` 5× migration rebuilds, serialized deploys, 64 MB `/dev/shm`
1. **`infra/openstates/Dockerfile:8,17,37-58`:** Move `ARG/ENV KESTREL_VERSION` to just before `COPY kestrel_os_update.py` (L60) so version bumps don't bust `apt-get` + `uv sync`. Use a 2-stage build with `--mount=type=cache,target=/root/.cache/uv`, apply `patches/` *after* `uv sync`, bind-mount `tests/` during verification instead of `COPY` + `rm -rf`, and add `.dockerignore`.
2. **`Makefile:118-127` & `scripts/db/schema-test.sh:12-29`, `schema-drift.sh:17-21`, `restore_test.py:341-345`:** `make test` runs all 149 Alembic + 27 Drizzle migrations 4–5× and loads `schema.sql` 3× serially. Build one migrated template DB and one `schema.sql` template DB once, then clone via `CREATE DATABASE ... TEMPLATE` (~100ms each) — cuts pre-pytest setup by ~60–75%.
3. **`.github/workflows/deploy.yml:47,150,193,222,264`:** All 5 jobs are pinned to `[self-hosted, archbox-main]`, serializing `worker` and `web`. Move `plan` and `worker` to `[self-hosted, archbox]` so `worker` and `web` run in parallel.
4. **`infra/docker-compose.dev.yml`:** Add `shm_size: 1g` (or `2g` for archbox) to `db` (currently defaults to 64 MB shared across up to 36+ concurrent CI Postgres connections).

#### `PERF-25` — Multi-host serialization in `text.listings` & `openstates` cold starts
- **`text/listings.py:789-829` & `infra/cron/crontab:43`:** Split WA, HI, MI, CT into 4 per-host locks/cron entries (or parallel threads) for 4× throughput at the same 1 req/s per host.
- **`infra/openstates/scheduled-all.sh:69,76-78,95-109` & `entrypoint.sh:21-35`:** Add `openstates.live due --all` at pass start (eliminates ~1,152 "not due" Python cold starts/day); raise `OPENSTATES_MAX_PARALLEL` from 2 to 4–6; stop running `os-initdb` + separate grant Python process on every scrape (~192×/day); disable unused scrapelib disk cache (`_cache`).

#### `PERF-29` & `PERF-33` — CI, `Makefile`, & Infra cleanups
- Remove duplicate `make migrate` in `.github/workflows/ci.yml:56-60` (`make db-up` already runs `migrate.sh`).
- Split `make check` (`Makefile:73-114`) into parallel `.PHONY` prerequisites (`ruff`, `mypy`, `pnpm lint`, `pnpm typecheck`, consolidated `scripts/checks/run_all.py`) and run static checks in parallel with DB tests in `ci.yml`.
- Auto-detect installed `pnpm` in `Makefile:5` (`PNPM ?= $(shell command -v pnpm 2>/dev/null || echo npx --yes pnpm@9.15.0)`).
- Persist `apps/web/.next/cache` in `deploy.yml` `web` job; use `pnpm --filter @kestrel/schema... install` + `uv sync --frozen --no-dev` instead of full `make setup` in `deploy.yml` `migrate` job.
- Drop `--pull` from routine `infra/worker/deploy.sh:27` builds; release `self._lock` before `time.sleep` in `infra/openstates/kestrel_os_update.py:89-94`; add `-j$(nproc)` and purge `curl` in `infra/postgres/Dockerfile:11-18`; set `fetch-depth: 1` on `main` pushes in `ci.yml:38`.

---

## Areas Audited & Confirmed Well-Optimized (No Action Needed)

- **Core bill normalizer & raw storage:** `pipeline/commit.py` (`_write`, `_prefetch_reads`, `write_votes`, `record_events`, `defer()`, `unnest()`) and `pipeline/raw_store.py` (`R2RawStore` with `keepalive.Pool` and `_seen` cache).
- **Text extraction & search pipeline:** `text/fleet.py`, `text/fetch.py` (`publish_texts`), `text/search_index.py`, `text/requests.py`, `text/prior_session.py`, `text/reread.py`.
- **Bulk zip/FTP state adapters:** `ca_leginfo/live.py`, `pa_palegis/live.py`, `nj_njleg/bills_live.py`, `nh_gencourt/live.py`, `ct_cga/live.py`, `tx_tlo`, `tx_witness` (conditional GET/HEAD/MDTM + `FtpClient` reuse).
- **Reports, backup, districts/maptiles, committee kinds:** `reports/query.py`, `render_pdf.py`, `render_docx.py`, `backup/` streaming `pg_dump`, `districts/blocks.py`, `maptiles/build.py`, `committee_kinds/`.
- **Heavy client libraries:** `maplibre-gl`, `pmtiles`, and `pdfjs-dist` are all dynamically imported; `marked` is scoped to `components/Markdown.tsx`.
