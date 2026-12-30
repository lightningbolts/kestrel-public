# 0948: Lobbying in Kentucky

## Context

K-1060 (decision 0925) left Kentucky out because the footer of `klec.ky.gov` says "© 2022
Commonwealth of Kentucky. All rights reserved." **The owner approved Kentucky on 2026-12-24 after being
told that the site says "All rights reserved".** The approval is for that footer. It is not an answer to
the question under KRS 61.874 below. The first production load has not been run.

Read on 2026-12-24, one request a second, under the project's User-Agent:

| Page | Found |
| --- | --- |
| `klec.ky.gov/robots.txt` | 404 |
| The footer of every page | the line above |
| Its Disclaimer (`kentucky.gov/policies/Pages/disclaimer.aspx`) | about outside links and correctness; limits no use |
| Its Policies (`kentucky.gov/policies/Pages/default.aspx`) | privacy and copyright complaints; "State law restricts the use of personally identifiable information for commercial purposes"; says nothing of automated reading |

No sign-in, agreement to accept, payment, CAPTCHA, 401 or 403 was met.

### KRS 61.874, not yet decided

Kentucky's open records law treats a commercial purpose separately. KRS 61.870(4) defines it as "the
direct or indirect use of any part of a public record or records, in any form, for sale, resale,
solicitation, rent, or lease of a service, or any use by which the user expects a profit", and leaves
out newspapers, news programs and litigation. KRS 61.874(4) lets an agency charge a fee for copies
requested for a commercial purpose, require a certified statement of the purpose and require a
contract. 61.874(5) makes it unlawful to obtain a copy for a commercial purpose without stating it,
where the agency required the statement, or to use for a commercial purpose a copy obtained for
another. KRS 61.8745 gives the agency three times its fee, costs and attorney's fees. The files here
are published on the Commission's website without any request, statement or contract; whether the
sections reach them is a legal question this decision does not answer.

**The first production load and the schedule wait for the owner's answer on it.** The crontab line is
commented out.

## The source

`klec.ky.gov/Reports/Reports/`. Only this year and the year before are published: `lecbills2024.rtf`
answered 404, and the money files name no year. Every file sends an ETag and a modification time and
answers 304. The money files and the bills were last written on 2026-10-20 (this year) and 2026-01-28
(last year); the lists of registrations change daily and are not used.

| File | Holds | Used |
| --- | --- | --- |
| `LAComp.txt`, `LACompPrior.txt` | each agent's pay from each employer, by period | yes |
| `EmpExp2015.txt`, `EmpExp2015Prior.txt` | each employer's advertising, receptions and meals, other expenses, pay to agents and total | yes |
| `lecbills<year>.rtf` (and `.pdf`) | what each employer says it lobbied, by period | the RTF |
| `EmpExpNOB.txt` | the employers' file again, grouped by line of business | no: a category is not a bill |
| `AgentCatExp<year>` (PDF, RTF) | what agents spent out of pocket | no |
| `Agents`, `AgentsByEmp` | who is registered, with contact details | no |

## Decision

One module, `lobbying/states/kentucky.py` (`ky-klec-lobby`).

- **Rows.** An agent, employer and period (the agent's pay), and an employer and period (its own
  expenses). Periods are January to April by the month, then May to August and September to December.
- **Each figure once.** Pay is reported by both sides. It is taken from the agents' file, which has
  cents and says who was paid. The employers' pay column is the same money rounded to dollars (on this
  year's files $21,003,990 against $21,003,961.60) and is not stored. An employer's row holds its other
  three columns as `expenses`. A printed 0 is 0.
- **The two files check each other.** An employer's pay for a period must be its agents' within $0.50
  a payment, and a year's differences must add to no more than 0.5% of its pay (and $100). This catches
  a file cut between two lines, also on a first load. On 2026-12-25 all 10,466 employer periods of both
  years differed by $0.50 at most. One that differs by more refuses the whole year until the Commission
  writes the files again.
- **Periods.** A row of any of the three files must be one of the six reporting periods.
- **Names.** Sources give no ids, so a filer is its name, ignoring case. The agents' file breaks a long
  employer's name over a page; the parts are joined as they stand. Every agent row and every bill entry
  of both years matched an employer's row by exact name. Two agents of one name would be one.
