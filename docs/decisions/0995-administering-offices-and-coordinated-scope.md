# 0995: Administering offices, coordinated subject scope, and 1-state headline casing

- **Date:** 2026-12-28
- **Task:** K-1227
- **Changes:** decisions 0990 and 0992 (`COVERS`, `coversOf`, `LAW_VERSION`, and 1-state headline formatting).

## Context

Live `l13` comparisons across 42 held state codes surfaced four general issues affecting any topic:

1. **Administering offices misread as narrow limits:** Statewide laws that assign a duty to a central official or department (e.g., `Cal. Gov. Code § 11546.45.5` assigning the statewide state-agency AI inventory to the Department of Technology, or `Ala. Code § 41-28-4` assigning it to the secretary) were flagged as narrow (`May cover only the Department of Technology`, `For the secretary`).
2. **Coordinated and role-noun subject phrases demoted:** `coversOf()` demoted `"health plans and carriers"` (`RCW 48.43.830`) on a question about `"health benefit plans"` because `"carriers"` was not in `told`, even though `"A and B"` is a union at least as broad as `"A"`. Similarly, `"minor account holders"` (`Iowa Code § 554J.2`) on a question about `"consumers or minors"` was demoted because `"account"` and `"holders"` were not in `GENERIC_ACTORS`.
3. **Dropped citations on failed Look 1 checks:** When `done()` in `topicLaw.ts` converted remaining `s.failed` entries into doubts, it dropped `f.cite` even when `f.cite` named a real section sent to the model.
4. **1-state headline capitalization:** `TopicPolicies.tsx` blindly lowercased the first character of `answer.label` after `"1 state: "`, turning `"Attorney General enforcement"` into `"attorney General enforcement"` and `"AI disclosure required"` into `"aI disclosure required"`.

## Decision

1. **Administering/enforcing offices in `COVERS`:** `COVERS` states that naming the official, board, or department that administers, enforces, or carries out a statewide rule does not make the rule narrow when the rule itself covers all the question asks about.
2. **`account holder(s)` & unqualified unions in `coversOf()`:**
   - Neutral `"account holder(s)"` is stripped only when checking if `who` already names the question's subject (so `"minor account holders"` is `"all"` while `"account holders"` alone stays `"some"`, and distinct regulated groups like `"Medicaid recipients"` vs `"Medicaid providers"` remain distinct).
   - When `who` is a coordination (`A and B` / `A or B`), if `limit` itself carries no narrowing qualifier, at least one clause is a complete subject match (multi-word match or single-word peer clauses, preventing shared modifiers like `"health"` in `"health and disability insurers"` from promoting), and no remaining clause contains digits or narrowing qualifiers, `coversOf()` returns `"all"`.
3. **Preserve valid `f.cite` in `topicLaw.ts`:** `done()` keeps `f.cite` on `s.failed` doubts whenever that cite matches a section in `s.sections`.
4. **`lowerLead()` for 1-state headlines:** Preserves leading acronyms (`AI`, `U.S.`) and multi-word capitalized titles (`Attorney General enforcement`) while lowercasing normal sentence-case labels (`Non-human status disclosure` -> `non-human status disclosure`).
5. **Versioning:** Bump `LAW_VERSION` to `l14` and include `l13` in `OLDER_LAW_VERSIONS` (`older: true`).

## Consequence

Statewide rules administered by a central office or phrased with role nouns or broader unions are no longer falsely demoted to `No general rule found`, failed Look 1 checks keep valid section links where available, and 1-state headlines render proper nouns and acronyms cleanly.
