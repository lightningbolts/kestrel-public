# 0061 Dashboards for every legislature and the national tile map

- Date: 2026-11-22
- Task: K-51

## Context
K-11 built two dashboards, Washington and Congress, from a hard-coded list in the job and the web app (decision 0016). It held the national map back until ten states were live. The all-states Open States backfill (K-44 and after) now loads one legislature after another, so the list has to follow the data. StatePulse showed every state on one map with several modes; Kestrel showed a list of two links.

Spec section 7 asks for the national map in MapLibre with nine state modes, built from tiles and figures in `ml.dashboard_figures` (K-27). That work needs a tile job and PMTiles in R2, which do not exist yet. The spec does not say:

- which legislatures get a dashboard, or what a dashboard shows before its data arrives;
- what to draw on the national map before K-27;
- how "Recent activity" and "Legislative pace" link to bills, since they count actions, not bills;
- which bills count toward the 20-bill rule for a rate.

## Decision

### Which legislatures
- **Every jurisdiction of kind `federal`, `state`, `district`, or `territory` gets a dashboard.** The job reads them from `core.jurisdictions` each run (`kestrel_ml.dashboards.refresh.legislatures`), so a newly loaded state appears at the next hourly run with no code change. `DASHBOARDS` is gone from both the job and the web app.
- **Panels follow the data.**
  - Congress always has the six K-11 panels.
  - A state has makeup, pace, topics, sponsors, and committees, and party unity only once floor roll calls of its current session are loaded.
  - A legislature with no session and no current members gets only its summary panel. Its page says plainly that Kestrel has not loaded it yet.
- **Every dashboard gains a summary panel ("This session")** at the top. It is one sentence of linked figures, and it is the national map's row for that legislature.
- **"This session" is the current numbering session** (`current_session`). For Open States states with a regular session per year, that is this year's session, and session pace compares it with the three regular sessions before it.
- **A standalone special session counts while it is open.** A special session with its own bill numbers (`bill_numbering`, no parent) is "this session" from its start date through its end date, then the dashboard returns to the regular session. A special session tied to a parent shares the parent's numbers and is never chosen, so Washington's specials stay inside the biennium.
- **As-of times are the legislature's own.** Open States logs each state as its own run under one adapter, so a panel's as-of time is the newest successful run of that adapter for the panel's jurisdiction. An adapter with no run for that jurisdiction falls back to its multi-jurisdiction runs.
- **A majority is of the seats filled when the seat total is unknown.** Open States rosters record no seat total, so the makeup panel then judges a majority against the members it counts.
- **Not current needs a freshness target.** Only legislatures with a row in `ingest.freshness_targets` get a lag, and today that covers Washington, Congress, and Oregon. Adding the six-hour Open States target for every state is a health-check change (it also opens incidents), left to its own task.

### The summary panel
The `summary` panel (new panel value) holds five figures per legislature. All are written in the same `ml.dashboard_figures` rows as K-11, so every number has a figure page:

| Measure | Value | Bills behind it |
| --- | --- | --- |
| `introduced` | Bills in the current session | Those bills |
| `enacted` | Of those, stage `enacted` | The enacted bills |
| `enactment_rate` | enacted ÷ introduced, in percent, one decimal | The enacted bills |
| `acted_7d` | Bills with an action dated in the last 7 days (the jurisdiction's own date) | Those bills |
| `actions_per_week` | Actions dated in the last 28 days ÷ 4 | The bills those actions are on |

- **Recent activity counts bills, not actions.** Spec section 7 says "actions in the last 7 days." A count of bills matches the list it links to, so the number and its list always agree, as in decision 0016. Legislative pace stays a count of actions per week, because a weekly rate is the point of that mode. Its figure page says it lists the bills those actions are on.
- **"Not current" comes from `ingest.adapter_health`.** At each refresh the job records, in the panel's facts, every source of the jurisdiction whose lag at the latest health check is above zero. This needed a new grant: `kestrel_ml` may select `ingest.adapter_health`.
- **The national map has no totals,** so the rule "count only states with a live source in the mode totals" has nothing to apply to yet. Totals would also need their own figures with bills behind them.

### The national map
- **A tile map until K-27.** It has one 44-unit square per state, D.C., and Puerto Rico on a 12 × 8 grid, placed roughly where each sits (`apps/web/lib/stateTiles.ts`). It is drawn as plain SVG on the server, needs no WebGL, and loads no third-party host. K-27 replaces it with the MapLibre map, and the table and figures stay.
- **Four of the nine modes:** Bill activity, Enactment rate, Recent activity, and Legislative pace. A segmented control picks the mode through `?mode=`. These four come from bills and actions alone. Time to passage, Bipartisan sponsorship, Topic trends, Legislators, and Representation stay with K-27.
- **Shading uses the ordered `--s1` to `--s4` scale.**
  - It has four equal steps from 0 to the largest shaded value: whole numbers for counts, and exact steps for a rate or a pace. The legend names each range.
  - Party colors are not used, since no mode is about party.
  - A state that is not current gets a dashed outline, and its table row says "Not current."
- **The 20-bill rule:** a state with fewer than 20 bills behind its figure stays unshaded, and its number stays in the table. For the enactment rate, the bills behind it are the session's bills (the rate's denominator), not only the bills enacted. A low rate over a large session is a real figure; a rate over 12 bills is not.
- **Every square links to its legislature's dashboard.** A state with no `core.jurisdictions` row is drawn as an empty, unlinked square, so the country keeps its shape.
- **The table is always there and covers every figure.**
  - It lists Congress first, then every state, D.C., and territory, with each figure as a link to its bills, the session, and the newest source with its as-of time.
  - It sorts by any column through `?sort=` and `?dir=`. A legislature without a figure sorts last either way.
  - A legislature with nothing loaded says "Not loaded yet."
- **One read per page.** The index reads the summary panels and their figures (without the bill arrays) in two indexed queries. The bill counts for the 20-bill rule come from each panel's `facts.billCounts`, which the job already writes (decision 0016). The new index `dashboard_panels_panel` serves the summary lookup.

### Schema
Alembic revision `0009`:

- adds `summary` to the `ml.dashboard_panels.panel` check;
- adds `enacted`, `enactment_rate`, `acted_7d`, and `actions_per_week` to the `ml.dashboard_figures.measure` check;
- adds the index above and the `ingest.adapter_health` grant.

`schema.sql` matches.

### The job
- **The job and its cron entry are unchanged:** hourly at 41 past, `python -m kestrel_ml.dashboards` (decision 0016). No new cron line.
- **Each legislature is replaced in its own transaction,** as before. The run time grows with the number of loaded legislatures. Each one adds a few indexed aggregate queries over its own bills, so 52 legislatures stay well inside the hour.

## Consequence
- A legislature's dashboard appears as soon as its first session or members load, and the national map and table fill in at the same refresh.
- The figure page names the legislature it belongs to (`legislature_name`), so its Back link no longer depends on a list in the code.
- The tests load a second seed, `services/ml/tests/fixtures/national_seed.sql`. It holds Oregon, an Open States state with yearly sessions and a source past its target, and Idaho, with nothing loaded. The job tests check the panels per legislature and every summary figure. The web tests check:
  - every summary figure links from the table in every mode;
  - the tiles link to their dashboards, and Oregon is dashed;
  - the 20-bill rule and the sort order;
  - the "not loaded yet" page.
