"""The nightly backup job (K-14) against a local fake S3 server, with stand-in pg_dump and
pg_restore commands. The real dump and restore run in scripts/db/restore-test.sh."""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from kestrel_ingest.backup import job
from kestrel_ingest.backup.fake_s3 import FakeS3
from kestrel_ingest.backup.s3 import S3Error
from kestrel_ingest.pipeline.raw_store import sigv4_headers

NOW = datetime(2026, 11, 20, 10, 23, tzinfo=UTC)
DUMP = b"PGDMP fake dump body"
# What `pg_restore --list` prints for a good app dump (abridged).
GOOD_TOC = """\
;
; Archive created at 2026-11-20 10:23:00 UTC
3001; 1259 16500 TABLE app memberships kestrel
3002; 0 16500 TABLE DATA app memberships kestrel
3003; 0 16600 TABLE DATA drizzle __drizzle_migrations kestrel
3004; 3256 16700 POLICY app memberships membership_read kestrel
3005; 0 16500 ROW SECURITY app memberships kestrel
"""


def command(stdout: bytes | str, exit_code: int = 0) -> list[str]:
    """A command that prints `stdout` and exits with `exit_code`."""
    body = stdout if isinstance(stdout, bytes) else stdout.encode()
    code = (
        f"import sys; sys.stdout.buffer.write({body!r}); "
        f"sys.stderr.write('boom' if {exit_code} else ''); sys.exit({exit_code})"
    )
    return [sys.executable, "-c", code]


@pytest.fixture
def s3() -> Iterator[FakeS3]:
    with FakeS3() as fake:
        yield fake


def config(s3: FakeS3, **kw: object) -> job.Config:
    base: dict[str, object] = {
        "database_url": "postgres://backup:p%40ss@db.example.test:6543/postgres?sslmode=require",
        "bucket": s3.client(),
        "pg_dump": command(DUMP),
        "pg_restore": command(GOOD_TOC),
    }
    base.update(kw)
    return job.Config(**base)  # type: ignore[arg-type]


def put(s3: FakeS3, key: str) -> None:
    s3.objects[key] = (b"old", {"x-amz-meta-sha256": "x"})


def test_aws_documented_list_signature() -> None:
    # The "GET Bucket (List Objects)" example in the AWS S3 Signature Version 4 documentation:
    # the query string must be signed in canonical form.
    headers = sigv4_headers(
        "GET",
        "examplebucket.s3.amazonaws.com",
        "/",
        {},
        hashlib.sha256(b"").hexdigest(),
        "AKIAIOSFODNN7EXAMPLE",
        "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        "us-east-1",
        datetime(2013, 5, 24, tzinfo=UTC),
        query={"max-keys": "2", "prefix": "J"},
    )
    assert headers["authorization"].endswith(
        "Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"
    )


def test_client_round_trip_and_paging(s3: FakeS3, tmp_path: Path) -> None:
    bucket = s3.client()
    src = tmp_path / "a.dump"
    src.write_bytes(b"x" * 1000)
    s3.page_size = 2
    for i in range(5):
        bucket.put_file(f"db/app-{i}.dump", src, "application/octet-stream", {"sha256": "abc"})
    put(s3, "other/z.dump")
    assert bucket.list("db/") == [f"db/app-{i}.dump" for i in range(5)]
    head = bucket.head("db/app-3.dump")
    assert head is not None and head["content-length"] == "1000"
    assert bucket.head("db/missing.dump") is None
    out = tmp_path / "out.dump"
    meta = bucket.get_file("db/app-3.dump", out)
    assert out.read_bytes() == src.read_bytes() and meta["x-amz-meta-sha256"] == "abc"
    bucket.delete("db/app-3.dump")
    assert "db/app-3.dump" not in s3.objects


