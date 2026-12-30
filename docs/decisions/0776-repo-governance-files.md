# 0776 Code owners, contributing and security notes, and Dependabot for Actions

- Date: 2026-12-16
- Task: K-867

## Context

The repository had no `CODEOWNERS`, no contributing or security notes outside AGENTS.md, and nothing to tell anyone when the pinned GitHub Actions (`actions/checkout@v4`, `actions/setup-node@v4`, `astral-sh/setup-uv@v6`) fall behind. The spec says nothing about any of these.

## Decision

1. `.github/CODEOWNERS` names @lightningbolts for AGENTS.md, the specs, `packages/schema/`, `.github/`, and `infra/openstates/`: the rules, the schema and its security, CI and secrets, and the GPL boundary.
2. `CONTRIBUTING.md` and `SECURITY.md` are short pointers into AGENTS.md. They add no rule.
3. Dependabot watches GitHub Actions only, monthly, as one grouped pull request. It does not watch npm or uv. Package updates stay manual, so the AGENTS.md safety rule on new dependencies and the license scan keep working on a person's pull request.

## Consequence

- GitHub asks the owner to review changes to those paths. It only blocks a merge if the owner turns on "Require review from Code Owners" in branch protection.
- A Dependabot pull request comes from a branch in this repository, so CI runs it on the archbox runners. That is at most one run a month.
- To stop it, delete `.github/dependabot.yml`.