- **Bills** stand on the employer's row, from the RTF, read by a small parser of the report writer's
  positioned text. No library reads it and none is added. It refuses text it cannot place, a missing
  page number and a file without the report writer's closing words.
  - A bill is a type (HB, SB, HR, SR, HJR, SJR, HCR, SCR, or the words House Bill and Senate Bill)
    with a number, and the further numbers of a list after it ("HB 2, 304 and 676"). A further number
    counts only where punctuation, "and", another type or the end follows, and is not a year, so some
    are missed and "HB 2, 30 meetings" names one bill.
  - Types are read in any case. It belongs to the regular session of the report's year, or of the year
    written against it, also in Kentucky's own "RS24HB19". A bare year between two bills is the second's.
  - A number with no type, a bill request (BR) and a subject name nothing. The words themselves are not
    stored.
- **Unchanged** is three 304 answers for a year, or the same bytes. A slice is a year; only the newest
  three years are asked about, and a year no longer published keeps its stored rows.
- **Also refused:** a line of the wrong shape, an employer's line whose columns do not add to its total,
  files of another year, and a list that lost more than 5% of its rows, however short (the shared
  allowance of five rows is not used).
- **Removal** follows decision 0908. A row is a filing of its own.
- No address, phone or email is in the files read or in any row.

### Pages

Added labels: "lobbyists and employers", the four-month periods and their due days, and notes that say
what a total is made of. An employer's own page shows its row as "$X in its own expenses", one added
branch in the lobbyist page. The pages say that what lobbyists spent out of pocket is not loaded. Bills
are named by employers, so an agent's own page names none.

### Schedule

Sundays in the states' shared lock, commented out.

## Checked against published figures

- The Ethics Reporter of September 2026 lists the leading spenders for January to August "using the
  numbers from the employer expense reports": KY Chamber of Commerce $495,139, KY Education Association
  $179,708, KY Bankers Association $133,651, Altria $129,343, LG&E and KU $119,113. The employers' file
  gives each to the dollar. Loaded from the agents' cents and the employers' expenses, the same five are
  within $1.
- It says agents and employers spent "close to $23 million", "($21 million)" of it pay. Loaded for
  2026 is $22,373,315 ($21,003,962 pay and $1,369,353 expenses). The rest is what agents spent out of
  pocket, which is not loaded.

## Consequence

The measurements below were made before the parser changes of 2026-12-25, which read about 600 more
"RS" references in the two years' words, so the bill links are more than stated here.

Measured on 2026-12-24 on a local database on the archbox. The load replayed files fetched before it, so
the fetch is timed apart, with the loader's own client.

| Run | Requests | Bytes received | Fetch | Load | Rollup |
| --- | --- | --- | --- | --- | --- |
| First load, 2025 and 2026 | 6 | 5.6 MB | 8 s | 7 s | 3 s |
| A usual week (all 304) | 6 | 0 | 5 s | under 0.1 s | 0.1 s |
| The largest scheduled run (every file rewritten) | 6 to 9 | about 5.6 MB | about 10 s | about 7 s | about 3 s |

No run holds the states' lock for a minute. The first load added 41,322 rows (30,856 of agents),
1,182 organizations (24 queued as near matches), 29,329 bill links of 29,332 references, 2,066
organization periods, 3,182 filer periods and 12,140 organization bills. Raw payloads were 8.3 MB as
replayed. The lobbying tables grew by 80 MB; expect about that in production, and up to 40 MB for each
further year. The bills were stubs made for the numbers the reports name (House and Senate bills to
950, others to 400), so this says nothing of how many production's bills will match.

The loader adds one query of its own, the state's sessions. On the sample:

| Query | Plan | Buffers hit / read | Time |
| --- | --- | --- | --- |
| The state's sessions | index `sessions_jurisdiction_id_identifier_key` | 2 / 0 | 0.02 ms |
| Stored rows of one year (19,760) | index `lobby_reports_state_period` | 1,371 / 0 | 4.5 ms |
| Upsert, one batch of 500 | `lobby_reports_source_key_key` | 16,629 / 12 | 15 ms |

A week with no change reads the sessions and the cursor, and writes the run log.

Not loaded: what agents spent out of pocket, the lists of registrations,
and years before last year.
