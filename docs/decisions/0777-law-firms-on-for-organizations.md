# 0777 Law firms on the For organizations page

- Date: 2026-12-16
- Task: K-869
- Builds on: decisions 0078 (voice and audience), 0205 and 0447 (the page's layout), 0158 (client conflict check)

## Context

Decision 0078 names "Policy staff and lawyers" as a workspace audience: they come for exact bill text, version diffs, strike-and-insert amendment language, redlines, and committee history. The design spec's first table names the "Lawyer or policy reader". But `/for-organizations`, the one public page that sells the workspace, spoke only to lobby firms, advocacy groups, and campaigns. It said nothing about the features a law firm checks first: statute pages, word diffs, cited summaries, effective dates, and the client conflict check. All of these are built (K-62, K-68, K-72, K-168, K-194, K-574).

Two smaller gaps sat on the same page:
- The Firm plan line left out the client conflict check, and the Advocate line left out after-enactment dates. Spec section 11 sells both on those plans.
- Decision 0078 approved the closing line "Create an account or sign in to start a workspace", but the page still said "Sign in to create a workspace."

## Decision

1. The lede names law firms beside lobby firms, advocacy groups, and campaigns. It says where "your organization and each client" stand.
2. A **For law firms** section comes between the features and the plans. It is a two-column definition list in the features' style, with six built features. Each one ends with the plan it starts on:
   - Statutes and the bills that change them: free.
   - Word-by-word version changes: free.
   - Cited summaries: free.
   - Effective dates: Advocate and up.
   - Client conflict check: Firm.
   - Client guest access: Firm.

   The section closes with a link to `/law`.
3. The list holds only built features. Passage odds and vote predictions stay under "planned after the 2027 pilot" (decision 0078, rule on unbuilt features). The lobbying report helper is left out until the workspace has a page for it.
4. The Advocate plan adds "effective dates" and the Firm plan adds "the client conflict check". This applies on the page and in `PLAN_OFFERS` (shown in workspace settings), matching spec section 11.
5. The closing line uses decision 0078's approved wording, with Create an account first.
6. The meta description names client conflict checks and law firms.

The design spec's For organizations row now describes the new section.

## Consequence

- A law firm reading the page sees the record features it would check first, and which plan each one needs. It does not have to infer them from lobbying copy.
- The page has three sections instead of two. `apps/web/test/k384-controls.test.tsx` now expects the three headings and the new closing line. `apps/web/test/k869-law-firms.test.tsx` checks that the section lists only built features with their plans, and that the plan lines match spec section 11.
- No route, data, or price changes.
