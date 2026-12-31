# Kestrel

**Open-core U.S. government, law, and public-records intelligence platform** — built by [Click Platforms LLC](https://kestrel.joinclick.co).

Kestrel ingests, normalizes, cross-links, and publishes official public records across **all 50 U.S. states, Washington, D.C., Puerto Rico, and the federal government**—built exclusively on free official feeds, bulk files, and open-source scrapers with zero paid data dependencies.

---

## What Kestrel Covers

Kestrel is more than a bill tracker. It connects the full lifecycle of lawmaking, regulation, executive action, and public influence in one relational model:

- **Legislation & Floor Activity**
  - Bills, substitute/engrossed versions, full-text extraction (including OCR fallback), section parsing, and version-to-version diffs
  - Deterministic cross-source bill identity and action deduplication (e.g., `ESSB 5001` and `SB 5001` resolve to one bill per biennium)
  - Roll-call votes with normalized `Aye`/`Nay` tallies, party-break detection, close-vote detection, and committee rosters
  - Hearing calendars, agendas, and upcoming deadlines
- **Codified Law (Statutes & U.S. Code)**
  - Structured readers for 44 state statutory codes, Washington, D.C., and the U.S. Code
  - Cross-links between pending bills and the statutory sections they amend, plus cross-state law comparison
- **Administrative Rulemaking & Executive Orders**
  - Federal and state agency rulemaking filings, stages, effective dates, and active public-comment deadlines
  - Federal and state executive orders linked to issuing officials and related policy areas
- **Fiscal Notes, Testimony & Lobbying**
  - Fiscal notes and budget impact rollups
  - Public testimony records (organizations tracked by name; individuals aggregated as counts only to respect public-records privacy laws)
  - Federal (LDA) and state lobbying disclosures, organizations, lobbyists, and bill-to-lobbyist connections
- **People, Districts & Civic Tools**
  - Legislators, voting records, committee memberships, sponsorships, and district maps (PostGIS + vector tiles)
  - Address-to-representative lookup (`/reps`), public dashboards, connection graphs, and live ingestion health monitoring (`/health`)

---

## Architecture

| Path | Stack | Role |
| --- | --- | --- |
| `apps/web` | TypeScript, Next.js (Cloudflare Workers via OpenNext) | Public web application, search, dashboards, maps, and public API routes (read-only access to `core`/`ml`) |
| `services/ingest` | Python 3.12 (`uv`), `pg8000`, `pydantic` | Official-source adapters, raw-payload archiver, deterministic normalizer, statute/rule/order/lobbying/fiscal pipelines, text/PDF extraction, and job runner |
| `services/ml` | Python 3.12 (`uv`) | Precomputed analytics, dashboard rollups, and similarity/topic pipelines |
| `packages/schema` | PostgreSQL 17, Alembic, PostGIS, `pgvector`, `pg_trgm`, `pg_partman` | Canonical `core`, `ingest`, `ml`, and `os` schemas and migrations |
| `infra` | Docker Compose | Local Postgres 17 cluster and isolated Open States scraper image (`infra/openstates/`) |
| `apps/e2e` | TypeScript, Playwright | End-to-end browser verification against production builds |

### Core Engineering Principles

1. **Free public data only** — Official public feeds, bulk archives, free APIs, and open-source scrapers; zero proprietary data vendors.
2. **Archive raw payloads first** — Every fetch stores the raw payload and SHA-256 before parsing so a parser fix never requires re-crawling.
3. **Strict schema boundaries** — One writer per database schema; the web role has read-only access to `core` and `ml`.
4. **No mock data outside tests** — Every public panel displays its source and as-of timestamp, and links back to the underlying records.
5. **GPL isolation** — Open States scrapers run in a separate container (`infra/openstates/`) and write only to `os`; no Kestrel package imports Open States code.
6. **Extension seams for open-core** — Optional workspace integrations attach cleanly through `services/ingest/src/kestrel_ingest/hooks.py` (Python entry points) and `apps/web/lib/workspace-slots/`.

---

## Open-Core Model

This repository (`kestrel-public`) contains the complete open-source platform: all ingest adapters, pipelines, schemas, and the public web application.

Commercial multi-user workspace features—shared watchlists, alert delivery, amendment drafting, client portals, AI assistant/insights, and Stripe billing—live in Click Platforms LLC's private downstream (`kestrel-cloud`) built on top of this repository's hook and slot seams.

---

## Quick Start

**Prerequisites:** Docker, Node.js 22+, and [uv](https://docs.astral.sh/uv/). (`pnpm` runs automatically via `npx` if not installed globally.)

```bash
make setup     # install Node and Python dependencies
make db-up     # start local Postgres 17 (PostGIS, pgvector, pg_partman)
make migrate   # apply Alembic migrations (core, ingest, ml, os)
make check     # lint, type checks, license scan, file-size & migration checks
make test      # Python + web unit/integration tests
```

Useful maintenance targets:

```bash
make clean-test-dbs  # drop scratch databases left by interrupted test runs (DRY_RUN=1 lists them)
make prune-worktrees # remove local git worktrees whose PRs merged
```

---

## Documentation

- [AGENTS.md](AGENTS.md) — Architecture rules, hard invariants, testing requirements, and coding conventions for contributors and coding agents.
- [CONTRIBUTING.md](CONTRIBUTING.md) — Pull request checklist and development workflow.
- [SECURITY.md](SECURITY.md) — Responsible vulnerability disclosure.
- [docs/spec/](docs/spec/) — Technical and design specifications.
- [docs/decisions/](docs/decisions/) — Architecture Decision Records (ADRs).

---

## License & CLA

- **License:** [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE). You are free to inspect, self-host, modify, and contribute; if you run a modified version as a network service, you must make your modified source code available under AGPL-3.0.
- **Contributions:** Pull requests are welcome! External contributors agree to the [Contributor License Agreement](CLA.md) so Click Platforms LLC can distribute contributions under both AGPL-3.0 and commercial licenses.
