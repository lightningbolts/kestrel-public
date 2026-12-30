# 0980: Keep every New Jersey meeting of a day, at the printed time

- **Date:** 2026-12-28
- **Task:** K-1211. Changes decision 0561 for New Jersey; decision 0975 left this for its own task.

## Context

On 2026-12-28 New Jersey's schedule listed 305 committee meetings and Kestrel held 284. A meeting's key
was its committee and day, and on 18 days a committee met two or three times (17 of them days of budget
hearings), so 21 meetings were written over by another.

The schedule also labels every start time `-05:00`, in summer too. It prints the wall time beside it: on
October 22 the label says `14:00:00-05:00` and the page says 2:00 PM. Kestrel trusted the label, so 223
meetings from March to October were stored one hour late. The wall time equals the printed one for all
302 meetings that print one.

## Decision

1. The start time is the wall time in New Jersey's own time zone. The offset label is ignored.
2. A committee's only meeting of a day keeps the day's key (`ABUB:2026-05-20`), so a new time is still a
   change of that meeting. More meetings on the day are numbered (`ABUB:2026-05-20:2`).
3. On such a day a meeting keeps the key already stored for its start time. A meeting with a new time
   takes a key of that day that no listed meeting holds, and otherwise a new number. The order in which
   the schedule lists them does not matter.

## Consequence

The first live run after the deploy writes the 21 missing meetings and corrects the 223 times. Nobody
edits the database by hand. All of them are past, so the run records no event and sends nothing. A
meeting ahead keeps its key and, in winter, its time.

When two meetings of one day both get new times at once, Kestrel cannot tell which is which, and pairs
them in time order. Every listed meeting is still stored.
