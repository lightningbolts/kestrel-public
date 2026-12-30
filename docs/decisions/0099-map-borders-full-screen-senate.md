# 0099 Map borders toggle, full screen, and a U.S. Senate mode

## Context

Readers asked to hide the outlines on the national map, to view the map larger than its frame, and to see the U.S. Senate next to the state legislatures and the House districts. The Senate has no districts: each state elects two senators, stored as `core.person_roles` rows on `us-upper` with no district and a seat label such as "WA, Class 1".

## Decision

- A "Hide borders" button removes the outlines between shapes and the cased state borders. On a district layer a thin state line stays, so the reader can still find each state. Hover and selection outlines stay. The setting is not saved in the page's query.
- A "Full screen" button pins the whole map block (controls, map, search) over the page and also asks for the browser's own full screen. Where the browser refuses or has none (iPhone Safari, embedded views), the pinned block still fills the window, and Escape or the button leaves it.
- The States view gains a "U.S. Senate" mode. A state is drawn in its senators' party when both share one, hatched when they differ (an independent with a Democrat counts as different), and left unshaded until both seats are loaded. The side panel lists both senators with their seat class, linked to their profiles, with the source and as-of time of their records.
- The national loader reads the serving senators straight from `core.person_roles` (about 100 rows on an indexed chamber) instead of a precomputed panel. That read is light, so rule 25 holds without a new table or job.

## Consequence

The Senate mode updates as soon as the Congress people import writes a new senator, without waiting for the hourly dashboard job. If the read grows (for example, to add Senate scores), it should move into `ml.dashboard_figures` like the other modes.
