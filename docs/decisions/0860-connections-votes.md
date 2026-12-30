# 0860 Votes in the connections explorer, and the graph first

- Date: 2026-12-22
- Task: K-958. Builds on decisions 0787, 0790, 0794, 0795, 0807 and 0844 (the connections explorer),
  and 0279, 0515 and 0689 (the member vote counts).

## Context

The connections explorer had no vote link, so it could not say who votes like whom, where a member
left their party, or how a member voted on a bill. With nine kinds of link its filters and key also
filled the first screen: a 1440x900 window showed the graph's top edge, a phone none of it.

## Decision

### Who votes like whom (`ml.member_vote_pairs`)

1. **What is compared.** Standing floor roll calls (`record_kind = 'roll_call'`, no committee, not
   removed) of one chamber in one session, and only the ones that were contested: at least 10 percent
   of the aye and nay votes were on the losing side. Every cast counts toward that, linked to a person
   or not. Two members are compared on the roll calls where both voted aye or nay; `same` is how many
   they voted alike on. A present, absent, excused or paired vote is not compared.
2. **Which session.** Per chamber, the newest session with at least 20 contested floor roll calls,
   looking back at most four sessions that have roll calls.
3. **Who.** Members who sit in that chamber now. A member who changed chambers is compared in the
   chamber they sit in now. A member who left has no rows, and is in nobody else's.
4. **Party** is the one printed on the member's newest contested roll call of that session, not today's.
   Independents and nonpartisan members have no other party, so they are in no cross-party list.
5. **What is stored.** At least 20 roll calls compared, then up to 5 closest in the chamber
   (`closest`), 5 closest from another party (`cross_party`), and 3 furthest apart (`furthest`) who
   are in neither of the others. A tie goes to the pair compared more often, then to id order.
6. **How.** The job reads a session's casts once, grouped by vote, party and side, and counts pairs
   with Python integers as bit sets (the ml service has no numpy, and none was added). It runs inside
   the member votes refresh, only for a legislature whose votes changed; a chamber is skipped without
   reading its casts when its stored session was not recounted and the members sitting now are the ones
   it was last counted with (`ml.member_pair_rosters`, one row per chamber). So a member who joins or
   returns causes a count, as one who leaves does. Only rows that differ are written.

### Vote links

7. **Three links.** `votes_with` (legislator to legislator, "Votes together: 84% of 212 contested
   votes", always with the count, linked to that member's voting record), `vote_break` (legislator and
   bill, "Broke with party: Nay on final passage", linked to the roll call), and `voted` (the path
   finder: "Voted Nay on final passage, March 3, 2026", linked to the roll call). There is no public
   page that compares two members, so the first links the other member's votes.
8. **From a legislator:** their stored pairs, and their 8 newest breaks on bills in their newest
   session, with the stored count of the rest. The votes job keeps those 8 per member and session in
   `ml.member_newest_breaks`, keyed by member, session and date, so the read is the same size whatever
   the member's history. They are not new columns on `ml.member_party_breaks`: that table is assumed to
   hold about 1 million rows (21.7 million casts, about 1 in 20 a break), and filling and indexing it
   would lock and rewrite it, while a new table starts empty and takes at most 8 rows a member and
   session. **From a bill:** the members who broke with their party on its newest floor roll call (the
   vote the bill page draws), at most 8 with the parties taking turns, the exact count of the rest, and
   one link to the full roll call. A party's side on a roll call is the majority of its aye and nay
   votes, the rule `ml.member_party_breaks` uses. Two rules keep the words true:
   - A source can correct a vote after the last count. Each of the 8 is checked against the casts stored
     now, and only an Aye or a Nay against the party's majority is called a break; any other is dropped
     from the list and from the count. The path finder works out the majority the same way.
   - On a bill, breaks are counted from the casts before anyone is looked up. Those not linked to a
     legislator are counted in a sentence of their own, and "Nobody broke with their party" is said only
     when the count is zero and every Aye and Nay has a party.
9. **The path finder** reads the member's own cast on the bill's newest floor roll call they voted on.
   It replaces a break link, which says less, and sits beside a sponsorship.
10. **Agreement is not support.** Vote lines are neutral in color; red and blue stay with party, navy and
    amber with stated positions. The key says that voting alike does not say two members agree.
11. **No votes, said once** under the graph: a member with none counted, a bill with no floor roll call,
    and a bill nobody crossed on. For a member with none, only the chamber's 5 newest floor roll calls are
    looked at, so the words speak of those and never of the whole chamber.

### The page

12. **Above the graph:** the two pickers, one row of questions, and the Web, Tree and Table switch. A
    traced path takes the questions' place, because it is the answer to what the reader asked.
13. **A question is a set of link kinds** and a real link (`ask=` in the address). Only questions the
    record's own loaded links answer are offered. The orders, in which the page prefers to open:
    - Bill: who is working on it, who crossed party lines, what law it changes, what is like it.
    - Legislator: who votes like them, where they broke with their party, what they sponsored.
    - Organization: what they lobby on, who lobbies for them, which agencies.
    - Lobbyist or firm: who they lobby for, which bills.
    - Rulemaking: which law is behind it, what sections change. Code section: which law, which rulemakings.
    - Agency: what rules it filed, who lobbied it. Statute: which bills change it, which rules rest on it.
    - Committee: who sits on it.
14. **The strongest answer** is the first in that order with at least 3 links; if none has 3, the one with
    the most. A map with 6 records or fewer around its center opens on Everything: all of it already
    fits, and a question would only hide part of it.
15. **The first view** draws at most 16 records (6 on a canvas under 480 px), the kinds of link taking
    turns, with "Show all" in the graph's toolbar. The table always lists every link. A line under the
    graph names the groups drawn and what the question leaves out. Two records sit to the sides of the
    center, so neither has its own line where its name goes.
16. **On a phone** the table comes first until the reader picks a view, which stays in the address
    (`view=`). The server cannot know the screen, so it sends both and the style sheet shows one.
17. **A pinned record keeps its place** through a question, a filter, or "Show all" that takes it off the
    graph and brings it back. Unpin, Organize, Collapse all, another view, or another record lets it go.
18. **Names** sit below, above, or beside their record, or in a corner between two lines, wherever they
    cover no line, record, or other name. With no free place a name drops its second line, then the
    others drop theirs, then it goes, and shows on hover or in the table. Before the corners, four
    evenly spaced lines always hid the center's own name. A corner
    where the name would nearly touch another record is refused, because it would read as that record's.
    Maps over 24 records skip the extra tries. A number sits beside its own line, never on one.

## Consequence

- Web requests read `ml.member_vote_pairs`, `ml.member_newest_breaks` and `ml.member_session_votes` by key,
  and `core.vote_casts` only by vote, or by person and vote. `test/k958-votes-plans.test.ts` fails on a
  full scan of a large table, any other read of the casts, or a read of 500 blocks or more.
- The three tables are empty until the first member votes refresh after the migration (within a day for a
  current session, a week for an old one). Until then a legislator shows no pairs, and their breaks as a
  count alone.
- A question changes the filters; a filter changed by hand leaves no question marked, and is not kept in
  the address.
