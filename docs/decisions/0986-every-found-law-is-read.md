# 0986: Every law the search finds is read

- **Date:** 2026-12-28
- **Task:** K-1216
- **Changes:** decisions 0970 and 0971, on how many sections are sent; decision 0978, on how two tries are put together.

## Context

A list of laws known by cite was made before any search ran: 78 laws on eight unrelated topics in twelve states, and 19 on energy and noncompetes from an earlier test. Then it was checked which of them reach the model. Four faults showed:

- Each state's text had room for 96,000 characters, filled section by section, up to 9,000 each and 18,000 for a very long one. It was full after about 15 sections. The ones after that were found, chosen and never sent.
- Each question sent five finds even when places were free. Known laws stood sixth and seventh.
- D.C. writes "non-compete" and the plan said "noncompete", which the word index takes for different words.
- Homeschooling was refused as a topic with too little law, though nearly every state regulates it. A small model names only some of the passages that answer a question, and others at each try. Each question was counted by its better try alone.

## Decision

- The room is shared: short sections are sent whole, and the rest get a part of what is left, cut around the words of the questions that found them. Each question's first two finds get three times the room of the others. Shared evenly, Minnesota's law on teaching at home was cut to its part on school records, and every answer from it was lost.
- The 24 sections chosen before are all still sent, those picked by heading too. Each question's next finds follow, up to 36. Sent in place of the headings, they pushed out Texas's minimum wage law, which only its heading finds.
- The room in all stays 96,000 characters, so a full state costs no more. A state whose finds left room before now fills it.
- A word is looked for joined, apart and with a hyphen. This is done for a list of common prefixes and for any hyphen, never for a topic.
- A state counts for a question when any try proved it, out of all the states any try read.

## Consequence

- The stored version stays `l11`: no comparison was stored under it before this change.
- A long section is shown in smaller parts than before. A quote is still looked for in the whole section.

## Measured

Offline, with Claude Haiku in place of the reader's model, on a copy of twelve states' law that held 17,157 sections. The copy has every section with the topics' words and not the whole codes, so production may rank a law lower.

- Known laws that reach the model: 94 of 97, and 85 of 97 before. On the eight topics picked beforehand, 76 of 78, and 73 before.
- The three missed share no name with the question: Conn. Gen. Stat. § 10-184 and Cal. Ed. Code § 48222 let a child be taught elsewhere and never say "home", and C.R.S. § 38-30-168 says "renewable energy generation device".
- Four topics answered once with each version (data breaches, minimum wage, texting while driving, homeschooling), with the same questions. Both answered 162 of 228. The change does not raise that number, nor the share that is right.
- Read against their quotes, about 23 of the new version's 225 answers were wrong or beside the question. Most rest on a special law, such as one on school records or insurers, used for a general rule. The older version makes the same mistake about as often.
- The law cited is better. Washington's data breach answers rest on the law for businesses and not the one for agencies, Florida's homeschooling answers on its homeschooling law, and Illinois's texting law is read, which it was not.
- Homeschooling had no comparison before, because too few states were counted for each question. It has one now.
