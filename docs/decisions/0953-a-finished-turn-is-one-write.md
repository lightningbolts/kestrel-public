# 0953 A finished turn is one write

- Date: 2026-12-26
- Task: K-1131. Changes how decision 0728's chats are saved, not what they hold.

## Context

A finished turn was saved in up to three requests, one after another: the chat, the question, the answer. A reader who left the page as the answer arrived ended them midway. In a real browser against a slow server, a new chat was kept empty and an older chat kept the question alone, and the answer was lost.

## Decision

1. **The question and the answer are sent together,** with the chat itself on its first turn, and stored in one transaction: all of it or none.
2. **The browser is asked to finish the request** after the page closes (`keepalive`). Browsers allow this for 64 KB; a larger turn is still one request, but leaving at that moment can stop it.
3. **The answer's time is a microsecond after its question's.** Messages are read by time and then by id, and ids made in one millisecond sort at random.
4. **One message at a time is still accepted,** for pages opened before this.

## Consequence

- A chat has room for a turn only when both messages fit under its 200.
- The create route now also refuses a body that repeats the reader's key.
- Chats that already lost an answer cannot be repaired: it was never sent.
