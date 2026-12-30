# 0979: Read a Michigan bill's page first when the feed names it again

- **Date:** 2026-12-28
- **Task:** K-1210. Follows decisions 0161, 0530 and 0974.

## Context

Michigan's change feed goes on naming a bill for days after its last action, in every 5-minute build.
Each build made the runner read every bill it names in full, five requests a bill. Between November 30
and December 28, 2026 that was 172,876 full reads of 288 bills, and 789 of them found a change.

The feed's own entry cannot decide which to skip. In 666 reads a call's answer had changed behind an
entry that had not: the entry prints only the last action, and new versions, journal pages and fiscal
analyses do not move it. A history call alone cannot either, since the analyses are only on the bill page.

The bill page prints all of it. The stored reads were replayed against the page content (its `<main>`
section, so the banner that prints the next meeting does not count), comparing the fully parsed bills:

| Rule | Requests | Changes missed or late |
| --- | --- | --- |
| Read every named bill in full (before) | 864,380 | 0 |
| Page first | 177,480 | 3: the calls gave them after the page |
| Page first, 1 more full read after a changed page | 181,508 | 0 |
| Page first, 2 more | 185,400 (79% fewer) | 0 |

Michigan also renumbers the internal ids in its history answers. Those are not in the parsed bill.

## Decision

1. A bill the feed names is read page first. If the page's content is the one last read, the bill is
   left alone, as after a 304: nothing is stored and the four calls are skipped.
2. A changed page is read in full in the same run, and again in full at the next two builds that name
   the bill (`SETTLE_READS`), because the page and the calls do not always change at the same moment.
3. A bill is read in full, without asking its page, when the runner holds no page for it, its last read
   failed, or its page did not show a bill (no bill heading), so an error page is never trusted.
4. The daily sweep and the gap sweep are unchanged. The daily sweep reads every recent bill in full, so
   a change the page did not show would be at most a day late.

## Consequence

The feed is polled as often as before, and a change is found in the same build. The cursor gains `pages`
and `settle`, for bills the feed named in the last three days; an older cursor reads each bill in full
until they are filled.
