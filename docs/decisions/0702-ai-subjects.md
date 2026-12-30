# 0702 AI answers about subjects beyond bill versions

## Context

Ask AI (decision 0681) answers questions about one version of a bill. The owner-approved plan "Ask AI and MCP beyond bills" extends it to people, committees, votes, dashboards, trends, district maps, and a workspace's own insights. K-725 is the storage, prompt, and route layer, with no UI. The real facts builders are K-726, the panels are K-727, and MCP is a later row.

The spec does not cover an answer about anything other than a bill's text. It also has no workspace-private AI answer. Rule 15 asks for row-level security, rule 16 for workspace reads through the `lib/db` helpers, rules 17 and 18 for a session and a daily limit, and rule 27 for shared constants in `@kestrel/schema`.

## Decision

**Owner decisions (2026-12-09), recorded here.**

- Answers about people (and the other public subjects) are public and cached like bill answers.
- Workspace briefs are shared with the workspace's members. A client guest sees only briefs scoped to their own client.
- There is no free-form question box. Every answer is a fixed task over a fixed block of facts.

**Subjects.** A subject is `<kind>:<id>`. The kinds are `bill_version` (the existing path), `person`, `committee`, `vote`, `dashboard`, `trend`, `district_map`, and `ws_insights`. They are listed in `AI_SUBJECT_KINDS` in `@kestrel/schema/ai`. Each kind has its own tasks (`AI_SUBJECT_TASKS`), and each task allows only some formats. A task that reads one part of the subject (one dashboard panel, one district) needs that part in the id. The id grammar per kind lives in `apps/web/lib/ai/subjects/presets.ts`. A trend window is capped at 104 weeks.

**The bill registry stays frozen.** Bill answers keep `PRESET_VERSION`, their prompt text, and their cache key byte for byte. Otherwise every saved bill answer would miss the cache once and be paid for again. Subjects get a separate registry that reuses the bill registry's audiences, lengths (without "sections"), formats, and languages by reference, so a reader sees the same choices. `apps/web/test/k725-subject-presets.test.ts` pins the bill preset version, one recorded bill cache key, and one rendered bill prompt.

**Neutrality.** Subject prompts start with `SUBJECT_RULES`: write only from the facts, never judge a person or a vote, use no labels such as "extreme" or "moderate", and never predict. Each kind has its own task version (`SUBJECT_VERSIONS`), so changing the person tasks re-keys only person answers. The preset version reads like `s1.person.t1.a1.l1.f1.g1`.

**Facts, not text.** A subject has no stored text. A builder `(client, subjectId, ctx) => {label, text, facts, asOf} | null` reads the facts inside the reader's transaction. A workspace subject is read inside `inWorkspace`, so row-level security already limits a guest to their own client. The prompt fences the facts in `<facts as_of="…">`, with any closing tag in them broken, and calls the subject's label untrusted. The cache key hashes the facts text, so when the facts change the answer is written again. `facts_as_of` records how fresh they were and is returned by `outputs`. Generating has to build the facts to compute the key, even on a cache hit. Reading saved answers (`outputs`) builds none. No builder ships in K-725, so `generate` and `input` answer 404 for every kind except a bill version until K-726.

**Checks.** `checkFactsOutput` checks every number in the answer against the facts, and flags any judging word from `NEUTRALITY_WORDS` that the facts don't use themselves. Like the bill checks, these only flag an answer. They never block it.

**Storage** (Drizzle migration 0029, `schema.sql` section 14). `app.ai_outputs` gains:

- `subject_kind`: existing rows are backfilled as `bill_version`.
- `subject_id`, `facts_sha256` and `facts_as_of`.
- `workspace_id` and `client_id`, with foreign keys that cascade.

`bill_id` and `version_id` become nullable. A CHECK requires either a bill-version row with no subject id, or a subject row with no bill, version, or compare and with a facts hash.

`visibility` gains `workspace`, which is only for `ws_insights` and always has a workspace. A non-workspace row has no workspace and no client. A key's answer is public or workspace with no owner. An on-device answer is private or workspace, with its owner.

A new partial index `ai_outputs_subject` serves subject lookups. The bill index is kept. `app.ai_generations` gains a nullable `subject_kind`, and its existing rows are backfilled.

**Row-level security.** A workspace row is readable through `app.can_read(workspace_id, client_id)`, which reads `app.memberships`, and its owner, if any, must be the reader. So:

- A member reads the workspace's briefs.
- A non-member reads nothing.
- A guest reads only rows whose `client_id` is their own client.

Inserts and updates use the same check. A done answer with no owner cannot be updated. `app.ai_served` uses the same visibility rules.

**Routes.**

- `outputs`, `generate`, `input`, `private` and `usage` take `subject=<kind>:<id>`. `ws_insights` also takes `ws=<slug>`.
- The `version` parameter works exactly as before, and `subject=bill_version:<id>` goes down the same path.
- A workspace subject needs a session, membership checked through `inWorkspace`, and a Team or Firm plan (403 `plan_required` otherwise). A non-member gets 404.
- A workspace answer is always sent `private, no-store` and never reaches the edge cache, even with no sign-in cookie.
- Bills and subjects count against one shared daily limit.

## Consequences

- The fact list's links are not stored. `prompt_template` keeps the rendered prompt with the facts text, as Vote outlook's prompt keeps its facts. K-727 rebuilds the links from the builder when it shows them.
- A client guest's brief is a separate answer from the workspace-wide brief. It is keyed by the client and paid for separately.
- Every new read uses an index. The read cost is stated in the K-725 pull request.
