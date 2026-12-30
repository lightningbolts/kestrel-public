# Open-Core Cutover Runbook (Option A — Decision 1007)

Follow these steps once you are ready to publish the public `kestrel` upstream repository.

## 1. Export a clean-history open-core tree

```bash
scripts/open-core/export.sh /tmp/kestrel-public
```

Add the full **GNU AGPL-3.0** license text to `/tmp/kestrel-public/LICENSE`, review `git status` and the file tree, and verify standalone:

```bash
cd /tmp/kestrel-public
make setup && make db-up && make migrate && make check
```

## 2. Create and push the public upstream repository

1. Create a new empty **public** GitHub repository (e.g. `lightningbolts/kestrel-public` or rename this private repo to `kestrel-cloud` and create public `lightningbolts/kestrel`).
2. Push the fresh single-commit history:

```bash
cd /tmp/kestrel-public
git remote add origin git@github.com:lightningbolts/<public-repo>.git
git push -u origin main
```

3. Enable a CLA check (e.g. CLA Assistant referencing `CLA.md`) on pull requests in the public repository.

## 3. Connect `kestrel-cloud` (private downstream) to `upstream`

In your private `kestrel-cloud` repository:

```bash
git remote add upstream git@github.com:lightningbolts/<public-repo>.git
git fetch upstream
git merge --allow-unrelated-histories -s ours upstream/main -m "Link kestrel-cloud to public upstream"
```

From that point on:
- External contributors open PRs against the public upstream repo.
- Public features and adapter fixes land in `upstream/main` and are pulled into `kestrel-cloud` via `git merge upstream/main`.
- Workspace, account, billing, AI, and ops features land only in `kestrel-cloud`.
