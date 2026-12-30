# 0462 The home hero, a shaded tile map, and source lines as lists

- Date: 2026-12-03
- Task: K-404. Changes decision 0449 point 1 ("the tiles still mean loaded, not a count") and
  point 3 (the tile map shaded by bill actions, not built then). Keeps decisions 0125 (the home
  tile map), 0058 (folded lists), 0114 (source times in the legislature's zone), and 0393 (each
  tile cites its newest bill feed read).

## Context

The owner saw on production (2026-12-03) that:

- a source line that cites several sources printed them all as one run-on paragraph of "As of
  ..., from ...; As of ..." clauses, dozens long on the home lists;
- opening "Show all 43 sources" under the tile map moved the hero text on the left, because the
  hero's grid centred both columns;
- every loaded state on the tile map was the same pale square, so the map looked empty;
- the map's caption named only the newest source ("from the Ohio Legislature's website"), so the
  national map seemed to be about Ohio;
- New Hampshire showed as not loaded though `nh-gencourt` runs.

## Decision

1. **A source line with several sources is a list.** `SourceLine` names each source once with
   its newest read, newest first. One source stays one sentence ("As of <time>, from <source>.").
   Several are a list, one per line, the source first and then its time ("Open States, as of Dec
   1, 2026, 2:52 PM PST", the words of the sentence in the other order). The first three show,
   and the rest fold under `More` as "Show all N sources", where N counts every source. Four
   sources all show, since folding one would hide less than the fold's own line takes. The list
   keeps the source line's size and color (`.source.source-list`).
2. **The hero's columns align to the top.** `.home-top-grid` changes from `align-items: center`
   to `start`. Opening the fold then grows the row downward and moves nothing above it. The other
   way, holding the opened list out of the row's height (a fixed height, or a list over the
   page), would cap or cover the list and break design spec section 10's rule that an opened
   control pushes nothing and covers nothing it should not. Top alignment needs no fixed size.
3. **Loaded tiles are shaded by a figure.** The figure is one `legislatures()` already returns:
   bills with an action in the last seven days (`acted_7d`) when the summary job counted it for
   any state shown, else bills introduced this session. The legend gives the dashboards map's own
   words for that figure, so it says which one it is. The states fall into quartile steps
   (`quartileBins`, as in the dashboards map's bill activity mode). Each step is a navy tint
   mixed from tokens (`--navy` at 15, 30, 45, and 80% over `--sunk`). Red and blue are not
   used. The map's own `--s1` to `--s4` scale was not used, because its middle steps cannot hold
   a 4.5 to 1 label in both themes with any text token (3.7 to 1 at best). The mixed tints hold
   at least 4.6 to 1: ink on the first three, the page color on the last. The legend lists each
   step's range. Each tile's accessible name and title read "<State>: <n> <figure words>". A
   loaded state the job has no figure for keeps the neutral fill and its name alone. A state
   with nothing loaded stays an outline. No query changed.
4. **The map's caption covers the map.** With more than one source, the caption is the span of
   read times, oldest to newest ("As of <oldest> to <newest>, from N sources."), and every
   source folds under "Show all N sources", newest first. It never names one legislature's
   source alone. With one source, it stays that source's sentence.

## Consequence

- Panels that cite several sources are taller by one line per shown source, and the fold keeps
  long lists short.
- The span sentence and the list order ("<source>, as of <time>") are new wording built from the
  existing source phrase. Neon may replace them.
- New Hampshire is not loaded because of data, not the map. Its bills are keyed to the
  `2025-2026` term (decision 0389). `nh-gencourt` creates that session with no start date and
  leaves the dates to the Open States runner (decision 0107). The dashboard job's
  `figure_session` (`services/ml/src/kestrel_ml/dashboards/figures.py`) skips sessions with no
  start date, so it writes no `introduced` figure for New Hampshire, and `isLoaded` reads the
  state as not loaded. `CURRENT_SESSION` in `refresh.py` treats an undated `2025-2026` as
  starting on 1 January 2025, so the two session pickers disagree. This is not confirmed against
  production data. The fix belongs in the dashboard job or the adapter, outside this task.
