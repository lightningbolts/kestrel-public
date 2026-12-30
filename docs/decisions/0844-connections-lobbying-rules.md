# 0844 Lobbying and rules in the connections explorer

- Date: 2026-12-22
- Task: K-943. Builds on decisions 0787, 0790, 0794, 0795 and 0807 (the connections explorer),
  0839 and 0843 (rules), and 0840 (public lobbying pages).

## Context

The connections explorer mapped bills, legislators, committees and statutes. Lobbying (K-939) and
rules (K-938, K-942) were stored but could not be reached from it, so a reader could not see which
organizations lobbied a bill, who they hired, which agency wrote the rule a bill led to, or what
statute that rule rests on. A busy bill has hundreds of lobbying organizations; drawn as-is, the
150-node web would hold nothing else.

## Decision

1. **Four new kinds.** `organization` (`core.orgs`; a merged org opens the one it was merged into),
   `lobbyist` (a lobbyist or firm by its rollup key, `pdc-…`, `lda-registrant-…`, `lda-lobbyist-…`),
   `rule` (a rulemaking by its id, a filing id that opens its rulemaking, or one code section by its
   `core.rule_nodes` id; the node says which in `ruleType`), and `agency` (`core.agencies`). Each
   works as a center, expands in place, and takes part in Web, Tree, Table, the path finder, the
   pickers, and recent picks. An unknown kind is a 400.
2. **Ten new edges, each with its proof.** Organization lobbied on bill (`lobby_org_bills`, filings
   and latest period; proof: the newest filing), organization signed in on bill (`testimony`,
   position counts; proof: the bill's hearings), organization hired lobbyist or firm (its newest
   period's `filer_list`), lobbyist or firm named a bill (`lobby_filer_summaries.bills`, proof: its
   newest filing naming the bill), organization lobbied a federal agency (`lobby_org_summaries.agencies`
   matched to `core.agencies` by exact name key), agency filed rulemaking, rulemaking rests on or
   carries out a statute, rulemaking follows from a bill, rulemaking changes a code section, and code
   section rests on or cites a statute. Every edge carries `proof: {label, href}`; the side panel and
   the table link it.
3. **Ranked and capped, with exact counts.** Each group has a quota (for a bill: 8 lobbying
   organizations by filings, 6 signing-in organizations by sign-ins, 4 lobbyists, 6 rulemakings) and
   reports `more: {edge, kind, shown, total, label}` with the exact total, shown as "+N more …". The
   150-node cap on expansion now gives each kind a fair share (an equal share, with a kind that needs
   less giving the rest to the others), keeps a node only when a kept node links to it, and says how
   many of each kind it left out.
4. **Shape, not only color.** Organization: square (`--ink-2`). Lobbyist or firm: diamond
   (`--muted`). Rulemaking: triangle (`--s3`); code section: the same triangle hollow. Agency:
   wide bar (`--ink-2`; a hexagon this small read as a dot in the screenshots). Each fill is 3:1 or more on `--surface` in both themes (checked in the test).
   Party colors stay with legislators. A sign-in line is navy only when every one of the
   organization's own sign-ins was pro, amber only when every one was con; a lobbying report names a
   bill, not a position, so no lobbying line is ever navy or amber. The new chips (Lobbying,
   Testimony, Rules) and legend entries appear only when the map holds them, so a legislator's map
   keeps its five chips.
5. **Indexed reads only.** Every new read runs under the explorer's 3-second statement timeout and
   its own savepoint. Two reads had no index, so migration `k943_connections_lobby_rules` adds
   `core.agency_name_key(text)` (lower case, a trailing parenthetical dropped, punctuation as space,
   a leading "the" dropped: the Federal Register loader's key), `core.lobby_us_agency_keys(jsonb)`,
   a GIN index on the latter over `lobby_org_summaries.agencies` (an agency's map finds the
   organizations that lobbied it), a trigram index on `core.agencies.name`,
   and a prefix index on `lower(name)` for two-letter searches (the picker).
   `test/k943-connections-plans.test.ts` seeds tens of thousands of rows and fails on any full scan of
   a large table in the plan of any new query.
6. **Empty tables say so.** A center of a new kind whose source tables hold nothing yet says it in
   plain words ("No rule filings are stored yet, so this agency's rulemakings cannot show.").
7. **Pickers.** The global search's lobbying rows become organizations or lobbyists. Rules and agencies
   are not in the global search on this branch (K-941 adds them), so `/api/connections?q=` answers
   rulemakings (filing title trigram and search vector), code sections (cite prefix), and agencies
   (name trigram); the picker shows up to four of these after the search's own. When K-941 lands, its
   `rules` and `agencies` rows map to the same kinds.
8. **Pages.** The bill page's connections panel lists the top five lobbying organizations, signing-in
   organizations, and rules, asked for after the page loads (`?only=lobbying-rules`), so the page's
   first render reads nothing new (decisions 0831, 0836). A bill with no related bills still gets the
   section when lobbying, sign-ins, or rules name it. Organization and lobbyist pages link "See
   connections". The rule and agency pages are K-941's; their link is left to that branch.

### After the outside review (2026-12-22)

9. **Links use the rules pages' own helpers.** This branch lands after K-941 (PR 1009); its
   migration follows `k941_rules_search`, and every rules link is built with `rulePath`,
   `ruleFilingPath`, and `ruleAgencyPath` from `lib/data/rulesKinds.ts`. A browser test opens each
   rules link the explorer draws and fails on "Page not found".
10. **Federal individual lobbyists.** The rollup keys a bill's filings by firm (`lda-registrant-…`)
    and its individual lobbyists apart (`lda-lobbyist-…`), so a bill's lobbyists and a federal
    lobbyist's proofs are read from the LDA tables (`lda_bill_mentions` by bill,
    `lda_activity_lobbyists` by lobbyist), counting only each report key's newest posted filing, the
    rule the rollup itself uses. Only reads changed; the rollup tables keep their shapes.
11. **The proof is the record that makes the link.** A rule's link to a bill is proved by the newest
    filing that cites the bill, not the rulemaking's newest filing.
12. **Sign-ins count people.** Each testimony row carries `people_count`; counts and ranking use its
    sum, in the bill pages' words: "Signed in: 25 people supported it". Individuals stay counts.
13. **Every pair is read directly.** The path finder reads each pair of kinds a new edge joins by its
    own index, so two records past each other's quotas are still linked.
14. **Quotas count live records.** A removed bill, statute, or code section is dropped before a
    group is ranked and counted, so a live record past several removed ones still shows, and "+N
    more" never counts what cannot be drawn. A filer's total is its rollup `bill_count`, since its
    bill list stops at 500.
15. **Searches of two letters** match the start of an agency name and whole words of a filing only;
    a substring needs three letters in a row, so a trigram index always has something to look up.
16. **The map is rebuilt from every open expansion.** Each expand or collapse recombines the loaded
    graph with every open expansion, so the cap's counts are exact and every expansion keeps its
    ranked groups (naming its record) and sources. A record that no longer links back to the loaded
    graph is dropped, and an expansion whose record left the map is closed. A slow center or path
    answer that a newer request replaced is ignored.

## Consequence

- Lobbying and rules sit on the same map as bills and law, each line provable from its record, and a
  busy record stays readable.
- An LDA agency name that does not match a Federal Register agency name exactly links nothing:
  certain matches only. Only an organization's top agencies (the rollup keeps its twenty most-named
  per jurisdiction) are searchable from the agency side.
- Washington's "lobbied" field (free text in PDC L-2) is not matched to agencies.