def test_downloaded_backup_is_owner_only(s3: FakeS3, tmp_path: Path) -> None:
    # A dump holds customer data, so other users of the host must not read the local copy,
    # even with a permissive umask or an existing world-readable file at the path.
    bucket = s3.client()
    src = tmp_path / "a.dump"
    src.write_bytes(b"secret rows")
    bucket.put_file("db/app-1.dump", src, "application/octet-stream", {"sha256": "abc"})
    out = tmp_path / "out.dump"
    out.write_bytes(b"old")
    out.chmod(0o644)
    old = os.umask(0)
    try:
        bucket.get_file("db/app-1.dump", out)
        fresh = tmp_path / "fresh.dump"
        bucket.get_file("db/app-1.dump", fresh)
    finally:
        os.umask(old)
    assert out.read_bytes() == b"secret rows"
    assert out.stat().st_mode & 0o777 == 0o600
    assert fresh.stat().st_mode & 0o777 == 0o600


def test_wrong_secret_is_refused(s3: FakeS3) -> None:
    with pytest.raises(S3Error, match="HTTP 403"):
        s3.client(secret_key="wrong").list("db/")


def test_pg_env_from_url() -> None:
    env = job.pg_env("postgresql://backup:p%40ss%2Fw@db.example.test:6543/kestrel?sslmode=require")
    assert env == {
        "PGHOST": "db.example.test",
        "PGPORT": "6543",
        "PGDATABASE": "kestrel",
        "PGUSER": "backup",
        "PGPASSWORD": "p@ss/w",
        "PGSSLMODE": "require",
    }


def test_config_from_env(s3: FakeS3) -> None:
    env = {
        "DATABASE_URL": "postgres://u:p@h/db",
        "R2_ACCOUNT_ID": "acct",
        "R2_ACCESS_KEY_ID": "k",
        "R2_SECRET_ACCESS_KEY": "s",
        "R2_BACKUP_BUCKET": "kestrel-backups",
        "BACKUP_RETENTION_DAYS": "45",
        "KESTREL_PG_DUMP": "scripts/db/pg-tool.sh pg_dump",
    }
    cfg = job.config_from_env(env)
    assert cfg.bucket.host == "acct.r2.cloudflarestorage.com"
    assert cfg.retention_days == 45 and cfg.scope == "app" and cfg.prefix == "db/"
    assert cfg.pg_dump == ["scripts/db/pg-tool.sh", "pg_dump"]
    assert job.config_from_env({**env, "BACKUP_DATABASE_URL": "postgres://b@h/x"}).database_url == (
        "postgres://b@h/x"
    )
    for bad in ({"BACKUP_RETENTION_DAYS": "0"}, {"BACKUP_RETENTION_DAYS": "ten"}):
        with pytest.raises(job.BackupError, match="BACKUP_RETENTION_DAYS"):
            job.config_from_env({**env, **bad})
    with pytest.raises(job.BackupError, match="R2_BACKUP_BUCKET"):
        job.config_from_env({k: v for k, v in env.items() if k != "R2_BACKUP_BUCKET"})
    with pytest.raises(job.BackupError, match="scope"):
        job.config_from_env({**env, "BACKUP_SCOPE": "everything"})


def test_nightly_run_uploads_and_prunes(s3: FakeS3) -> None:
    cfg = config(s3)
    old = job.backup_key(cfg, NOW - timedelta(days=31))
    kept = job.backup_key(cfg, NOW - timedelta(days=29))
    for key in (old, kept, "db/app-notes.txt", "db/full-20200101T000000Z.dump"):
        put(s3, key)
    result = job.run_backup(cfg, NOW)
    assert result.key == "db/app-20261120T102300Z.dump"
    body, meta = s3.objects[result.key]
    assert body == DUMP and meta["x-amz-meta-sha256"] == hashlib.sha256(DUMP).hexdigest()
    assert result.deleted == [old]
    # Keys the job did not write, and other scopes, are never touched.
    assert set(s3.objects) == {
        kept,
        result.key,
        "db/app-notes.txt",
        "db/full-20200101T000000Z.dump",
    }
    assert job.latest_key(cfg) == result.key


