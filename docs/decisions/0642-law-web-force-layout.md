# 0642 The law web is a force layout that loads parts on demand

## Context

The owner asked for the statutes web to work like a note-graph web: zoom, pan and drag with the mouse and by touch, and a click on a part that opens it in more detail. The old web was a fixed radial drawing of the parts the page already had, so a click could not go deeper than the page's own tree, and it had no zoom or pan.

## Decision

- The web runs a small force layout in the browser (`lib/statutes/webSim.ts`), written by hand instead of adding d3, so no new dependency. It cools and stops, and honors reduced motion by settling before the first paint.
- A click on a part fetches its parts from a public, cached route, `/api/statutes/[state]/children`, for the session the page shows. The route reads published statute rows only; it is public because the statute pages are.
- The web shows at most a cap of parts; the part opened last keeps its parts first.
- Tree mode keeps the tidy radial drawing, with the same zoom and pan.

## Consequence

A reader can open the United States Code title by title, chapter by chapter, down to sections, from one page. Each open is one cached request.
