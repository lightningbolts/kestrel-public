# 0697: The workspace district map draws at 5 tracked bills

## Context

AGENTS.md section 8 says a chart with fewer than 20 bills behind it shows a table instead. The workspace dashboard's "Your bills by district" panel applied that rule to its district map since K-238 (PR 337): the map drew only when 20 or more of the workspace's tracked bills were in the chosen legislature. A workspace tracking bills across several legislatures rarely has 20 in one. On 2026-12-09 the owner's workspace tracked 31 bills, with 9 at most in one legislature (Ohio), so the panel showed only the table and the owner read it as the map having been removed.

## Decision

The owner chose to lower the district map's threshold to 5 tracked bills in the legislature (2026-12-09). Below 5 the panel still shows the table with the note, now "The map appears at 5 tracked bills in this legislature." The table stays under the map at any count, so every number is still readable and links to its bills.

The rule in AGENTS.md section 8 stands for charts. The 20-bill threshold of the "Tracked bills by state" map and the public maps is unchanged.

## Consequence

A workspace sees its district map once 5 of its bills are in one legislature. With few bills, the map shades few districts, and most stay at zero; the counts are exact and the table gives them in full.
