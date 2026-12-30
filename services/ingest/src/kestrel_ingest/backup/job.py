"""The nightly database dump to R2 (spec section 12 Operations, task K-14).

1. `pg_dump --format=custom` of the `app` and `drizzle` schemas (the scope "app") to a local
   temporary file. `drizzle` holds the app migration journal, so a restore knows which Drizzle
   migration the dump matches. The scope "full" dumps the whole database, for a self-hosted
   Postgres that has no host backups (decision 0011); nothing schedules it yet.
2. `pg_restore --list` reads the file back, and the job checks that it holds the expected
   tables, data, and row-level security policies. A broken dump is never uploaded.
3. The file goes to the backup bucket as `<prefix><scope>-<UTC time>.dump`, with its SHA-256
   in the object metadata, and a HEAD request confirms the stored size.
4. Only after that, dumps of the same scope older than the retention period are deleted. The
   newest dump is never deleted, and keys the job did not write are never touched.

pg_dump connects with the PG* environment variables taken from the database URL, so the
password never appears in a process list. Any Postgres host works (Supabase, the worker server,
local Docker), as long as the role can read every row: the table owner or a role with BYPASSRLS
(pg_dump refuses to dump a table that row-level security would filter).
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from kestrel_ingest.backup.s3 import S3Bucket, file_sha256, open_private

SCOPES: dict[str, list[str]] = {
    "app": ["--schema=app", "--schema=drizzle"],
    "full": [],
}
DEFAULT_RETENTION_DAYS = 30
DEFAULT_PREFIX = "db/"
CONTENT_TYPE = "application/vnd.postgresql.custom-dump"
_STAMP = "%Y%m%dT%H%M%SZ"

# libpq URL query parameters the job passes on as PG* environment variables.
_URL_PARAMS = {
    "sslmode": "PGSSLMODE",
    "sslrootcert": "PGSSLROOTCERT",
    "sslcert": "PGSSLCERT",
    "sslkey": "PGSSLKEY",
    "connect_timeout": "PGCONNECT_TIMEOUT",
    "application_name": "PGAPPNAME",
    "options": "PGOPTIONS",
}


class BackupError(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    database_url: str
    bucket: S3Bucket
    scope: str = "app"
    prefix: str = DEFAULT_PREFIX
    retention_days: int = DEFAULT_RETENTION_DAYS
    pg_dump: list[str] = field(default_factory=lambda: ["pg_dump"])
    pg_restore: list[str] = field(default_factory=lambda: ["pg_restore"])

    def __post_init__(self) -> None:
        if self.scope not in SCOPES:
            raise BackupError(f"unknown backup scope {self.scope!r} (app or full)")
        if self.retention_days < 1:
            raise BackupError("BACKUP_RETENTION_DAYS must be at least 1")
        if self.prefix and not self.prefix.endswith("/"):
            raise BackupError("BACKUP_PREFIX must end with /")


@dataclass(frozen=True)
class Result:
    key: str
    size: int
    sha256: str
    deleted: list[str]


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise BackupError(f"{name} is not set (see .env.example)")
    return value


def config_from_env(env: Mapping[str, str] = os.environ) -> Config:
    """Settings from the worker's environment (/etc/kestrel/worker.env, through run.sh)."""
    endpoint = env.get("R2_ENDPOINT", "").strip()
    if not endpoint:
        endpoint = f"https://{_required(env, 'R2_ACCOUNT_ID')}.r2.cloudflarestorage.com"
    bucket = S3Bucket(
        endpoint,
        _required(env, "R2_BACKUP_BUCKET"),
        _required(env, "R2_ACCESS_KEY_ID"),
        _required(env, "R2_SECRET_ACCESS_KEY"),
        region=env.get("R2_REGION", "").strip() or "auto",
    )
    url = env.get("BACKUP_DATABASE_URL", "").strip() or _required(env, "DATABASE_URL")
    days = env.get("BACKUP_RETENTION_DAYS", "").strip() or str(DEFAULT_RETENTION_DAYS)
    if not days.isdigit():
        raise BackupError(f"BACKUP_RETENTION_DAYS must be a whole number of days, not {days!r}")
    return Config(
        database_url=url,
        bucket=bucket,
        scope=env.get("BACKUP_SCOPE", "").strip() or "app",
        prefix=env.get("BACKUP_PREFIX", "").strip() or DEFAULT_PREFIX,
        retention_days=int(days),
        pg_dump=shlex.split(env.get("KESTREL_PG_DUMP", "").strip() or "pg_dump"),
        pg_restore=shlex.split(env.get("KESTREL_PG_RESTORE", "").strip() or "pg_restore"),
    )


