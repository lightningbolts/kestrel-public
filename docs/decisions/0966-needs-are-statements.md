# 0966: What an answer needs is a statement, not a word

- **Date:** 2026-12-27
- **Task:** K-1189

## Context

Since decision 0965 a plan lists what the law must say for each answer, and a reading quotes the section for each. That was tried with Claude Haiku, which wrote statements. The first run on Gemini (`gemini-3.5-flash-lite`) wrote single words: "prohibit", "restrict", "system". Of eight states begun, five were read and none got an answer. Delaware's tit. 25, § 318 makes covenants against rooftop solar void, and was still turned away.

## Decision

- A need holds three words or more. Shorter ones are left out of the plan.
- A plan with any loose need is asked for once more, told what was wrong. It shares the one repeat a refused topic has, so a run costs no more at the most. If the repeat gives no plan, the first stands without its loose needs.
- An answer with no needs left takes one quote and the second look, as before decision 0965.
- An answer whose label opens with "no", "none" or "without" needs law that says so, whether or not the model marked it.
- The stored version is now `l6`. Version `l5` is not shown as an older comparison: production held one, with five states and no answers.

## Consequence

- An answer whose two facts were both given as loose words is proved by one quote and the second look only.
- Not yet tried on Gemini. The first run after the deploy is the test.
