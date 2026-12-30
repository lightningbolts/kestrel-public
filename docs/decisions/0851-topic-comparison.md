# 0851 Compare a topic across legislatures

## Context

The owner asked for a box on the dashboards where a reader types a topic in plain words ("abortion", "AI", "ice cream shop zoning laws") and sees how each legislature handles it, on the public site and with more in a workspace. Measured on production on 2026-12-22, read only:

- `core.topics`, `core.bill_topics` and `ml.topic_trends` are empty. Subjects are missing for many states.
- Embeddings cover about 351,000 of 505,000 bills, and unevenly: none in DC and Tennessee, 1% in Oklahoma, 3% in Indiana, all in many others. Counts built on them would compare coverage, not law.
- `core.bills.search` (titles, short descriptions, subjects) is filled for every bill and indexed. Code section headings are indexed; code bodies are not.
- Ten codes are not loaded: Arkansas, Georgia, Indiana, Mississippi, New Hampshire, Ohio, Oklahoma, Puerto Rico, Tennessee, Vermont. Maryland's is loaded with almost no headings.

## Decision

1. **Matching is by words, through a written concept table.** `lib/topics/concepts.ts` holds about 100 topics. Each has the synonyms a reader may type and up to six terms Kestrel searches. A synonym must mean the same thing: a narrower word ("solar", "asylum") is searched as itself, never widened to "energy" or "immigration". The page always shows the terms it searched.
2. **Anything not in the table is searched as typed.** All the words must appear, in any order ("cat declawing" finds "declawing of cats"); quotes ask for the exact phrase. Several topics in one sentence must all match. Words such as "how do states regulate" are dropped.
3. **Counts come from one predicate**, `core.bills.search @@ websearch_to_tsquery(...)`, the same one `/bills?q=` and topic alerts use, so a number and the list behind it agree.
4. **Three groups, by record only.** Enacted; still open (not final, session not over); ended (vetoed, dead, or the session is over with no enactment). A session is over when its own end date, else its parent's, else 31 December of the last year in its name, has passed, because many sessions have no end date. Legislatures' sessions differ, so years are filtered in two-year periods.
5. **No position is ever stated.** Kestrel counts bills and headings. It does not say a state allows, bans, supports or has no law on something. Nothing found reads as nothing found in what Kestrel holds. A code that is not loaded says so and is never shown as 0. Local topics (zoning, food trucks, parking) say that city and county law is not held.
6. **No embeddings in this version.** The nearest bills to the average of a topic's word matches added about 10 differently worded bills for "right to repair", 2 to 5 for other topics and noise for "ice cream" (292 ms). The concept table recovers most of that gain without the coverage problem.
7. **A topic that matches little offers wider ones, as separate topics.** The count of the topic typed stays as it is, zero included. Under it the page lists each part alone, then topics that contain a part (`wider` in the table), each labelled as wider, with its own count and a link that opens it as its own search. Wider bills are never added to the count, the map or the table of the topic typed. For "ice cream shop zoning laws" (0 bills) they are ice cream (43), zoning (589), dairy (298), and food service and food safety (326).
8. **Words that share a stem with another word are searched by phrases when alone.** The search index stores "zoning" as "zone" and "parking" as "park", so "zoning" alone also found enterprise zones: of 4,550 matches 1,437 had zoning, rezoning or land use in the title, and of 5,084 for "parking" 984 had parking. Alone these use phrases such as "zoning ordinance" and "parking space"; beside another topic the plain word is kept, because the other topic already narrows it. This trades some missed bills for far fewer wrong ones.
9. **The public page is `/dashboards/topics`.** Its address holds the topic, filters, sort and open legislature, so any view can be shared. The dashboards and each legislature's dashboard carry the topic box, which opens it. The page reads nothing until a reader gives a topic; then the counts, the sources, and the open legislature load in parts, each behind visible progress. Under 20 matching bills it shows the table and no map. A legislature with no matching bills keeps an unshaded tile marked 0, apart from the lightest shade, because none and one are different answers.
10. **Opening a legislature brings its panel into view, between the map and the table.** The panel loads after the address changes, so the page scrolls to it only when the reader followed a link to it (`#state`); paging and filters never move the page.
11. **The workspace page is the public page with more on it.** `/w/<workspace>/insights/topics` draws the same body from the same shared reads, so the two can never show different counts, and its bill links stay in the workspace. A client guest gets 404: the page covers every state's bills, not the client's own.
12. **Saving uses saved views** (0841) with the scope `topics`, which keeps the address: topic, filters, open legislature and the states side by side. Sharing with the workspace, renaming and deleting are the ones saved views already have.
13. **Alerts use the topic alerts that exist.** "Create bill alert" opens the alert settings with the topic's words and states filled in. Nothing is stored until the reader presses Save there, so plan limits and channels apply unchanged. No second alert path was added.
14. **Bills are added to a list by id, not by number.** One legislature has an HB 1 in every session, so a number could add the wrong session's bill. The add keeps the list's plan limit, audit entry and Undo. A client's list is chosen like any other list.
15. **Two to four states sit side by side,** read one statement a state on one connection. A part with nothing to list is left out, because the count above it says 0; a code that is not loaded, or loaded without headings, is named as the reason its sections cannot match.
16. **The export is a CSV of the matching bills, 1,000 at most,** and says so when it is cut. It names each source with its own as-of time, apart from the time of the download.

