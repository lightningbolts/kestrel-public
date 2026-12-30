# 0755 On-device chat may propose adding a bill to a list

## Context

Decision 0722 kept proposal tools out of the on-device loop: Gemini Nano is small, and an action should not rest on its tool choice. The owner asked for agentic workspace actions to work and be tested in multi-turn chats (2026-12-13, K-837). For example, "what's on my lists?" followed by "add Washington HB 1960 to the first one".

## Decision

The on-device loop may show one kind of card, `propose_add_to_list`, under these rules:

- **Who:** a paid reader who is not a client guest. These are the same plan checks as the keyed loop (`proposalsAllowed`).
- **How it is chosen:** the model never chooses it. The tool is withheld from the model's tool list. The loop plans the card itself, only when the question asks to add a bill to the list read in the previous turn and `get_bill` has resolved that same bill (`onDevice/followup.ts` `listProposal`).
- **What the server does:** the card is built by the same `buildProposal` the keyed loop uses, which writes nothing.
- **What makes the change:** the change still happens only through Confirm, which calls the existing app route. Row-level security, the audit row, Undo and the rate limit all apply.

Every other proposal stays keyed-only.

## Consequence

The on-device chat can add a bill to a list after the reader confirms. A named list other than the one just read, and every other action, still needs the reader's own key. The harness tests the card in its workspace conversation. By default it clicks Not now. With `confirmActions`, it may click Confirm only on a list named "Ask harness", then undoes the add and checks the undo.
