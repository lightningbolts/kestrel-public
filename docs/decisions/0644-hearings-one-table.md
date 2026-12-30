# 0644 The Hearings page is one table under one title

## Context

The owner found /hearings convoluted next to People and Bills on 2026-12-07. Each day had its own
26 px heading and its own table with a hidden header; the title changed with the week ("Hearings,
next 7 days", "Hearings, week of ..."); every row ended in an "Official agenda" line under the
bills; many agendas listed one line that only repeated the committee ("Appropriations meeting");
and a source that lists one meeting twice showed it twice. Kestrel held 48,497 hearings in 49
legislatures, with 150 upcoming, and the page did not say so.

## Decision

- The title is "Hearings" or "Hearings in <legislature>", and under it a count of every hearing
  held: "48,497 hearings in 49 legislatures since April 2024." It replaces the weekly lede of
  K-381 (decision 0452). The week or range moves to the line over the list: "125 hearings in the
  next 7 days."
- One table with one drawn header row (Time, Committee, Bills); each day is a divider row in it.
- The legislature, chamber, and room are one muted line under the committee, joined by " · ".
- The agenda is a small "Agenda" link beside the committee's name. A hearing with an agenda but no
  bills listed says "No bills listed."
- An agenda line with no bill whose words only restate the committee's name is left out.
- A meeting listed twice (same legislature, committee, start, place, and agenda) shows once.

## Consequence

The page reads like People and Bills: a count, a view switch on the right, and one table whose
columns line up down the whole list. Upcoming and Past keep their filters, pager, and sign-up
buttons.
