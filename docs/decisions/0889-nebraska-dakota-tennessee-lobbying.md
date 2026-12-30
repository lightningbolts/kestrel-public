# 0889: Lobbying in Nebraska, South Dakota and Tennessee

## Context

K-1021 adds three states to the layer of decision 0861. Each was checked on 2026-12-23.

| Source | `robots.txt` | Terms |
| --- | --- | --- |
| Nebraska Clerk of the Legislature, `nebraskalegislature.gov` | allows the files read; `Crawl-delay: 3`; closes three bill search pages, none read | the disclaimer only disclaims warranty |
| South Dakota Secretary of State, `sosenterprise.sd.gov` | 404, so everything is allowed | the state disclaimer (below) |
| Tennessee Bureau of Ethics, `ilobbysearch.app.tn.gov` | 404 | TN.gov terms of use allow copying that does not mislead; the privacy statement calls the data public record |

**South Dakota's wording.** The state's disclaimer says: "Anyone may view,
copy or distribute information found on the [site] for personal or informational use", with no
obligation to the state. It neither permits nor forbids commercial use and says nothing about
automated reading. The state has not confirmed that our use is allowed.

**The owner approved loading it on 2026-12-23**, knowing that. The approval covers South Dakota's
lobbying data only. Its pages name the source and the time it was read. If the site comes to ask for an
account, a click-through agreement or a payment, the load stops and the owner is asked again.

All three need no sign-up, key or CAPTCHA.

## Decision

One module a state on the shared layer. No year or session is written in the code. No address, phone
or email is stored in a row. No migration.

**What holds for all three:**

- A missing or short answer is never taken as a smaller truth. A stored row goes only after two reads,
  20 hours apart, lack it (decision 0908). None of the three names a filing, so a row is a filing of its
  own and never goes because another row changed. A lobbyist or employer retyped counts twice until the
  second read.
- **There is one rule for this, the shared one.** This task first had its own: a row went when a second,
  *different* report lacked it too. It is gone. It was the stronger sign only while a file keeps
  changing. Nebraska's past years are files that no longer change, so a row wrongly kept would have
  stayed for ever, and one report printed twice in a day was a second sign after minutes. What does
  protect Nebraska more than the wait is in the file itself and stays: every page's number, each
  block's total, and the refusal of a report that lost more than 5% of its lines or pairs.
- A year closed for more than two years is read once a quarter, so there the second read is the next
  quarter's.
- A 401 or 403, or a 429 that does not say how long to wait, ends the source's whole run at once.
  The three loaders turn off the shared client's repeated 429 requests for themselves
  (`ends_when_refused`, read by `live.py`). Every other adapter keeps them.
- A cookie is sent only to the origin (scheme, host and port) it is meant for, and is taken only
  from the origin that was asked. `http.py` drops the `Cookie` header, and nothing else, when a
  redirect leaves the origin. Only one other adapter sends a cookie, New Mexico's
  (`nm_nmlegis`), to its own `https` host, so no other adapter's requests change.

### Nebraska (`ne-clerk-lobby`)

**Two PDFs a year:** `expense_by_lobbyist` (receipts and expenses, per lobbyist, principal and
quarter) and `activity_final_by_bill` (the bills each lobbied, with support, oppose or neutral).

- A row is one lobbyist, principal and calendar quarter. `compensation` is the Comp column.
  `expenses` is the total expense less the lobbyist's compensation and reimbursement to others.
- **The lobbyist's side carries the money**, not the principal's: the current
  `expense_by_principal` file holds one quarter only. Where a principal is itself a lobbyist listed
  with other principals (a firm paying its own people), its row is `passed_through`. The two names
  are matched on their words without legal form, since the report heads a firm like a person
  (`MACDONALD, LINDSAY HARR`).
- A block with no total line, or whose quarters do not add to it, is not taken. All stored rows of
  that lobbyist and principal stay, also when another of the pair's blocks can be read.
- **Every page prints its number.** A PDF whose numbers skip, repeat or come from two printings is
  refused. All six real files run from 1 without a gap.
- A pair whose bill lines are all gone from the statement, while its report stands, keeps its bills
  until a read 20 hours later lacks them too. The shared rule is for rows, so this wait is kept in the
  year's own entry (`bills_missed`), with the same hours; the same files are then read once more. The
  whole year is refused when the number of pairs with bill lines falls sharply.
- A quarter that has not begun is left out, and the same file is read again once it has.
- **Namesakes.** The report names a lobbyist and says nothing else about one. It heads each lobbyist
  once, so a second heading of the same name is a second person, with an id of their own and no bill
  where both have the same principal. The 2022, 2024 and 2026 files have no such case. Whether one
  name in two years is one person cannot be told: 52 of the 385 names found in more than one year
  share no principal between a year and the others.
- **Whether a source names bills is written down for each state** (`SOURCE_NAMES_BILLS` in
  `lobbyingLabels.ts`), never worked out from the bills matched. Where Nebraska's reports name bills
  and none is matched, the pages and the assistant's answers say so, and show no count.
