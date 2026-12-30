# 0768 Floor vote appointments include nominations, and show only where there are some

- Date: 2026-12-14
- Task: K-858 (follow-up)

## Context

The `/votes` Appointments list (decision 0624) matched only roll calls on a `core.bills` record
classified `appointment`. On 2026-12-14 that missed two kinds of confirmation vote:

- Mississippi files 216 nominations under their own `nomination` classification (192 floor roll
  calls). They showed in the default list and never under Appointments.
- Congress stores the Senate's nomination votes with no record behind them: "On the Nomination",
  and the cloture and motion-to-proceed votes on a nomination ("On the Cloture Motion PN1078"),
  475 floor roll calls. Congress's Appointments list was empty.

Pennsylvania, New Jersey, and most other legislatures have no appointment roll call on file, yet
the control still offered the empty list. In Washington's list "Appointment SGA 9171" ran under the
motion, and "Confirmed" broke inside the word.

## Decision

- An appointment roll call is a floor roll call on a record classified `appointment` or
  `nomination`, or a floor roll call with no record whose motion starts "On the Nomination" or names
  a PN number. The default list leaves all three out, as 0624 leaves appointments out.
- The nomination votes with no record are read once per page as a list of ids (through
  `votes_bill`'s null entries), and the list filters on `v.id`, which `votes_floor_roll_calls`
  holds. Matching the motion in the list's own read made the plain list's count read the table
  instead of the index alone (K-326).
- The Vote type control shows only where the legislature has an appointment roll call; elsewhere the
  page shows every vote, whatever the address asks. Congress calls the choice "Nominations".
- A vote to confirm says Confirmed or Not confirmed; a cloture, procedural, or amendment vote on one
  keeps its own words. A nomination with no record shows "Nomination PN1078-12" in the bill column.
- A long record label wraps at its spaces in the bill column, and a result word never breaks.

## Consequence

Production counts on 2026-12-14: Appointments lists Congress 475, Illinois 1,573, Mississippi 297,
Puerto Rico 473, Washington 155; each default list plus its Appointments list equals every floor
roll call. `/bills` still treats Mississippi's `nomination` records as bills; that list is not
changed here.
