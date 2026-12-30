# 0345 No plain values from client modules

## Context

On 2026-11-29 the workspace Dashboard failed for every user. `components/InsightAttention.tsx`, a server component, imported `DISTRICT_MAP_MODES` from `components/map/WorkspaceDistrictMap.tsx`, which starts with "use client". React Server Components give the server a client reference for every export of a client module, so the array was not an array and `.map` threw. Type checks and unit tests passed, because both see the real module. Two more imports had the same shape: `THEME_SCRIPT` in the root layout, and `positionLabel` in the bills drill-down.

## Decision

A server module imports only components (PascalCase names) and types from a "use client" module. Constants, helpers, and copy that both sides need live in a plain module, usually under `apps/web/lib/`, and both sides import that. `apps/web/test/k270-client-boundary.test.ts` fails on any other value import or re-export (K-270).

## Consequence

A shared constant gets its own small file, such as `lib/map/district-modes.ts` or `lib/theme.ts`. The test reads only named imports, so a client module's default export still counts as a component.
