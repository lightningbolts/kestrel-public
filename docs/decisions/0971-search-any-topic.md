# 0971: Search the law on any topic, not the ones tried

- **Date:** 2026-12-27
- **Task:** K-1196

## Context

Decision 0970 was tested on energy and AI only. The owner asked that comparisons be general.

- The prompts explained their rules with solar covenants and AI in hiring, which every topic's plan then read.
- The search was run on production for 16 laws on other topics in six states, such as noncompetes, raw milk, hazing and sports betting, with words written by hand. It missed Fla. Stat. § 627.42393 on step therapy. 334 sections held the topic's words, and the 60 taken were whichever the database gave first.
- Taking the 60 with the most rule words instead lost Mo. Rev. Stat. § 67.309, a law of 726 characters that holds one of the five words. Counting words favors long laws, and the first hundred already do.

## Decision

- Of the sections that hold one of the topic's names, the 60 shortest are read for each question, beside the hundred with the most rule words.
- No prompt takes an example from a topic a comparison was tuned on. A test names those words.
- A change to the search is tried on unrelated topics as well as the one that showed the fault.

## Consequence

- All 16 laws come in the first three places, and five are sent. Of the 11 energy and AI laws tried with the last stored plans, 8 come in the first three. The others are Fla. Stat. § 366.032 (7th), and Idaho Code § 67-6628A (8th) and KRS 117.322 (22nd), which say "synthetic media" where the plan did not.
- The search is general, but it can only find what the plan's words name.
