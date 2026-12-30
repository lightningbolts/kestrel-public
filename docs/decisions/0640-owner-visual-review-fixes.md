# 0640 Fixes from the owner's visual review of 2026-12-07

## Context

The owner reviewed the bill page, the workspace bill page, the home page, `/people` and `/bills` in production and found a white card around the code sections, a smeared and overprinted connections graph, a timeline that crammed a one-day bill against its frame, a home vote band with a small arc and empty space, the makeup chart moved below the directory, and a source line that jumped when paging. The live checks before this measured widths and colors, not how the pages read.

## Decision

- Lists that belong to a section sit on the band; no white card around them on a paper band.
- SVG label halos use the band's own color through `--graph-halo`, set by the band stack.
- The graph's center label goes in the widest gap between its edges; edge labels sit beside their line.
- The bill timeline pads its axis (a week each side for one day, 4 percent of the span otherwise) and names a House lane "House".
- The home seat chart stacks its key under the arc, as the vote page does, and the band aligns at the top.
- `/people` shows the chamber's makeup first, in the reader's state (reverses the order part of K-598, audit #18).
- A source line under a pager has one height whether or not it has a "View all" button.
- Code cites sort with a numeric collator, so they read in code order.

## Consequence

Every web change is checked live with screenshots at phone, tablet and desktop widths before it is called done, not only by measurement.
