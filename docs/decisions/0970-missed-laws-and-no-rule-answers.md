# 0970: Missed laws, and answers that a state has no rule

- **Date:** 2026-12-27
- **Task:** K-1195

## Context

Version `l6` compared energy and AI on 42 states with Gemini (`gemini-3.5-flash-lite`). Every quote was real, but known laws were missing. Two causes were found.

- **The search.** A question on AI in campaigns was looked up by "deepfake", "candidate" and "election". Every election law holds the last two. The laws on AI came 6th to 32nd in eight states checked, and five are sent. In six of them, the law came first among the sections that also hold one of the topic's own names.
- **The second look.** Solar covenant laws in 12 states were found and quoted, then left out. The plan's answers overlapped ("voids covenants", "voids covenants and limits local bans"), and the second look was told to give none when more than one fits. An answer also asked for "void" where a law says "shall not prohibit".

All four answers that a state has no rule were wrong. Gemini copied "One plain sentence on what is counted" from the prompt. The page waited 48 seconds in all for a limit that is counted by the minute.

## Decision

- Sections that hold one of the topic's names take turns with the rest in each question's five places. They are also read when they fall outside the hundred with the most rule words.
- When a section meets more than one answer, both looks give the one furthest down an ordered list, or the first of an unordered one. What counts is the law's effect, not its wording. An exception that lets the barred thing go on in the ordinary case defeats the answer.
- No answer may say that a state has no rule. Such answers are left out of new plans and of stored comparisons, where the state is shown as not confirmed. A question may have a single answer; it is then unranked.
- Copied help is left blank. A plan that broke a rule code can see is asked for once more, in the one repeat it already had.
- One pause holds every state: 15 seconds, then 65 seconds up to three times. An answer in between starts the count again.
- The stored version is now `l7`.

## Consequence

- A state is never said to have no rule, even where a statute says so. Where a law preempts or permits something, that is worded as the rule it is.
- A run that meets a daily limit takes about three and a half minutes to say so.
