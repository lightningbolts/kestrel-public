# 0864 The words on the home and organization pages are Neon's, and new words there follow their style

- Date: 2026-12-22
- Task: K-965
- Changes: decision 0857 (its pages keep their layout; their words are replaced); design spec section 9 (words)

## Context

The owner said the home page and `/for-organizations` read like AI writing and had Gemini Neon rewrite them. The owner asked for Neon's text to replace ours, at the owner's request on 2026-12-22.

## Decision

- The headings, buttons, ledes, step and feature text, source lines, empty states, plan blurbs and questions on `/` and `/for-organizations` are Neon's words, applied as written. Nobody rewords them to taste. A change to those words is the owner's call.
- Two strings were left as they were because another change surrounds them: the map's legislature picker label (`map_pick`) and the position demo's label (`t_label`). They take Neon's words in a later change.
- New words on these two pages keep to the style Neon's text shows:
  - Speak to the reader as "you" and use contractions (it's, you'll, aren't).
  - Use plain, spoken verbs: "Take a bill", "Hook up", "Dig into", "Look up", "Browse", "Set up".
  - Join clauses with commas and "and", not colons or semicolons, in running text.
  - Say the thing once, with no stacked lists of nouns where a sentence will do.
- The rules in AGENTS.md section 8 still hold over this style: Aye and Nay, a plain word a lobbyist would use, an as-of time and a source on every panel, no filler copy.

## Consequence

Tests that assert these words assert Neon's. The wording of dates, counts, names and links is unchanged, so every number still links to the bills behind it. Neon's text builds some lines from live values (the position demo's "Currently {status}") and reads awkwardly when the value is capitalized; the owner can ask Neon for a fix.