- The bills are linked from the activity report, on the pair's first quarter. "Neutral" is stored as
  position "other", as written "neutral". A special session is `<legislature>S<n>`; this form was
  not checked against `core.sessions`.
- **Only each legislature's second year is published as a file** (2022, 2024 in numbered folders,
  2026 in `Current`). The numbered folders are not linked from the lobby page; they are the same
  public path and `robots.txt` leaves them open. Past files end at September. A special session's bill
  cell can touch the name or print below its row; both are read. 2018 and 2020 have
  activity only, so no rows. First years are only in a per-filer web page, about 1,000 requests a
  year: not read.
- Registrations with no report have no row. For 2026 the source counts 1,075 registrations and the
  report file holds 1,021 pairs.
- The pages show "What changed" by year only where the year before is loaded, and say where a finished
  year's quarters stop.

### South Dakota (`sd-sos-lobby`)

**The search page's "Export Selected Year" button**, one year a request: a zip of pipe-separated text.

- A row is one registration, 1 January to 31 December. **No amount:** expense reports are separate
  forms, not loaded. No bill is named; the subjects are free text and are not stored.
- "Pending Authorization" registrations are left out (136 of 392 for 2027).
- The source gives no lasting lobbyist id, so the id is made from the full name and shown on no
  page. **Namesakes are kept apart:** two registrations of one full name in a year are one person's
  only if they share an email, phone, ZIP code or employer. These are compared while the file is
  read, and never stored or hashed. The second person's id ends in the number of their first
  registration. Both are shown under the name as written. Between years a registration number or an
  employer carries the id on. Of 875 names, 3 are two people.
- **Five more names cannot be told apart:** in different years they share nothing, which fits a
  namesake and also a person who moved to another job. Each is one lobbyist here.
- Public-entity lobbyists have their own search with no export, which answered empty: not read.

### Tennessee (`tn-bec-lobby`)

**The lobbyist search of each year, then one archive page a lobbyist** (all years, with employer,
registration id and withdrawal). The archive page answers only inside a session, so the run sends
back the cookies of the search page. `Response` gained a `cookies` field for this.

- **A page is used only if it has, in every year up to this one, at least the registrations that the
  year's search counts.** Past years are searched once a quarter, and their counts are kept in the
  cursor, so a page that lost old registrations removes nothing until the search agrees. A changed
  count of any year reads that lobbyist's page again.
- **A run tells pages read, failed and skipped apart** (`pages_read`, `pages_unread`,
  `pages_skipped`). Only a page that was read notes a registration it lacks, or confirms one. The digest
  covers all pages together and is the same when a page was skipped or failed, so for this loader it
  confirms only what the run's pages say (`Slice.confirms` in `base.py`). A failed page leaves the note
  and its time as they were.
- **A lobbyist with a noted registration is read again by the next run**, and never from a page that an
  earlier run stored.
- A read that finds nothing to store for the one new lobbyist it asked about is no empty source: the
  shared layer refuses an empty read only when it would take every stored row.
- A search that lost more than 5% of its lines is refused.
- **A first load that stops goes on where it was.** It takes the pages stored in the last 14 days, and
  asks again for one that no longer matches the searches.

- A row is one registration. It ends on the withdrawal date where there is one. **No amount.**
- **Employers' spending reports are not loaded.** They give ranges ("$350,000 - $400,000"), need two
  more pages an employer (about 2,400 requests a year), and by decision 0861 a range is never a
  figure.
- **The first load is about 1,860 requests, more than the "hundreds" asked for.** The alternative
  was no employer for past years. It runs once, at one request a second.
- A week reads this year's and next year's searches, then only the pages of lobbyists who are new,
  whose line count moved, or whose turn it is (each once a quarter).
- An unreadable page keeps its stored rows and is read again; more than 25 stop the run.
- **Next year's registrations are searched before the archive lists them** (in December 2026, 2027
  lines with no archive line). They are stored once the archive shows them; the whole list is read
  again when the year turns. Whether the archive lists them on 1 January is not checked.
- "No registrations found" is taken only for a lobbyist with nothing stored.
- Government lobbyists have their own search: not read.

## Checked against what the sources publish (sample load, 2026-12-23)

| Source | Loaded | Published |
| --- | --- | --- |
| Nebraska 2022, compensation January to September | $16,633,983.99 | the Clerk's total for the first three quarters: $16,633,983.99 |
| Nebraska 2024 | $19,168,591.63 (file of 12 November 2024) | $19,223,823.39 on the live page, which has later filings |
| Nebraska 2026 | $17,388,010.94 (file of 20 October 2026) | $21,605,696.53 on the live page, which has later filings |
| South Dakota 2023 to 2027 | 718, 744, 826, 936, 256 | the export's Active and Withdrawn lines: the same five |
| Tennessee 2017 to 2026 | 2,083 to 3,662 a year | each year's search lines: the same ten |

The page's "spending" for Nebraska is lower than the compensation above plus expenses, because pay
a firm makes to its own people is not counted again.

## Consequence

- Nebraska shows amounts and bills for 2022, 2024 and 2026. South Dakota and Tennessee show who
  lobbies for whom, with no amounts.
- The crontab lines are weekly and commented out until each first load is run by hand and watched.
