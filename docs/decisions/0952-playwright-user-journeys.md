# 0952 Playwright walks the main user journeys

- Date: 2026-12-26
- Task: K-1140. Adds to decision 0491, which chose a small DevTools harness over a new dependency.

## Context

The browser tests in `apps/web/test` each check one fix or one layout rule. None walked a reader from start to finish, such as from a new account to a colleague at work in the same workspace. The owner asked for Playwright for those journeys.

## Decision

1. The journeys live in `apps/e2e`, a package of their own, so nothing in the web app's code, dependencies or test setup changes. It depends on `playwright`, not `@playwright/test`: `next` names the second as an optional peer, and pnpm would link it into the app. Both give the same test runner. Playwright is Apache-2.0 and is a development dependency only.
2. They use the Google Chrome already on the runners. Nothing downloads a browser.
3. The setup copies the migrated database, loads the dashboard tests' seed, stands in for Click's Auth server, and serves the production build. Pages can reach only that server, email stays in the outbox, and no journey touches Stripe.
4. A journey never retries, and an uncaught error in the page fails it.
5. `make test` runs them after the web tests, on the build those tests made. CI keeps the trace of a failed journey for three days.
6. Layout checks and checks of one fix stay in `apps/web/test` on the DevTools harness. A new journey is for a path a customer takes across several pages.

## Consequence

CI's web half grows by the length of the journeys and their database. Safari and Firefox stay untested: the runners have only Chrome.
