# AGENTS.md

Instructions for any coding agent (Claude Code, Codex, opencode, Cursor, Gemini, or others) and for any person who works in this repo. Read this file in full before you change anything.

## 1. What Kestrel is

Kestrel tracks state legislatures and Congress for lobby firms, advocacy groups, and campaigns. The public site is free. Paid workspaces add shared lists, alerts, dashboards, amendment drafting, and client reports.

Kestrel is owned by Click Platforms LLC. It succeeds StatePulse, and it must not repeat the StatePulse mistakes: a dependency on keyed APIs, a timestamp bug that sent false alerts, and mock data on live pages.

## 2. Sources of truth

| Order | Source | Use |
| --- | --- | --- |
| 1 | `docs/spec/technical-spec.md` | Pipeline, rules, acceptance tests. Section numbers in this file refer to it. |
| 2 | `packages/schema/schema.sql` | Every table, column, key, index, policy, and grant. Spec section 4 summarizes it. |
| 3 | `docs/spec/design-spec.md` | Every screen, color, and label. |
| 4 | `docs/decisions/` | Decisions made after the spec, one file each. |
| 5 | This file | How to work in the repo. |
| 6 | `docs/TASKS.md` and `docs/tasks/` | What to build next, and how to know it is done. |

- When two sources conflict, the higher one wins.
- When the spec is silent or unclear, stop and ask. Do not invent a rule.
- When you make a decision the spec does not cover, write it in `docs/decisions/NNNN-short-title.md` (context, decision, consequence) in the same pull request. Take the number `make decision-number` prints; `make check` fails on a number already used (`docs/decisions/0156-unique-decision-numbers.md`).

## 3. Repo map

| Path | Language | Contents | Writes to |
| --- | --- | --- | --- |
| `apps/web` | TypeScript, Next.js on Cloudflare Workers | Public site and workspace app | `app` schema only |
| `apps/e2e` | TypeScript, Playwright | The main user journeys, run in Chrome against a production build | Its own scratch database |
| `services/ingest` | Python 3.12, `uv` | Adapters, normalizer, job runner, dispatcher, report jobs | `ingest`, `core` |
| `services/ml` | Python 3.12, `uv` | Deferred until after the pilot (section 9) | `ml` |
| `packages/schema` | SQL, generated TypeScript types | Alembic migrations for `core`, `ingest`, `ml` | Migrations only |
| `infra` | YAML | Docker Compose for the worker server, the scraper image, cron | Nothing at run time |
| `docs` | Markdown | Specs, decisions, tasks | Nothing |

The Open States scrapers run from their own container image in `infra/openstates/`, and they write only to the `os` schema.

## 4. Commands

Run these from the repo root. Each one must pass before you open a pull request.

| Command | Does |
| --- | --- |
| `make setup` | Installs Node and Python dependencies |
| `make db-up` | Starts a local Postgres 17 (the Supabase version) with PostGIS, `pgvector`, `pg_trgm`, `btree_gin`, `btree_gist`, `citext`, and `pg_partman` |
| `make migrate` | Applies Alembic and Drizzle migrations to the local database |
| `make check` | Runs lint, type checks, the license scan, the file-size check, the `set_config` check, the migration chain check, and the task file check |
| `make test` | Runs every test in section 12 and section 19, then the user journeys |
| `make journeys` | Runs only the user journeys in `apps/e2e` (Playwright) |

If a command does not exist yet, your task is probably to create it. Check `docs/TASKS.md` and `docs/tasks/` (`make tasks` lists both).

## 5. Hard rules

CI enforces every rule here that a machine can check. Never weaken a check to make a pull request pass.

### Data

