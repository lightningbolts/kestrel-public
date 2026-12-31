"""K-14 restore test: last night's `app` dump, restored to a scratch database, passes the
row-level security tests. Local only; run it through scripts/db/restore-test.sh (`make test`).

1. Build <db>_restore_src from the migrations and fill it with two firms' workspace data
   (owner, editor, client guest, lists, notes, audit rows) on top of core bills.
2. Run the real nightly job (kestrel_ingest.backup) against it: pg_dump in the local container,
   upload to a fake S3 server on 127.0.0.1 that already holds older dumps. Never real R2.
3. Build <db>_restore_dst from a dump of everything except `app` and `drizzle`. This stands in
   for the rest of a recovered database (the host's own backup, or core rebuilt from raw
   payloads), because app rows reference core bills.
4. Fetch the newest dump from the fake bucket (SHA-256 checked) and pg_restore it into the
   scratch database.
5. Check the restored database: the same rows, policies, row-level security switches, grants,
   owners, and sequences as the source; each user sees exactly what they saw before, and
   nothing of another workspace; then the existing checks: scripts/checks/rls.py, the web
   app's pooled RLS, workspace isolation, and client guest tests, and
   packages/schema/tests/schema_test.sql as a superuser and after tests/owner_setup.sql.

Both databases are dropped at the end, pass or fail.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.native
from kestrel_ingest.backup import job
from kestrel_ingest.backup.fake_s3 import FakeS3

ROOT = Path(__file__).resolve().parents[2]
PSQL = str(ROOT / "scripts/db/psql.sh")
PG_TOOL = str(ROOT / "scripts/db/pg-tool.sh")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
SRC = f"{BASE}_restore_src"
DST = f"{BASE}_restore_dst"


def uid(n: int) -> str:
    return f"00000000-0000-7000-8000-{n:012x}"


J = "ocd-jurisdiction/test:k14/government"
SESSION, BILL1, BILL2 = uid(0x1401), uid(0x1402), uid(0x1403)
ALICE, ERIN, GINA, BOB = uid(0x14A1), uid(0x14A2), uid(0x14A3), uid(0x14A4)
W1, W2 = uid(0x14E1), uid(0x14E2)
C1, C2 = uid(0x14C1), uid(0x14C2)
L1, L2, L3 = uid(0x14D1), uid(0x14D2), uid(0x14D3)


def say(msg: str) -> None:
    print(f"restore test: {msg}", flush=True)


def psql(db: str, *args: str, sql: bytes | None = None) -> None:
    subprocess.run([PSQL, db, *args], input=sql, check=True)


def connect(db: str) -> Any:
    return pg8000.native.Connection("kestrel", host=HOST, database=db, password="kestrel")


@contextmanager
def database(db: str) -> Iterator[Any]:
    conn = connect(db)
    try:
        yield conn
    finally:
        conn.close()


def recreate(db: str) -> None:
    psql(
        "kestrel", "-c", f"drop database if exists {db} with (force)", "-c", f"create database {db}"
    )


def seed(conn: Any) -> None:
    """Two firms. Alice owns W1 (clients C1, C2), Erin edits W1, Gina is W1's guest for C1,
    Bob owns W2."""
    conn.run("begin")
    conn.run(
        "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
        " values (:j, 'city', 'K14 Test', 'tk14', 'America/Los_Angeles', 'Test Legislature')",
        j=J,
    )
    conn.run(
        "insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)"
        " values ('k14-lower', :j, 'lower', 'House', 'Representative', 98)",
        j=J,
    )
    conn.run(
        "insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (:s, :j, '2027-2028', '2027-28', 'biennium', true)",
        s=SESSION,
        j=J,
    )
    for bill, n in ((BILL1, 1), (BILL2, 2)):
        conn.run(
            "insert into core.bills (id, jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at) values"
            " (:b, :j, :s, 'HB', :n, :ident, 'Test bill', 'introduced', '\\x00', now())",
            b=bill,
            j=J,
            s=SESSION,
            n=n,
            ident=f"HB {n}",
        )
    for user, name in ((ALICE, "alice"), (ERIN, "erin"), (GINA, "gina"), (BOB, "bob")):
        conn.run(
            "insert into app.users (id, auth_user_id, email, name) values (:u, :c, :e, :n)",
            u=user,
            c=f"user_k14_{name}",
            e=f"{name}@k14.test",
            n=name.title(),
        )
    conn.run(
        "insert into app.workspaces (id, slug, name, plan, created_by) values"
        " (:w1, 'k14-one', 'Firm one', 'firm', :a), (:w2, 'k14-two', 'Firm two', 'team', :b)",
        w1=W1,
        w2=W2,
        a=ALICE,
        b=BOB,
    )
    conn.run(
        "insert into app.clients (id, workspace_id, name) values"
        " (:c1, :w1, 'Client one'), (:c2, :w1, 'Client two')",
        c1=C1,
        c2=C2,
        w1=W1,
    )
    conn.run(
        "insert into app.memberships (user_id, workspace_id, role, client_id) values"
        " (:a, :w1, 'owner', null), (:e, :w1, 'editor', null), (:g, :w1, 'guest', :c1),"
        " (:b, :w2, 'owner', null)",
        a=ALICE,
        e=ERIN,
        g=GINA,
        b=BOB,
        w1=W1,
        w2=W2,
        c1=C1,
    )
    conn.run(
        "insert into app.watchlists (id, workspace_id, client_id, name, created_by) values"
        " (:l1, :w1, :c1, 'C1 list', :a), (:l2, :w1, :c2, 'C2 list', :a),"
        " (:l3, :w2, null, 'Bob list', :b)",
        l1=L1,
        l2=L2,
        l3=L3,
        w1=W1,
        w2=W2,
        c1=C1,
        c2=C2,
        a=ALICE,
        b=BOB,
    )
    conn.run(
        "insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, client_id,"
        " added_by) values"
        " (:w1, :l1, :b1, :c1, :a), (:w1, :l1, :b2, :c1, :e),"
        " (:w1, :l2, :b1, :c2, :a), (:w2, :l3, :b2, null, :b)",
        w1=W1,
        w2=W2,
        l1=L1,
        l2=L2,
        l3=L3,
        b1=BILL1,
        b2=BILL2,
        c1=C1,
        c2=C2,
        a=ALICE,
        e=ERIN,
        b=BOB,
    )
    # K-88: one position per bill and client in app.positions, here each item's client.
    conn.run(
        "insert into app.positions (workspace_id, bill_id, client_id, grade, tags, set_by)"
        " select i.workspace_id, i.bill_id, i.client_id, g.grade, '{}', i.added_by"
        " from app.watchlist_items i join (values (:l1, :b1, 'support'), (:l1, :b2, 'oppose'),"
        " (:l2, :b1, 'monitor'), (:l3, :b2, 'support')) g (list, bill, grade)"
        " on i.watchlist_id = g.list::uuid and i.bill_id = g.bill::uuid",
        l1=L1,
        l2=L2,
        l3=L3,
        b1=BILL1,
        b2=BILL2,
    )
    conn.run(
        "insert into app.notes (workspace_id, bill_id, author_id, body) values"
        " (:w1, :b1, :a, 'W1 note'), (:w2, :b2, :b, 'W2 note')",
        w1=W1,
        w2=W2,
        b1=BILL1,
        b2=BILL2,
        a=ALICE,
        b=BOB,
    )
    conn.run(
        "insert into app.audit_log (workspace_id, actor_id, action, target_type, target_id)"
        " values (:w1, :a, 'list.created', 'watchlist', :l1),"
        " (:w2, :b, 'list.created', 'watchlist', :l3)",
        w1=W1,
        w2=W2,
        a=ALICE,
        b=BOB,
        l1=L1,
        l3=L3,
    )
    conn.run("commit")


CATALOG = {
    "policies": "select tablename, policyname, permissive, roles::text, cmd, qual, with_check"
    " from pg_policies where schemaname = 'app' order by 1, 2",
    "row-level security switches": "select relname, relrowsecurity, relforcerowsecurity"
    " from pg_class where relnamespace = 'app'::regnamespace and relkind in ('r', 'p')"
    " order by 1",
    "table grants": "select grantee, table_name, privilege_type"
    " from information_schema.role_table_grants where table_schema = 'app' order by 1, 2, 3",
    "column grants": "select grantee, table_name, column_name, privilege_type"
    " from information_schema.column_privileges where table_schema = 'app' order by 1, 2, 3, 4",
    "function grants and owners": "select p.oid::regprocedure::text,"
    " pg_get_userbyid(p.proowner), p.prosecdef, p.proacl::text"
    " from pg_proc p where p.pronamespace = 'app'::regnamespace order by 1",
    "table owners": "select tablename, tableowner from pg_tables where schemaname = 'app'"
    " order by 1",
    "sequences": "select sequencename, last_value from pg_sequences where schemaname = 'app'"
    " order by 1",
    "drizzle journal": "select hash, created_at from drizzle.__drizzle_migrations order by 2, 1",
}


def tables(conn: Any) -> list[str]:
    rows = conn.run(
        "select c.relname from pg_class c where c.relnamespace = 'app'::regnamespace"
        " and c.relkind in ('r', 'p') and not c.relispartition order by 1"
    )
    return [r[0] for r in rows]


def workspace_tables(conn: Any) -> list[str]:
    rows = conn.run(
        "select table_name from information_schema.columns where table_schema = 'app'"
        " and column_name = 'workspace_id' order by 1"
    )
    return [r[0] for r in rows if r[0] in tables(conn)]


def fingerprint(conn: Any) -> dict[str, Any]:
    """Everything a restore must carry over, read as the superuser."""
    found: dict[str, Any] = {name: conn.run(sql) for name, sql in CATALOG.items()}
    for table in tables(conn):
        found[f"rows of app.{table}"] = conn.run(
            "select count(*), md5(coalesce(string_agg(t::text, E'\\n' order by t::text), ''))"
            f" from app.{table} t"
        )
    return found


def as_user(conn: Any, user: str | None, sql: str) -> Any:
    """Run one query as the web role for `user`, the way the web app does (rule 15)."""
    conn.run("begin")
    try:
        conn.run("set local role kestrel_web")
        conn.run("select set_config('app.user_id', :u, true)", u=user or "")
        return conn.run(sql)
    except pg8000.native.DatabaseError as err:
        return f"error {err.args[0].get('C', '')}"
    finally:
        conn.run("rollback")


def visible(conn: Any, user: str | None) -> dict[str, Any]:
    return {
        table: as_user(conn, user, f"select count(*), array_agg(workspace_id) from app.{table}")
        for table in workspace_tables(conn)
    }


def count(conn: Any, user: str | None, table: str, where: str = "true") -> int:
    rows = as_user(conn, user, f"select count(*) from app.{table} where {where}")
    assert not isinstance(rows, str), f"{user} cannot read app.{table}: {rows}"
    return int(rows[0][0])


def check(ok: bool, what: str) -> None:
    if not ok:
        raise AssertionError(f"FAIL: {what}")


def check_isolation(conn: Any) -> None:
    """What each seeded user may see in the restored database."""
    for table in workspace_tables(conn):
        for user, own in ((ALICE, W1), (ERIN, W1), (GINA, W1), (BOB, W2)):
            rows = as_user(
                conn, user, f"select count(*) from app.{table} where workspace_id <> '{own}'"
            )
            if not isinstance(rows, str):
                check(rows[0][0] == 0, f"{user} sees another workspace's rows in app.{table}")
        rows = as_user(conn, None, f"select count(*) from app.{table}")
        if not isinstance(rows, str):
            check(rows[0][0] == 0, f"rows of app.{table} visible with no user")
    check(count(conn, ALICE, "watchlist_items") == 3, "Alice sees W1's three list items")
    check(count(conn, ERIN, "notes") == 1, "Erin sees W1's note")
    check(count(conn, BOB, "watchlist_items") == 1, "Bob sees W2's one list item")
    check(count(conn, BOB, "workspaces") == 1, "Bob sees one workspace")
    check(count(conn, GINA, "watchlist_items") == 2, "Gina sees only client one's items")
    check(count(conn, GINA, "watchlist_items", f"client_id = '{C2}'") == 0, "guest sees client two")
    check(count(conn, GINA, "clients") == 1, "Gina sees only her client")
    check(count(conn, GINA, "notes") == 0, "the guest sees no firm notes")
    check(count(conn, ALICE, "positions") == 3, "Alice sees W1's three positions")
    check(count(conn, BOB, "positions") == 1, "Bob sees W2's one position")
    check(count(conn, GINA, "positions") == 2, "Gina sees only client one's positions")


def compare(src: dict[str, Any], dst: dict[str, Any], what: str) -> None:
    for key in sorted(set(src) | set(dst)):
        if src.get(key) != dst.get(key):
            raise AssertionError(
                f"FAIL: {what}: {key} differs\n  source:   {src.get(key)}\n"
                f"  restored: {dst.get(key)}"
            )


def run(*cmd: str, env: dict[str, str] | None = None) -> None:
    subprocess.run(list(cmd), check=True, cwd=ROOT, env={**os.environ, **(env or {})})


def main() -> int:
    if not (ROOT / "packages/schema/drizzle").exists():
        say("skipped (open-core mode: no packages/schema/drizzle)")
        return 0
    tool_url = "postgres://kestrel:kestrel@localhost:5432/"  # as seen inside the container
    try:
        say(f"building {SRC} from the migrations")
        recreate(SRC)
        subprocess.run(
            [str(ROOT / "scripts/db/migrate.sh"), SRC], check=True, stdout=subprocess.DEVNULL
        )
        with database(SRC) as conn:
            seed(conn)
            before = fingerprint(conn)
            seen_before = {u: visible(conn, u) for u in (ALICE, ERIN, GINA, BOB, None)}

        with FakeS3() as s3, tempfile.TemporaryDirectory(prefix="kestrel-restore-") as tmp:
            cfg = job.Config(
                database_url=tool_url + SRC,
                bucket=s3.client(),
                pg_dump=[PG_TOOL, "pg_dump"],
                pg_restore=[PG_TOOL, "pg_restore"],
            )
            now = datetime.now(UTC)
            expired = job.backup_key(cfg, now - timedelta(days=31))
            older = job.backup_key(cfg, now - timedelta(days=1))
            s3.objects[expired] = (b"expired", {})
            s3.objects[older] = (b"an older dump", {})
            result = job.run_backup(cfg, now)
            check(result.deleted == [expired], f"the 31-day-old dump was pruned: {result.deleted}")
            check(older in s3.objects, "the day-old dump was kept")
            say(f"nightly job stored {result.key} ({result.size} bytes)")

            say(f"building {DST} from everything but app")
            recreate(DST)
            base = Path(tmp) / "base.dump"
            env = job.pg_env(tool_url + SRC)
            with base.open("wb") as f:
                subprocess.run(
                    [
                        PG_TOOL,
                        "pg_dump",
                        "--format=custom",
                        "--exclude-schema=app",
                        "--exclude-schema=drizzle",
                    ],
                    env={**os.environ, **env},
                    stdin=subprocess.DEVNULL,
                    stdout=f,
                    check=True,
                )
            with base.open("rb") as f:
                subprocess.run(
                    [PG_TOOL, "pg_restore", "--exit-on-error", "--dbname", DST],
                    env={**os.environ, **env},
                    stdin=f,
                    check=True,
                )

            key = job.latest_key(cfg)
            check(key == result.key, f"the newest dump is last night's: {key}")
            dump = Path(tmp) / "app.dump"
            job.fetch(cfg, result.key, dump)
            say(f"restoring {result.key} into {DST}")
            with dump.open("rb") as f:
                subprocess.run(
                    [
                        PG_TOOL,
                        "pg_restore",
                        "--exit-on-error",
                        "--single-transaction",
                        "--dbname",
                        DST,
                    ],
                    env={**os.environ, **env},
                    stdin=f,
                    check=True,
                )

        with database(DST) as conn:
            compare(before, fingerprint(conn), "restored catalog and data")
            for user, seen in seen_before.items():
                compare(seen, visible(conn, user), f"rows visible to {user}")
            check_isolation(conn)
        say("rows, policies, grants, owners, and per-user visibility match the source")

        dst_url = f"postgres://kestrel:kestrel@{HOST}:5432/{DST}"
        run("uv", "run", "python", "scripts/checks/rls.py", "--url", dst_url)
        pnpm = os.environ.get("PNPM", "npx --yes pnpm@9.15.0").split()
        run(
            *pnpm,
            "--filter",
            "@kestrel/web",
            "exec",
            "vitest",
            "run",
            "test/pooled-rls.test.ts",
            "test/workspace-isolation.test.ts",
            "test/client-guest.test.ts",
            env={
                "KESTREL_DB_NAME": DST,
                "KESTREL_WEB_DATABASE_URL": f"postgres://kestrel_web:kestrel_web@{HOST}:5432/{DST}",
            },
        )
        schema = ROOT / "packages/schema/tests"
        psql(DST, "-f", "-", sql=(schema / "schema_test.sql").read_bytes())
        say("schema_test.sql passed on the restored database (superuser)")
        psql(DST, "-f", "-", sql=(schema / "owner_setup.sql").read_bytes())
        psql(DST, "-f", "-", sql=(schema / "schema_test.sql").read_bytes())
        say("schema_test.sql passed on the restored database (owner)")
        say("passed")
        return 0
    finally:
        psql(
            "kestrel",
            "-c",
            f"drop database if exists {SRC} with (force)",
            "-c",
            f"drop database if exists {DST} with (force)",
        )


if __name__ == "__main__":
    sys.exit(main())
