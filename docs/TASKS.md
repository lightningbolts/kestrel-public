# Kestrel tasks

Take tasks in order unless "Depends on" allows otherwise. Each task is one pull request. Mark a task done by changing `[ ]` to `[x]` in the same pull request.

New tasks do not go in this file. Each one is its own file in [`docs/tasks/`](tasks/README.md), after the tasks below, so two pull requests never edit one shared file (decision 0153). `make tasks` lists both.

Section numbers refer to `docs/spec/technical-spec.md`.

## Phase 1: Weekend build (November 21 to 22, 2026)

### [x] K-01 Repo foundation
- **Spec:** 3, 4, 12, 19
- **Depends on:** nothing
- **Build:**
  - pnpm workspace for `apps/web`, `uv` workspace for `services/*`.
  - `Makefile` with the targets in AGENTS.md section 4.
  - Local Postgres 17 in Docker Compose with PostGIS, `pgvector`, and `pg_partman` (a small custom image on top of the official PostGIS 17 image), to match Supabase.
  - Load `packages/schema/schema.sql` and run its tests in CI, in both modes from `packages/schema/README.md`.
  - CI on GitHub Actions: lint, type checks, tests, the license scan, the 1 MB file check, and the check that rejects a session-level `set_config`.
  - A health page route that reads `ingest.runs` (empty for now).
- **Done when:** `make setup && make db-up && make migrate && make check && make test` passes on a clean clone, and CI passes on the pull request.