1. **Free data only.** Kestrel never pays for data. Every source is a bulk file, an open-source scraper on our own server, an official public feed, or a free API. A free API may need a key from any issuer (a legislature or a third party) when the key costs nothing, our volume needs no paid tier, and the terms allow our use, including showing the data on a public site. Store each key only as a GitHub Actions secret in the `production` environment, never in the repo, and skip a source whose key is missing or refused instead of failing it, so the product keeps working and keeps its stored history without that source (`docs/decisions/0045-legislature-issued-keys.md`, `docs/decisions/0369-free-sources-and-keys-preapproved.md`). Any free source is approved in advance, with no need to ask, when its terms, its `robots.txt`, and the law allow our use, and it honors rules 11 to 14. Ask only for a source that costs money, or one whose terms or the law forbid our use (`docs/decisions/0092-free-vote-sources-preapproved.md`, decision 0369).
2. **One writer per schema.** Only the Open States runner writes `os`. Only the normalizer writes `core` and `core.bill_events`. Only the web app writes `app`. Only ML jobs write `ml`. The web app's database role has no write access to `core` or `ml`.
3. **Store raw payloads first.** Every fetch writes the payload to R2 and one `ingest.raw_objects` row (URL, fetch time, SHA-256) before any parsing. A parser bug must never force a new crawl.
4. **`changed_at` moves only when `content_hash` changes.** A fetch that finds no change writes nothing except the run log.
5. **Backfill runs write no events and no deliveries.** Alerts never fire on history.
6. **Bill identity.** The bill key is jurisdiction, two-year session, chamber, and base number. Washington prefixes (S, E, 2S, ESSB, and so on) are version labels, not parts of the key. ESSB 5001 and SB 5001 are one bill. HB 1000 of 2025 and HB 1000 of 2027 are two bills.
7. **Dates.** Store a legislative date as `date` in the jurisdiction's own time zone. Store only fetch and detection times as `timestamptz`.
8. **Action identity.** `action_hash` is SHA-256 of `acted_at`, `chamber`, and the description in lower case with spaces collapsed. The source's ordinal stays out of the hash.
9. **Votes say Aye and Nay.** Map yea, yes, and Y to aye during normalization. A committee report signature is stored as a signature, never as an aye or a nay (section 15).
10. **No mock data outside tests.** No route or component may return data marked `source: 'mock'`. A page with no data says so.
11. **Individuals are counts.** Testimony records store organizations by name and individuals as counts only. No table may hold an individual's name from a testimony record (RCW 42.56.070).

### Sources

12. Respect each site's `robots.txt`. Default to 1 request per second per host.
13. Send the User-Agent `Kestrel/<version> (+https://<domain>/bot; <contact email>)`.
14. Every adapter ships with recorded fixtures from the real source and a test that parses them. Record fixtures once, then never call the live source in a test.

### Security

15. **Row-level security.** Every `app` table that holds workspace data has `workspace_id` and a policy that checks `app.memberships`. A new `app` table without row-level security policies fails CI. No login role may own a table, because the policy helpers run as the owner. Set the user with `set_config('app.user_id', <id>, true)` inside a transaction. A session-level `set_config` call is a CI failure, because Hyperdrive reuses connections.
16. **Two checks, not one.** App code also filters by `workspace_id` from the session through the one shared helper in `apps/web/lib/db`. Never write a raw query around it.
17. **Auth by default.** Every route requires a session and a rate limit. A public route opts out through the `public()` wrapper, and CI lists every public route in the pull request.
18. **Language model routes** require a signed-in user and a per-user daily limit. Comparing the law on a topic has a weekly limit by plan instead (`docs/decisions/0969-weekly-comparisons-by-plan.md`).
19. **The audit log is append-only.** The web app's role may insert into `app.audit_log` and may not update or delete rows.
20. **Stripe webhooks are the only writer of a workspace's plan.** Webhook handlers must be idempotent.
21. **No secrets in the repo.** The repo holds only `.env.example`. CI fails on any committed file over 1 MB.

### Code boundaries

22. **GPL boundary.** No Kestrel package imports Open States code. The normalizer reads `os` through SQL only. The license scan fails on a GPL package in any lockfile outside `infra/openstates/`.
23. **Schema changes go through migrations.** Use Drizzle for `app` and Alembic for `core`, `ingest`, and `ml`. Nobody edits a database by hand. Every migration also updates `packages/schema/schema.sql`, and CI checks that a fresh database built from the migrations matches it. A new Alembic revision's id is `k<task>_<slug>` (for example `k158_task_status`, at most 32 characters), its files are `<id>.py` and `<id>.sql`, and its `down_revision` is the head of main; never take the next number. Never rename or edit a merged migration. CI fails unless the ids are unique and the history has one head (`docs/decisions/0153-conflict-proof-migrations-and-task-status.md`).
24. **Heavy work runs on the worker server.** PDF and DOCX reports, text extraction, and summaries run as jobs from `ingest.jobs`. A web request must stay well under the Workers CPU limit.
25. **Dashboards read precomputed tables.** No page runs a heavy query when a user opens it.
26. **Events go through `core.record_event()`.** Never insert into `core.bill_events` directly. The function writes the deduplication key first and skips a repeat.
27. **Closed value sets are `text` with a `CHECK` constraint.** Do not create enum types.

## 6. Tests that must always exist

