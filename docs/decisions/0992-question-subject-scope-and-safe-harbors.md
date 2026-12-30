# 0992: Recognize question subjects in scope checks and capture safe-harbor disclosure laws

- **Date:** 2026-12-28
- **Task:** K-1224
- **Changes:** decisions 0990 and 0991 (how `coversOf` judges question-level subjects, how `NOT_AN_ANSWER` treats disclosure safe harbors, and `LAW_VERSION`).

## Context

Live `l12` comparisons on `AI` (42 of 42 held codes read) exposed two recall losses:

1. **False narrow-scope demotions:** `toldBy()` passed only `[answer.label, ...policy.about]` to `coversOf()`, omitting `policy.question` and `policy.help`. As a result, Nebraska's statewide healthcare AI law (`Neb. Rev. Stat. § 44-5443`) was demoted to `No general rule found` (`For utilization review agents`) on a question explicitly about utilization review organizations, and Nebraska's minor-chatbot law (`Neb. Rev. Stat. § 86-1803`) was demoted because `limit: "An operator"` passed `standsIn()` even though `COVERS` states that everyday regulated-actor words like `operator` do not make a rule narrow.
2. **Missed political deepfake laws:** Known state statutes (e.g., MN, ND, MT, NM, WA, TX) were missed because `concepts.ts` omitted `synthetic media` and `digital replica` from `ai`'s `terms`, and `NOT_AN_ANSWER`'s rule against answering from exceptions conflicted with laws drafted as *"unlawful unless it includes a clear disclosure."*

## Decision

1. **Question-subject scope check (`subjectTold`).** `toldBy(policy, key)` includes affirmative non-common words from `policy.question` (excluding `help` and excluding words belonging to other answers' labels), preserving discrimination when a question contrasts groups across answers (e.g., `"Every paddler"` vs `"Children"`) while recognizing the question's shared subject as general.
2. **Generic regulated-actor nouns (`GENERIC_ACTORS`).** `operator`, `provider`, `entity`, `business`, `company`, `organization`, `agent`, and `user` (singular/plural; keeping `owner` distinct from `operator`) are treated as generic actor words in `scope.ts` rather than narrow limits.
3. **Safe-harbor disclosure rule.** `NOT_AN_ANSWER` explicitly states that a prohibition allowing an act only if a disclosure, notice, consent, or other step is given sets a rule requiring that step.
4. **AI statutory synonyms & versioning.** Added `synthetic media` and `digital replica` to `ai`'s `headings` in `concepts.ts` (keeping `terms` at 6 per `k951-interpret`), included extra `headings` in `lawTopic().meaning`, updated `WORDS_RULE` to carry relevant `<meaning>` synonyms into `about`, and bumped `LAW_VERSION` to `l13` with `l12` kept in `OLDER_LAW_VERSIONS` (`older: true`).

## Consequence

Statewide laws covering the exact actors a question asks about are no longer falsely demoted to `No general rule found`, and safe-harbor disclosure / synthetic-media laws are surfaced and counted cleanly.