def pg_env(url: str) -> dict[str, str]:
    """PG* environment variables for a postgres:// URL."""
    parts = urlsplit(url)
    if parts.scheme not in ("postgres", "postgresql"):
        raise BackupError("the database URL must start with postgres:// or postgresql://")
    env = {
        "PGHOST": parts.hostname or "localhost",
        "PGPORT": str(parts.port or 5432),
        "PGDATABASE": unquote(parts.path.lstrip("/")) or "postgres",
    }
    if parts.username:
        env["PGUSER"] = unquote(parts.username)
    if parts.password:
        env["PGPASSWORD"] = unquote(parts.password)
    for name, value in parse_qsl(parts.query):
        if name in _URL_PARAMS:
            env[_URL_PARAMS[name]] = value
    return env


def backup_key(cfg: Config, when: datetime) -> str:
    return f"{cfg.prefix}{cfg.scope}-{when.astimezone(UTC).strftime(_STAMP)}.dump"


def key_time(cfg: Config, key: str) -> datetime | None:
    """The time in a key this job wrote for this scope, else None."""
    m = re.fullmatch(re.escape(f"{cfg.prefix}{cfg.scope}-") + r"(\d{8}T\d{6}Z)\.dump", key)
    return datetime.strptime(m.group(1), _STAMP).replace(tzinfo=UTC) if m else None


def _run(cmd: list[str], cfg: Config, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
    env = {**os.environ, **pg_env(cfg.database_url)}
    try:
        return subprocess.run(cmd, env=env, check=True, **kwargs)  # type: ignore[call-overload,no-any-return]
    except FileNotFoundError as err:
        raise BackupError(f"{cmd[0]} not found; install the Postgres 17 client tools") from err
    except subprocess.CalledProcessError as err:
        stderr = (err.stderr or b"").decode("utf-8", "replace").strip()
        raise BackupError(
            f"{shlex.join(cmd[:1])} failed (exit {err.returncode}): {stderr}"
        ) from err


def dump(cfg: Config, out: Path) -> None:
    """Write a custom-format dump of the configured scope to `out`."""
    args = ["--format=custom", "--no-password", "--lock-wait-timeout=120s"]
    if SCOPES[cfg.scope]:
        args += ["--strict-names", *SCOPES[cfg.scope]]
    with open_private(out) as f:
        _run([*cfg.pg_dump, *args], cfg, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.PIPE)


def verify(cfg: Config, path: Path) -> None:
    """Read the dump's table of contents back; fail unless it holds what a restore needs."""
    with path.open("rb") as f:
        toc = _run([*cfg.pg_restore, "--list"], cfg, stdin=f, capture_output=True).stdout.decode()
    if cfg.scope == "app":
        needed = {
            "app tables": r"\bTABLE app ",
            "app table data": r"\bTABLE DATA app ",
            "row-level security policies": r"\bPOLICY app ",
            "row-level security switches": r"\bROW SECURITY app ",
            "the Drizzle journal": r"\bTABLE DATA drizzle ",
        }
    else:
        needed = {"table data": r"\bTABLE DATA "}
    missing = [what for what, pattern in needed.items() if not re.search(pattern, toc)]
    if missing:
        raise BackupError(f"the dump is missing {', '.join(missing)}")


def prune(cfg: Config, now: datetime, keep: str) -> list[str]:
    """Delete this scope's dumps older than the retention period. Returns the deleted keys."""
    cutoff = now - timedelta(days=cfg.retention_days)
    dated = sorted((t, k) for k in cfg.bucket.list(cfg.prefix) if (t := key_time(cfg, k)))
    if not dated:
        return []
    newest = dated[-1][1]
    deleted = []
    for when, key in dated:
        if when < cutoff and key not in (keep, newest):
            cfg.bucket.delete(key)
            deleted.append(key)
    return deleted


def run_backup(cfg: Config, now: datetime | None = None) -> Result:
    now = now or datetime.now(UTC)
    key = backup_key(cfg, now)
    with tempfile.TemporaryDirectory(prefix="kestrel-backup-") as tmp:
        path = Path(tmp) / "db.dump"
        dump(cfg, path)
        verify(cfg, path)
        size = path.stat().st_size
        sha = file_sha256(path)
        cfg.bucket.put_file(key, path, CONTENT_TYPE, {"sha256": sha, "scope": cfg.scope})
    stored = cfg.bucket.head(key)
    if stored is None or stored.get("content-length") != str(size):
        raise BackupError(f"{key} was not stored in full; old dumps were kept")
    return Result(key, size, sha, prune(cfg, now, keep=key))


def latest_key(cfg: Config) -> str | None:
    dated = sorted((t, k) for k in cfg.bucket.list(cfg.prefix) if (t := key_time(cfg, k)))
    return dated[-1][1] if dated else None


def fetch(cfg: Config, key: str, out: Path) -> None:
    """Download a dump and check it against the SHA-256 stored with it."""
    headers = cfg.bucket.get_file(key, out)
    expected = headers.get("x-amz-meta-sha256")
    actual = file_sha256(out)
    if not expected or expected != actual:
        raise BackupError(f"{key}: SHA-256 {actual} does not match the stored {expected}")
