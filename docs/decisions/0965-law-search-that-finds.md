# 0965: Words tried on the law first, and proof for every part of an answer

- **Date:** 2026-12-26
- **Task:** K-1187

## Context

The owner's second energy comparison left many states blank or wrong, for three reasons:

- **Slow searches.** The word index holds no positions, so a phrase made the database read every text with its words, in all states. Texas took 74 seconds and was cut off.
- **Laws missed.** The model chose search phrases no code uses. Several solar access laws say only "solar collector", which it never asked for.
- **Answers half proved.** One answer said "audit and guarantee required". Seven states got it from sections that never mention an audit, since one quote was enough.

## Decision

- **Two lists of words.** Each question has names of its subject (`about`) and words of a rule (`says`). A section must hold one of each. The index is asked for words, never phrases. It counts how many rule words each section holds, and only the 100 likeliest for each question are read.
- **Order.** A section ranks by how many rule words stand near a name, and how near, then by its heading. A name's words apart from each other count half.
- **Words tried first.** After planning, the database counts what each word finds and in how many states, and lists the names state codes print in their headings. The model then betters its words in one more request. Words that find nothing, or more than 8,000 sections, are pointed out to it. If this step fails, the first plan stands.
- **The state in the index.** `statutes_state_words` replaces `statutes_body_words`. It holds the state beside the words, through `btree_gin`, so a lookup reads one state's matches instead of all 42. The old index is dropped in a revision of its own, once the new one stands.
- **One quote for each need.** The plan lists up to three things each answer needs. A reading must quote the section for each, word for word, or it is not kept. An answer that says the law is silent or requires nothing needs a section that says so.
- Stored comparisons in the older format stay until the reader runs "Compare again".

## What was measured

Read-only, on production, before the new index:

| Check | Before | After |
| --- | --- | --- |
| Texas, a four-question search | 74 s | 3.6 s |
| 26 known solar access laws in the top five | 16 | 26 (21 first, all in the top three) |
| "Audit and guarantee" given with no audit in the section, 7 states that had it | 7 | 0 |

- Counting half for a name's words apart moved the savings contract laws of Montana, South Carolina and New Mexico from 11th, 8th and 4th to 1st, and moved no solar law.
- A plan with four broad questions took 5.4 s for Washington, 3.5 s of it in 32 index lookups across all states. On made-up data the new index cut one such lookup from 27 ms to 3 ms.
- Answers were read by Claude Haiku for 16 states. Readers use models of their own choice, which may do better or worse.

## Consequence

- A comparison makes one more request, two at most: 86 to 129 for 42 states one at a time, 53 to 105 with fewer requests.
- Fewer states may get an answer to a question, since half-proved ones are now left out and the page says so.
- Arizona holds the text of 6,691 of 25,158 sections and Kansas 27,989 of 43,317, so a blank there may be a law Kestrel does not have.
