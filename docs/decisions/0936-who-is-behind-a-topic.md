# 0936 Who is behind a topic's bills

- Date: 2026-12-25
- Task: K-1072. Builds on decisions 0710 (sponsor party), 0851 and 0934 (topic comparison), and 0861 (lobbying reports).

## Context

The owner asked for the topic comparison to show sentiment, legislators and lobbyists, not only how many bills there are.

## Decision

1. **A section under the results, public and workspace:** the first sponsor's party in each legislature, the ten legislators who are primary sponsors of the most bills, the ten organizations whose lobbying reports name the most, and the eight bills with the most testimony.
2. **Party is the first-listed primary sponsor's party when the bill was introduced,** as in decision 0710. A bill with no known party is counted as not known, never guessed.
3. **For and against are shown bill by bill and never added up.** Supporting one bill on a topic can mean the opposite of supporting another, so a total would look like public opinion and be wrong. For the same reason an organization's row says it lobbied, not which side it took.
4. **Testimony is counts only** (AGENTS.md rule 11).
5. **It covers every session held** and says so. The filters above it work on session dates that are read in the page, not in SQL.
6. **Three reads on their own connection,** once the counts have settled (K-1077), so a broad topic's people never slow its counts: sponsors, organizations, testimony. Each is kept by the words searched and has the same 8-second ceiling as the counts, so a part that is too slow says so and a part that fails is left out, without touching the others or the rest of the page. (K-1074. At first it was one read, which ran past the ceiling on the live site for "abortion".) Each takes the matching bills as one list, so Postgres reads their pages together rather than bill by bill.

## Consequence

- Testimony shows only where a legislature publishes sign-ins, which today means Washington.
- Lobbying shows only where a state's reports name bills.
- How members voted by party is not here. Reading every cast on every matching bill is too heavy for a page; it needs a precomputed table.
