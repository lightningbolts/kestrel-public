# 0967: The D.C. Code comes from the Council's bulk XML, and cut law text is refused

Date: 2026-12-27. Task: K-1190. Changes decision 0663 for D.C. only.

## Context

The D.C. loader read `index.json` for each chapter. Those files are a table of contents: each
paragraph stops at about 80 characters, and a section with no numbered paragraph has no text at
all. The load of 2026-12-08 raised no error. It stored 11,862 of about 18,600 sections, and 96% of
a sample ended mid-sentence.

## Decision

- Read `DCCouncil/law-xml-codified`, which the Council's site names as the way to download the
  code. The code is in the public domain. The newest `publication/<date>` branch is chosen from the
  repository's list, and its commit is fetched as one archive (about 71 MB, two requests a load).
- A section with no text of its own (repealed, expired, not funded, recodified) is left out, as
  before. Title 99 holds versions that are not in force, and is left out.
- The Uniform Commercial Code is stored by article: `D.C. Code tit. 28, art. 1`, `D.C. Code § 28:1-101`.
- Every state load now refuses a batch in which no line is over 200 characters and most sections end
  mid-sentence. Both marks are needed: Wyoming breaks its lines, and Wisconsin's text is stored
  without its final period.

## Consequence

The next D.C. load replaces every section's text and adds about 6,700. A new load is needed for the
fix to reach readers. The check finds cut text, not missing sections.
