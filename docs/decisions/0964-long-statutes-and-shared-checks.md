# 0964: Very long statutes are read whole, and states may share the second look

- **Date:** 2026-12-26
- **Task:** K-1186

## Context

The word index of decision 0963 holds the first 200,000 characters of a statute, and a phrase's place is sure only in a text's first 16,383 words. Of 1.62 million texts, 213 are longer than 90,000 bytes. Illinois's power procurement law, 20 ILCS 3855/1-75, holds "equity accountability" only past what the index can place.

A comparison also makes two requests for each state, one to read and one to check. The owner asked whether states can share requests, and that readers may choose, if the answers stay as accurate.

## Decision

- A small partial index, `statutes_long_bodies`, lists the texts over 90,000 bytes. A state's own are always candidates. Every candidate is searched in parts of 50,000 characters, each 1,000 over the last, so no phrase falls between two. A phrase counts once however many parts hold it.
- A long section is cut for the model around each phrase in turn, those of the question that found it first, so a common phrase cannot use up the room. Texts over 50,000 characters get 18,000 characters instead of 9,000.
- The reader may choose "Fewer requests". Up to five states then share the second look. Each state's law is still read in requests of its own, and each answer is still judged alone, from its own section. "One state at a time" stays the default.
- A shared check that cannot be read is asked for once more. If it still cannot, those states are not stored and can be read again. A failure in one state's own reading is only that state's.

## What was measured

78 real sections from 42 states, on solar bans and deposit deadlines, many of which do not answer the question. Claude Haiku checked them one state at a time and five at a time, twice each, against Claude Sonnet one at a time.

| Way | Same as the reference | Answered differently | Left out |
| --- | --- | --- | --- |
| One at a time | 150 of 156 | 6 | 0 |
| Five at a time | 150 of 156 | 5 | 1 |

The disagreements were on sections open to more than one reading. The trial is small, covers two questions and one maker's models, and measured only the second look. It does not show that every model does as well.

## Consequence

- For 42 states a run takes about 85 to 128 requests one at a time, and about 52 to 104 with fewer. The page gives both ends for what is left.
- Reading states in shared first requests was not built: each state's sections fill a request already.
