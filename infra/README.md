# infra

Docker Compose for the worker server and local development. The Open States scraper image is in `infra/openstates/`, the only place GPL code may appear.

| Path | Use |
| --- | --- |
| `docker-compose.dev.yml` | Local Postgres (`make db-up`) and the staging copy of the Open States dump |
| `docker-compose.worker.yml` | Worker server containers. Today only `openstates-scraper`, which `worker/deploy.sh` builds and cron runs |
| `openstates/` | The scraper image: openstates-scrapers at a pinned commit, a wrapper that applies the crawl rules (AGENTS.md rules 12 and 13), `scheduled-run.sh` for one state (decision 0014), and `scheduled-all.sh`, the hourly cron entry point for every scheduled state (decision 0043) |
| `worker/` | `bootstrap.sh` (one-time host setup as root, decision 0007), `deploy.sh` (run by the deploy workflow), `run.sh` (loads `/etc/kestrel/worker.env` for cron), and `job.sh`, the allowlist of named jobs the worker-job workflow runs, such as the K-03 load in `jobs/` (decision 0043) |
| `cron/crontab` | The worker server's cron table |

Build the scraper image locally:

```
docker compose -f infra/docker-compose.worker.yml build openstates-scraper
```
