# 0489 The home map's activity legend steps by the active legislatures

- Date: 2026-12-03
- Task: K-431
- Builds on: decision 0098 (quartile steps), 0307 (district count quartiles), 0462 (the home tile
  map's figure, K-404), 0461 (idle legislatures), 0484 (legend labels, K-426, unchanged here)

## Context

The owner's screenshot of the home page's national map ("Bills with an action in the last seven
days", Congress plus the states), 2026-12-03: the legend read `0`, `1 to 5`, `6 to 1,534`. Almost
every active state fell in the last step.

The home tile map (`tileShades`, `components/OtherLegislatures.tsx`) stepped this count with
`quartileBins` over every state's value, zeros included. In December 33 of 52 legislatures are at
0, so the first two quartile cuts are 0 and the third about 5; the edges collapse to {0, 5, max}
and three steps cover the scale. The `/dashboards` state map already leaves an idle state
unshaded (it has fewer than 20 bills behind it) and says so in the idle note; the home tile map
shaded it in the lightest step.

## Decision

- A recent-activity count (`acted_7d`; `actions_per_week` is never a whole-count tile figure)
  steps by `activeBins` (`apps/web/lib/map/modes.ts`): quartiles of the active values only
  (value > 0), the first step starting at the smallest active value. Each upper edge is a value,
  edges that meet merge, and fewer steps spread over the dark end, as `quartileBins` does, so no
  step is empty, there are never more steps than distinct active values, and every edge is a whole
  number. A state at 0 is left unshaded and counted in the existing idle note (`COPY.idle`, now
  built by `idleWords` for both maps), shown under the tile legend. All states at 0: no legend
  steps, the note alone.
- Chosen over rounded geometric edges (1, 2–5, 6–20, 21–100, 101+): with production's distribution
  (19 active values from 1 to 1,534) the quartiles give 1 to 3, 4 to 11, 12 to 66, 67 to 1,534, four
  steps of five, five, five and four states, none but the open top one wider than 5.5x. Fixed edges
  give five steps for four shades and leave steps empty in a quiet week; quartiles keep the rule
  of decision 0098 that each step holds about a quarter of the states shown.
- Other places `quartileBins` feeds a count with zeros:
  - The `bills` mode (the only mode that sets `quartiles`) shades bills introduced this session.
    A state at 0 has fewer than 20 bills behind it and is already unshaded, so zeros never reach
    the cutoffs there. No change. The home tile map's fallback to bills introduced keeps
    `quartileBins` too.
  - District counts (`zeroOrQuartileBins`: bills sponsored, acted on in seven days, enacted,
    median days). When a quarter or more of the districts shown are 0 (the case where the first
    quartile cut is 0), 0 keeps the lightest step and the other three steps are terciles of the
    districts above 0. A district at 0 stays shaded: the district maps have no idle note, and a
    0 there is a figure under the whole map's 20-bill rule. With fewer zeros nothing changes.
  - The `/dashboards` state map's Recent activity and Legislative pace in the Count scale use equal
    steps (`modeBins`), not quartiles, and are not changed here.

## Consequence

- In a quiet month the home map's four shades separate a state with a few actions from one with
  hundreds, and the idle states read as idle rather than as the lightest step.
- The legend's labels keep the "lo to hi" form; no new copy. The idle note is the sentence the
  `/dashboards` map already prints.