### Query embeddings, if they are wanted later

| Option | Cost | Delay | When it fails |
| --- | --- | --- | --- |
| Precomputed vectors for the concept table | None | None | Never; but cannot embed a new phrase, so it adds little to the table itself |
| Our worker server answers with bge-small | None, but a new endpoint on the ingest server | Network plus about 50 ms (estimate) | Topic search depends on the worker being up |
| Cloudflare Workers AI bge-small | Free allowance, then paid | Not measured | A new production service: needs the owner's yes |

Even coverage of bills comes first; without it none of these can drive counts.

## Judged queries

Production, 2026-12-22. For each query a fixed random sample of the matching bills (15 for broad topics, 12 for others, all when fewer) was read by title and marked relevant or not. One reader, titles only, so read these as rough. "Bills" is every match in every session held.

| Query | Bills | Legislatures | Relevant in sample |
| --- | --- | --- | --- |
| abortion | 1,956 | 51 | 13 of 15 |
| How do different states handle AI? | 1,786 | 53 | 14 of 15 |
| energy | 10,432 | 53 | 25 of 30 |
| governance | 2,243 | 51 | 10 of 15 |
| immigration | 3,637 | 53 | 12 of 15 |
| gun control | 5,841 | 53 | 14 of 15 |
| affordable housing | 1,797 | 50 | 15 of 15 |
| school vouchers | 414 | 46 | 14 of 15 |
| voting rights | 2,320 | 52 | 14 of 15 |
| ice cream | 43 | 13 | 9 of 12 |
| food truck permits | 76 | 27 | 11 of 12 |
| short-term rentals | 235 | 46 | 11 of 12 |
| right to repair | 189 | 39 | 11 of 12 |
| PFAS in firefighting foam | 20 | 8 | 11 of 12 |
| psilocybin therapy | 38 | 16 | 12 of 12 |
| kratom | 261 | 46 | 12 of 12 |
| daylight saving time | 134 | 36 | 12 of 12 |
| data centers and electricity rates | 22 | 13 | 12 of 12 |
| noncompete agreements for doctors | 21 | 8 | 12 of 12 |
| book bans in school libraries | 203 | 41 | 10 of 12 |
| deepfakes in elections | 72 | 29 | 11 of 12 |
| cat declawing | 29 | 14 | 12 of 12 |
| noise from leaf blowers | 8 | 1 | 8 of 8 |
| rent control | 371 | 36 | 11 of 12 |
| tattoo parlors | 60 | 21 | 9 of 12 |
| credit unions | 319 | 44 | 10 of 12 |
| hair braiding license | 632 | 52 | 10 of 12 |
| cell phones in schools | 132 | 35 | 10 of 12 |
| raw milk | 67 | 25 | 12 of 12 |
| zoning | 589 | 46 | 12 of 15 |
| parking | 385 | 39 | 10 of 12 |
| vaccines | 1,224 | 51 | 9 of 12 |
| food service and food safety | 326 | 42 | 12 of 12 |
| dairy | 298 | 39 | 10 of 12 |
| occupational licensing | 1,247 | 48 | 10 of 12 |
| consumer protection | 2,656 | 50 | 9 of 12 |
| controlled substances | 3,128 | 52 | 8 of 12 |
| banking | 1,848 | 49 | 6 of 12 |
| ice cream shop zoning laws | 0 | 0 | none to judge; offers the four wider topics above |

That is 433 of 497 (87%). The order inside a state puts title matches first: the first five bills in Illinois, Texas and Washington for seven topics were nearly all on topic. "Banking" is the weakest: its phrases also sit in the subject lists of real estate and licensing bills, so no other topic offers it as a wider one. "Governance" and "controlled substances" come next; the word governance is itself vague and is read as open meetings, public records and ethics.

**What it misses.** Recall was not measured. A bill that uses none of the listed words in its title, short description or subjects is not counted. "Ice cream shop zoning laws" matches nothing as a whole; the page then says so, offers the wider topics, and lists bills whose full text holds the words.

## Consequence

- Adding or changing a concept changes counts, so check samples on real bills first. `test/k951-interpret.test.ts` guards the shape, not the relevance.
- The bill count is one grouped read (613 ms for guns, 2.6 s cold for energy). It runs only after a reader asks for a topic, loads after the page's form with visible progress, and is cached by the terms searched.
- Full-text search reads its date windows once for all topics and keeps them for a day (30 days at most). Finding them took 3.2 s and 34,883 blocks in production on each new narrow topic; the search itself takes about 0.1 to 1.5 s. Old dates give the same results, because a window is used only when it holds enough matches.
