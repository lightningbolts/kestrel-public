# 0940 The law on any topic, compared with the reader's own model

- Date: 2026-12-26
- Task: K-1082. Builds on decisions 0934 (abortion's readings), 0681 (readers bring their own key) and 0935 (the assistant's law tool).

## Context

Kestrel compared what state law says on one topic, abortion, from readings kept in the repo. The owner asked for something that handles any topic, on the public page and in a workspace, instead of readings added one topic at a time.

## Decision

1. **A signed-in reader's own model reads the law,** on their key, when they press "Compare the law". The page says about how many requests that takes before it starts, and it can be stopped.
2. **Two kinds of call.** The first plans the comparison: three to five questions on which states differ, each with answers from least to most strict, and the phrases a code would use in its headings. The rest read one state each, from at most 14 sections of its code.
3. **An answer stands only on words of the law.** Code finds the quote word for word in the section the answer names, and every number in the detail in that section. An answer that fails is dropped, never repaired.
4. **The result is kept for everyone,** public page and workspaces alike, so nobody pays for it twice. It holds statutes and readings only: no reader, no key, no prompt. A state is read again when its reading is 90 days old and a reader asks.
5. **"No answer found" is its own answer.** It means no section with a matching heading answered the question. It is never drawn or counted as "no rule", and neither is a state whose code Kestrel does not hold.
6. **"Overall" averages the questions,** each counting the same, and leaves out a state that answers fewer than half of them. It is the first view, because how strict a state is on the whole is the first thing a reader asks.
7. **Its own daily limit** (AGENTS.md rule 18): 300 calls a user in 24 hours, about six comparisons. The other daily limit would be used up by one.
8. **Abortion keeps its own readings,** which cover states whose code Kestrel does not hold and name court rulings. They are never replaced by a model's.
9. **The assistant answers from the same store.** For a topic nobody has compared it says so and links to the button.

## Consequence

- Sections are found by their headings, because the codes' full text has no word index. A rule under an unrelated heading is missed: Washington's class 3 e-bike age limit sits in a driver's license section. That shows as "No answer found".
- A model can choose the wrong section or misjudge an answer. The page says so beside the results, and every answer links to its section.
- Court rulings, agency rules and local law are not read.
- Tried on real sections on electric bicycles from Colorado, New York, Texas, Utah and Washington: every answer kept had its quote in the section named.
