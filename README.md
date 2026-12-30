# Kestrel

Open-core legislative tracking for state legislatures and Congress, by Click Platforms LLC.

This repository contains the public Kestrel platform: all state and Congress ingest adapters, normalizer, statutes, rules, executive orders, fiscal notes, testimony, lobbying, core database schema, and the public web application. Commercial multi-user workspace features (`kestrel-cloud`) live in a private downstream built on top of this repository.

## License & Contributing

- Licensed under the **GNU Affero General Public License v3.0** ([LICENSE](LICENSE)).
- External pull requests are welcome! Contributors agree to the [Contributor License Agreement (CLA.md)](CLA.md).
- Start with [AGENTS.md](AGENTS.md). It holds the rules for people and coding agents.
- New here? [CONTRIBUTING.md](CONTRIBUTING.md) is the short version. Report security problems through [SECURITY.md](SECURITY.md).
- The build order is in [docs/TASKS.md](docs/TASKS.md).
- The specs are in [docs/spec/](docs/spec/).

Needs Docker, Node 22 or later, and [uv](https://docs.astral.sh/uv/). pnpm runs through `npx`.

```
make setup     # install dependencies
make db-up     # start local Postgres
make migrate   # apply migrations
make check     # lint, types, license and file checks
make test      # all tests
make clean-test-dbs  # drop scratch databases killed test runs left (DRY_RUN=1 lists them)
make prune-worktrees # remove worktrees whose PR merged (DRY_RUN=1 lists them)
make install-worktree-sweep  # run prune-worktrees and clean-test-dbs daily on this Mac
```