| Test | Checks |
| --- | --- |
| Parser fixtures | Each adapter parses its stored fixtures into the expected snapshots |
| Idempotency | The same raw payload processed twice writes zero new events the second time |
| Change detection | A fixture pair (before and after) writes exactly the expected events |
| Backfill silence | A backfill run writes zero deliveries |
| Delivery uniqueness | One event matched by three rules for one user gives one delivery per channel |
| Auth sweep | Every non-public route returns 401 without a session |
| Pooled RLS | Two users' requests on one pooled connection: the second never sees the first user's rows |
| Workspace isolation | Direct SQL as a user in two workspaces returns no row from the wrong one |
| Client guest boundary | A client guest cannot read another client's bill, note, or draft |
| Bill identity | The identity cases in rule 6 resolve as stated |
| Date boundary | A Washington action at 11:30 PM Pacific stores the correct date |
| Vote sums | For every stored roll call, casts by position equal the reported counts |
| Webhook replay | A replayed Stripe event changes nothing |
| Schema tests | `packages/schema/tests/schema_test.sql` passes on a fresh database, both as a superuser and after `tests/owner_setup.sql` (a superuser skips row-level security and can hide bugs) |

Do not delete, skip, or loosen a test to make your change pass. If a test is wrong, say so in the pull request and fix the test in a separate commit with a reason.

## 7. How to work

1. Take one task from `docs/TASKS.md` or `docs/tasks/`. Do only that task. A new task is its own file, `docs/tasks/K-<number>.md` (`docs/tasks/README.md`); never add one to `docs/TASKS.md`.
2. Create a branch named `k-<task number>-<short-name>`, for example `k-04-wa-adapter`.
3. Read the spec sections the task names before you write code.
4. Write the tests first when the task has a "Done when" check that a test can express.
5. Run `make check` and `make test`.
6. Open a pull request with the template below. Never push to `main`.
7. Mark the task done in the same pull request: in its own file in `docs/tasks/`, or in place in `docs/TASKS.md` for a task already listed there.

### Pull request template

```
Task: K-NN <title>
Spec sections: <numbers>

What changed:
- ...

How I checked it:
- <command and result>

Decisions made (with file in docs/decisions/, if any):
- ...

Public routes added: <list or "none">
```

### Commits

Write each commit message in the imperative, under 72 characters, for example `Add Washington adapter fixtures`. Each commit should build and pass tests.

### Safety

- Never run a migration, a backfill, or a delete against the production database. Production changes go through CI only.
- Never send real email, Slack messages, or Stripe charges from local code. Use the test modes.
- Ask before you add a dependency that is over 1 MB, has a copyleft license, or needs a network call at run time.

## 8. Interface rules

Read `docs/spec/design-spec.md` before you build or change any screen. The short version:

- Party colors: blue for Democrats, red for Republicans, a neutral color for independents. Never use red or blue for any other meaning.
- Positions: navy for support (pro), amber for oppose (con).
- Labels say Aye and Nay, never Yes and No.
- Every panel shows its as-of time and its source. Every number links to the bills behind it.
- A chart with fewer than 20 bills behind it shows a table instead.
- Use plain words a lobbyist would use. Do not add decorative gradients, emoji, or filler copy.
- Every control, menu, tooltip, and picker is Kestrel's own component; never ship a stock browser one (decision 0863).
- Every list of options (menu, listbox, suggestions, chip row, segmented control) slides one highlight for the mouse and the keys: `lib/glide.ts`, `components/GlideGroup.tsx` for a row of chips, `components/SegThumb.tsx` for a segmented control. It opens with the `drop` keyframes and leaves through `lib/menuExit.ts` (decision 0902).
- A field that fetches as the reader types shows the shared searching state from `components/Searching.tsx`: the spinner in the field, shimmer rows on the first search, and the old results kept and dimmed (`aria-busy`) during a newer one. To pick a record, use `components/RecordPicker.tsx`.
- A filter form that loads its list again wraps the list in `components/ListPanel.tsx` with `pending`: the old rows dim in place, the spinner shows by the control that was used after 150 ms, and the new rows ease in (decision 0906).
- Rows line up, a match is bold (`.hit`), and rows are 44 px on touch. Nothing on the page shifts, and reduced motion gets no movement.
- `apps/web/test/k1031-options-check.test.ts` fails on a list or field that skips these. An exception needs a written reason in its one list.

## 9. Glossary

| Term | Meaning |
| --- | --- |
| Biennium | A two-year legislative session. Washington numbers bills per biennium, and a bill from the first year carries over to the second. |
| Cutoff | A date by which a bill must clear a stage, or it dies for the session. Stored in `core.session_cutoffs`. |
| Substitute bill | A committee's replacement text, marked S (SHB, SSB). A second substitute is 2S. |
| Engrossed | The bill text with floor amendments included, marked E (EHB, ESSB). |
| Fast adapter | Our own adapter for an official feed, faster than the Open States scraper for that state. Washington has one in v1. |
| CSI | Washington's Committee Sign-In system, the source of testimony records. |
| PDC | Washington's Public Disclosure Commission, the source of lobbying records. |
| OFM | Washington's Office of Financial Management, the source of fiscal notes. |
| RCW | The Revised Code of Washington, the current state law. |
| Event | One row in `core.bill_events`. Every alert comes from exactly one event. |
