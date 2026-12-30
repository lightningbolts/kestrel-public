# 0981: A third reading settles what two leave open

- **Date:** 2026-12-28
- **Task:** K-1212
- **Changes:** decision 0978, on steps that are numbers and differ.

## Context

Each law is read twice, and an answer is shown when both readings give it with words from the law. Where they differed, the state was left blank as "not confirmed". On the energy comparison of 38 states run on Gemini, 32 of the 36 withheld answers were such differences, at least eight of them on well-known laws. Offline, on six unrelated topics and twelve codes, 72 of 336 were withheld.

The owner also pointed out that two readings that differ can both be right: a law may give one deadline in one case and another in another.

## Decision

- A third reading takes only what the first two left open, all of it in one request for a batch. It is shown both answers without saying whose they were, and must prove its own.
- An answer is confirmed when the third reading and one of the first two give it. "None" needs two readings that found nothing. An answer only one reading gave is never shown as the state's.
- Several answers may be confirmed together, each with its own words: always for a question of kinds, and for a scale whose steps are numbers, which then shows "Depends on the case". A scale of other steps keeps the furthest.
- The third reading first writes what the section is about and what is asked. A law on another thing gives no answer. A rule for one small corner, where a reading had found nothing, stays unconfirmed.
- It reads each quote again by itself and says whether it states the answer, the opposite, or something else. Only the first counts. Copied right is not the same as proof: "shall not be liable" was quoted for a party being liable.
- A quote that names a length of time must fall in the step it is given for. "Within three weeks" is not "15 days or less". Code checks this for every reading.
- What is still open is shown as "Unconfirmed", with the possible answers, the law and its words, and a line that readings differed and more than one may be right. It is not counted or colored as an answer.
- When the third request fails, everything already paid for is kept, as unconfirmed.

## Consequence

- A state read alone takes at most four requests, and a group of n states at most 2n + 3. The limit for one comparison is 400 requests.
- The stored version stays `l11`: no comparison was stored under it before this change.

## Measured

Offline, on real sections of twelve codes, with Claude Haiku. The first two readings are made afresh in each run, so the runs differ by chance as well.

| Run | Answered, of 336 | Unconfirmed |
| --- | --- | --- |
| Before (decision 0978) | 208 | 72 |
| Third reading alone | 243 | 15 |
| With the check of what the section is about | 244 | 18 |
| With the check that each quote states its answer | 218 | 37 |

- The strictest version was kept, though it answers fewer. In the run before it, about 7 of 69 settled answers were wrong or misleading. In its own run it was about 5 of 61, one of them a wrong deadline that code now refuses.
- Of 60 answers that the first two readings agreed on, sampled from the same run, about 5 were wrong or misleading too. Settled answers are about as right as the others: some 92 in 100. That is one person's reading of each quote against its law, not a lawyer's.
- The length-of-time check refused 2 of 1,056 kept answers over three runs, both wrong.
- Still wrong at times: a landlord who may keep the interest read as interest owed, and a law on one trade or program read as the state's rule. AI, where fewer states have law, had 1 of 5 questions answered by half the states in the last run, and 3 of 5 in the two before.
- Not measured on the model most readers use, or on all codes.
