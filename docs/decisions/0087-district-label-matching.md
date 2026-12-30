# 0087: Matching a member's district label to a Census district

## Context

A current role links to a district only when the source's district label equals a Census code
(`backfill/roles.py`). Open States writes several states differently from the Census files, so
on 2026-11-24 the national map drew these chambers with nobody in them:

| Chamber | Open States label | Census code and name |
| --- | --- | --- |
| Minnesota House | `1A` | `01A` |
| Alaska Senate | `A` | `00A` |
| Idaho House | `10A` (seat A of district 10) | `10` |
| New Hampshire House | `Belknap 1` | `1`, "New Hampshire State House District Belknap 01" |
| Massachusetts House | `1st Barnstable` | `1`, "Massachusetts 1st Barnstable District" |
| Massachusetts Senate | `Berkshire, Hampden, Franklin and Hampshire` | `D01`, "Massachusetts Berkshire-Hampden-Franklin-Hampshire District" |
| Vermont House | `Addison-1` | `A-1`, "Vermont Addison-1 State House District" |
| Vermont Senate | `Chittenden Southeast` | `CHS`, "Vermont Chittenden South East Senatorial District" |
| D.C. Council | `Ward 1` | `1`, "District of Columbia Ward 1" |

## Decision

`resolve_district` tries, in order, among the districts in effect that day:

1. The code itself.
2. The code's key: the label in lower case with punctuation, spaces, the word "and", and
   leading zeros removed (`01A` and `1A` give `1a`).
3. The key of the Census name, without the state's name and the words "State House", "State
   Senate", "Senatorial", "District", and the like.
4. For a label of a number and one letter, the district with that number, with the letter
   stored as the seat label (Idaho).

A key that two districts share matches neither. Labels with no Census shape stay unlinked, as
before: at-large seats (D.C., Puerto Rico), Maine's tribal seats, and New Hampshire's floterial
districts, which the Census files do not carry.

Checked against every current role in the Open States people repository: every district that a
current member holds a label for now has that member, except the cases above.

## Undated current roles

Open States gives no start date for 84 current roles (32 in South Carolina, 13 in Alabama, the
rest a few per state), and `core.person_roles.start_date` is not null. Such a role now starts at
`term_start`: January 1 of the latest odd year, the start of the current two-year term period.
A role whose source has an end date but no start date is still left out and counted. When the
source adds a start date, the next import replaces the role with it. The date moves forward
when a new odd year begins, and the import rewrites those roles once then.

## Consequence

The next people import links these members to their districts and adds the undated ones.
