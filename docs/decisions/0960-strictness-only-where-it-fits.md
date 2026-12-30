# 0960 A topic is ranked by strictness only where strictness fits

- **Task:** K-1182
- **Date:** 2026-12-26
- **Changes:** decision 0940, which gave every topic an overall strictness view.

## Context

Every comparison was headed "How strict is each state on ...?" and averaged a state's answers into one strictness score. That reads well for abortion or firearms, where the law limits one thing. On energy the questions are separate (what utilities must buy, what is subsidized, who sets rates), so the question means little and the average means nothing. The owner asked for this framing only where it makes sense.

## Decision

- Before anyone has compared a topic, the heading asks "How does state law on X compare?". Nothing is assumed about the topic.
- The plan's `strict` clause is optional. The model gives it only when every question asks how far the law limits or demands one thing, and leaves it out when unsure.
- With the clause, the page keeps the Overall view. Without it there is no Overall view and no score; the page opens on the first question, and the reader moves between questions as before.
- Answers still run from least to most of what their own question asks about, so the map's shades keep their meaning.
- `LAW_VERSION` stays `l2`. The one comparison stored under it, on artificial intelligence, has a clause that fits, and 42 states were read for it on a reader's key.

## Consequence

Whether strictness fits is the reader's model's judgment. A wrong "no" loses only the Overall view; the questions and readings are the same.
