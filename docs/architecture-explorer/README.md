# Kestrel architecture explorer

An interactive, offline page for explaining Kestrel's architecture, for example in an interview or onboarding session. It covers the same ground as [`../TECHNICAL_DEEP_DIVE.md`](../TECHNICAL_DEEP_DIVE.md), with diagrams you can click and simulators you can step through:

| Section | What it shows |
| --- | --- |
| High-level architecture | Clickable map of every component; buttons light up one flow (ingest, public read, workspace, alerts, AI, reports) |
| End-to-end | A 16-step sequence: a Washington committee passes a bill, and a lobbyist gets an email and a fresh page |
| Database | One Postgres, six schemas, 198 tables, and who uses them |
| Worker server | cron, flock, slot lanes, and the hour of a poller; a slot simulator |
| Scheduling | The crontab by group, the two tiers of sources per state, session-aware pacing |
| Ingestion | The adapter contract and pipeline; a live SHA-256 change-detection and event-dedupe demo |
| Job queue | The state machine and a simulator for `SKIP LOCKED`, leases, backoff, and attempt fencing |
| Downstream | Alerts, the text pipeline, ML rollups, reports |
| Web app | The request lifecycle, a workspace write under RLS, and a pooled-connection leak demo |
| Trade-offs, Q&A, numbers | Talking points for the interview |

Each section has speaker notes; turn them off in the side menu before sharing your screen.

## Run it

From the repo root:

```sh
corepack pnpm install
corepack pnpm --filter @kestrel/architecture-explorer dev      # live reload
corepack pnpm --filter @kestrel/architecture-explorer build    # writes dist/index.html
```

`build` produces one self-contained `dist/index.html` (about 120 KB, no network calls). You can open it directly from disk. `dist/` is not committed.

A built copy is committed as [`kestrel-architecture.html`](kestrel-architecture.html), so you can download it and open it without building. It is generated: after changing anything in `src/`, run `corepack pnpm --filter @kestrel/architecture-explorer snapshot` and commit the updated file with your change.

## How it is built

- Preact and TypeScript, built with Vite; `vite-plugin-singlefile` inlines the script and styles.
- Diagrams are hand-placed SVG (`src/components/Graph.tsx`, `src/components/SeqPlayer.tsx`), with node and edge data in each section file.
- The figures come from `docs/TECHNICAL_DEEP_DIVE.md`. Update both when the system changes.