### [x] K-02 Schema migrations and bill identity
- **Spec:** 4, 5, 19 (bill identity, dates)
- **Depends on:** K-01
- **Build:**
  - Split `packages/schema/schema.sql` into the first Alembic migration (`core`, `ingest`, `ml`, roles, grants) and the first Drizzle migration (`app`, row-level security). Do not change any table while you split it.
  - A CI check that builds a fresh database from the migrations and compares it with `schema.sql`.
  - A CI check that fails when an `app` table has no row-level security policy.
  - A daily job that runs `call partman.run_maintenance_proc();` (pg_cron on Supabase, the worker's cron locally).
  - The bill key function and the Washington prefix parser (S, E, 2S, ESSB, and so on).
- **Done when:** the schema tests, the bill identity test, and the date boundary test pass, and the CI comparison shows no difference.

### [ ] K-03 Open States backfill
- **Spec:** 2, 5 (first load), 14 (database size), 19 (database size)
- **Depends on:** K-02
- **Build:**
  - A script that restores the Open States PostgreSQL dump into a staging Postgres on the worker server.
  - The normalizer path from `os` to `core` for every state, as a backfill run with no events.
  - A report of rows and disk size per state after the run.
- **Done when:** bill, action, and vote row counts per state in `core` match the dump, the backfill silence test passes, and the size report is saved in `docs/decisions/`.
- **Status:** code, fixture tests, and the backfill silence test are in. Still open: the full restore and backfill, and the size report (`docs/decisions/0004-k03-openstates-backfill.md`, Consequence). The load can move to the archbox and hand back to the worker server (`docs/decisions/0086-k03-load-on-the-archbox.md`). Florida special-session letters, Nebraska A and CA bills, Michigan lettered joint resolutions, Missouri substitutes, Iowa drafts, and DC override votes now parse (`docs/decisions/0144-open-states-state-identifier-forms.md`). The states that ended `partial` on them load again on the next `--skip-done` pass.

### [x] K-04 Congress, legislators, and districts backfill
- **Spec:** 2, 8
- **Depends on:** K-02
- **Build:** import BILLSTATUS bulk XML, the congress-legislators and openstates/people YAML files, and the Census TIGER shapes (CD, SLDU, SLDL) as backfill runs.
- **Done when:** every member of Congress and every Washington legislator has a current party, district, and term, and a PostGIS lookup returns three districts for a test point in Seattle.

### [x] K-05 Washington fast adapter
- **Spec:** 2, 5, 19 (off-session testing)
- **Depends on:** K-02
- **Build:**
  - The adapter for Washington Legislative Web Services, behind the `SourceAdapter` interface.
  - Recorded fixtures from the 2026 session, and a replay harness that feeds them in date order.
- **Done when:** the parser fixture, idempotency, and change detection tests pass, and a replay of the 2026 session produces the same events as the stored 2026 bill histories.

### [ ] K-05b Washington live runner
- **Spec:** 2, 5 (freshness targets), 17 (acceptance tests)
- **Depends on:** K-05, K-13
- **Build:** `python -m kestrel_ingest.adapters.wa_wslws.live`, every 2 minutes from cron under `flock`: incremental change discovery from the WSLWS status change, introduced, and committee meeting calls, a silent backfill of the biennium on the first run, roll call rechecks, and a daily roster and committee report refresh (docs/decisions/0020-wa-live-runner.md).
- **Done when:** a live run in session meets the 5-minute freshness target.
- **Status (2026-11-26):** runner, cron entry, fixtures, and tests are in. `KESTREL_BOT_DOMAIN` and `SCRAPER_CONTACT_EMAIL` are set on the worker server, and live runs have started (4 succeeded by 2026-11-25, 1 partial on 2026-11-26). The worker server has been offline since 2026-11-26 4:12 PM PT, and the archbox stand-in runs its jobs meanwhile. Still needed: a dated Washington `core.sessions` row for the 2027 session (now written by `ensure_wa`, decision 0023). A burst of more than about 49 changed bills misses the 5-minute target at one request per second (decision 0020).

### [ ] K-06 Open States scraper runner
- **Spec:** 2, 19 (GPL boundary)
- **Depends on:** K-03
- **Build:** the scraper container image in `infra/openstates/`, scheduled per state, proven on Oregon (Washington is excluded, decision 0014). It writes to `os`, and the normalizer picks up the changes.
- **Done when:** a scheduled Oregon run completes, and the license scan shows the GPL code only inside `infra/openstates/`. The live proof is on Oregon because Washington's robots.txt disallows the hosts its scraper needs (decision 0014).
- **Status (2026-11-26):** image, runner, Oregon schedule, and source precedence are built (decision 0014). Both settings are set on the worker server, and scheduled Oregon runs have succeeded (5 runs, the last on 2026-11-26).

### [ ] K-07 Congress live runners
- **Spec:** 2, 5 (freshness targets)
- **Depends on:** K-04
- **Build:** the govinfo RSS watcher for BILLSTATUS and the House and Senate roll call vote runner.
- **Done when:** both runners meet their freshness targets for 24 hours against live Congress data.

### [x] K-08 Events, dispatcher, and email alerts
- **Spec:** 10, 19 (email delivery)
- **Depends on:** K-05, K-07
- **Build:** the `match_event` job, `app.deliveries`, the sender with instant email, retries, and the unsubscribe link per rule. Email goes through Resend in test mode locally.
- **Done when:** the delivery uniqueness and backfill silence tests pass, and a replayed Washington status change reaches a test inbox within 5 minutes.
- **Status (2026-11-20):** built (decision 0018). The delivery uniqueness, backfill silence, idempotency, unsubscribe, retry, and end-to-end replay tests pass, with a fake transport in place of Resend. Left open until the owner provides a Resend API key and sending domain and the replay reaches `delivered@resend.dev` within 5 minutes. On 2026-11-26 the replay of the 2026-02-12 HB 1710 status change ran on a scratch database, and the worker server sent that exact message through Resend with the production key and `kestrel.joinclick.co` sender to `delivered@resend.dev` (test-mode guard on). Resend accepted it within seconds (message `01a2197f-ada2-79df-ae1f-bbcd2e0589f0`). The key is send-only, so the delivered status is checked in the Resend dashboard; the task closes when the owner confirms it there. Done 2026-11-26: the owner confirmed in the Resend dashboard that the message was delivered. The spec has no section 19; the email rules are in section 10.

### [x] K-09 Web app: auth, workspaces, lists, bill page
- **Spec:** 6, 15, 19 (row-level security)
- **Depends on:** K-02
- **Build:**
  - Clerk sign-in, Drizzle models for the `app` tables that K-02 created, and the shared query helper that sets `app.user_id` with `set_config(..., true)` in each transaction.
  - Workspace switcher, invitations by email, watchlists (table and board), and the bill page with the timeline and votes.
  - The `public()` route wrapper.
- **Done when:** the auth sweep, pooled RLS, workspace isolation, and client guest boundary tests pass.

### [x] K-10 Public site, representatives, and civic pages
- **Spec:** 8, 17
- **Depends on:** K-04, K-09
- **Build:** the public routes in section 17, the district finder through the Census Geocoder with the PostGIS check as a fallback, representative profiles, and the civic pages.
- **Done when:** the district finder returns the correct three districts for 50 test addresses in 10 states, and no route returns mock data.

### [x] K-11 Public dashboards
- **Spec:** 7
- **Depends on:** K-10
- **Build:** the Washington and Congress dashboards and the district map, all from precomputed tables. The national map waits until at least 10 states are live.
- **Done when:** every panel shows its as-of time and source, and every number links to its bills.

### [x] K-12 Versions, summaries, and diff
- **Spec:** 6 (bill page), 9 (text summaries), 16 (base text and line numbers)
- **Depends on:** K-05
- **Build:** the text fetch job, `core.bill_version_lines` from the printed PDF, summaries cached per version and prompt version, and the version diff view.
- **Done when:** a Washington bill with three versions shows each diff, and its line table matches the printed PDF for 20 sampled lines.

### [x] K-26 CI/CD
- **Spec:** 3, 12 (operations), 14
- **Depends on:** K-02
- **Build:** a deploy workflow that runs after CI passes on `main`: production migrations, then the web app on Cloudflare Workers and the worker server over SSH. Each job runs only when its secrets exist (docs/decisions/0007-k26-ci-cd.md).
- **Done when:** a merge to `main` with every secret set applies the migrations, deploys the web app, and deploys the worker server, and a merge without secrets passes and deploys nothing.
- **Status (2026-12-16):** both checks have run on `main`. Without secrets, deploy run 44819891218 (c75f1bc, 2026-11-20) passed with migrate, web, and worker skipped. With every secret set, deploy runs on `main` apply the migrations and deploy the web app and the worker server, every job passing; the last five (d012df9 to ff80847, 2026-12-15) all did.

### [x] K-27 MapLibre map parity
- **Spec:** 7 (Maps), 8, 15; design spec (Geographic map)
- **Depends on:** K-11, K-15
- **Build:** the tile job (Protomaps US basemap extract and `tippecanoe` district and state layers as PMTiles in R2), the figures for the nine state modes and four district overlays in `ml.dashboard_figures`, and the MapLibre GL map with its side panel, address pin, and table (docs/decisions/0033-hosting-sizes-and-maplibre-map.md, docs/decisions/0082-maplibre-map.md). Representation shades once Census population is approved and loaded.
- **Done when:** every StatePulse map mode has its section 7 counterpart, every shaded state or district links to the bills or members behind it, the map loads no third-party host, and the table alone covers every figure with WebGL turned off.

### [x] K-28 Page layout, pagination, and loading
- **Spec:** design spec 4 (Page widths, Spacing, Pages and lists, Loading), 10 (review checklist)
- **Depends on:** K-09, K-10
- **Build:** the `PageShell`, `Section`, `Pager`, and `PageSkeleton` components; three page widths and one spacing scale in `globals.css` in place of inline layout styles; keyset paging for public bills, a person's bills, and the workspace activity feed; one week per hearings page; page numbers for workspace bill tables; and loading skeletons for the public site and the workspace (docs/decisions/0034-page-layout-and-paging.md).
- **Done when:** no page container sets its own width, no static inline layout style remains, every list from the design spec's paging table pages as stated, the paging test walks every bill once across ties and bills with no action, and `make check` and `make test` pass.

### [x] K-29 Shared public data cache and public navigation
- **Spec:** technical spec 3 (Hosting), 17 (Caching); design spec 9
- **Depends on:** K-10, K-11, K-28
- **Build:** `lib/cache.ts` (`sharedRead`), which keeps cookie-free public reads in the Next.js data cache for 5 minutes; an R2 incremental cache for OpenNext (bucket `kestrel-next-cache`, binding `NEXT_INC_CACHE_R2_BUCKET`) behind each colo's Cache API; shared reads on the home page, dashboards, district maps, figures, and the bill, vote, committee, and person pages; and the design spec's navigation brought in line with the seven public sections (docs/decisions/0035-shared-public-cache.md); and purge on events: a D1 tag cache, `purge_cache` jobs queued with each event, and signed dispatcher requests to `/api/cache/purge` that drop the bill, vote, and person entries (docs/decisions/0036-cache-purge-on-events.md).
- **Done when:** no cached reader takes a user, a workspace, or a cookie; a cached value comes back with the same Dates and strings it was read with; only a current, correctly signed purge request names events; an event resolves to its bill, roll calls, sponsors, and voters; each new event queues one purge job that the dispatcher sends once; and `make check` and `make test` pass. Before deploy, set `CACHE_PURGE_SECRET` on the Worker and the worker server.

### [x] K-30 Page frame, metadata, and formatting
- **Spec:** design spec 2, 4, 9, 10
- **Depends on:** K-28, K-29
- **Build:** page titles ("%s, Kestrel") and descriptions, an icon, `sitemap.xml`, and `robots.txt`; not-found and error pages; one formatting module (`lib/format.ts`) for dates, times with their zone, percents, and counts; commas in place of middle dots; pager summaries with row numbers; sponsor names with party suffixes; `aria-current`, breadcrumbs, a skip link, and the workspace's public-site link, sign-out, and footer; a one-row public nav at 640px, scroll wrappers on every table, and a light and dark switch; and `MenuSelect` in place of the four native selects (docs/decisions/0038-frame-and-formatting.md).
- **Done when:** every date reads "Nov 3, 2026", every time names its zone, no "·" remains in the interface, no native `<select>` remains, every route outside the workspace has a title, and `make check` and `make test` pass.

### [x] K-34 Search and keyboard shortcuts
- **Spec:** design spec (Search, Keyboard)
- **Depends on:** K-10, K-30
- **Build:** a public, rate-limited `/api/search` route with exact bill-number matching (Washington prefixes as version labels), prefix matches on titles, roll calls on matched bills, and trigram matches on legislators and committees; a Cmd-K and `/` search dialog with grouped results; J and K row movement, G then W/T/V/H, and a `?` help dialog (docs/decisions/0041-search-and-keys.md).
- **Done when:** "ESSB 5001", "SB5001", and "s.b. 5001" open the same bill first, shortcuts never fire while typing, Esc returns focus, and `make check` and `make test` pass.

### [x] K-32 Legislator directory and voting record
- **Spec:** design spec 4, 6, 7 (person page)
- **Depends on:** K-10, K-28, K-30
- **Build:** a public `/legislators` directory with legislature, chamber, party, and sort controls, name search, and page numbers; and a voting record on each person page for one session, with a stats sentence whose numbers link to their filters, Aye, Nay, Not voting, and Broke with party filters with counts, bill search, and keyset paging; stacked table rows at 640 px (docs/decisions/0039-legislator-directory.md).
- **Done when:** every directory read is cached on validated keys only, every count links to the roll calls behind it, filters keep the scroll position, and `make check` and `make test` pass.

### [x] K-33 Track, new since you last looked, and following legislators
- **Spec:** design spec 1, 3, 6 (workspace), 7
- **Depends on:** K-28, K-30
- **Build:** a Track button on the public bill page and bill rows and a Follow button on the person page and rep rows (sign-in link when signed out; workspace and list menu when signed in; audit rows; Free plan limits of 25 bills and 25 legislators under a per-workspace lock); `app.seen_marks` and `app.follows` with row-level security (Drizzle `0007`); the `--hl` highlight, folder dots, and "N new actions since you last looked" with Mark all as seen; a `/w/<ws>/people` feed of followed legislators; a `people` scope for alert rules in the matcher (docs/decisions/0040-track-and-new.md).
- **Done when:** a user never sees another user's seen marks on a pooled connection, a client guest cannot read follows, the 26th bill or legislator on Free is refused with a plain message, opening a bill marks it seen and a prefetch does not, one event matched by several people rules gives one delivery per channel, and `make check` and `make test` pass.

### [x] K-38 Personal watchlist and configurable follow alerts
- **Spec:** technical spec 11 (Public tier), design spec 6, 7
- **Depends on:** K-33
- **Build:** the first Track or Follow by a user with no workspace makes, in one transaction under a per-user advisory lock, a personal workspace (plan from the column default), a Watchlist for Track, the item or follow, and the audit rows; a Watchlist made on demand for an editor in a workspace with no list; the Free plan's one open list; a per-user follow alert stored as `alert_rules` with scope `{"people": [p], "follow": true}`, on by default for votes and sponsorships in Kestrel (plus instant email on a paid plan when the user already gets email there), set from the person page and a Your alerts settings screen, paused on unfollow; the matcher counts a follow alert only while the workspace follows the person and only for events detected after the follow (Drizzle `0008`, docs/decisions/0046-watchlist-and-follow-alerts.md).
- **Done when:** the first Track gives one workspace, one Watchlist, one item, and its audit rows, also under two concurrent clicks; a viewer is refused; the Free limits hold; toggling, events, channels, and unfollow each change what matches; a follow alert and a bill rule give one delivery per channel; no delivery for events detected before the follow; another user and a client guest cannot read or change someone's follow alerts; and `make check` and `make test` pass.

### [x] K-35 Side panel and tabs with counts
- **Spec:** design spec 3, 4 (Side panel, Tabs), 7
- **Depends on:** K-28, K-30
- **Build:** a 480 px side panel opened by a plain click on a person, committee, bill, or row (Cmd-click opens the full page), kept in `?panel=` so Back closes it, with content from the same cached loaders as the full page; and `Tabs` with counts, kept in `?tab=`, on the workspace bill page (docs/decisions/0042-side-panel-and-tabs.md).
- **Done when:** modified clicks are never intercepted, focus is trapped and returned, Back closes the panel and restores the previous tab, public panels read no user data, and `make check` and `make test` pass.

### [ ] K-36 Remote worker jobs and Open States for every state
- **Spec:** technical spec 5, 18
- **Depends on:** K-03, K-06
- **Build:** a `worker-job.yml` workflow (dispatch from `main`, production environment) that runs allowlisted jobs on the worker (`k03-start`, `k03-status`, `scrapers-status`); a resumable K-03 backfill job (staging Postgres, newest dump, `--since 2024`, size report, `k03-done`); an hourly dispatcher that runs every scheduled state after `k03-done`, at most 2 at once; a silent baseline for each state's first live run; the scraper image with `mdbtools` and `poppler-utils` (docs/decisions/0043-remote-worker-jobs.md).
- **Done when:** the workflow runs only allowlisted jobs, the backfill finishes and reports its size, the first live run per state writes no events, and `make check` and `make test` pass.
- **Status (2026-11-22):** built and tested; the backfill is started from the workflow after this merges and deploys.

### [x] K-37 Open States for keyed states (DC, IN, NY, VA)
- **Spec:** technical spec 1, 2, 5; AGENTS.md rule 1
- **Depends on:** K-36
- **Build:** AGENTS.md rule 1 amended for free keys a legislature issues itself; the deploy workflow writes the production secrets present to a mode-600 env file on the worker, over ssh stdin, under the variables the pinned scrapers read (`DC_API_KEY`, `INDIANA_API_KEY`, `NEW_YORK_API_KEY`, `VA_API_KEY`), read only by the scraper container; the dispatcher runs `ny` and `va` (`bills`) only when the key is present and logs "skipped: no key" otherwise; DC and Indiana stay unscheduled while their robots.txt blocks the scraper; keyed-state runs verify TLS on every request; New York patches in the scraper image for the Senate API's December 1, 2026 change (no `full=true` listings) and the 2027-2028 session (docs/decisions/0045-legislature-issued-keys.md).
- **Done when:** a keyed state runs only with its key, the env file holds only present keys under the scraper names, no key value reaches a command line, a log, or step output, each state's first live run is a silent baseline, and `make check` and `make test` pass.

### [x] K-31 Bill filters and sort
- **Spec:** design spec 4, 7 (bill list)
- **Depends on:** K-28, K-30
- **Build:** filters on `/bills` for legislature, chamber, stage, subject, prime sponsor, and a last-action date range; sorts by latest action, newest introduced, and bill number; all state in the URL; a one-sentence summary with "Clear filters"; keyset paging for every sort with one index per order (Alembic `0004`); shared-cached lists without search words (docs/decisions/0044-bill-filters.md).
- **Done when:** every filter and sort survives paging and Back, no list plan has a sort step or a sequential scan, an invalid date is dropped with a message, rows stack at 640 px, and `make check` and `make test` pass.

### [x] K-39 Site-wide formatting pass
- **Spec:** design spec 1, 2, 3, 4, 8, 9
- **Depends on:** K-30, K-31, K-32, K-33
- **Build:** "Legislators" in the public navigation; dark `--bad` and `--warn` and the invitation dot moved off red and yellow; the regular Source Serif weight; right-aligned number headings, denser rows, quieter links and list buttons, spacing on the scale, `.t log` stacked rows on phones, and no sideways scroll on the bill list at 768 px; a stylesheet brace and nesting check in `make check` (docs/decisions/0047-formatting-pass.md).
- **Done when:** every public page has no horizontal page scroll at 1280, 768, and 375 px in both themes, red and blue mean only party and yellow only "new", and `make check` and `make test` pass.

### [x] K-40 Public chamber charts and vote detail
- **Spec:** design spec 5, 6; technical spec 15, 17
- **Depends on:** K-32, K-35
- **Build:** a hover and focus bubble on every seat (name, party, district, and on a vote the position, "broke with party", or "chair"), clamped inside the chart, with click or Enter opening the member's page; the public vote page's Chamber view (result, every seat, broke with party, changed sides, full roll call, other votes); "Makeup of the legislature" on `/legislators` (House or Senate, color by party, committee type, or tenure, one committee highlighted, all by links and GET forms); "Members in the chamber" on a committee page; a "Chamber view" link from each roll call on a bill page. Public pages read through the shared cache and leave out party unity (docs/decisions/0048-public-chamber-charts.md).
- **Done when:** the bubble never leaves the chart in light or dark at 375 px, every chart works without JavaScript, legend rows read like "5 of 58 Democrats" with a committee picked, no public page runs the party unity view, and `make check` and `make test` pass.

### [x] K-41 Stable layout and one control height
- **Spec:** design spec 4 (Controls, Containers), 10 (Stable layout)
- **Depends on:** K-39
- **Build:** the select reserves the width of its longest option; selected tabs, navigation items, and folder rows no longer turn bold; buttons, fields, selects, and segments share a 36 px height (28 px small) from `--control-h`; the scrollbar's space is always reserved, and menus and dialogs scroll only their own lists (docs/decisions/0049-stable-layout.md).
- **Done when:** opening a menu, dialog, or the side panel never scrolls or widens the page, choosing any option in a select leaves its width and the controls beside it in place, every control on a row measures the same height, and `make check` and `make test` pass.

### [x] K-42 Containers and say-it-once audit
- **Spec:** design spec 4 (Containers), 10 (Say it once)
- **Depends on:** K-41
- **Build:** every public and workspace page puts each kind of content in the container the table in section 4 names, and drops every caption, subtitle, help line, or empty state that restates its heading or the data beside it.
- **Done when:** a list of every page shows the captions removed or kept (with the fact each kept one adds), no page has a box inside a box, and `make check` and `make test` pass.

### [x] K-43 Web tests clean up only their own rows
- **Spec:** AGENTS.md section 6
- **Depends on:** none
- **Build:** the Washington jurisdiction and the `wa-upper` chamber that several web test files share come from one Vitest global setup (`apps/web/test/shared-fixtures-setup.ts`), which runs after the dashboard database copy and removes only what it made after every file has finished; no test file creates or deletes them. The legislator directory test tags its people with a letters-only suffix, because name searches drop digits and a hex tag matched other files' people.
- **Done when:** `KESTREL_DB_NAME=kestrel_flake make migrate`, then `make test` three times in a row on that database without dropping it, passes every time, and `make check` passes.

### [x] K-44 Legislators for every state
- **Spec:** technical spec 2 (openstates/people YAML, daily), 15
- **Depends on:** K-04, K-03
- **Build:** `backfill people-all` for every state, DC, and Puerto Rico, run daily from cron and at once from the worker-job workflow (`people-start`, `people-status`); `openstates.backfill --unlinked` and `job.sh k03-relink` to link the casts of states loaded before their legislators (docs/decisions/0053-all-state-legislators.md); the plan for more kinds of jurisdiction (docs/decisions/0054-more-jurisdictions.md).
- **Done when:** every state has current legislators in `core.people`, a state loaded before them has its casts linked with no events written, and `make check` and `make test` pass.

### [x] K-45 People route
- **Spec:** design spec 6, 9; technical spec 17
- **Depends on:** K-32, K-40
- **Build:** the public directory and "Makeup of the legislature" move from `/legislators` to `/people`, beside the member page at `/people/[id]`; `/legislators` and any path under it answer a permanent redirect (308) to the same path under `/people` with the query string kept; the public navigation says "People"; every internal link, the sitemap, and the spec route tables name `/people` (docs/decisions/0055-people-route.md).
- **Done when:** `/legislators?leg=wa&page=2` answers 308 with Location `/people?leg=wa&page=2`, no internal link points at `/legislators`, the auth sweep lists both routes as public, and `make check` and `make test` pass.

### [x] K-46 Public bill text and diffs
- **Spec:** design spec 4, 9; technical spec 6, 16
- **Depends on:** K-12
- **Build:** the public bill page prints one version's text after History, with a switch between the versions that have text and a 200,000-character limit with a link to the official text, and shows the stored version-to-version diffs under "What changed" without queuing new ones (docs/decisions/0056-public-bill-text.md).
- **Done when:** a Washington bill with three versions shows each version's text and each step's diff on its public page, a long version stops at a paragraph break with a link to the rest, and `make check` and `make test` pass.

### [x] K-47 Open States bill versions
- **Spec:** technical spec 2, 5, 16
- **Depends on:** K-03, K-06, K-12
- **Build:** the Open States reader writes `core.bill_versions` from `os.opencivicdata_billversion` and its links, with a key of note and date that survives a new import, the PDF link first, then HTML, and the media type; versions count in the content hash; a backfill writes no events; a secondary source (Washington) adds none; live states seed their stored bills in a quiet backfill-kind run once; `openstates.backfill --missing-versions`, run by `job.sh k03-relink`, refills dump states with any bill loaded before versions; a new URL for a stored version clears its text and is fetched again; a twin keeps the first version's row; `job.sh text-backfill` queues text for stored versions (docs/decisions/0057-openstates-versions.md).
- **Done when:** a backfill writes versions with no events or jobs, a state loaded without versions gets them on a rerun with no events and is unchanged after that, the first live run announces no old version while a later new version writes `version.added` and one `fetch_text` job, and `make check` and `make test` pass.

### [x] K-48 Bill page layout and Back link
- **Spec:** design spec 4, 9
- **Depends on:** K-46
- **Build:** the bill text and diffs on their own page, with the bill page listing the versions; history, votes, and sponsors folded after their first rows; boxes for every bill page section and aside group; a Back link before every page's breadcrumbs; parallel reads on the bill page (docs/decisions/0058-bill-page-layout.md).
- **Done when:** old `?version=` addresses redirect to the text page, the Back link returns to the previous Kestrel page or goes up one level, folded lists open without JavaScript, and `make check` and `make test` pass.

### [x] K-49 More bill filters and orders
- **Spec:** design spec 4, 7 (bill list)
- **Depends on:** K-31
- **Build:** filters on `/bills` for bill type (the Open Civic Data classification), session (within the chosen legislature), and any sponsor role (prime only, or prime or cosponsor); four more orders, earliest action, oldest introduced, and title A to Z and Z to A, in a Sort select; search words also match subjects; keyset paging for every order in every legislature, one legislature, and one session, each with its own index (Alembic `0007`) (docs/decisions/0059-more-bill-filters.md).
- **Done when:** every new filter and order survives paging and Back, no list plan for any order and scope has a sort step or a sequential scan on `core.bills`, an invalid session or type is dropped, a subject word finds its bill, and `make check` and `make test` pass.

### [x] K-50 People filters and sorts
- **Spec:** design spec 4, 6; technical spec 4
- **Depends on:** K-44
- **Build:** `/people` searches name, district, and committee; filters by committee (shared with the makeup chart's highlight) and by sitting, former, or both; sorts by name, district, tenure, bills sponsored, bills cosponsored, or latest activity; a one-sentence summary with Clear filters; a Bills column. The counts and each member's listed seat come from `ml.member_activity`, which `python -m kestrel_ml.members` refreshes each hour (docs/decisions/0060-people-filters.md).
- **Done when:** every filter and sort lives in the address and survives paging and Back, the sorts read only the precomputed table, a former member is listed once by their last seat, and `make check` and `make test` pass.
### [x] K-51 Dashboards for every legislature and a national map
- **Spec:** 7 (Public dashboards, Maps), 5 (freshness targets)
- **Depends on:** K-11, K-44
- **Build:** a dashboard at `/dashboards/<abbr>` for Congress and every state, D.C., and territory legislature, with makeup, pace, topics, sponsors, committees, and party unity where floor roll calls are loaded; a summary panel per legislature (bills this session, enacted, enactment rate, bills acted on in the last 7 days, actions a week over 28 days) in `ml.dashboard_figures`, refreshed by the hourly dashboard job; and a `/dashboards` index with a tile map of the states in four modes and a sortable table of every legislature (docs/decisions/0061-legislature-dashboards.md). The MapLibre map stays with K-27.
- **Done when:** every legislature with data has a dashboard and every one without says so, every shaded state links to its dashboard, the table alone covers every figure as a link to its bills, a state with fewer than 20 bills behind a figure stays unshaded, a state past its freshness target is marked not current, and `make check` and `make test` pass.

### [x] K-52 Site speed
- **Spec:** technical spec 17; design spec 9
- **Depends on:** K-29, K-48
- **Build:** shared public reads serve a stale entry while Next.js refreshes it in the background, up to 1 hour (untagged) or 24 hours (tagged, which event purges keep current), and never a stale miss past 5 minutes; the person page reads its profile, voting record, and reader at once; `core.vote_cast_flags` reads each cast's party majority for its own vote; new indexes for a bill's sponsors and each vote's party casts; cold and warm timings before and after (docs/decisions/0062-site-speed.md).
- **Done when:** a page whose shared entry is past 5 minutes answers as fast as a fresh hit, a member's voting record no longer scans every cast, the timing table is in the decision, and `make check` and `make test` pass.

### [x] K-53 Public plain-English summaries
- **Spec:** design spec 8, 9; technical spec 9
- **Depends on:** K-12, K-48
- **Build:** a "Plain-English summary" box under "What it does" on the public bill page with the stored plain summary of the newest version that has one, naming that version, labelled machine-written, with its as-of time and source; the text page shows the shown version's own summary above its text; both read the cached versions loader, with no new query and no migration (docs/decisions/0064-public-summaries.md).
- **Done when:** a bill with a stored summary shows it with its label and version, a bill with none has no summary box, and `make check` and `make test` pass.

### [x] K-54 Detailed summaries and related bills
- **Spec:** technical spec 4, 9; design spec 8, 9
- **Depends on:** K-12, K-48, K-53
- **Build:** a `summarize_detail` text job that writes a structured summary of each bill version with text (overview, what it changes, who it affects, money, dates, sections changed) into `core.detailed_summaries`, with the plain summaries' model setup, a daily limit, and a per-run cap; a `related_bills` job that ranks up to 10 bills in the same legislature and 10 in others by MinHash text overlap into `core.related_bills`, with no embeddings and no new API; backfill flags for both; a folded "Detailed summary" box on the bill page and a "Related bills" box in its aside, both machine-labelled with their as-of time and source (Alembic `0011`, docs/decisions/0065-detailed-summaries-and-related-bills.md).
- **Done when:** both jobs pass over fixtures with a fake model and write nothing on a second run, the caps hold, a version without text fails at once, the boxes draw nothing without rows, the schema tests pass, and `make check` and `make test` pass.

### [x] K-61 More summary lengths per bill version
- **Spec:** technical spec 4, 9; design spec 4, 9
- **Depends on:** K-53, K-54
- **Build:** a one-sentence summary (under 280 characters), a 100-word summary, and a legal detail (sections, statutes, definitions, effective dates, penalties) of each version with text, in `core.summary_lengths` with model, prompt version, and time, written by the `summarize_detail` job in the same model call as the detailed summary (or alone for versions that already have one); `backfill --detail` queues the missing ones; a segmented control in the bill page's summary box that works without scripts; not in list rows (Alembic `0015`, docs/decisions/0072-summary-lengths.md).
- **Done when:** a version with stored lengths shows each with its label, a version without them shows only what exists, the job writes the lengths from a fixture through a fake model and writes nothing on a rerun, and `make check` and `make test` pass on a fresh database.

### [x] K-55 Bill topics and aligned rows
- **Spec:** design spec 4, 7 (bill list)
- **Depends on:** K-49
- **Build:** a Topic filter on `/bills` with 22 fixed topics, each a set of words matched against the bill's search text (title and subjects), so it works in every legislature whether or not the source gives subjects; no visible "Search" label before the search field; table cells and their buttons on one baseline, and the Sort label level with its select (docs/decisions/0066-bill-topics.md).
- **Done when:** each topic finds bills in Washington and Congress, an unknown topic is dropped, the topic survives paging, the cache key, and the filter sentence, and `make check` and `make test` pass.

### [x] K-56 Menus that work without scripts
- **Spec:** design spec 2, 4, 10
- **Depends on:** K-31, K-50
- **Build:** every themed select renders a native select with the same name, options, and value over its closed button until the page hydrates, so a reader without scripts can choose; the same box in both states, so nothing shifts; one control per name; a `<noscript>` submit button for each form whose menus submit on change, and the bill sort menu joined to the filter form by its `form` attribute (docs/decisions/0067-menus-without-scripts.md).
- **Done when:** with scripts off, each filter and sort on `/bills` and `/people` can be changed and submitted and the result is the filtered list; with scripts on, the menus behave as before; tests cover the server markup; and `make check` and the web tests pass.

### [x] K-57 Pages without scripts
- **Spec:** design spec 2, 4 ("Loading"); technical spec 17
- **Depends on:** K-28, K-52
- **Build:** the public `loading.tsx` skeletons go, so a direct load sends the whole page and a reader with scripts off sees it; `PageLoading` in the public layout shows the skeleton at once when a scripted reader follows a link (or a G shortcut) to another index page, and never for a filter or pager change or a detail page (docs/decisions/0068-pages-without-scripts.md).
- **Done when:** with scripts off, `/bills?state=wa` and `/people?leg=wa` show their filtered lists in the normal layout; with scripts on, client navigation still shows the skeleton at once; `make check` and the web tests pass on a fresh database.

### [x] K-58 Compare bills across legislatures
- **Spec:** design spec 8, 9; technical spec 9
- **Depends on:** K-53, K-54
- **Build:** a public `/compare?bills=<id>,...` page with 2 to 6 bills side by side (legislature, session, stage, sponsors, introduced and last action dates), their stored plain and detailed summaries, their sections lined up by shared key words, and a stored AI synthesis of how they differ; a `compare_bills` text job that writes the synthesis from the stored summaries into `core.bill_comparisons` under a daily limit and a per-run cap; a signed-in "Write a comparison" request that queues the job under a per-user daily limit; and a "Where this policy spread" table on the bill page listing the bill and its matched bills in other legislatures in the order they were introduced, with "Compare with similar bills" (Alembic `0012`, docs/decisions/0069-compare-bills.md).
- **Done when:** from a bill with matches in two other legislatures a reader reaches a comparison where every bill links to its page, the job writes the synthesis once with a fake model and the page shows it labelled with its model and date, the spread lists bills in date order, the auth sweep passes, and `make check` and `make test` pass on a fresh database.

### [x] K-59 Map modes and metrics for paying customers
- **Spec:** 7 ("State modes", "District layers"), 4 (`ml.dashboard_figures`)
- **Depends on:** K-11, K-51, K-55
- **Build:** the national map gains Time to passage, Bipartisan sponsorship, Rising topic, and Legislators modes and state house, state senate, and congressional district layers; each legislature's dashboard gains Where bills stop, Time to passage, Sponsor success, and Bipartisan sponsorship panels, and its Topics panel uses the fixed topics. The hourly dashboard job precomputes every figure (migration 0013). Near-cutoff, hearing-to-floor, and representation wait for their data; MapLibre waits for K-27 (docs/decisions/0070-dashboard-metrics.md).
- **Done when:** each new mode and metric shows on the national map or the legislature dashboards with its as-of time and source; every number links to its bills or members; a figure with fewer than 20 bills behind it shows a table; a state past its freshness target is marked; tests cover the job's figures from fixtures; `make check` and `make test` pass on a fresh database.

### [x] K-60 Executive orders
- **Spec:** technical spec 4, 5; design spec 9
- **Depends on:** K-04, K-49
- **Build:** a `core.executive_orders` table (Alembic `0014`) written only by `kestrel_ingest.orders`, which reads the Federal Register's executive orders and the Washington Governor's order table, stores every payload first, writes an order only when its content hash changes, and reads each order's text (Federal Register plain text, Washington PDFs); a daily cron and an `orders-start` worker job; a public `/executive-orders` list with jurisdiction, status, and date filters and a sort, a page per order with its text and source link, and a link from each dashboard; a survey of every other state's source (docs/decisions/0071-executive-orders.md).
- **Done when:** federal and Washington orders load from recorded fixtures through the whole pipeline, a second run with no change writes nothing, the list and order pages show real data with as-of time and source, an empty jurisdiction says so, and `make check` and `make test` pass on a fresh database.

## Phase 2: Prove the data (November 23 to December 6)

### [ ] K-13 Ingestion alerts and health page
- **Spec:** 12 (operations), 19 (ingestion alerts)
- **Depends on:** K-07
- **Done when:** an adapter stopped on purpose sends a push notification and an email within 30 minutes.
- **Status (2026-11-20):** the health check job, the alert channels (ntfy or Discord push, Resend email), the freshness targets, and the `/health` snapshot page are built, and the tests pass with fake transports. The rules are in spec section 12 (there is no section 19). Still open: the live check on the worker server. Set `KESTREL_INGEST_DATABASE_URL`, `HEALTH_NTFY_URL`, `HEALTH_ALERT_EMAIL_TO`, `RESEND_API_KEY`, `EMAIL_FROM`, and `KESTREL_ENV=production` in `/etc/kestrel/worker.env`, stop a runner's cron line, and confirm both notices arrive. docs/decisions/0019-k13-ingest-health.md

### [x] K-14 Backups and restore test
- **Spec:** 19 (backups)
- **Depends on:** K-09
- **Build:** a nightly dump of the `app` schema to R2, kept for 30 days. Supabase daily backups (7 days, included in Pro) cover the rest. Point-in-time recovery costs about $100 per month, so it waits.
- **Done when:** a restore of last night's `app` dump to a scratch database passes the row-level security tests.

### [x] K-15 Votes and chamber views
- **Spec:** 15
- **Depends on:** K-09
- **Build:** vote pages, derived values as SQL views, the seat chart, the district tile map, and committee report signatures.
- **Done when:** the vote sums test passes, and every Washington seat in the seat chart and the district map is reachable by keyboard.

### [ ] K-16 Slack alerts, dashboards, and reports
- **Spec:** 7, 10, 19 (report generation)
- **Depends on:** K-08, K-11
- **Done when:** a 50-bill report renders on the worker server in under 60 seconds, and a Slack test channel receives an instant alert.
- **Status (2026-11-20):** Built and tested locally. See docs/decisions/0021.
  - A 50-bill report rendered in under 0.1 s in each format on a development machine.
  - Slack was tested with a fake transport only.
  - Still open: render on the provisioned worker server, and send one instant alert to a real Slack test channel. Use `SLACK_DRIVER=webhook`, and put that channel's URL in `SLACK_TEST_WEBHOOK_URLS`.

### [x] K-17 Amendment drafting
- **Spec:** 16
- **Depends on:** K-12
- **Done when:** the generated amendment lines for a test draft match the page and line numbers in the printed bill.

### [x] K-18 Stripe billing
- **Spec:** 11, 19 (billing)
- **Depends on:** K-09
- **Build:** Stripe Checkout, the customer portal, Stripe Invoicing for pilots, `app.billing`, and the webhook handler as the only writer of a workspace's plan.
- **Done when:** the webhook replay test passes, and a canceled test subscription moves the workspace to the Public tier at the end of the period.

## Phase 3: Before the first paid customer

These are not coding tasks for agents. A person owns each one.

- [ ] **K-19 Name search.** Search USPTO for "Kestrel" in classes 9 and 42. Record the result and its date in `docs/decisions/`. Then buy the domain. Search done 2026-11-20 (decision 0024): no blocking mark for legislative software, but the bare word is crowded in class 42; get an attorney's clearance opinion. Still open: buying the domain.
- [ ] **K-20 Legal documents.** Write the terms of service, the privacy policy, and the data accuracy statement for Kestrel's actual data flows. A lawyer reviews all three before the first pilot. This review also covers the testimony features under RCW 42.56.070.
  - **Status:** 2026-11-26: the three drafts were refreshed to match the code, and the review packet for counsel is ready (`docs/legal/review-packet.md`). Waiting on the lawyer's review and the owner's blanks.
- [x] **K-25 Supabase check.** In a test project, confirm that the postgres role can create the six roles and give `kestrel_ingest` and `kestrel_billing` BYPASSRLS, and that `pg_partman`, `btree_gist`, `postgis`, and `vector` all install. Record the result in `docs/decisions/`. Do this before K-02 merges. Done 2026-11-20: all steps pass on Supabase (decision 0022).
- [ ] **K-21 Email domain.** Set SPF, DKIM, and DMARC on the sending subdomain. Start DMARC at `p=none` and move to `p=quarantine` after one clean week.
- [x] **K-22 Records requests.** Send the committee sign-in requests to the House and the Senate, with no fees authorized.
  - **Status:** sent 2026-11-30 by email to both chambers' public records offices, with the text in decision 0113 and no fees authorized. Tracking numbers go in decision 0113 when the chambers send them.

## Phase 4: January session

### [ ] K-23 Live Washington acceptance
- **Spec:** 13 (acceptance tests)
- **Window:** January 11 to 18, 2027
- **Done when:** for 7 days, 100% of 350 sampled Washington events match the Legislature's website, with zero duplicate alerts and zero alerts for bills with no real change.
- **Status (2026-11-26):** the checker is built (`python -m kestrel_ingest.acceptance.wa`, decision 0140) with fixture tests. Not done: the 7-day live run, January 11 to 18, 2027 (runbook in decision 0140).

### [ ] K-24 Insight features
- **Spec:** 18
- **Depends on:** K-15, K-12
- **Build:** cutoff warnings, the testimony record from CSI, fiscal notes, current law, lobbying next to bills, and meeting briefs.
- **Done when:** each feature passes the check in its section 18 row, and no table holds an individual's name from a testimony record.

## Phase 5: Features no competitor offers

Each task builds one feature from technical spec section 18, part B (decision 0073).

### [x] K-62 Client conflict check
- **Spec:** 18 (B1), 6
- **Depends on:** K-09
- **Build:** flag a bill, a companion, or a close match where two clients of one firm workspace hold support and oppose, or where one client's positions differ across linked bills; `/w/[ws]/conflicts` with Acknowledge for admins, written to `app.audit_log`.
- **Done when:** fixtures with a same-bill conflict, a companion conflict, and no conflict give exactly two flags; a client guest never sees another client's flag; the RLS tests pass.
- **Status (2026-11-26):** built (decision 0158). Flags are computed from `app.positions` when read (`apps/web/lib/data/conflicts.ts`, calling `isConflict`); `/w/[ws]/conflicts` lists them with Acknowledge for owners and admins, one `app.audit_log` row each; the bill and client pages show a "Conflict" mark. Test: `apps/web/test/k62-conflicts.test.tsx`.

### [x] K-63 Lobbying report helper
- **Spec:** 18 (B2)
- **Depends on:** K-09
- **Build:** `app.lobby_activity` with RLS; the activity log page; period-end export of Washington PDC L-2 fields as CSV and a printable page.
- **Done when:** a month of fixture entries exports the expected L-2 rows, the page says the user files the report, and the workspace-isolation test covers the new table.

### [ ] K-64 Coalition map
- **Spec:** 18 (B3)
- **Depends on:** K-24 (testimony)
- **Build:** a nightly job writes `ml.org_alignment` from `core.testimony` and workspace positions; `/w/[ws]/coalitions` as a table.
- **Done when:** fixture testimony on five bills gives the expected agreement for each org pair, a row with fewer than 20 bills lists its bills, and no person's name is read or stored.

### [ ] K-65 Law as amended
- **Spec:** 18 (B4)
- **Depends on:** K-24 (current law)
- **Build:** for each section with `amends_cite`, the current statute, the statute as amended, and a redline, on the bill text page.
- **Done when:** ten fixture sections from Washington bills produce the expected amended text, and a cite that does not resolve shows "Not available" with the official link.

### [x] K-66 Fiscal roll-up
- **Spec:** 18 (B5)
- **Depends on:** K-24 (fiscal notes)
- **Build:** totals by biennium, fund, and agency for a list, a client, and a session, from a precomputed table.
- **Done when:** fixture notes sum to the expected totals, unparsed notes are counted on their own line and never as zero, and each total links to its notes.

### [ ] K-67 Money next to votes
- **Spec:** 18 (B6)
- **Depends on:** K-24 (lobbying), PAC contributions loaded from PDC open data
- **Build:** PAC contributions from orgs linked to a bill, next to each member's vote, on vote pages and member profiles.
- **Done when:** fixtures show the expected rows with the footnote, no individual donor is stored, and every amount links to its PDC record.

### [x] K-68 After enactment
- **Spec:** 18 (B7)
- **Depends on:** K-12
- **Build:** parse effective-date, expiration, and partial-veto sections from enrolled text and veto messages; show the dates on the bill page; alert on each date.
- **Done when:** five enacted Washington fixtures give the expected dates and vetoed sections, an unparsed date shows "Not available", and the alert fires once per date.

### [x] K-69 How to weigh in
- **Spec:** 18 (B8), 17
- **Depends on:** K-10
- **Build:** the bill page box with the next hearing, the sign-in close time, the reader's legislators on that committee, and the official links; a link card for groups to embed.
- **Done when:** a fixture bill with a hearing shows each part, one with none says "No hearing scheduled", and the page works with scripts off.

### [ ] K-70 Pre-session requests
- **Spec:** 18 (B9)
- **Depends on:** owner approval of the new source (rule 1)
- **Build:** an adapter for Washington OFM's agency request legislation list, matched to filed bills.
- **Done when:** the owner has approved the source in `docs/decisions/`, fixtures parse, and each matched request links to its bill.

### [x] K-71 My legislators' record
- **Spec:** 18 (B10), 17
- **Depends on:** K-38
- **Build:** on `/reps` for a signed-in person, a table of their own members' Aye and Nay votes on the bills on their personal watchlist.
- **Done when:** the table matches fixture votes, another user never sees it (pooled RLS test), and a signed-out reader sees the address field instead.

### [x] K-72 Cited summaries
- **Spec:** 18 (B11), 9
- **Depends on:** K-53, K-54
- **Build:** each summary sentence stores the line range it comes from; a checker drops a sentence it cannot tie to the text; a Spanish version with the same citations.
- **Done when:** every stored sentence in the fixtures has a line range that opens the text at those lines, an untied sentence is dropped, and the summary cache key includes the language (`services/ingest/tests/text/test_k72_cited_summaries.py`, `test_k72_cite.py`, and `apps/web/test/k72-cited-summaries.test.tsx`; decision 0251).

### [x] K-73 Voice and audience guide
- **Spec:** design spec 5, 9, 10
- **Depends on:** K-42
- **Build:** a voice and audience guide for all user-facing text, written by Gemini 4 Neon and approved by the owner (docs/decisions/0078-voice-and-audience.md); the owner's spec changes: the vote margin counts ayes over the line ("cleared that line by 7"), the bill page says "Open official comment form" and "Sponsors", the public header shows "Workspace" to a signed-in reader, and home and civic list the same 7 days of hearings as `/hearings`.
- **Done when:** `test/voice-and-audience.test.ts` passes, and `make check` and `make test` pass.

### [x] K-74 Bugs from the Neon re-review
- **Spec:** design spec 4, 5, 7, 9; AGENTS.md rule 9
- **Depends on:** K-73
- **Build:** the confirmed bugs from the Neon re-review of current main (docs/decisions/0080-review-bug-fixes.md):
  - owners and admins can remove a client guest;
  - a guest no longer sees a Members link, an admin notice, or a zero count;
  - Send invitations stays off for a client guest until a client exists;
  - reports name their lists for every role;
  - the unsubscribe page links to Your alerts or Slack alerts;
  - committee reports list signatures, not a roll call;
  - party rows count paired votes as not voting, like the result box;
  - "Former U.S. Senator" keeps its capitals;
  - dashboards say "1 bill";
  - the bill page tells an out-of-state reader that their legislators do not vote on the bill, and marks a legislator in the other chamber;
  - a seat opens in the side panel;
  - `/compare` shows one pending notice after a request.
- **Done when:** `test/k74-review-bugs.test.tsx` passes, and `make check` and `make test` pass.

### [x] K-75 Copy, steady layout, and text contrast
- **Spec:** design spec 2, 4 (Accessibility, Loading), 10; AGENTS.md section 8
- **Depends on:** K-73, K-74
- **Build:**
  - apply Neon's copy rows from the re-review to the public pages, workspace pages, and shared components, word for word (rows that need feature work stay open);
  - all text meets 4.5:1 in both themes: secondary text uses `--muted`, and light-theme party and oppose text uses the `*-ink` shades (docs/decisions/0081-text-contrast-and-stable-layout.md);
  - a click does not move the page: view switches keep the scroll position, the loading skeleton takes the target page's width, the follow alert note sits out of the flow, and the position menu and address button keep one width.
  The national map's move to MapLibre is K-27, in its own branch.
- **Done when:** `test/k75-contrast-layout.test.ts` passes, and `make check` and `make test` pass.

### [x] K-76 One type scale, phone layout, and copy that needed features
- **Spec:** design spec 3 (Type), 4, 8, 10; technical spec 16; AGENTS.md section 8
- **Depends on:** K-75, K-27
- **Build:**
  - one named type scale for every text size, one gap under section headings, and one gap above source lines (docs/decisions/0083-type-scale-and-phone-layout.md);
  - at 640 px and below: the workspace tree as a drawer, HTML bar charts whose labels keep their size, and stacked roll call and text version tables;
  - tab titles built from page data on people, compare, and executive orders; the time zone name on hearings; real chamber names in the people filter; a way back from an empty roll call; a link from an unknown jurisdiction; figure explanations on the meta line; the linked home bill count; vote-switchers in "Who could offer it". Wording from Neon.
- **Done when:** `test/k76-type-mobile.test.ts` passes, and `make check` and `make test` pass.

### [x] K-77 Census population by district
- **Spec:** technical spec 2, 7 (Representation); AGENTS.md rules 1, 3, 14
- **Depends on:** K-04, K-27
- **Build:**
  - show the Census Bureau's Vintage 2025 population estimate (July 1, 2025) as residents per seat: scale each 2020 block by its finest Vintage 2025 area's estimate ÷ its April 1, 2020 estimates base, rake to county estimates, sum into every loaded plan, and round each plan to the state's Vintage 2025 total (migration 0019, `population_estimate`);
  - load each district's 2020 census count into `core.districts.population` by summing 2020 census blocks (PL 94-171) into every loaded plan by point in polygon, with `python -m kestrel_ingest.backfill census-population`;
  - each chamber and plan must add up to the state's 2020 count, or it is not written;
  - `census-population-check` compares the block sums with the 119th Congressional District Summary File and writes nothing;
  - load the 120th Congress plan (`tiger-cd --year 2026 --congress 120`) and make every current-district read pick the plan in effect on a date (docs/decisions/0085-upcoming-district-plans.md);
  - migration 0018 records each count's raw object;
  - the summary panel cites the Vintage 2025 estimates once it shows residents per seat, and the figure says it is an estimate and gives its date;
  - the worker server runs the load through the `census-population-start` job (docs/decisions/0084-census-population.md).
- **Done when:** `services/ingest/tests/test_census_population.py` and `test_plan_boundary.py` pass, and `make check` and `make test` pass.


## Phase 6: Inbox bot and Slack app

These are future tasks. Lobbyists and aides can track bills, log notes and positions, check votes, and set alerts from email and Slack without opening the site. Decision 0090 maps the owner's feature spec onto Kestrel's stack and lists the open questions. Every reply states only database facts, with the official source URL and the fetch time of the newest raw object behind it. Votes say Aye and Nay.

### [x] K-78 Bot tables and shared command parser
- **Spec:** 6, 10, 12; AGENTS.md rules 9, 10, 15, 16, 18; decision 0090
- **Depends on:** K-09, K-38
- **Owner first:** which tier gets the bot, and how long `raw_input` is kept (decision 0090, questions 3 and 4)
- **Build:**
  - a Drizzle migration for `app.channel_identities` (user, workspace, provider `email` or `slack`, external id, verified time) and `app.bot_messages` (channel, external message id unique for idempotency, raw input cleared after the retention period, parsed intent, status `success`, `failed`, `unauthorized`, or `ambiguous`), both with RLS and in `schema.sql`;
  - `apps/web/lib/bot/command-parser.ts`: regex first, then a language model call with a strict JSON schema under the per-user daily limit. Intents: `track` (add to a watchlist), `brief`, `note` (with an optional position of `support`, `oppose`, `monitor`, or `amend`), `alert` (an `app.alert_rules` row), `votes` (Aye and Nay from `core.vote_casts` with dates and links), and `report` (the past 7 days, through the K-16 report job);
  - `apps/web/lib/bot/executor.ts`, which runs each intent through the shared `apps/web/lib/db` helper as the matched user;
  - bill references resolve under rule 6: "ESSB 5001" and "SB 5001" are one bill, and a missing state or session asks the user to choose.
- **Done when:** parser fixtures for each intent in both email and Slack wording give the expected structured intents; an ambiguous bill and an unknown sender each get the expected reply with no write; the same external message id run twice writes once; the workspace-isolation and pooled RLS tests cover both tables.

### [ ] K-79 Inbound email bot
- **Spec:** 10, 12; AGENTS.md rules 17, 21; decision 0090
- **Depends on:** K-78, K-08, K-21
- **Owner first:** the inbound provider (decision 0090, question 1) and the MX or routing record for `bot@kestrel.joinclick.co`
- **Build:** `apps/web/app/api/webhooks/email/inbound/route.ts` as a `public()` route with a rate limit. It checks the provider signature, rejects mail without DKIM and SPF passes, matches the sender to a verified `app.channel_identities` row, and asks a sender in several workspaces to name one. It reads the stripped reply text for replies to Kestrel digests and the full body for forwarded threads. `apps/web/lib/email/bot-mailer.ts` replies in the thread (`In-Reply-To`, `References`) through the K-08 sender, with the source and "View in Kestrel" footer.
- **Done when:** recorded webhook fixtures cover a track, a digest reply with a note and a position, a forwarded thread that names two bills, a spoofed sender (rejected, nothing written), and a replayed webhook (one execution); replies go to a fake transport; the auth sweep lists the route as public.

### [ ] K-80 Bot commands from alert replies
- **Spec:** 10
- **Depends on:** K-79
- **Build:** each instant alert and digest carries a signed reply token for its bill and workspace, so a reply such as "Note: spoke with chair, moving Thursday" attaches to the right bill without naming it. The token expires, and the reply must still come from a verified identity.
- **Done when:** a fixture reply to a digest with three bills attaches the note to the bill named in the reply, a reply with no bill named attaches to the bill in the token, and an expired or altered token gets an "Open the bill in Kestrel" reply with no write.

### [ ] K-81 Morning hearing and floor docket
- **Spec:** 7, 10; AGENTS.md rules 7, 24, 25
- **Depends on:** K-08, K-24 (meeting briefs)
- **Build:** a worker job from `ingest.jobs`, run on weekday mornings before 6:00 in each legislature's own time zone. It lists the hearings and floor items for each workspace's watchlist bills on that local date, with the room, time, and the team's position, and sends one digest per subscribed member through the existing delivery path. It sends nothing on a day with no items, and it reads precomputed hearing rows only.
- **Done when:** fixture hearings around midnight Pacific land on the right day; a workspace with no items gets no email; a member gets one digest no matter how many rules match; backfill runs send nothing.

### [ ] K-82 Slack app: install, slash command, and mentions
- **Spec:** 6, 10, 12; AGENTS.md rules 15, 17, 21; decision 0090
- **Depends on:** K-78, K-16
- **Owner first:** whether the Slack app replaces or sits beside the K-16 webhook connection (decision 0090, question 2); creating the Slack app, with its signing secret and client secret in the secret store
- **Build:**
  - OAuth v2 install and callback routes that link a Slack team to one Kestrel workspace, admins only, written to `app.audit_log`;
  - an `app.slack_installations` table with the bot token encrypted;
  - Slack users matched to members by verified email, through `users.info`, into `app.channel_identities`;
  - `/kestrel` at `api/webhooks/slack/commands`, which checks `X-Slack-Signature` with a timing-safe compare, rejects requests older than 5 minutes, answers within 3 seconds, and posts slower answers to `response_url`;
  - `app_mention` and `message.im` at `api/webhooks/slack/events`, which handle `url_verification` and deduplicate on `event_id`.
- **Done when:** recorded Slack payload fixtures cover each intent, a bad signature, a stale timestamp, and a replayed `event_id` (one execution); a Slack user with no matching member gets a "link your account" reply with no write; the RLS tests cover the new table; the sends go to a fake transport.

### [ ] K-83 Slack interactive alerts
- **Spec:** 10; design spec (positions, party colors); AGENTS.md section 8
- **Depends on:** K-82
- **Build:** Block Kit alerts and replies with a header (bill number and short title, linked to the bill page); fields for status, sponsor, next hearing with room and time, and team position; Set Support, Set Oppose, and Set Monitor buttons; an Add note button that opens a modal; and a context line with the source and the fetch time. `api/webhooks/slack/interactions` checks the signature, acts as the clicking user's matched member, and refuses a client guest who has no access to the bill.
- **Done when:** a fixture button click changes the position for that workspace only and writes `app.audit_log`; a modal submission writes one `app.notes` row; a click by an unmatched Slack user changes nothing; the Block Kit snapshot matches the fixture alert.

### [x] K-84 Version comparison and Back link
- **Spec:** design spec 4, 9, 10
- **Depends on:** K-48
- **Build:** on the bill text page, one list of the bill's versions in order, with each version's date and, between two versions, the step's stored word counts; it picks both the version to read and the step to compare, and sits in a sticky aside (first, at phone width). "What changed" names its step with Previous and Next step links, numbers each change with a "Go to change" line, keeps the version names at the top of the window, and stacks each change at phone width. The switches replace the history entry, the Back trail counts a change of only the query string as one step, and the Back link never opens the side panel (docs/decisions/0099-version-comparison-ui.md).
- **Done when:** a seven-version bill's versions and steps fit one column at 375 px with no sideways scroll, only the stored version-to-version steps are offered, the `version`, `from`, and `to` addresses still work, Back from the text page returns to the page before it however many versions and steps were picked, and `make check` and `make test` pass.

### [x] K-85 Text for prints without line numbers
- **Spec:** 5 (step 5), 16; AGENTS.md rules 3, 14; decisions 0046, 0056, 0077
- **Depends on:** K-12, K-17
- **Build:**
  - a PDF with no margin line numbers stores its text, page count, sections, neighbour diffs, and summary jobs, and no line table, so the public text page and "What changed" show it and amendment drafting does not offer it (decision 0077);
  - the plain reading drops the page number Congress prints atop each later page and the print footer ('•HRES 1650 EH'), so a paragraph runs on across a page break (docs/decisions/0100-text-without-line-numbers.md);
  - `python -m kestrel_ingest.text.backfill --retry-dead` (the worker job `text-retry-dead`) queues versions whose text job died before the fix, and the new job stores their text;
  - a recorded fixture of H.Res. 1650 (119th), engrossed in the House, one of the dead versions in production.
- **Done when:** `services/ingest/tests/text/test_congress_text.py` shows the enrolled H.J.Res. 106 print and H.Res. 1650 with text, sections, and zero lines, and a dead job queued again by `--retry-dead`; a scanned PDF still fails for good; `make check` and `make test` pass.

### [x] K-86 OCR for scanned PDFs
- **Spec:** 5 (step 5), 16; AGENTS.md rules 3, 14; decisions 0077, 0103
- **Depends on:** K-12, K-85
- **Build:**
  - a PDF with no text layer is read by OCR: each page rendered with pypdfium2 and read with Tesseract, and the text marked in `core.bill_versions.text_from_ocr` (migration 0022);
  - no diff, comparison request, or "what changed" summary uses OCR text; the bill text page says the text was read by OCR, and the list of versions marks its steps "Not compared (scan)" (docs/decisions/0103-ocr-for-scanned-pdfs.md);
  - Tesseract in `infra/worker/bootstrap.sh`, and a CI check that the runner has it;
  - recorded fixtures of two Massachusetts scans (HD6027 and HD5236, 194th), dead versions in production.
- **Done when:** `services/ingest/tests/text/test_ocr_text.py` reads both scans, stores a scanned version's text with no line table, diff, or change summary, and `apps/web/test/scan-text.test.tsx` shows the OCR note and the uncompared step; a blank scan still fails for good; `make check` and `make test` pass.

### [x] K-87 UI and UX user test of the live site
- **Spec:** AGENTS.md section 8; design spec 3, 4, 5, 7, 9, 10, 11
- **Build:** a test of https://kestrel.joinclick.co as a Washington lobbyist, public pages and the workspace, reviewed by Neon (docs/reviews/2026-11-25-ui-ux-user-test.md), and focused fixes in `apps/web`:
  - committee seats for sessions with no start date (F-01);
  - an empty panel's source line from the legislature's newest live read, each source's newest time, no notes on empty panels, and a dashboard panel with no run behind its rows that cites the newest read and its count time (F-15, N-01, N-08, D-03);
  - list menus that stay on screen, jump by letter, and default to the list's legislature, a list page title, and no pressed state on the map's label-swapping buttons (F-37, F-38, F-39, D-06);
  - the Scores section left out when empty, "Different chamber" in the roll-call grid, a note on a blank map, and a Free dashboard that shows only the plan note (F-03, F-08, F-21, F-31).
  - a matrix of every dashboard and map control, each combination tried on the live site, and where each empty panel comes from (the review's "Dashboard and map combinations").
- **Done when:** every finding in the review is fixed in a pull request or listed with the reason it is not, and `make check` and `make test` pass on each fix branch.

### [x] K-88 Graded positions on a bill
- **Spec:** 4 (`app.watchlist_items`), 6 (watchlist item); design spec 5 and 9; AGENTS.md section 8 (navy for support, amber for oppose)
- **Depends on:** K-09; changes K-62 (client conflict check) and the reports
- **Owner request (2026-11-26):** organizations need finer controls when they take a position on a bill than support, oppose, monitor, and amend. Today `position` is a single value checked against those four (`schema.sql`, `app.watchlist_items`).
- **Owner answers (2026-11-26):** decision 0141. A fixed scale of strong support to strong oppose plus monitor, with workspace tags and notes; per client; reason, as-of date and setter with history, a condition and draft link, and a bill version; shades of navy and amber with the word on every mark; any support against any oppose is a conflict; shown in alerts, Slack, client reports, bot commands, and the comment flow.
- **Build:** per decision 0141, the spec and design spec updates, a migration (positions in their own `app` table keyed by item and client, with row-level security), the editor select, the toast text, alert and report text, the conflict rule, and a decision record.
- **Done when:** every answer above is in a decision, the migration matches `schema.sql`, an editor can set each position, a viewer sees it as plain text, and the conflict check and reports use it.
- **Status (2026-11-26):** built (decision 0143).
  - Built: `app.positions` with row-level security, and the migration from `watchlist_items.position`.
  - Built: the bill page editor and viewer, shaded marks on the table, board, and activity views, the toast, and the review-position flag.
  - Built: email and Slack alert text, client reports with the reason, and dashboards.
  - Built by K-62: the conflict rule (`isConflict` in `packages/schema/src/positions.ts`) is called by the conflict check (decision 0158).
  - Waits on K-79 and K-80: the bot command grammar is written (`parsePositionCommand`, `commandText`) for them to use.
  - Waits on the official comment flow: the stance preselect is written (`commentStance`) for it to use.
  - Follow-up: K-88b drops the deprecated `watchlist_items.position` column.

### [x] K-88b Drop the deprecated watchlist_items.position
- **Spec:** 4 (`app.watchlist_items`); decision 0143 item 1
- **Depends on:** K-88 live in production (the web app and worker deployed, not only migrated)
- **Build:** a Drizzle migration that drops `watchlist_items_position_check` and `app.watchlist_items.position`, with the matching `schema.sql`, `packages/schema/src/app.ts`, and snapshot changes; update `positions_migration_after.sql` check M12, which asserts the column is still there.
- **Done when:** no code reads or writes the column, the fresh-database schema check passes, and `make check` and `make test` pass.
- **Status (2026-12-16):** done. Drizzle migration `0036_drop_watchlist_position` drops the check and the column, and `schema.sql`, `app.ts`, and the snapshot follow. No code, view, or test insert reads or writes the column (positions come from `app.positions` since K-88). Check M12 is unchanged because `positions-migration-test.sh` applies only migrations 0000 to 0010, where the column still exists; its comment now says 0036 drops it later. The schema drift check, the positions migration check, the schema tests, and the Drizzle snapshot check pass on Postgres 17.

### [x] K-98 Dense board and Gantt, readable timelines
- **Spec:** design spec 4 (bill timeline and history), 7 (board), 10 (workspace timeline); AGENTS.md section 8
- **Depends on:** K-87 (the user test and the workspace views it fixed)
- **Build:** per decision 0142, in `apps/web`:
  - a board whose stage columns take width by their cards and flow cards side by side, empty stages named in one line, sticky column heads, and a compact density (default from 30 bills);
  - the workspace Gantt as HTML at its real type size, in a box capped to the window with a pinned month axis and bill labels, a density, a zoom (fit, 2×, 4×) that opens on Today, and a title on every mark;
  - the bill timeline as HTML with one counted dot per lane and day, stage names stacked so they do not overprint, and a month axis;
  - the bill history grouped by day, the date printed once per day.
- **Done when:** a 60-bill list fits the board and the Gantt with much less scrolling on a laptop screen, the timelines read more easily, nothing scrolls the page sideways at phone width, and `make check` and `make test` pass.

### [x] K-99 Tile map gaps: dot clusters and the true-shape link
- **Spec:** 15 (district map); 7 (district map)
- **Depends on:** K-15 (seat chart and tile map), K-27 (district maps)
- **Build:** in `apps/web`, a tile with more than 4 seats draws its seats as a cluster of dots (`dotLayout` in `lib/seats.ts`), and the tile maps on the vote and chamber pages link to the chamber's true-shape map on the dashboards when one exists (`shapeMapKey` in `lib/data/votePage.ts`).
- **Done when:** an 11-seat district draws 11 focusable, labeled dots that stay inside the tile without overlapping, a 4-seat district keeps its parts, the link appears only for a chamber with a district map, and `make check` and `make test` pass.
- **Status (2026-11-26):** built.

### [x] K-100 Workspace map of tracked bills by state
- **Spec:** 7 (workspace dashboard, maps); design spec "Geographic map"; AGENTS.md rules 15, 25 and section 8
- **Depends on:** K-16 (workspace dashboard), K-27 (dashboards map and tiles)
- **Owner request (2026-11-26):** the workspace dashboard gets a MapLibre GL map like the public dashboards, showing the workspace's watched bills by state.
- **Build:** per decision 0145, a `states` panel from the insights job (Drizzle migration 0011 widens the panel check), a merge of its rows in `lib/data/insights.ts`, the map (`components/map/WorkspaceMap.tsx`) and a table of every legislature by position on `/w/[ws]/insights`, and state figures on the bills-behind page.
- **Done when:** every count on the map and in its table opens the bills behind it, a guest sees only their client's counts, a workspace under 20 tracked bills sees the table alone, and `make check` and `make test` pass.
- **Status (2026-11-26):** built (decision 0145).

### [x] K-101 Recount a dashboard only when its inputs changed
- **Spec:** 7 (public dashboards); AGENTS.md rules 24 and 25
- **Depends on:** K-11, K-51
- **Build:** per decision 0146, `kestrel_ml.dashboards` records each scope's count in `ml.dashboard_refreshes` and recounts a legislature or a map only when a run for its jurisdiction finished or is still going, a multi-jurisdiction run other than the text worker's finished, its day turned, or the set of its sources not current changed. The restage pass logs a replay run for each state where it changed a bill. `--all` recounts everything. The cron line takes a lock, so a run that outlasts the hour keeps the next from starting.
- **Done when:** a second hourly run with nothing new recounts nothing, a run for one state recounts only that state, and `make check` and `make test` pass.

### [x] K-102 A client guest's dashboard counts match the bills they can open
- **Spec:** 6 (client guests), 7 ("Workspace dashboard"); decisions 0021 and 0143
- **Depends on:** K-16, K-88
- **Problem:** the insights job counts a client's position on a bill that only another list tracks (decision 0143), and writes it to the client's rows. A client guest cannot open that bill, so a count of 1 opened an empty list. Found by Devin on PR 195; the pipeline and scoreboard on main had the same gap.
- **Build:** per decision 0147, `insights()` in `apps/web/lib/data/insights.ts` cuts a guest's rows to the bills on their client's lists; firm members' rows are unchanged. No row-level security policy or bill access check changes.
- **Done when:** a guest's counts match the bills they can open, firm members' counts are unchanged (`apps/web/test/k102-guest-counts.test.tsx`, with one position-only bill and one bill on the guest's client list), and `make check` and `make test` pass.

### [x] K-103 Bill list totals and searches that don't read every bill
- **Spec:** 7 (public bill list); AGENTS.md rules 2 and 25
- **Depends on:** K-101
- **Owner request (2026-11-26):** every page loads in at most 2 seconds, and under 1 second where it can.
- **Build:** per decision 0148, migration 0028 adds `ml.bill_counts` (one row per session: its bill count and bill types) and `bills_identifier_compact`. The dashboards job rewrites a legislature's counts each time it recounts that legislature. It also recounts a legislature that has no counts yet. `/bills` reads the stored counts for its type and session menus and for the total of a list chosen only by legislature or session, and counts live when no row exists. The typed bill-number match compares the upper-cased identifier with its spaces removed, so a word search can use the indexes.
- **Done when:** the stored counts match the bills, a legislature without counts is recounted on the next run, a legislature-only total reads the stored counts while any other filter counts live, "hb10" and "Hb 10" still find HB 10, the bill-number condition is answered from its index, and `make check` and `make test` pass.
- **Status (2026-11-26):** built (decision 0148). Member and vote pages already load in under 1.5 seconds and needed no change. Live searches still took about 50 seconds because the planner reads no statistics from the partial index; migration `k103_bill_identifier_stats` adds statistics on the expression (decision 0154).

## Phase 7: Fast adapters for every legislature

Decision 0149 surveys every legislature's official free sources and ranks these tasks. Take them in order once the owner approves it; until then, none starts. Each task is its own `k-NN-<code>-fast` branch and pull request with its own decision file. Each adapter follows decision 0149 section 1. Decision 0151 amends the plan after a second read of every source: it changes 25 tasks, and adds K-151 to K-157 at the places its section 2 gives. Open States stays the backstop wherever an adapter is missing.

### [x] K-104 Fast adapter source survey
- **Spec:** 2, 5 (freshness targets); AGENTS.md rules 1, 12 to 14
- **Depends on:** K-05b, K-06, K-07
- **Build:** a survey of every state, DC, Puerto Rico, and Congress: official free sources, posting lag, robots.txt, request cost at 1 request per second, and reachable freshness, with a ranked build order and one task per adapter (decision 0149, notes in `docs/reviews/fast-adapter-survey/`).
- **Done when:** decision 0149 and tasks K-105 to K-150 are merged, and the owner has the ranked list.
- **Status (2026-11-26):** decision 0151 amends it after a second read: faster sources for 25 tasks, and tasks K-151 to K-157.

### [x] K-105 Fast adapter framework
- **Spec:** 2, 5 (freshness targets); decision 0149
- **Depends on:** K-05b, K-06; the owner's approval of the decision 0149 order
- **Build:** the shared parts every fast adapter needs, per decision 0149 section 1: an FTP fetcher in `kestrel_ingest/http.py` with the same pacing, User-Agent, and raw-first storage as `PoliteClient`; conditional GET (`ETag`, `If-Modified-Since`) in `PoliteClient`; a helper that writes a fast adapter's `ingest.freshness_targets` row and `pipeline/precedence.py` entry; a shared live-runner skeleton (cursor load and save, in-session check, once-a-day out of session, silent first run) taken from `wa_wslws/live.py`; and a test kit for the four required tests.
- **Done when:** `wa_wslws` runs on the shared skeleton with no change in behavior (its tests pass unchanged), and a toy adapter in the tests uses every shared part; and `make check` and `make test` pass.
- **Status (2026-11-26):** built (decision 0150).

### [x] K-106 US House floor and faster roll calls
- **Spec:** 2, 5 (freshness targets); decision 0149 (US row); decision 0151
- **Depends on:** K-07, K-105; the owner's approval of the decision 0149 order
- **Build:** a `us-house-floor` adapter that polls `clerk.house.gov/floor/<YYYYMMDD>.xml` every 30 to 60 seconds in session with a conditional GET (`If-None-Match`; the Clerk answers 304 with no body) and writes House floor actions; the House half of `us-votes` driven by the roll calls the floor file names instead of a blind probe; the Senate vote menu every 5 minutes with a conditional GET. First, a decision file on how floor actions and the later BILLSTATUS rows for the same action are deduplicated (rule 8's `action_hash` does not match across the two, decision 0149).
- **Freshness target:** 2 minutes (House floor), 15 minutes (House roll calls) in session.
- **Done when:** a House floor action reaches `core.bill_events` within 2 minutes of the Clerk's update on a session day, and the same action arriving later from BILLSTATUS writes no second event; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-26):** built (decision 0153). House floor results are hints in `core.early_actions` that name the Clerk and are settled by BILLSTATUS like the Senate's. The floor and 5-minute votes cron lines are in the crontab, commented out until the owner turns them on.

### [x] K-107 New York fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (NY row)
- **Depends on:** K-105, K-37; the owner's approval of the decision 0149 order
- **Build:** an `ny_nysenate` adapter on the Open Legislation API with `NEW_YORK_API_KEY` (decision 0045): `/api/3/bills/updates/{from}/{to}` as the change list, then one bill fetch each (`view=no_fulltext`, never `fullBill`). Assembly floor and committee votes from `nyassembly.gov` bill pages if the API lacks them (check first). A missing key skips the state.
- **Freshness target:** 5 minutes in session.
- **Done when:** a bill change in the updates feed reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Built:** decision 0207. Waits for the owner: Open Legislation fixtures recorded with `NEW_YORK_API_KEY` (the tests use hand-written payloads in the documented shapes until then; the Assembly pages are recorded), and the live 5-minute check once the worker and the session are back.

### [x] K-108 Pennsylvania fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (PA row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `pa_palegis` adapter: the House and Senate votes RSS on `palegis.us` every 5 minutes, each new roll call fetched once; the House `/house/rss/session/reports` "Daily Session Update" RSS for that day's floor actions at adjournment; the hourly Bill History XML zip (weekdays) diffed by each bill's updated date for actions and versions. Avoid the legacy `legis.state.pa.us` host.
- **Freshness target:** 5 minutes (votes), 1 hour (other actions) in session.
- **Done when:** a roll call in the votes RSS is stored within 5 minutes, a House floor action in the session-update RSS within 5 minutes of that item, and an action in the hourly zip within 1 hour of the zip's update; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-26):** built (decision 0225). Two runners: `pa_palegis.live` reads the Bill History zip (a HEAD first, then only the bills whose `lastUpdate` changed), and `pa_palegis.votes` reads the votes RSS (each roll call fetched once) and the House Daily Session Update (hints in `core.early_actions`, settled by the zip). Both cron lines are in the crontab, commented out until the owner turns them on. The timing checks need a live session week.

### [x] K-109 California daily adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (CA row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `ca_leginfo` adapter on `downloads.leginfo.legislature.ca.gov`: the nightly incremental `pubinfo_<Day>.zip` (bills, versions, history, votes, hearings), with the full `pubinfo_daily` dump once a week as a check. Never fetch `leginfo.legislature.ca.gov` (Cloudflare challenge). California has no live source today (decision 0043), so this also gives it votes.
- **Freshness target:** 1 day in session.
- **Done when:** each night's incremental zip is loaded by the next morning, and the weekly full dump finds no difference the incrementals missed; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-110 Texas fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (TX row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `tx_tlo` adapter on the TLO FTP site through the K-105 FTP fetcher: `billhistory/history_periodic.xml` (about hourly) and `history.xml` (daily) as the change lists, then each changed bill's history XML; the allowed TLO RSS `todaysbillspassed` as a passage hint that triggers an early read of the named bills (record its refresh rate first). Never fetch `/tlodocs/` or `/BillLookup/` (disallowed). Record votes from the House and Senate journals are a separate step inside the task, only if their hosts allow it.
- **Freshness target:** 1 hour in session.
- **Done when:** a change in `history_periodic.xml` reaches `core.bill_events` within 1 hour; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-111 Michigan fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (MI row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `mi_legislature` adapter: `billupdate.xml` RSS every 2 minutes in session, then `GetHistoryActionsForBill` and `GetDocumentsForBill` from LITWebServices for each bill it names; a daily sweep of the day's bills in case a poll missed the feed's short window. Follow the site's automated data policy (1 request per second).
- **Freshness target:** 5 minutes in session.
- **Done when:** a bill in the RSS reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-112 North Carolina fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (NC row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `nc_ncleg` adapter: `ChamberActionsByDay` RSS for each chamber over the cursor's date range, then `BillHistory` RSS from `webservices.ncleg.gov` and roll call transcripts from `www.ncleg.gov` (2-second crawl delay). Parse the bill from the item link and guid (the titles carry a .NET type string).
- **Freshness target:** 5 minutes in session.
- **Done when:** an action in the feed reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-113 US floor schedule and committee meetings
- **Spec:** 2, 5 (freshness targets); decision 0149 (US row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `us-schedules` adapter: docs.house.gov Bills This Week (Atom and the week XML), the House committee meeting RSS feeds (one per committee) with their meeting XML, and the Senate `hearings.xml`. It writes hearings and floor-schedule items to the bills they name.
- **Freshness target:** 15 minutes (floor schedule), 30 minutes (committee meetings) in session.
- **Done when:** a new or changed House meeting is stored within 30 minutes and a Bills This Week update within 15 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-114 Ohio fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (OH row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `oh_solar` adapter on the keyless SOLAR API: the legislation list diffed on `revno` for new bills and versions every 5 minutes; each poll also reads `/calendars/house/`, `/calendars/senate/` and the pending committee meetings for today, and fetches `/legislation/<bill>/actions/` for every bill they name (20 to 100 requests); a rotation of the remaining bills' actions as the backstop. Build the calendar-and-agenda bill set as a small shared helper in `kestrel_ingest/fast/` (decision 0151). Votes come from the actions' `yeas` and `nays` lists, mapped through `/legislators/`.
- **Freshness target:** 5 minutes (versions, and actions on calendared and agenda bills), 45 minutes (other actions) in session.
- **Done when:** a new version, or an action on a bill on that day's calendar or agenda, is stored within 5 minutes, and any other action within 45 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-26):** built (decision 0231): `oh_solar` on the SOLAR API, with the shared calendar-and-agenda helper `kestrel_ingest/fast/agenda.py`. The cron line is in the crontab, commented out until the owner turns it on. Still needs a live run: the first backfill, the lag from a floor or committee action to the API, and the rotation's cycle on a heavy session day (decision 0231, Consequences).

### [x] K-115 Georgia fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (GA row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `ga_legis` adapter on `legis.ga.gov/api` with the site's JS-derived token (decision 0045, re-derived when the token call fails): `Vote/list` for each chamber every 2 minutes, a `Legislation/Search` status sweep every 10 minutes, and `Legislation/detail` and `Vote/detail` for each change. Stop with a clear error when the response shape changes.
- **Freshness target:** 10 minutes in session.
- **Done when:** a roll call is stored within 5 minutes and a status change within 10 minutes of the source; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-28):** built (decisions 0232 and 0309). `ga_legis.live` reads both vote lists every 2 minutes and sweeps the search pages every 6, fetching only changed bills and new roll calls; roll calls are stored under `ga-legis-votes`. Fixtures were recorded once from the real API. The cron line is commented out until the owner turns it on. Still needs a live run: the first production backfill, and a measured lag from a roll call to its event. The 2026 Special Session was not recorded.

### [x] K-116 Virginia fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (VA row); decision 0151
- **Depends on:** K-105, K-37; the owner's approval of the decision 0149 order
- **Build:** a `va_lis` adapter that listens on the keyless SignalR hub `lis.virginia.gov/LegislationEvent/events` (`ReceiveEvent`), the one the public LIS bill page uses: one negotiate and one long-lived connection, listen only, never invoke a write method, reconnect with backoff, and store each message raw before parsing. After each reconnect, fill the gap from the keyless public history API (`/LegislationEvent/api/GetPublicLegislationEventHistoryListAsync`) and the hourly LIS blob CSVs (HEAD checks on `BILLS.CSV`, `VOTE.CSV`, `HISTORY.CSV`). The partner API with `VIRGINIA_API_KEY` is optional, for full votes if the hub and CSVs lack them. Settle in this task's decision how a push runner fits the cron and `flock` layout. Check in January whether the hub broadcasts every bill.
- **Freshness target:** 5 minutes in session.
- **Done when:** a bill-history event from the hub reaches `core.bill_events` within 5 minutes, and an event missed during a disconnect is filled from the history API or the CSVs within 1 hour; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-117 New Jersey bill actions
- **Spec:** 2, 5 (freshness targets); decision 0149 (NJ row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** extend `nj_njleg` to read the bill history and bill tables from `DB<year>.zip`, behind a HEAD check so the 175 MB file downloads only when it changed. The vote reader stays as it is.
- **Freshness target:** 1 hour in session.
- **Done when:** an action in a new zip reaches `core.bill_events` within 1 hour of the zip's `Last-Modified`; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-26):** built (decision 0234). `nj_njleg.bills_live` reads `DB<year>_TEXT.zip`, the same tables as the 175 MB `DB<year>.zip` in 1.5 MB of CSV and published at the same time, with a conditional GET. Actions use the legislature's own wording, and Open States adds no New Jersey actions once this runner holds the bill. The cron line is commented out until the owner turns it on. Still needs a live run: the first production backfill, and a measured lag from a rebuild to its event.

### [x] K-118 Maryland fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (MD row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `md_mgaleg` adapter: `POST /mgawebsite/FloorActions/CheckProceedingsChanged` for each chamber every minute in session, then `GetProceedings/{chamber}` when it reports a change, for floor actions; `legislation.json` every 15 minutes with a conditional GET, diffed on each bill's `StatusCurrentAsOf`, then the bill detail page for its full history; floor and committee vote PDFs parsed with a vote-sum check. Record the proceedings format in January (it returns 500 out of session).
- **Freshness target:** 5 minutes (floor actions), 1 hour (other actions) in session.
- **Done when:** a floor action in the proceedings reaches `core.bill_events` within 5 minutes, and a status change in the JSON within 1 hour; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-119 Oregon fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (OR row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `or_olis` adapter on the keyless OData API: `$filter` on `CreatedDate` or `ModifiedDate` for MeasureHistoryActions, MeasureVotes, CommitteeVotes, Measures, MeasureDocuments, CommitteeMeetings and CommitteeAgendaItems. Open States stays as Oregon's backstop.
- **Freshness target:** 5 minutes in session.
- **Done when:** an action reaches `core.bill_events` within 5 minutes of its `CreatedDate`; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-120 Alabama fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (AL row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `al_alison` adapter on the ALISON GraphQL API, public queries only: `instrumentHistories` since the cursor's date, `instruments` for new bills, `rollCallVotes` for each new roll call, `meetings` for hearings. Stop with a clear error when a query's shape changes.
- **Freshness target:** 5 minutes in session.
- **Done when:** a history row reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-121 Massachusetts bill actions
- **Spec:** 2, 5 (freshness targets); decision 0149 (MA row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** extend `ma_malegislature` with `DocumentHistoryActions`: every 5 minutes, the bills on the day's House and Senate calendars (`/ClerksOffice/{House|Senate}/Calendar`), hearing agendas and new roll calls, using the shared calendar helper from K-114; the full Documents list once a day for new bills; and a tiered re-read of other active bills about every 30 to 60 minutes. The roll call reader stays as it is.
- **Freshness target:** 5 minutes (calendared and agenda bills), 1 hour (other active bills) in session.
- **Done when:** an action on a calendared or agenda bill reaches `core.bill_events` within 5 minutes, and one on another active bill within 1 hour; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-122 Colorado fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (CO row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `co_leg` adapter: the bill search sorted by "Last Action Descending" as the change list (send `Accept: text/html`), then the bill page and its floor and committee vote pages. Bill text downloads are disallowed by robots.txt, so versions are listed, not fetched. Never subscribe to `/cable/` (disallowed) without the legislature's permission.
- **Freshness target:** 5 minutes in session.
- **Done when:** an action reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-26):** built (decision 0257) on fixtures from the 2026 session. The cron line is in the crontab, commented out until the owner turns it on. The 5-minute live check waits for the 2027 session (opens 2027-01-13).

### [x] K-123 Kansas fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (KS row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `ks_kslegislature` adapter: the `/li/api/v13/rev-1/bill_status/` dump with a conditional GET, diffed on `revno` and each action's `occurred_datetime`; the per-measure or action-code Atom feeds as a cheaper trigger if they prove complete; vote pages for new roll calls. Ask KLISS whether the legacy API will stay (decision 0149, section 3).
- **Freshness target:** 5 minutes in session.
- **Done when:** an action reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-124 Mississippi fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (MS row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `ms_billstatus` adapter: `all_measures/allmsrs.xml` with a conditional GET, diffed on each measure's last action, then its history XML; roll call PDFs from `ACT_VOTE` links with a vote-sum check. The files are ISO-8859-1.
- **Freshness target:** 5 minutes in session.
- **Done when:** a last-action change reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-125 Kentucky fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (KY row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `ky_lrc` adapter: the House and Senate proceedings pages and committee vote pages under `apps.legislature.ky.gov/record/<session>/` every 15 minutes, then each named bill's page and its `vote_history.pdf`. The Legislative Record is compiled after each legislative day (decision 0151), so record in this task's decision whether pages change during the day. Poll before the next day replaces a proceedings page.
- **Freshness target:** 15 minutes after the Record posts, in session.
- **Done when:** a change on a Record page reaches `core.bill_events` within 15 minutes of the page's update; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-26):** built (decision 0238). The `ky-lrc` runner polls both proceedings pages and re-reads the bills they name when the Record changes; fixtures are from the ended 2026 session, so the live 15-minute check, the intraday compile cadence and the first 27RS backfill wait for January 2027. The committee vote PDFs are scanned images and are not read. The cron line is in the crontab, commented out until the owner turns it on.

### [x] K-126 Missouri fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (MO row); decision 0151; decision 0255
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `mo_legislature` adapter: the Senate `DailyActions?selectedId=YYYYMMDD` page every 5 minutes as the Senate change list (it also lists House actions on Senate bills); the House bill list, calendar and hearing XML (at most every half hour, `Crawl-delay: 20`) and a targeted re-read of only the House bills named there or in the Senate actions. Never fetch `house.mo.gov`.
- **Freshness target:** 5 minutes (Senate), 1 hour (House) in session.
- **Done when:** a Senate action is stored within 5 minutes and a House action on a calendared bill within 1 hour; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-127 Indiana fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (IN row)
- **Depends on:** K-105, K-37; the owner's approval of the decision 0149 order
- **Build:** an `in_iga` adapter on `api.iga.in.gov` with `INDIANA_API_KEY` (decision 0045); first read the API docs with the key and record whether a dated actions endpoint exists. With one, poll it; without one, re-read bills on the day's calendars and agendas first. A missing key skips the state.
- **Freshness target:** 15 minutes or 1 hour in session.
- **Done when:** an action reaches `core.bill_events` within the target this task's decision sets (15 minutes with a dated endpoint, 1 hour without); and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Built:** decision 0163, at the 1-hour target: no dated actions endpoint could be confirmed without the key. Waits for the owner: IGA API fixtures recorded with `INDIANA_API_KEY` (the tests use hand-written payloads in the Open States scraper's field names until then), the check for a dated endpoint in the keyed documentation, and the live 1-hour check once the worker is back.

### [x] K-128 Florida fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (FL row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Built as:** `fl_flhouse` (decision 0168): flhouse.gov carries both chambers' history and floor votes, so every bill is read there; the citators are the change list.
- **Build:** a `fl_flsenate` adapter: first check whether flhouse.gov `/Sections/Bills/billsdetail.aspx` (not disallowed, no `Crawl-delay`) carries both chambers' history, and record it. Then the bills on the day's Senate and House calendars and committee agendas, read every cycle (from flhouse.gov if it qualifies, otherwise from `flsenate.gov` at its 10-second `Crawl-delay`); the Online Sunshine citator PDFs (`senhist.pdf`, `hsehist.pdf`) as the change list for the rest; vote PDFs with a vote-sum check.
- **Freshness target:** 30 minutes (calendared and agenda bills), 1 hour (other bills) in session.
- **Done when:** an action on a calendared bill reaches `core.bill_events` within 30 minutes, and an action in a new citator within 1 hour; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-129 Wisconsin fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (WI row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `wi_legis` adapter: the per-chamber vote lists every 5 minutes for new roll calls; every 5 minutes, the proposal history pages of bills on the day's floor calendars (`/document/sessioncalendar/...`) and hearing schedules, using the shared calendar helper from K-114; a rotation of other bill pages as the backstop. If LTSB allows `/feed/` (decision 0149, section 3), switch to the feeds.
- **Freshness target:** 5 minutes (votes and calendared floor bills), 1 hour (other actions) in session.
- **Done when:** a new floor roll call, or an action on a bill on that day's floor calendar, is stored within 5 minutes, and any other action within 1 hour; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-130 Minnesota bill actions
- **Spec:** 2, 5 (freshness targets); decision 0149 (MN row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** extend `mn_legislature`: the daily House and Senate journals name the bills that moved, and the run re-reads those from `api.revisor.mn.gov`; a slow full rotation catches the rest. Confirm the `status_result.php` robots.txt line with the Revisor first.
- **Freshness target:** 1 hour after the journal in session.
- **Done when:** an action in a posted journal reaches `core.bill_events` within 1 hour of the journal; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-131 Iowa fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (IA row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `ia_legis` adapter: the Session Daily fragment (`sessiondaily?action=getSessionDailyBills&v.template=legislation/sessionDailyTable&layout=false&date=…&ga=…&dailyAction=1,…,9`; every action code must be passed) every 5 minutes, then each named bill's history page; roll calls from the next day's journal PDFs with a vote-sum check.
- **Freshness target:** 5 minutes (actions), 1 day (votes) in session.
- **Done when:** an action in Session Daily reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-26):** the `ia_legis` adapter, its fixtures (the October 2, 2026 special session) and tests are in; the cron line is committed off (`docs/decisions/0162-iowa-fast-adapter.md`). Not done: the first live runs, which wait for the 92nd General Assembly (January 11, 2027), a dated Iowa session, the worker server, and the owner's word on the cron line.

### [x] K-132 Utah fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (UT row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `ut_legislature` adapter: the keyless per-bill JSON `le.utah.gov/data/{session}/{bill}.json` (ETag; millisecond action times; vote counts) for a watch set of at most 30 bills every cycle at the 10-second `Crawl-delay` (the day's floor calendars first, then bills customers watch); the glen `billlist` with `UTAH_API_KEY` (a legislature key under decision 0045, which the owner signs up for) at most once an hour, as Utah asks, as the full change list. Member positions stay out (`svotes.jsp` is disallowed). A missing key leaves only the watch set.
- **Freshness target:** 5 minutes (watch set), 1 hour (other bills) in session.
- **Done when:** an action on a watch-set bill reaches `core.bill_events` within 5 minutes, and a change in `billlist` within 1 hour; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-133 South Carolina fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (SC row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `sc_statehouse` adapter: `POST /statusact.php` (`op=statusactivitysearch`, today's date range, `statustype=HC` and `SC`) every 5 minutes as the change list; each response carries the bills' full dated histories with roll call totals, so no per-bill requests are needed for actions. Member positions stay out (`votehistory` is disallowed). Watch Cloudflare and response sizes.
- **Freshness target:** 10 minutes in session.
- **Done when:** an action in the status-activity report reaches `core.bill_events` within 10 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-134 Louisiana fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (LA row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `la_legis` adapter: conditional GETs on the per-chamber Daily Legislative Actions PDFs (`lastlegs/h{MMDD}.pdf`, `s{MMDD}.pdf`) every 5 minutes, then `BillInfo.aspx` for each bill they name; record in this task's decision whether the PDFs are rewritten during the day. If they are not, add a rotation of `BillInfo.aspx` pages in session. Floor vote PDFs with a vote-sum check.
- **Freshness target:** 15 minutes if the PDFs are rewritten during the day, otherwise 1 hour, in session.
- **Done when:** an action reaches `core.bill_events` within the target this task's decision sets; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-135 Nevada fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (NV row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `nv_nelis` adapter: check whether the NELIS list pages carry last-action dates (then use them as the change list); otherwise a rotation of bill overview, history and vote tabs. `*/Reports/*` is disallowed. The bill page shell's tab counts ("Votes 2", "Meetings 4") can serve as cheap change hints.
- **Freshness target:** 1 hour in session.
- **Done when:** an action reaches `core.bill_events` within 1 hour; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-136 Alaska fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (AK row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `ak_basis` adapter on the BASIS REST API (query in the `X-Alaska-Legislature-Basis-Query` header): `bills;actions;startdate=<cursor day>` as the change list, then actions and votes for each changed bill.
- **Freshness target:** 5 minutes in session.
- **Done when:** an action reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-137 Wyoming fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (WY row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `wy_wyoleg` adapter on `api.wyoleg.gov`: `BillInformations` filtered on `lastActionDate`, diffed on the `lastAction` text, then `BillReferences` for each changed bill (actions and named roll calls). Stop with a clear error when the shape changes.
- **Freshness target:** 5 minutes in session.
- **Done when:** an action reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-138 New Hampshire fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (NH row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `nh_gencourt` adapter on `gc.nh.gov/dynamicdatadump`: `Docket.txt` and `RollCallSummary.txt` with conditional GETs (`Crawl-delay: 11`), and `RollCallHistory.txt` only when the summary changed. Store roll call totals from the Docket action text ("RC 305-12") as soon as they appear; member positions follow when the roll call files carry them (Senate the next morning).
- **Freshness target:** 5 minutes in session.
- **Done when:** a Docket row, with its roll call totals, reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Done:** decision 0189. The 5-minute check on the worker waits for the January 2027 session and the owner's word on cron.

### [x] K-139 Maine fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (ME row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `me_legislature` adapter on the Bill Tracker's Breeze OData backend: `Stamp` and `Rollcall` since the last `StampID` and `RollcallID`, then `LegislativeItem` for each changed bill. The cursor is the ID, not `StampDate`, because entries are backdated. Stop with a clear error when the shape changes.
- **Freshness target:** 5 minutes in session.
- **Done when:** a new Stamp reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-140 Arkansas bill actions
- **Spec:** 2, 5 (freshness targets); decision 0149 (AR row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** extend `ar_arkleg`: `/Bills/RecentActivities?date=` as the change list, and the bill detail page it already reads for the actions. The roll call reader stays as it is.
- **Freshness target:** 15 minutes in session.
- **Done when:** an action reaches `core.bill_events` within 15 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-141 Montana fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (MT row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `mt_legmt` adapter on `api.legmt.gov` (`Crawl-delay: 10`): the bulk bill search diffed on each bill's status timestamps, then votes and hearings for each changed bill. Use the API, not the F5-protected HTML. Ask the Legislative Services Division about bot use first (decision 0149, section 3).
- **Freshness target:** 15 minutes in session.
- **Done when:** a status change reaches `core.bill_events` within 15 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-142 South Dakota fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (SD row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `sd_legislature` adapter on the keyless `sdlegislature.gov/api`: `GET /api/Bills/BillStatus/{SessionId}` (every bill and action in one response of about 3.7 MB, cached 60 seconds, no ETag) every 5 minutes, diffed on the action logs, and `Votes/{id}` for each new vote's member positions.
- **Freshness target:** 5 minutes in session.
- **Done when:** an action reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-27):** built (decision 0185). One BillStatus request per poll, skipped when the body is unchanged; only changed bills are fetched. Fixtures are the 2026 session's final data; the 5-minute check waits for the 2027 session (January 12). The cron line is in the crontab, commented out until the owner turns it on.

### [x] K-143 Delaware fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (DE row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `de_legis` adapter: the eight stage RSS feeds and the `/json/DailyRecords/*` endpoints as change lists, then the bill detail and voting-report JSON. The feed URLs change with each General Assembly, so the adapter finds them from the RSS page.
- **Freshness target:** 5 minutes in session.
- **Done when:** an action reaches `core.bill_events` within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-144 North Dakota fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (ND row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `nd_legis` adapter on the documented keyless JSON API: `/api/assembly/{asm}/data/bills.json` and `roll_call.json` with conditional GETs every 5 minutes; record in this task's decision how often they regenerate in session. If they regenerate less often than every few minutes, add the day's calendar (`/legend/chamber_calendar/`) and each named bill's actions page.
- **Freshness target:** 5 minutes if the JSON regenerates in session, otherwise 20 minutes.
- **Done when:** an action reaches `core.bill_events` within the target this task's decision sets; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-27):** built (decision 0242). `nd-legis` polls `assemblies.json`, `bills.json` and `roll_call.json` by conditional GET every 5 minutes in session and commits only the bills whose JSON moved. The 2025-26 sessions are over, so how often the files regenerate in session is not measured yet: the runner's own raw objects measure it in January 2027, and the calendar fallback waits for that result. The cron line is in the crontab, commented out until the owner turns it on.

### [x] K-145 Hawaii fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (HI row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** after the Hawaii LRB confirms the `data.capitol.hawaii.gov` host may be used (decision 0149, section 3): an `hi_capitol` adapter that diffs the status reports for each measure type, then reads each changed measure page (votes inline). Without that answer the task waits. The 2026 session moves to the site's Archives on 2026-11-30, so the fixtures may come from the archive.
- **Freshness target:** 10 minutes in session.
- **Done when:** a status change reaches `core.bill_events` within 10 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-146 Connecticut fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (CT row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `ct_cga` adapter through the K-105 FTP fetcher: the `ftp.cga.ct.gov/pub/data` CSVs regenerate on the hour (decision 0151), so poll at 5 minutes past each hour and diff `bill_history.csv` and `bill_info.csv`; read new roll call PDFs from the per-year vote folders with a vote-sum check.
- **Freshness target:** 1 hour in session.
- **Done when:** an action reaches `core.bill_events` within 10 minutes of the hourly CSV refresh; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status:** built and tested on fixtures recorded 2026-11-27 (`docs/decisions/0259-connecticut-fast-adapter.md`). The 10-minute check waits for a live run in session (January 2027), and the cron line stays commented out until the owner turns it on.

### [x] K-147 New Mexico fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (NM row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `nm_nmlegis` adapter: the session directory listings (file timestamps) for new versions and vote PDFs, and a rotation of bill pages for actions; vote PDFs with a vote-sum check and Yes mapped to Aye. First try one `Legislation_List` postback for the current session: if it returns every bill's action string, use it instead of the rotation.
- **Freshness target:** 30 minutes in session.
- **Done when:** a new vote PDF is stored within 15 minutes and an action within 30 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-30):** built and tested on fixtures recorded 2026-11-30 (`docs/decisions/0382-new-mexico-fast-adapter.md`). One `Legislation_List` postback returns every measure's action string, so it is the change list, with the votes and final folder listings beside it. The 15- and 30-minute checks wait for a live run in session (January 2027), and the cron line stays commented out until the owner turns it on.

### [x] K-148 Nebraska fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (NE row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `ne_legislature` adapter: the daily agenda and day view name the bills to read (`Crawl-delay: 3`), then each bill page and its vote pages; a full pass once a day. If the Clerk allows `search_by_date.php`, use it instead.
- **Freshness target:** 15 minutes in session.
- **Done when:** an action on an agenda bill reaches `core.bill_events` within 15 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-27):** built (decision 0261). robots.txt disallows `search_by_date.php`, so the agenda, the journal summaries and the introduced list name the bills to read. The 15-minute bound is proved on recorded fixtures; the live posting lag waits for the 110th Legislature (2027-01-06). The cron line stays commented out.

### [ ] K-149 West Virginia fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (WV row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** first re-survey `wvlegislature.gov` (it was down on 2026-11-26): robots.txt, the all-bills list, floor activity, and vote PDFs, in this task's decision file. Then a `wv_legislature` adapter that diffs the all-bills list and reads each changed bill's history.
- **Freshness target:** 15 minutes in session.
- **Done when:** an action reaches `core.bill_events` within 15 minutes, or the decision file shows why the source cannot be used; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-150 Puerto Rico fast adapter
- **Spec:** 2, 5 (freshness targets); decision 0149 (PR row); decision 0151
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** a `pr_sutra` adapter: `/medidas?fecha_evento_desde=…&fecha_evento_hasta=…` (today, 50 per page) every 5 minutes as the event-date change list, then each named measure's page; probe the next SUTRA measure ids for new filings; a table that maps the Spanish actions to Kestrel's action kinds. Bill PDFs under `/SutraFiles/` are disallowed, so versions are listed, not fetched.
- **Freshness target:** 15 minutes in session.
- **Done when:** a new measure or a posted event reaches `core.bill_events` within 15 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-27):** built on recorded fixtures (decision 0243). Still needs a live run: a 15-minute check in session, SUTRA's posting lag, a veto's wording, the duplicate actions against Open States, and the owner's word on the cron line.

### [x] K-151 US Senate floor actions
- **Spec:** 2, 5 (freshness targets); decision 0151 (US Senate row)
- **Depends on:** K-105, K-106; the owner's approval of the decision 0149 order
- **Build:** a `us-senate-floor` adapter on the LIS daily floor activity XML at its new path, `senate.gov/legislative/LIS/floor_activity/<MM_DD_YYYY>_Senate_Floor.xml` (listed in `all-floor-activity`), with a conditional GET each morning from 8:30 AM ET until the day's file appears; it writes Senate floor actions and applies K-106's deduplication rule against BILLSTATUS. A second part, the Periodical Press Gallery log (`periodicalpress.senate.gov/wp-json/wp/v2/posts`, `modified_gmt`) as a 5-minute hint, is built only after the owner approves alerting on text that is not the official record (decision 0151, section 2).
- **Freshness target:** 1 day (official floor actions) in session; 5 minutes (press gallery hints) in session.
- **Done when:** a Senate floor action in the LIS file reaches `core.bill_events` within 30 minutes of the file's first posting, and the same action arriving later from BILLSTATUS writes no second event; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-26):** the press gallery hint part is built (decision 0152); the owner approved it. Its cron line is in the crontab, commented out until the owner turns it on.
- **Status (2026-11-27):** the LIS part is built (decision 0244). LIS results are hints in `core.early_actions` that name the Senate floor activity file, settled by BILLSTATUS like the House Clerk's; they also settle the press gallery's hints. Its cron line is in the crontab, commented out until the owner turns it on. The 30-minute timing still needs a live run on the worker.

### [x] K-152 Oklahoma House floor votes
- **Spec:** 2, 5 (freshness targets); decision 0151 (OK row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `ok_okhouse` adapter on `former.okhouse.gov` (no robots.txt): `/Legislation/ShowVotes.aspx` every 5 minutes as the change list, then each new roll call's text file under `/<NN>LEG/` (confirm the path first) for member positions, with a vote-sum check; each row's action text gives House floor passage or failure. Check whether `oksenate.gov` floor vote pages are allowed and add them if so. Never fetch `oklegislature.gov` (disallowed).
- **Freshness target:** 5 minutes (House floor votes) in session.
- **Done when:** a House floor roll call in `ShowVotes.aspx` is stored within 5 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-27):** built (decision 0178). The `ok_okhouse` adapter reads the vote list every 5 minutes and each new roll call from `/60LEG/OKH<rcs>.TXT` (not `/61LEG/`), checks that it adds up, and outranks Open States for House roll calls. The `oksenate.gov` vote pages sit behind a JavaScript bot challenge, so the Senate is not added. The cron line is commented out. Not done: the live 5-minute check, which waits for the 61st Legislature (2027-02-01), and adding its Speaker to `SPEAKERS`.

### [x] K-153 Rhode Island votes and text versions
- **Spec:** 2, 5 (freshness targets); decision 0151 (RI row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `ri_votes` adapter: the `votes.rilegislature.gov/Votes/House` and `/Votes/Senate` lists every 5 minutes, then each new day's roll calls; the `webserver.rilegislature.gov/BillText26/` House and Senate text indexes, diffed for new versions. Never fetch `status.rilegislature.gov` (disallowed).
- **Freshness target:** 15 minutes in session.
- **Done when:** a floor roll call is stored, and a new text version listed, within 15 minutes; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-27):** built (decision 0187): the `ri_rilegislature` adapter writes floor roll calls (taking over Open States' copies) and new text versions (which Open States then does not add twice), and its tests pass on recorded fixtures. Its cron line is commented out until the owner turns it on. Not done: the live check of posting lag, which waits for the 2027 session in January.

### [x] K-154 Illinois intraday last actions
- **Spec:** 2, 5 (freshness targets); decision 0151 (IL row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `il_ilga` adapter: the current weekday's `/documents/reports/static/Bill Synopsis-All Introduced Bills-with Last Action-<Weekday>.pdf` by conditional GET at most every 15 minutes (the robots.txt comment asks bots to prefer `ftp.ilga.gov`; record that choice in this task's decision), diffed into a change list; each changed bill's status page at the 10-second `Crawl-delay`; the nightly `ftp.ilga.gov` BillStatus XML as the full check. Record how often the PDF is rebuilt in session.
- **Freshness target:** 2 hours in session.
- **Done when:** a last action in a rebuilt report PDF reaches `core.bill_events` within 30 minutes of the PDF's `Last-Modified`; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [x] K-155 Idaho status list
- **Spec:** 2, 5 (freshness targets); decision 0151 (ID row)
- **Depends on:** K-105; the owner's approval of the decision 0149 order
- **Build:** an `id_legislature` adapter: the session's status list page (or Bill Center) every 15 minutes, diffed on each measure's status, then each changed bill page (roll calls inline). Statuses change when the day's journals post, so the gain over Open States is hours, not minutes.
- **Freshness target:** 15 minutes after the journal posts, in session.
- **Done when:** a status change on the list page reaches `core.bill_events` within 15 minutes of the page's update; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).
- **Status (2026-11-27):** built (decision 0245). The `id-legislature` adapter reads the status list every 15 minutes, hashes only its measure table, and reads each measure whose status changed (plus 2 in rotation). Fixtures from the 2026 session; the live check of journal timing, the Open States action text match and the cron line wait for the 2027 session and the owner's word.

### [x] K-156 Vermont milestones
- **Spec:** 2, 5 (freshness targets); decision 0151 (VT row)
- **Depends on:** K-105, K-37; the owner's approval of the decision 0149 order
- **Build:** first check whether `/bill/passed/`, `/bill/released/` and `/bill/bills-in-out-committee/` render on the server (not from a disallowed loader), and record it. If they do: a `vt_legislature` extension that polls those lists at the 30-second `Crawl-delay` and reads `committee/loadHistoryByBill` for each bill they add. If they don't, close the task with that note.
- **Freshness target:** 30 minutes (milestones) in session.
- **Done when:** a bill newly listed as passed or released reaches `core.bill_events` within 30 minutes, or this task's decision shows why the lists cannot be used; and `make check` and `make test` pass; the parser, idempotency, change-detection and backfill-silence tests pass on fixtures recorded once from the real source; a first run writes no events or deliveries; `ingest.freshness_targets` and spec section 5 carry the target; the cron line is in `infra/cron/crontab` but not deployed without the owner's word (decision 0149, section 1).

### [ ] K-157 Official email alerts
- **Spec:** 2, 5 (freshness targets); decision 0151 (email alerts)
- **Depends on:** K-105; the owner's choice of which alert accounts to create
- **Build:** an inbound-email adapter for the legislatures' own alert services: each message is stored raw, parsed into bill and action, and treated as a change hint that triggers that state's adapter or its Open States run. Candidates (decision 0151): KY Bill Watch, CT CGA Bill Tracking, DE Notification Service, NJ bill subscriptions, AZ Bill Status Inquiry, RI Bill Tracker, OK LENS, Utah tracking. The owner creates and holds every account; no code signs up for anything. Measure each service's delay in session before relying on it.
- **Done when:** alerts from at least one owner-created account are stored and parsed into change hints, and this task's decision records each service's measured delay; and `make check` and `make test` pass on recorded fixture messages.
