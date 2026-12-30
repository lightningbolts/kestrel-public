# 0451 The people, legislator, and civic pages in the redesign

- Date: 2026-12-02
- Task: K-380. Builds on decision 0447.

## Context

The Person and Civic boards lay the legislator and civic pages out in full-width white bands and
80 px sections, with tables and panels out of their boxes. The pages render inside the shared page
frame (`PageShell`, a 1,240 px column), which this task does not own. The Person board's lede
("43rd District since 2017; prime sponsor of 26 bills this session, 13 of which passed both
chambers.") states figures the page does not read today: bills sponsored this session (the page
counts every session) and how many of them passed both chambers. The people list, Your legislators,
the finder, and the committee page have no board.

## Decision

1. **Bands without leaving the frame.** A band (`.pp-band`) is drawn inside the page column; a
   box shadow of its own color, clipped to its height (`clip-path: inset(0 -100vmax)`), carries
   the white to both window edges. Nothing widens the page or scrolls sideways, and the frame stays
   the one `PageShell`.
2. **One set of area classes.** `app/styles/people.css` holds `pp-sec` (a section, 80 px above and
   below), `pp-band`, `pp-cols` (main column and a 300 px aside, 72 px apart), `pp-flat` (a table
   without its box), `pp-stats`, `pp-alert`, `pp-dl`, `pp-steps`, and `pp-p`, all on the 0447
   tokens. The pages with no board use the same classes, so they read as the Person board.
3. **The Person board's lede is not built.** Its figures need a count the page does not run, and
   the brief allows no extra database work, so the head keeps today's line (party, district, and
   time in office). The lede can come with a task that adds the two counts to the page's load.
4. **Phone-width filters.** At 640 px and below the people list's filter card drops its frame and
   the party segments take the small text size, so "Democrats" and "Republicans" fit whole in the
   one-row segmented control (0447) at 375 px.

## Consequence

- Each page keeps its routes, reads, controls, links, and words; only classes and wrappers change.
- The stage pips stay the shared 7 px squares (`StageBar`, not in this task); the boards draw them
  as 12 by 6 px bars.
