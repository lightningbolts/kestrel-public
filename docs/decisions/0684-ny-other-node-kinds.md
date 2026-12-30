# 0684 New York node kinds outside the stored levels

- Date: 2026-12-09
- Task: K-693

## Context

`core.statute_nodes.level` is a closed set (title, subtitle, division, part, subpart, chapter,
subchapter, article, subdivision, section). The New York Senate API also returns RULE,
JOINT_RULE, SUBARTICLE, PREAMBLE and MISC documents (the legislative rules laws, the
Constitution, Education Law and others). On 2026-12-09 six laws failed to load on the level
check, and an unlabelled kind took the law's own cite. A rules law also numbers its sections
again under each rule, so two sections shared one cite.

## Decision

- A kind outside the set is stored as `part`; its cite keeps its own label (`rule 3`,
  `joint rule 2`, `subart. 1`, `preamble`, `misc.`), and any other new kind is cited by its own
  name, so no node takes the law's cite.
- A section under a rule or joint rule is cited under it: `N.Y. Asse. Rule. Law rule 2 § 1`.
- The level set is unchanged; no migration.

## Consequence

Every New York law loads. The stored level of these nodes is approximate (`part`); the cite and
heading carry the real name.
