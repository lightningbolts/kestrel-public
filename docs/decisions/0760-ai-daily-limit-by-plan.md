# 0760 The AI daily limit follows the plan

## Context

AGENTS.md rule 18 requires a per-user daily limit on language model routes. Decisions 0681 and 0718 set one limit for everyone: 100 generations in 24 hours (`AI_DAILY_LIMIT`). On 2026-12-13 the owner, on the Firm plan, hit it during normal work and said: "The limits should be much higher for firm plans."

## Decision

- The daily limit comes from the best plan among the workspaces a user belongs to as a member. A client guest's membership does not count. Deleted workspaces do not count.
  - Public: 100
  - Advocate: 300
  - Team: 1,000
  - Firm: 5,000
- `usedToday` reads the plan in the same query that counts generations, under the same per-user advisory lock. Every limited route uses it: the assistant turn, `/api/ai/generate`, and the two on-device stores.
- A set `AI_DAILY_LIMIT` still overrides every plan. It is the operator's lever, and the tests use it. Production leaves it unset.

## Consequence

A Firm user can work all day without hitting the limit, while a runaway client stays capped. The limit stays per user, so adding seats does not pool questions. Changing a tier means changing `PLAN_DAILY_LIMITS` and this decision.
