# 0265 Coverage grid: every jurisdiction measured each night, every gap explained

Date: 2026-11-27

Task: K-175. Builds on decisions 0052 (say it once), 0263 (voting seats), 0264 (committees everywhere), 0266 (the session a figure describes), and 0267 (casts linked by name).

## Context

The dashboards, the national map, and the district maps cover 53 legislatures (50 states, D.C., Puerto Rico, Congress). Tests and spot checks grew up around Washington. A state whose casts stopped linking to members, or whose text never loaded, showed an empty panel that nobody noticed, the StatePulse failure Kestrel must not repeat (AGENTS.md section 1). The spec asks for a health page per adapter (section 12, Operations) but says nothing about per-jurisdiction data completeness.

## Decision

1. **A source capability registry** (`services/ingest/src/kestrel_ingest/coverage/capabilities.py`). Each source (every fast adapter, the Open States scrapers, the bulk loaders) lists the capabilities it provides: bills, versions, text, actions, sponsors, roll calls, member casts, committees, committee members, members, seat totals, district shapes. A capability no source provides for a jurisdiction is accepted only with a written reason (for example robots.txt blocks Colorado's version downloads; Puerto Rico has no fixed seat count). A test fails on any capability with neither a source nor a reason, and on any fast adapter missing from the registry.

2. **A precomputed grid, `ingest.coverage`** (Alembic `k175_coverage`), one row per jurisdiction x chamber x measure x item: value, expected, status (`ok`, `gap`, `missing`), reason, previous value, measured_at. `ingest.coverage_incidents` holds the open and closed alerts. They carry the same grants as the other `ingest` tables; the web role may read the grid for the K-176 page (rule 25: no page computes coverage on request).

3. **Measures and their floors** (`coverage/measures.py`, SQL in `measures.sql`). All counts are over the session each dashboard counts (the `session_id` on its summary panel), so the grid measures what a reader sees:
   - share of versions with text (90%), of bills with an action (99%), of prime sponsors linked to a member or committee (90%), of floor casts linked to a member (95%), of active committees with members (90%);
   - at least one bill, roll call, and committee;
   - voting members sitting (`core.person_roles.voting`, decision 0263; delegates are counted apart), and seats in the districts in effect, equal to `core.chambers.seats`;
   - at most 14 days since the last action and 21 since the last floor vote, while the legislature is in session;
   - every dashboard panel, national map mode, and district map score has figures, or a reason the dashboard job wrote (`facts.reasons`). The lists are the dashboard job's and the map's own registries; a test fails when they drift.

   - A blank district map score carries the dashboard job's reason code (decision 0266). A code about the legislature itself (nonpartisan, no Democrat or Republican, no party majority, no cosponsored bills) is an accepted gap. A code about missing data (no bills, no roll calls, no casts, casts or sponsors unlinked) follows that data's cell; when that cell is fine, the two disagree and the score alerts.

4. **Status.** A cell at or above its floor is `ok`. A short cell is a `gap` when it has a reason: the capability registry's, the session rule's (out of session the staleness measures do not apply), the dashboard job's stated reason, or "Follows X" when the cell it depends on (casts on roll calls, text on bills, a panel on the data under it) is already short. Otherwise it is `missing`. "Follows" keeps one break from raising a dozen alerts.

5. **Alerts.** The nightly job (`python -m kestrel_ingest.coverage`, cron 11:53 UTC, after the 11:41 dashboard recount) opens an incident when a cell turns `missing`, or when its value falls from the last run (a drop alerts even on an accepted gap: text that was there and vanished is news). It sends one digest per health channel through the existing health alert path (`kestrel_ingest.health.notify`; test mode and fake channels locally), and one recovery notice when incidents close. A rerun the same day sends nothing new.

6. **Tests over every jurisdiction.** A fixture (`services/ingest/tests/fixtures/k175`) builds a healthy legislature for each of the 53 seeded jurisdictions. The pytest suite runs the real dashboard job on it and checks that the grid has no gap without a reason, and that each break alerts once and recovers. The vitest suite renders every dashboard, district map (each overlay and score), national map mode, and one figure page per panel and measure from it, and fails on a blank panel, NaN, `undefined`, Infinity, or a seat total that disagrees with `core.chambers.seats`.

7. **The production audit** runs read-only: `--audit-sql DAY` prints the measure query, which the Supabase SQL tool runs; `--from-json` prints the grid from its rows. The 2026-11-27 audit is in `docs/reviews/k175-coverage-2026-11-27.md`.

## Consequence

- A new panel, map mode, or score cannot ship without a coverage cell and a rendering test for all 53 jurisdictions.
- A new source must declare its capabilities; a missing one needs a reason in the same pull request.
- The first audit found 352 gaps with no reason (text not loaded, committees and their members outside a few states before the K-171 import runs, cast linking at 0% in several states before the K-172 relink runs, Arizona's House districts counting 30 seats against 60). K-171 to K-174 address most of these; the rest are follow-up work, each visible each night until fixed or explained.
- K-176 builds the public Coverage page from `ingest.coverage` and spot checks against official sources.
