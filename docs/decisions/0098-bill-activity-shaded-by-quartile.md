# 0098 Bill activity is a shaded map, by quartile

## Context

The national map drew Bill activity as one circle per state, sized in screen pixels from four steps (5 to 18 px radius). A pixel size does not follow the zoom: at the national view a large circle covered small states, and zoomed in it shrank to a dot inside its state. The steps were four equal parts of the largest count, and bill counts are skewed (one large state has several times the bills of most), so nearly every state fell in the smallest step.

The side panel for a selected state also ran to the bottom of the map, over the legend and the map credits.

## Decision

- Bill activity shades each state's own shape, like the other state modes. A fill follows the state's outline at every zoom, so there is nothing to rescale.
- Its four steps are quartiles of the current states' counts (`quartileBins` in `apps/web/lib/map/modes.ts`), not four equal parts of the largest. Steps that would share a boundary merge, so no step is empty, and the largest step is always the darkest. The 20-bill rule and the "not current" outline are unchanged. Other modes keep equal steps.
- The circle layer and its feature state are removed. The tile job's `state_points` layer stays in the tiles, unused, so no tile rebuild is needed.
- With the side panel open, the legend keeps to the map left of the panel, and the panel stops above the map credits. On a phone the panel stays a bottom sheet.

## Consequence

A reader compares states by shade instead of circle size, and most states now land in different steps. Legend labels show quartile ranges, which are uneven widths. A later change could apply quartiles to other skewed modes.