def test_retention_is_configurable(s3: FakeS3) -> None:
    cfg = config(s3, retention_days=7)
    eight = job.backup_key(cfg, NOW - timedelta(days=8))
    six = job.backup_key(cfg, NOW - timedelta(days=6))
    put(s3, eight)
    put(s3, six)
    assert job.run_backup(cfg, NOW).deleted == [eight]
    assert six in s3.objects


def test_newest_dump_is_never_pruned(s3: FakeS3) -> None:
    # A clock far ahead must not delete the only good dumps.
    cfg = config(s3)
    job.run_backup(cfg, NOW)
    assert job.prune(cfg, NOW + timedelta(days=400), keep="none") == []
    assert job.latest_key(cfg) is not None


@pytest.mark.parametrize(
    "overrides,message",
    [
        ({"pg_dump": command(b"", exit_code=1)}, "failed"),
        ({"pg_restore": command("3001; 1259 16500 TABLE app memberships kestrel\n")}, "missing"),
        ({"pg_dump": ["/nonexistent/pg_dump"]}, "not found"),
    ],
)
def test_a_bad_dump_uploads_and_deletes_nothing(
    s3: FakeS3, overrides: dict[str, object], message: str
) -> None:
    cfg = config(s3, **overrides)
    old = job.backup_key(cfg, NOW - timedelta(days=90))
    put(s3, old)
    with pytest.raises(job.BackupError, match=message):
        job.run_backup(cfg, NOW)
    assert list(s3.objects) == [old]


def test_fetch_checks_the_hash(s3: FakeS3, tmp_path: Path) -> None:
    cfg = config(s3)
    key = job.run_backup(cfg, NOW).key
    job.fetch(cfg, key, tmp_path / "ok.dump")
    assert (tmp_path / "ok.dump").read_bytes() == DUMP
    s3.objects[key] = (b"tampered", s3.objects[key][1])
    with pytest.raises(job.BackupError, match="SHA-256"):
        job.fetch(cfg, key, tmp_path / "bad.dump")


def test_large_file_goes_up_in_parts(s3: FakeS3, tmp_path: Path) -> None:
    # K-723: the street-level basemap (~20 GB) is over the 5 GiB single-PUT limit. Small limits
    # here stand in for the real ones; part 2 fails once and is sent again.
    bucket = s3.client(part_size=10, single_put_limit=25)
    src = tmp_path / "big.pmtiles"
    src.write_bytes(bytes(range(256)) * 2 + b"tail")
    s3.fail_parts = [2]
    bucket.put_file("basemap/b.pmtiles", src, "application/vnd.pmtiles", {"sha256": "abc"})
    data, meta = s3.objects["basemap/b.pmtiles"]
    assert data == src.read_bytes() and meta["x-amz-meta-sha256"] == "abc"
    assert not s3.uploads
    assert sum("partNumber=2&" in r for r in s3.requests) == 2
    # A file at or under the limit is still one PUT.
    small = tmp_path / "small"
    small.write_bytes(b"x" * 25)
    before = len(s3.requests)
    bucket.put_file("small", small, "application/octet-stream")
    assert len(s3.requests) == before + 1 and s3.objects["small"][0] == b"x" * 25


def test_a_failed_part_aborts_the_upload(s3: FakeS3, tmp_path: Path) -> None:
    bucket = s3.client(part_size=10, single_put_limit=25)
    src = tmp_path / "big.pmtiles"
    src.write_bytes(b"y" * 40)
    s3.fail_parts = [3, 3, 3]
    with pytest.raises(S3Error):
        bucket.put_file("basemap/b.pmtiles", src, "application/vnd.pmtiles")
    assert "basemap/b.pmtiles" not in s3.objects
    assert not s3.uploads  # aborted, no orphaned parts
