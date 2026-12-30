# 0645 South Carolina hearing keys use the meeting's own week

## Context

The South Carolina hearings reader (K-512, decision 0562) keyed each meeting by the week of the page that listed it. A week's page on `scstatehouse.gov/meetings.php` can also list the next week's meetings, so on 2026-12-07 production held 11 meetings twice (12 extra rows): once under the November 30 page and once under the December 7 page. The joint Education Oversight meeting of December 14 was stored three times.

## Decision

- A meeting's key is `sc-statehouse:hearing:<Monday of the meeting's own day>:<agenda stem>`. Two pages that list one meeting give it one key.
- A live run cancels a meeting still ahead only when no page it read lists it, and cancels nothing when any page failed, because the failed page may have listed a meeting of another week.
- A row stored under the old page-week key counts as present while its agenda stem is listed, so the change of key never reads as a cancellation or sends an alert.
- The 12 duplicate rows already in production are deleted with the owner's approval (2026-12-07). Each had a copy under its own week; no event referred to them.

## Consequence

One row per South Carolina meeting. Other hearing readers key by the source's own meeting id and are not affected; the same-committee repeats seen in Georgia, New York, Connecticut, Wisconsin and Minnesota have other causes and are separate work.
