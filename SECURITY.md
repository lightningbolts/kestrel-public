# Security

Report a security problem privately to the repository owner, @lightningbolts. Do not open an issue or a pull request that describes it, and do not test against the production site or database.

Include what you found, where (file, route, or table), and the steps to reproduce it on a local database (`make db-up`).

Areas that matter most (AGENTS.md section 5):

- Row-level security and workspace isolation in the `app` schema (rules 15 and 16)
- Routes that skip the session or the rate limit (rules 17 and 18)
- The append-only audit log (rule 19)
- Stripe webhook handling (rule 20)
- Secrets in the repository or in logs (rule 21)
